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
use tray_icon::{
	Icon, MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent,
	menu::{Menu, MenuEvent, MenuItem},
};
use wry::{WebContext, WebViewBuilder};

#[derive(Debug, Deserialize)]
#[serde(tag = "type", rename_all = "lowercase", deny_unknown_fields)]
enum Message {
	Ready { iip: bool },
	Input { data: String },
	Outputack { id: u64 },
	Resize { cols: u16, rows: u16 },
}

#[derive(Default)]
struct StartupState {
	started: bool,
	closing: bool,
}
impl StartupState {
	fn begin_close(&mut self) {
		self.closing = true;
	}
	fn accept_ready(&mut self) -> bool {
		if self.started || self.closing {
			return false;
		}
		self.started = true;
		true
	}
	fn may_cleanup(&self, child_exists: bool) -> bool {
		self.closing && !child_exists
	}
}

#[derive(Default)]
struct NavigationGate {
	target: Option<control::NavigationTarget>,
	open: bool,
	active: usize,
}
struct NavigationPermit(std::sync::Arc<std::sync::Mutex<NavigationGate>>);
impl Drop for NavigationPermit {
	fn drop(&mut self) {
		if let Ok(mut gate) = self.0.lock() {
			gate.active -= 1;
		}
	}
}
fn enter_navigation(
	gate: &std::sync::Arc<std::sync::Mutex<NavigationGate>>,
) -> Option<(control::NavigationTarget, NavigationPermit)> {
	let mut state = gate.lock().ok()?;
	if !state.open {
		return None;
	}
	let target = state.target.clone()?;
	state.active = state.active.checked_add(1)?;
	Some((target, NavigationPermit(gate.clone())))
}

enum AppEvent {
	Page(Message),
	Output(Vec<u8>, u64, SyncSender<()>),
	InputWritten,
	InputFailed { written: usize, message: String },
	TrayRestore,
	TrayCheck,
	InstanceWake(SyncSender<bool>),
	InstanceError(String),
	QuitRequested,
	QuitResult { generation: u64, result: std::result::Result<(), String> },
	QuitTimeout(u64),
	CleanupTick,
	Exited { message: String, success: bool },
	Error(String),
}

fn write_input(
	writer: &mut impl Write,
	bytes: &[u8],
) -> std::result::Result<(), (usize, std::io::Error)> {
	let mut written = 0;
	while written < bytes.len() {
		match writer.write(&bytes[written..]) {
			Ok(0) => {
				return Err((written, std::io::Error::new(std::io::ErrorKind::WriteZero, "终端写入为零")));
			}
			Ok(count) => written += count,
			Err(e) if e.kind() == std::io::ErrorKind::Interrupted => continue,
			Err(e) => return Err((written, e)),
		}
	}
	Ok(())
}

