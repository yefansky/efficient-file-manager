#![allow(dead_code)]
//! Bounded control helper invocation; it never terminates the Yazi process.
use std::{
	io::{self, Read},
	os::windows::process::CommandExt,
	path::Path,
	process::{Command, Stdio},
	thread,
	time::{Duration, Instant},
};
const CREATE_NO_WINDOW: u32 = 0x08000000;
const MAX_OUTPUT: u64 = 64 * 1024;
fn run(
	program: &Path,
	args: &[&str],
	runtime: Option<&Path>,
	yazi_id: Option<u64>,
	timeout: Duration,
) -> io::Result<Vec<u8>> {
	let mut command = Command::new(program);
	command
		.args(args)
		.creation_flags(CREATE_NO_WINDOW)
		.stdin(Stdio::null())
		.stdout(Stdio::piped())
		.stderr(Stdio::null());
	if let Some(path) = runtime {
		command.env("XDG_RUNTIME_DIR", path);
	}
	if let Some(id) = yazi_id {
		command.env("YAZI_ID", id.to_string());
	}
	let mut child = command.spawn()?;
	let mut output = child.stdout.take().ok_or_else(|| io::Error::other("无法读取控制进程输出"))?;
	let (tx, rx) = std::sync::mpsc::sync_channel(1);
	thread::spawn(move || {
		let mut bytes = Vec::new();
		let result = (&mut output).take(MAX_OUTPUT + 1).read_to_end(&mut bytes);
		let _ = tx.send((result, bytes));
	});
	let deadline = Instant::now() + timeout;
	let status = loop {
		match child.try_wait() {
			Ok(Some(status)) => break status,
			Ok(None) => {}
			Err(e) => {
				let _ = child.kill();
				let _ = child.wait();
				return Err(e);
			}
		}
		if Instant::now() >= deadline {
			let _ = child.kill();
			let _ = child.wait();
			return Err(io::Error::new(io::ErrorKind::TimedOut, "控制进程超时"));
		}
		thread::sleep(Duration::from_millis(20));
	};
	let remaining = deadline.saturating_duration_since(Instant::now());
	let (result, bytes) = rx
		.recv_timeout(remaining)
		.map_err(|_| io::Error::new(io::ErrorKind::TimedOut, "等待控制进程输出超时"))?;
	result?;
	if bytes.len() > MAX_OUTPUT as usize {
		return Err(io::Error::new(io::ErrorKind::InvalidData, "控制进程输出过长"));
	}
	if !status.success() {
		return Err(io::Error::other(format!("控制进程退出失败：{status}")));
	}
	Ok(bytes)
}
fn version_signature(bytes: &[u8]) -> io::Result<String> {
	let text = std::str::from_utf8(bytes).map_err(io::Error::other)?;
	let mut lines = text.lines();
	lines.next().ok_or_else(|| io::Error::new(io::ErrorKind::InvalidData, "版本输出为空"))?;
	let rest = lines.collect::<Vec<_>>().join("\n");
	if !rest.contains("Version:") {
		return Err(io::Error::new(io::ErrorKind::InvalidData, "版本输出格式不完整"));
	}
	Ok(rest)
}
pub fn send_quit(
	yazi: &Path,
	ya: &Path,
	runtime: &Path,
	id: u64,
	timeout: Duration,
) -> io::Result<()> {
	if !ya.is_file() {
		return Err(io::Error::new(io::ErrorKind::NotFound, "同目录 ya.exe 不存在"));
	}
	let yazi_version = version_signature(&run(yazi, &["--version"], None, None, timeout)?)?;
	let ya_version = version_signature(&run(ya, &["--version"], None, None, timeout)?)?;
	if yazi_version != ya_version {
		return Err(io::Error::new(io::ErrorKind::InvalidData, "ya 与 Yazi 版本不一致"));
	}
	run(ya, &["emit-to", &id.to_string(), "quit"], Some(runtime), None, timeout)?;
	Ok(())
}
#[derive(Clone)]
pub struct NavigationTarget {
	pub yazi: std::path::PathBuf,
	pub ya: std::path::PathBuf,
	pub runtime: std::path::PathBuf,
	pub client_id: u64,
}
#[derive(Debug, PartialEq)]
pub enum NavigationOutcome {
	Navigated,
	Already,
	ChangedWithError,
	Rejected(String),
	Unknown(String),
}
pub fn navigate(
	target: &NavigationTarget,
	path: &str,
	request: &str,
	slot: std::sync::Arc<std::sync::atomic::AtomicBool>,
) -> NavigationOutcome {
	use std::sync::atomic::Ordering;
	if let Err(e) = crate::protected_runtime::PrivateRuntime::verify_socket_at(&target.runtime) {
		return NavigationOutcome::Rejected(format!("控制 socket 未就绪或不安全：{e}"));
	}
	let timeout = Duration::from_secs(3);
	let result = (|| -> io::Result<Vec<String>> {
		let yazi_version = version_signature(&run(&target.yazi, &["--version"], None, None, timeout)?)?;
		let ya_version = version_signature(&run(&target.ya, &["--version"], None, None, timeout)?)?;
		if yazi_version != ya_version {
			return Err(io::Error::new(io::ErrorKind::InvalidData, "ya 与 Yazi 版本不一致"));
		}
		let raw = run(
			&target.ya,
			&["exec", "shell_context"],
			Some(&target.runtime),
			Some(target.client_id),
			timeout,
		)?;
		serde_json::from_slice::<Vec<String>>(&raw).map_err(io::Error::other)
	})();
	let context = match result {
		Ok(v) if v.len() == 3 => v,
		Ok(_) => return NavigationOutcome::Rejected("导航上下文格式无效".into()),
		Err(e) => return NavigationOutcome::Rejected(format!("读取导航上下文失败：{e}")),
	};
	let normalized: std::path::PathBuf = Path::new(path).components().collect();
	let Some(normalized) = normalized.to_str().map(str::to_owned) else {
		return NavigationOutcome::Rejected("路径不能编码为 UTF-8".into());
	};
	if slot.compare_exchange(false, true, Ordering::AcqRel, Ordering::Acquire).is_err() {
		return NavigationOutcome::Rejected("上一目录检查尚未结束，请稍后重试".into());
	}
	let (tx, rx) = std::sync::mpsc::sync_channel(1);
	let to_check = normalized.clone();
	thread::spawn(move || {
		struct Release(std::sync::Arc<std::sync::atomic::AtomicBool>);
		impl Drop for Release {
			fn drop(&mut self) {
				self.0.store(false, Ordering::Release);
			}
		}
		let _release = Release(slot);
		let result = std::fs::read_dir(to_check).and_then(|mut entries| match entries.next() {
			Some(Err(e)) => Err(e),
			_ => Ok(()),
		});
		let _ = tx.send(result);
	});
	let deadline =
		unsafe { windows_sys::Win32::System::SystemInformation::GetTickCount64() }.saturating_add(6000);
	match rx.recv_timeout(Duration::from_secs(3)) {
		Ok(Ok(())) => {}
		Ok(Err(e)) => return NavigationOutcome::Rejected(format!("无法打开目标目录：{e}")),
		Err(_) => {
			return NavigationOutcome::Rejected("目录检查超时，未提交导航；后台检查可能仍在结束".into());
		}
	}
	let tab = format!("--tab={}", context[0]);
	let epoch = format!("--epoch={}", context[1]);
	let deadline_arg = format!("--deadline={deadline}");
	let request_arg = format!("--request={request}");
	let path_arg = format!("--target={normalized}");
	let result = run(
		&target.ya,
		&["exec", "shell_commit", &path_arg, &tab, &epoch, &deadline_arg, &request_arg],
		Some(&target.runtime),
		Some(target.client_id),
		timeout,
	);
	match result {
		Ok(raw) => match serde_json::from_slice::<String>(&raw).as_deref() {
			Ok("navigated") => NavigationOutcome::Navigated,
			Ok("already_at_target") => NavigationOutcome::Already,
			Ok("navigated_with_error") => NavigationOutcome::ChangedWithError,
			_ => NavigationOutcome::Unknown("提交返回无法识别的结果，请勿自动重试".into()),
		},
		Err(e) => NavigationOutcome::Unknown(format!("提交回执未确认：{e}；请勿自动重试")),
	}
}

