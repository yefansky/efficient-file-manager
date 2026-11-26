use anyhow::{Context, Result, bail};
use base64::{Engine as _, engine::general_purpose::STANDARD};
use portable_pty::{CommandBuilder, MasterPty, PtySize, native_pty_system};
use serde::Deserialize;
use std::{
	io::{Read, Write},
	path::PathBuf,
	sync::mpsc::{self, SyncSender},
	thread,
};
use tao::{
	event::{Event, WindowEvent},
	event_loop::{ControlFlow, EventLoopBuilder},
	window::WindowBuilder,
};
use wry::{WebContext, WebViewBuilder};

#[derive(Debug, Deserialize)]
#[serde(tag = "type", rename_all = "lowercase", deny_unknown_fields)]
enum Message {
	Ready,
	Input { data: String },
	Outputack { id: u64 },
	Resize { cols: u16, rows: u16 },
}
enum AppEvent {
	Page(Message),
	Output(Vec<u8>, u64, SyncSender<()>),
	InputWritten,
	CloseTimeout,
	Exited(String),
	Error(String),
}

fn main() -> Result<()> {
	let mut args = std::env::args_os().skip(1);
	let program = PathBuf::from(args.next().context("用法：yazi-windows-shell <yazi.exe> [目录]")?);
	if !program.is_absolute() || !program.is_file() {
		bail!("Yazi 程序必须是存在的绝对路径");
	}
	let directory = args.next();
	if args.next().is_some() {
		bail!("仅支持一个初始目录");
	}
	let data_dir = PathBuf::from(
		std::env::var_os("YAZI_SHELL_WEBVIEW_DATA")
			.context("请指定绝对路径 YAZI_SHELL_WEBVIEW_DATA")?,
	);
	if !data_dir.is_absolute() {
		bail!("YAZI_SHELL_WEBVIEW_DATA 必须是绝对路径");
	}
	std::fs::create_dir_all(&data_dir)?;
	let mut context = WebContext::new(Some(data_dir));
	let event_loop = EventLoopBuilder::<AppEvent>::with_user_event().build();
	let window = WindowBuilder::new().with_title("私有文件管理器（外壳原型）").build(&event_loop)?;
	let html = include_str!("../assets/index.html")
		.replace("__CSS__", include_str!("../assets/xterm.css"))
		.replace("__XTERM__", include_str!("../assets/xterm.js"))
		.replace("__FIT__", include_str!("../assets/addon-fit.js"))
		.replace("__IMAGE__", include_str!("../assets/addon-image.js"));
	let page_proxy = event_loop.create_proxy();
	let webview = WebViewBuilder::new_with_web_context(&mut context)
		.with_custom_protocol("yazi".into(), move |_, request| {
			if request.uri().path() == "/" {
				wry::http::Response::builder()
					.header("Content-Type", "text/html; charset=utf-8")
					.body(std::borrow::Cow::Owned(html.clone().into_bytes()))
					.unwrap()
			} else {
				wry::http::Response::builder()
					.status(404)
					.body(std::borrow::Cow::Borrowed(&[] as &[u8]))
					.unwrap()
			}
		})
		.with_url("http://yazi.localhost/")
		.with_navigation_handler(|url| url == "http://yazi.localhost/")
		.with_new_window_req_handler(|_, _| wry::NewWindowResponse::Deny)
		.with_ipc_handler(move |request| {
			if request.uri().to_string() != "http://yazi.localhost/" || request.body().len() > 1024 * 1024
			{
				return;
			}
			if let Ok(message) = serde_json::from_str::<Message>(request.body()) {
				let _ = page_proxy.send_event(AppEvent::Page(message));
			}
		})
		.build(&window)
		.context("创建 WebView2 失败，请检查运行时及用户数据目录")?;
	let proxy = event_loop.create_proxy();
	let mut master: Option<Box<dyn MasterPty + Send>> = None;
	let mut writer: Option<SyncSender<Vec<u8>>> = None;
	let mut output_ack: Option<(u64, SyncSender<()>)> = None;
	let mut closing = false;
	let mut killer: Option<Box<dyn portable_pty::ChildKiller + Send + Sync>> = None;
	let mut size = PtySize { rows: 24, cols: 80, pixel_width: 0, pixel_height: 0 };
	let mut started = false;
	event_loop.run(move |event, _, flow| {
		*flow = ControlFlow::Wait;
		match event {
			Event::WindowEvent { event: WindowEvent::CloseRequested, .. } => {
				if let Some(k) = killer.as_mut() {
					closing = true;
					window.set_title("正在关闭…");
					if let Err(e) = k.kill() {
						closing = false;
						window.set_title(&format!("关闭进程失败：{e}"));
					} else {
						let timeout = proxy.clone();
						thread::spawn(move || {
							thread::sleep(std::time::Duration::from_secs(10));
							let _ = timeout.send_event(AppEvent::CloseTimeout);
						});
					}
				} else {
					*flow = ControlFlow::Exit;
				}
			}
			Event::UserEvent(AppEvent::Page(Message::Resize { cols, rows }))
				if (1..=1000).contains(&cols) && (1..=1000).contains(&rows) =>
			{
				size.cols = cols;
				size.rows = rows;
				if let Some(p) = &master {
					if let Err(e) = p.resize(size) {
						eprintln!("终端缩放失败: {e}");
					}
				}
			}
			Event::UserEvent(AppEvent::Page(Message::Input { data })) => {
				let result = STANDARD.decode(data).map_err(|e| e.to_string()).and_then(|bytes| {
					if bytes.len() > 8192 {
						return Err("输入块过大".into());
					}
					writer
						.as_ref()
						.ok_or("终端输入已关闭".to_owned())?
						.try_send(bytes)
						.map_err(|e| e.to_string())
				});
				if let Err(e) = result {
					let _ = webview.evaluate_script("window.inputStopped()");
					window.set_title(&format!("终端输入失败：{e}"));
				}
			}
			Event::UserEvent(AppEvent::Page(Message::Outputack { id })) => {
				if output_ack.as_ref().is_some_and(|(pending, _)| *pending == id) {
					if let Some((_, ack)) = output_ack.take() {
						let _ = ack.send(());
					}
				}
			}
			Event::UserEvent(AppEvent::InputWritten) => {
				if let Err(e) = webview.evaluate_script("window.inputWritten()") {
					let _ = webview.evaluate_script("window.inputStopped()");
					window.set_title(&format!("终端输入确认失败：{e}"));
				}
			}
			Event::UserEvent(AppEvent::Page(Message::Ready)) if !started => {
				started = true;
				let result = (|| -> Result<_> {
					let pair = native_pty_system().openpty(size)?;
					let mut cmd = CommandBuilder::new(&program);
					cmd.env_clear();
					for (key, value) in std::env::vars_os() {
						cmd.env(key, value);
					}
					if let Some(path) = &directory {
						cmd.arg(path);
					}
					let mut reader = pair.master.try_clone_reader()?;
					let mut write = pair.master.take_writer()?;
					let mut child = pair.slave.spawn_command(cmd)?;
					let kill = child.clone_killer();
					let (input_tx, input_rx) = mpsc::sync_channel::<Vec<u8>>(1);
					let p = proxy.clone();
					thread::spawn(move || {
						while let Ok(bytes) = input_rx.recv() {
							if let Err(e) = write.write_all(&bytes) {
								let _ = p.send_event(AppEvent::Error(format!("终端输入失败：{e}")));
								break;
							}
							if p.send_event(AppEvent::InputWritten).is_err() {
								break;
							}
						}
					});
					let p = proxy.clone();
					thread::spawn(move || {
						let mut buffer = [0u8; 8192];
						let mut id = 0u64;
						loop {
							match reader.read(&mut buffer) {
								Ok(0) => break,
								Ok(n) => {
									id += 1;
									let (ack, received) = mpsc::sync_channel(1);
									if p.send_event(AppEvent::Output(buffer[..n].to_vec(), id, ack)).is_err() {
										break;
									}
									if received.recv_timeout(std::time::Duration::from_secs(30)).is_err() {
										let _ = p.send_event(AppEvent::Error("终端渲染确认超时".into()));
										break;
									}
								}
								Err(e) => {
									let _ = p.send_event(AppEvent::Error(format!("读取终端失败: {e}")));
									break;
								}
							}
						}
					});
					let p = proxy.clone();
					thread::spawn(move || {
						let message = match child.wait() {
							Ok(status) => format!("Yazi 已退出：{status}"),
							Err(e) => format!("等待 Yazi 失败：{e}"),
						};
						let _ = p.send_event(AppEvent::Exited(message));
					});
					Ok((pair.master, input_tx, kill))
				})();
				match result {
					Ok((m, w, k)) => {
						master = Some(m);
						writer = Some(w);
						killer = Some(k);
						if let Err(e) = webview.evaluate_script("window.inputReady()") {
							window.set_title(&format!("输入初始化失败：{e}"));
						}
					}
					Err(e) => {
						window.set_title(&format!("启动失败：{e:#}"));
						eprintln!("启动失败：{e:#}");
					}
				}
			}
			Event::UserEvent(AppEvent::Output(bytes, id, ack)) => {
				let encoded = STANDARD.encode(bytes);
				output_ack = Some((id, ack));
				if let Err(e) = webview.evaluate_script(&format!("window.acceptBytes('{encoded}',{id})")) {
					window.set_title(&format!("终端显示失败：{e}"));
				}
			}
			Event::UserEvent(AppEvent::CloseTimeout) if closing => {
				closing = false;
				window.set_title("等待子进程退出超时，请再次关闭");
			}
			Event::UserEvent(AppEvent::Exited(message)) => {
				killer = None;
				writer = None;
				if closing {
					*flow = ControlFlow::Exit;
				} else {
					let _ = webview.evaluate_script("window.inputStopped()");
					window.set_title(&message);
				}
				eprintln!("{message}");
			}
			Event::UserEvent(AppEvent::Error(message)) => {
				let _ = webview.evaluate_script("window.inputStopped()");
				if let Some(k) = killer.as_mut() {
					let _ = k.kill();
				}
				window.set_title(&message);
				eprintln!("{message}");
			}
			_ => {}
		}
	});
}