#[cfg(windows)]
fn start_instance(
	event_loop: &tao::event_loop::EventLoop<AppEvent>,
	directory: Option<&std::ffi::OsStr>,
	navigation: std::sync::Arc<std::sync::Mutex<NavigationGate>>,
	scan_slot: std::sync::Arc<std::sync::atomic::AtomicBool>,
) -> Result<bool> {
	use single_instance::{Election, Names, Reply, Request};
	let channel = std::env::var("YAZI_SHELL_CHANNEL").unwrap_or_else(|_| "source".into());
	let names = Names::new(&channel)?;
	let path = directory
		.map(|p| p.to_str().map(str::to_owned).ok_or_else(|| anyhow::anyhow!("路径包含无法传递的字符")))
		.transpose()?;
	let proxy = event_loop.create_proxy();
	let (startup_tx, startup_rx) = mpsc::sync_channel::<std::result::Result<bool, String>>(1);
	thread::spawn(move || match names.elect() {
		Err(e) => {
			let _ = startup_tx.send(Err(format!("单实例选举失败：{e}")));
		}
		Ok(Election::Secondary(names)) => {
			let id = format!(
				"{}-{}",
				std::process::id(),
				std::time::SystemTime::now()
					.duration_since(std::time::UNIX_EPOCH)
					.unwrap_or_default()
					.as_nanos()
			);
			let request = Request { id, path };
			let result = names
				.request(&request, std::time::Duration::from_secs(25))
				.map_err(|e| format!("无法联系已有窗口：{e}"))
				.and_then(|r| {
					if matches!(r.status.as_str(), "visible" | "navigated" | "already") {
						Ok(false)
					} else {
						Err(r.message)
					}
				});
			let _ = startup_tx.send(result);
		}
		Ok(Election::Primary(primary)) => {
			let mut first = true;
			loop {
				let ready = std::cell::Cell::new(false);
				let result = primary.serve_once_ready(
					std::time::Duration::from_secs(1),
					|| {
						ready.set(true);
						if first {
							let _ = startup_tx.send(Ok(true));
							first = false;
						}
					},
					|request| {
						let id = request.id;
						let outcome = if let Some(path) = request.path {
							let Some((target, _permit)) = enter_navigation(&navigation) else {
								return Reply {
									id,
									status: "rejected".into(),
									message:
										"路径转发尚未就绪或已关闭，未提交导航；若因退出请求关闭，请安全退出后重启恢复"
											.into(),
								};
							};
							match control::navigate(&target, &path, &id, scan_slot.clone()) {
								control::NavigationOutcome::Navigated => Some("navigated"),
								control::NavigationOutcome::Already => Some("already"),
								control::NavigationOutcome::ChangedWithError => {
									return Reply {
										id,
										status: "unknown".into(),
										message: "目标路径已提交但后续步骤出错，请检查窗口，勿自动重试".into(),
									};
								}
								control::NavigationOutcome::Rejected(message) => {
									return Reply { id, status: "rejected".into(), message };
								}
								control::NavigationOutcome::Unknown(message) => {
									return Reply { id, status: "unknown".into(), message };
								}
							}
						} else {
							None
						};
						let (tx, rx) = mpsc::sync_channel(1);
						let shown = proxy.send_event(AppEvent::InstanceWake(tx)).is_ok()
							&& rx.recv_timeout(std::time::Duration::from_secs(2)).unwrap_or(false);
						if shown {
							let status = outcome.unwrap_or("visible");
							Reply {
								id,
								status: status.into(),
								message: if outcome.is_some() {
									"路径已切换；列表仍可能加载或失败".into()
								} else {
									"已有窗口可见".into()
								},
							}
						} else {
							Reply {
								id,
								status: "failed".into(),
								message: if outcome.is_some() {
									"路径可能已切换，但窗口未确认可见；请勿自动重试".into()
								} else {
									"未能确认已有窗口可见".into()
								},
							}
						}
					},
				);
				if let Err(e) = result {
					if !ready.get() {
						let message = format!("单实例管道不可用：{e}");
						if first {
							let _ = startup_tx.send(Err(message));
						} else {
							let _ = proxy.send_event(AppEvent::InstanceError(message));
						}
						break;
					}
					if e.kind() != std::io::ErrorKind::TimedOut {
						eprintln!("单实例请求未处理：{e}");
					}
				}
			}
		}
	});
	match startup_rx.recv_timeout(std::time::Duration::from_secs(28)) {
		Ok(Ok(primary)) => Ok(primary),
		Ok(Err(message)) => anyhow::bail!("{message}"),
		Err(e) => anyhow::bail!("单实例初始化未完成：{e}"),
	}
}

#[cfg(windows)]
fn show_startup_error(message: &str) {
	use std::os::windows::ffi::OsStrExt;
	use windows_sys::Win32::UI::WindowsAndMessaging::{MB_ICONERROR, MB_OK, MessageBoxW};
	let title: Vec<u16> =
		std::ffi::OsStr::new("私有文件管理器").encode_wide().chain(Some(0)).collect();
	let text: Vec<u16> = std::ffi::OsStr::new(message).encode_wide().chain(Some(0)).collect();
	unsafe {
		MessageBoxW(std::ptr::null_mut(), text.as_ptr(), title.as_ptr(), MB_OK | MB_ICONERROR);
	}
}