#[cfg(test)]
mod tests {
	use super::*;
	#[test]
	fn compares_full_version_fields() {
		let a = b"Yazi\n Version: 1\n Debug: true\n";
		let b = b"Ya\n Version: 1\n Debug: true\n";
		let c = b"Ya\n Version: 2\n Debug: true\n";
		assert_eq!(version_signature(a).unwrap(), version_signature(b).unwrap());
		assert_ne!(version_signature(a).unwrap(), version_signature(c).unwrap());
		assert!(version_signature(b"invalid").is_err());
	}
	#[test]
	fn missing_helper_fails() {
		let path = std::env::temp_dir().join("missing-yazi-control-should-not-exist.exe");
		assert_eq!(
			send_quit(&path, &path, &std::env::temp_dir(), 1, Duration::from_millis(100))
				.unwrap_err()
				.kind(),
			io::ErrorKind::NotFound
		);
	}
	#[test]
	fn helper_timeout_kills_only_helper() {
		let exe = Path::new(r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe");
		let start = Instant::now();
		let result = run(
			exe,
			&["-NoProfile", "-Command", "Start-Sleep -Seconds 10"],
			None,
			None,
			Duration::from_millis(300),
		);
		assert_eq!(result.unwrap_err().kind(), io::ErrorKind::TimedOut);
		assert!(start.elapsed() < Duration::from_secs(3));
	}
}