fn cleanup_runtime(
	runtime: &mut Option<protected_runtime::PrivateRuntime>,
	log_dir: &std::path::Path,
) {
	if let Some(r) = runtime.take() {
		let path = r.root().to_owned();
		if let Err(e) = r.cleanup() {
			let message = format!("运行目录保留于 {}：{e}", path.display());
			eprintln!("{message}");
			if let Ok(mut file) = std::fs::OpenOptions::new()
				.create(true)
				.append(true)
				.open(log_dir.join("retained-runtime.log"))
			{
				let _ = writeln!(file, "{message}");
			}
		}
	}
}

fn continue_cleanup(pending: &mut Option<(std::time::Instant, String, bool, bool)>, exit: bool) {
	if let Some((_, _, _, flag)) = pending {
		*flag |= exit;
	}
}

fn main() -> Result<()> {
	let result = run();
	#[cfg(windows)]
	if let Err(e) = &result {
		show_startup_error(&format!("{e:#}"));
	}
	result
}
fn run() -> Result<()> {
	let mut args = std::env::args_os().skip(1);
	let program = PathBuf::from(args.next().context("用法：yazi-windows-shell <yazi.exe> [目录]")?);
	if !program.is_absolute() || !program.is_file() {
		bail!("Yazi 程序必须是存在的绝对路径");
	}
	let directory = args.next();
	if args.next().is_some() {
		bail!("仅支持一个初始目录");
	}
	let event_loop = EventLoopBuilder::<AppEvent>::with_user_event().build();
	let navigation = std::sync::Arc::new(std::sync::Mutex::new(NavigationGate::default()));
	let scan_slot = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
	#[cfg(windows)]
	match start_instance(&event_loop, directory.as_deref(), navigation.clone(), scan_slot.clone()) {
		Ok(true) => {}
		Ok(false) => return Ok(()),
		Err(e) => return Err(e),
	}
	let data_dir = (|| -> Result<PathBuf> {
		let data_dir = PathBuf::from(
			std::env::var_os("YAZI_SHELL_WEBVIEW_DATA")
				.context("请指定绝对路径 YAZI_SHELL_WEBVIEW_DATA")?,
		);
		if !data_dir.is_absolute() {
			bail!("YAZI_SHELL_WEBVIEW_DATA 必须是绝对路径");
		}
		std::fs::create_dir_all(&data_dir)?;
		Ok(data_dir)
	})();
	let data_dir = match data_dir {
		Ok(value) => value,
		Err(e) => return Err(e),
	};
	let runtime_base = std::env::var_os("YAZI_SHELL_RUNTIME_BASE")
		.map(PathBuf::from)
		.unwrap_or_else(|| data_dir.clone());
	let log_dir = data_dir.clone();
	let mut context = WebContext::new(Some(data_dir));
	let builder = WindowBuilder::new().with_title("私有文件管理器（外壳原型）");
	let window = builder.build(&event_loop)?;
	let menu = Menu::new();
	let restore = MenuItem::with_id("restore", "恢复窗口", true, None);
	let quit = MenuItem::with_id("quit", "退出", true, None);
	menu.append_items(&[&restore, &quit])?;
	let mut pixels = vec![0u8; 16 * 16 * 4];
	for y in 0..16 {
		for x in 0..16 {
			let i = (y * 16 + x) * 4;
			let color = if (3..13).contains(&x) && (4..12).contains(&y) {
				[242, 190, 70, 255]
			} else {
				[42, 85, 127, 255]
			};
			pixels[i..i + 4].copy_from_slice(&color);
		}
	}
	let icon = Icon::from_rgba(pixels, 16, 16)?;
	let tray = match TrayIconBuilder::new()
		.with_icon(icon)
		.with_tooltip("私有文件管理器")
		.with_menu(Box::new(menu))
		.with_menu_on_left_click(false)
		.build()
	{
		Ok(tray) => Some(tray),
		Err(e) => {
			eprintln!("创建托盘失败，窗口将保持可见：{e}");
			None
		}
	};
	let restore_proxy = event_loop.create_proxy();
	TrayIconEvent::set_event_handler(Some(move |event| {
		if matches!(
			event,
			TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. }
				| TrayIconEvent::DoubleClick { button: MouseButton::Left, .. }
		) {
			let _ = restore_proxy.send_event(AppEvent::TrayRestore);
		}
	}));
	let menu_proxy = event_loop.create_proxy();
	MenuEvent::set_event_handler(Some(move |event: MenuEvent| match event.id.as_ref() {
		"restore" => {
			let _ = menu_proxy.send_event(AppEvent::TrayRestore);
		}
		"quit" => {
			let _ = menu_proxy.send_event(AppEvent::QuitRequested);
		}
		_ => {}
	}));
	if tray.is_some() {
		let check_proxy = event_loop.create_proxy();
		thread::spawn(move || {
			loop {
				thread::sleep(std::time::Duration::from_secs(2));
				if check_proxy.send_event(AppEvent::TrayCheck).is_err() {
					break;
				}
			}
		});
	}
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
	let mut runtime =
		Some(protected_runtime::PrivateRuntime::create(&runtime_base).context("创建安全运行目录失败")?);
	let runtime_dir = runtime.as_ref().expect("created runtime").root().to_owned();
	let client_id = runtime.as_ref().expect("created runtime").client_id();
	let mut gate = navigation.lock().map_err(|_| anyhow::anyhow!("导航状态不可用"))?;
	gate.target = Some(control::NavigationTarget {
		yazi: program.clone(),
		ya: program.with_file_name("ya.exe"),
		runtime: runtime_dir.clone(),
		client_id,
	});
	gate.open = true;
	drop(gate);
	let proxy = event_loop.create_proxy();
	let mut master: Option<Box<dyn MasterPty + Send>> = None;
	let mut writer: Option<SyncSender<Vec<u8>>> = None;
	let mut output_ack: Option<(u64, SyncSender<()>)> = None;
	let initial_tray = tray.as_ref().map(|t| t.set_tooltip(Some("私有文件管理器")));
	if let Some(Err(e)) = &initial_tray {
		eprintln!("托盘注册检查失败：{e:?}");
	}
	let mut tray_ready = initial_tray.is_some_and(|r| r.is_ok());
	let mut hidden = false;
	let mut quitting = false;
	let mut control_running = false;
	let mut quit_generation = 0u64;
	let mut child_exit: Option<(String, bool)> = None;
	let mut cleanup_pending: Option<(std::time::Instant, String, bool, bool)> = None;
	let mut killer: Option<Box<dyn portable_pty::ChildKiller + Send + Sync>> = None;
	let mut size = PtySize { rows: 24, cols: 80, pixel_width: 0, pixel_height: 0 };
	let mut startup = StartupState::default();
	event_loop.run(move |event, _, flow| {
		*flow = ControlFlow::Wait;
		match event {
			Event::WindowEvent { event: WindowEvent::CloseRequested, .. } => {
				if killer.is_none() {
					startup.begin_close();
					if cleanup_pending.is_some() {
						continue_cleanup(&mut cleanup_pending, true);
					} else {
						if let Ok(mut gate) = navigation.lock() {
							gate.open = false;
						}
						cleanup_pending = Some((std::time::Instant::now(), String::new(), true, true));
						let _ = proxy.send_event(AppEvent::CleanupTick);
					}
				} else {
					let status = tray.as_ref().map(|t| t.set_tooltip(Some("私有文件管理器")));
					if let Some(Err(e)) = &status {
						eprintln!("关闭时托盘检查失败：{e:?}");
					}
					tray_ready = status.is_some_and(|r| r.is_ok());
					if tray_ready {
						window.set_visible(false);
						hidden = true;
					} else {
						window.set_visible(true);
						window.set_title("托盘不可用，窗口保持打开；安全退出尚未实现");
					}
				}
			}
			Event::UserEvent(AppEvent::InstanceWake(reply)) => {
				window.set_minimized(false);
				window.set_visible(true);
				window.set_focus();
				hidden = false;
				let _ = reply.send(window.is_visible());
			}
			Event::UserEvent(AppEvent::InstanceError(message)) => {
				window.set_visible(true);
				hidden = false;
				window.set_title(&message);
				eprintln!("{message}");
			}
			Event::UserEvent(AppEvent::QuitRequested) => {
				window.set_minimized(false);
				window.set_visible(true);
				window.set_focus();
				hidden = false;
				if killer.is_none() {
					startup.begin_close();
					if cleanup_pending.is_some() {
						continue_cleanup(&mut cleanup_pending, true);
					} else {
						if let Ok(mut gate) = navigation.lock() {
							gate.open = false;
						}
						cleanup_pending = Some((std::time::Instant::now(), String::new(), true, true));
						let _ = proxy.send_event(AppEvent::CleanupTick);
					}
				} else if !quitting {
					if let Ok(mut gate) = navigation.lock() {
						gate.open = false;
					}
					quitting = true;
					control_running = true;
					quit_generation = quit_generation.wrapping_add(1);
					let generation = quit_generation;
					let p = proxy.clone();
					let yazi = program.clone();
					let ya = program.with_file_name("ya.exe");
					let root = runtime_dir.clone();
					let nav_gate = navigation.clone();
					let pending_scan = scan_slot.clone();
					window.set_title("正在请求安全退出…");
					thread::spawn(move || {
						let result = (|| -> std::io::Result<()> {
							let drain_deadline = std::time::Instant::now() + std::time::Duration::from_secs(5);
							loop {
								let idle = nav_gate.lock().map(|g| g.active == 0).unwrap_or(false)
									&& !pending_scan.load(std::sync::atomic::Ordering::Acquire);
								if idle {
									break;
								}
								if std::time::Instant::now() >= drain_deadline {
									return Err(std::io::Error::other(
										"导航工作未结束，退出未发送；路径请求保持关闭",
									));
								}
								thread::sleep(std::time::Duration::from_millis(50));
							}
							let deadline = std::time::Instant::now() + std::time::Duration::from_secs(3);
							loop {
								match protected_runtime::PrivateRuntime::verify_socket_at(&root) {
									Ok(()) => break,
									Err(e)
										if e.kind() == std::io::ErrorKind::NotFound
											&& std::time::Instant::now() < deadline =>
									{
										thread::sleep(std::time::Duration::from_millis(50))
									}
									Err(e) => return Err(e),
								}
							}
							control::send_quit(&yazi, &ya, &root, client_id, std::time::Duration::from_secs(3))
						})()
						.map_err(|e| e.to_string());
						let _ = p.send_event(AppEvent::QuitResult { generation, result });
					});
				}
			}
			Event::UserEvent(AppEvent::QuitResult { generation, result })
				if generation == quit_generation =>
			{
				control_running = false;
				match result {
					Err(error) => {
						quitting = false;
						window.set_visible(true);
						hidden = false;
						window.set_title(&format!("退出请求失败：{error}；路径转发已关闭，安全退出后重启恢复"));
						eprintln!("退出请求失败：{error}");
					}
					Ok(()) => {
						window.set_title("退出请求已发送，等待 Yazi 确认与退出…");
						let p = proxy.clone();
						thread::spawn(move || {
							thread::sleep(std::time::Duration::from_secs(30));
							let _ = p.send_event(AppEvent::QuitTimeout(generation));
						});
					}
				}
				if let Some((message, success)) = child_exit.take() {
					let requested_exit = cleanup_pending.as_ref().is_some_and(|p| p.3);
					cleanup_pending = Some((
						std::time::Instant::now(),
						message,
						success,
						requested_exit || (quitting && success),
					));
					let _ = proxy.send_event(AppEvent::CleanupTick);
				}
			}
			Event::UserEvent(AppEvent::QuitTimeout(generation))
				if generation == quit_generation && quitting && !control_running =>
			{
				quitting = false;
				window.set_visible(true);
				hidden = false;
				window.set_title("退出未完成或已取消；路径转发关闭，安全退出后重启恢复");
			}
			Event::UserEvent(AppEvent::TrayRestore) => {
				window.set_visible(true);
				window.set_focus();
				hidden = false;
			}
			Event::UserEvent(AppEvent::TrayCheck) => {
				let status = tray.as_ref().map(|t| t.set_tooltip(Some("私有文件管理器")));
				if tray_ready {
					if let Some(Err(e)) = &status {
						eprintln!("托盘注册已失效：{e:?}");
					}
				}
				tray_ready = status.is_some_and(|r| r.is_ok());
				if !tray_ready && hidden {
					window.set_visible(true);
					hidden = false;
					window.set_title("托盘不可用，窗口已恢复");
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
			Event::UserEvent(AppEvent::InputFailed { written, message }) => {
				writer = None;
				let _ = webview.evaluate_script(&format!("window.inputFailed({written})"));
				window.set_title(&message);
				eprintln!("{message}");
			}
			Event::UserEvent(AppEvent::InputWritten) => {
				if let Err(e) = webview.evaluate_script("window.inputWritten()") {
					let _ = webview.evaluate_script("window.inputStopped()");
					window.set_title(&format!("终端输入确认失败：{e}"));
				}
			}
			Event::UserEvent(AppEvent::Page(Message::Ready { iip })) if startup.accept_ready() => {
				let result = (|| -> Result<_> {
					let pair = native_pty_system().openpty(size)?;
					let mut cmd = CommandBuilder::new(&program);
					cmd.arg("--client-id");
					cmd.arg(client_id.to_string());
					if iip {
						cmd.arg("--shell-image-protocol");
						cmd.arg("iip");
					} else {
						window.set_title("图片预览不可用：本地解码自检失败");
					}
					cmd.env_clear();
					for (key, value) in std::env::vars_os() {
						cmd.env(key, value);
					}
					cmd.env("XDG_RUNTIME_DIR", &runtime_dir);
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
							if let Err((written, e)) = write_input(&mut write, &bytes) {
								let _ = p.send_event(AppEvent::InputFailed {
									written,
									message: format!("终端输入失败：{e}"),
								});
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
					thread::spawn(move || match child.wait() {
						Ok(status) => {
							let _ = p.send_event(AppEvent::Exited {
								message: format!("Yazi 已退出：{status}"),
								success: status.success(),
							});
						}
						Err(e) => {
							let _ = p.send_event(AppEvent::Error(format!("无法确认 Yazi 已退出：{e}")));
						}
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
			Event::UserEvent(AppEvent::Exited { message, success }) => {
				startup.begin_close();
				if let Ok(mut state) = navigation.lock() {
					state.open = false;
					state.target = None;
				}
				killer = None;
				writer = None;
				let _ = webview.evaluate_script("window.inputStopped()");
				eprintln!("{message}");
				if control_running {
					child_exit = Some((message, success));
				} else {
					cleanup_pending =
						Some((std::time::Instant::now(), message, success, quitting && success));
					let _ = proxy.send_event(AppEvent::CleanupTick);
				}
			}

			Event::UserEvent(AppEvent::CleanupTick) => {
				if let Some((started, message, _success, exit)) = cleanup_pending.take() {
					if !startup.may_cleanup(killer.is_some()) {
						window.set_visible(true);
						hidden = false;
						window.set_title("清理已停止：子进程仍在或关闭状态无效");
						eprintln!("清理已停止：子进程仍在或关闭状态无效，运行目录保留");
						return;
					}
					let idle = !control_running
						&& navigation.lock().map(|g| g.active == 0).unwrap_or(false)
						&& !scan_slot.load(std::sync::atomic::Ordering::Acquire);
					if idle {
						cleanup_runtime(&mut runtime, &log_dir);
					} else if started.elapsed() >= std::time::Duration::from_secs(5) {
						if let Some(r) = runtime.take() {
							let text = format!("运行目录保留于 {}：控制工作未在限时内结束", r.root().display());
							eprintln!("{text}");
							if let Ok(mut f) = std::fs::OpenOptions::new()
								.create(true)
								.append(true)
								.open(log_dir.join("retained-runtime.log"))
							{
								let _ = writeln!(f, "{text}");
							}
						}
					} else {
						cleanup_pending = Some((started, message, _success, exit));
						let p = proxy.clone();
						thread::spawn(move || {
							thread::sleep(std::time::Duration::from_millis(100));
							let _ = p.send_event(AppEvent::CleanupTick);
						});
						return;
					}
					if exit {
						*flow = ControlFlow::Exit;
					} else {
						window.set_visible(true);
						hidden = false;
						window.set_title(&message);
					}
				}
			}
			Event::UserEvent(AppEvent::Error(message)) => {
				writer = None;
				let _ = webview.evaluate_script("window.inputStopped()");
				window.set_visible(true);
				hidden = false;
				window.set_title(&message);
				eprintln!("{message}");
			}
			_ => {}
		}
	});
}

#[cfg(test)]
mod tests {
	use super::*;
	#[test]
	fn close_then_ready_then_cleanup_cannot_spawn() {
		let mut state = StartupState::default();
		state.begin_close();
		assert!(!state.accept_ready());
		assert!(state.may_cleanup(false));
		assert!(!state.may_cleanup(true));
	}
	#[test]
	fn ready_only_once_and_cleanup_needs_closing() {
		let mut state = StartupState::default();
		assert!(state.accept_ready());
		assert!(!state.accept_ready());
		assert!(!state.may_cleanup(false));
		state.begin_close();
		assert!(!state.may_cleanup(true));
		assert!(state.may_cleanup(false));
	}
	#[test]
	fn navigation_gate_closes_before_cleanup_and_tracks_inflight() {
		let gate = std::sync::Arc::new(std::sync::Mutex::new(NavigationGate {
			target: Some(control::NavigationTarget {
				yazi: "yazi".into(),
				ya: "ya".into(),
				runtime: "runtime".into(),
				client_id: 1,
			}),
			open: true,
			active: 0,
		}));
		let (_, permit) = enter_navigation(&gate).unwrap();
		{
			let mut state = gate.lock().unwrap();
			state.open = false;
			assert_eq!(state.active, 1);
		}
		assert!(enter_navigation(&gate).is_none());
		drop(permit);
		assert_eq!(gate.lock().unwrap().active, 0);
	}
	struct Partial {
		remaining: usize,
		data: Vec<u8>,
	}
	impl Write for Partial {
		fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
			if self.remaining == 0 {
				return Err(std::io::Error::other("simulated"));
			}
			let count = self.remaining.min(bytes.len());
			self.data.extend_from_slice(&bytes[..count]);
			self.remaining -= count;
			Ok(count)
		}
		fn flush(&mut self) -> std::io::Result<()> {
			Ok(())
		}
	}
	#[test]
	fn counts_written_bytes_on_failure() {
		let mut w = Partial { remaining: 3, data: vec![] };
		let (count, _) = write_input(&mut w, b"abcdef").unwrap_err();
		assert_eq!(count, 3);
		assert_eq!(w.data, b"abc");
	}
	#[test]
	fn writes_all_bytes_on_success() {
		let mut w = Partial { remaining: 6, data: vec![] };
		write_input(&mut w, b"abcdef").unwrap();
		assert_eq!(w.data, b"abcdef");
	}
}
#[cfg(windows)]
mod control;
#[cfg(windows)]
mod protected_runtime;
#[cfg(windows)]
mod single_instance;
