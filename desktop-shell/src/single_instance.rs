#![allow(dead_code)]
//! Windows single-instance primitives. Navigation is rejected until a completion
//! contract is available. SID and session checks separate
//! users and sessions; they do not authenticate the elected primary against a
//! malicious process with the same account and permissions.
use serde::{Deserialize, Serialize};
use std::{
	ffi::{OsStr, c_void},
	io, mem,
	os::windows::ffi::OsStrExt,
	ptr, thread,
	time::{Duration, Instant},
};
use windows_sys::Win32::{
	Foundation::{
		CloseHandle, ERROR_ALREADY_EXISTS, ERROR_NO_DATA, ERROR_PIPE_BUSY, ERROR_PIPE_CONNECTED,
		ERROR_PIPE_LISTENING, GetLastError, HANDLE, INVALID_HANDLE_VALUE, LocalFree, STILL_ACTIVE,
	},
	Security::{
		Authorization::{ConvertSidToStringSidW, ConvertStringSecurityDescriptorToSecurityDescriptorW},
		GetTokenInformation, SECURITY_ATTRIBUTES, TOKEN_QUERY, TOKEN_USER, TokenUser,
	},
	Storage::FileSystem::{
		CreateFileW, FILE_FLAG_FIRST_PIPE_INSTANCE, OPEN_EXISTING, PIPE_ACCESS_DUPLEX, ReadFile,
		WriteFile,
	},
	System::{
		Pipes::{
			ConnectNamedPipe, CreateNamedPipeW, DisconnectNamedPipe, GetNamedPipeClientProcessId,
			GetNamedPipeServerProcessId, PIPE_NOWAIT, PIPE_READMODE_BYTE, PIPE_REJECT_REMOTE_CLIENTS,
			PIPE_TYPE_BYTE, SetNamedPipeHandleState,
		},
		RemoteDesktop::ProcessIdToSessionId,
		Threading::{
			CreateMutexW, GetCurrentProcess, GetCurrentProcessId, GetExitCodeProcess, OpenProcess,
			OpenProcessToken, PROCESS_QUERY_LIMITED_INFORMATION,
		},
	},
};
const MAX_FRAME: usize = 16 * 1024;
const IO_TIMEOUT: Duration = Duration::from_secs(3);
fn wide(s: &str) -> Vec<u16> {
	OsStr::new(s).encode_wide().chain(Some(0)).collect()
}
fn error() -> io::Error {
	io::Error::last_os_error()
}
struct Handle(HANDLE);
impl Drop for Handle {
	fn drop(&mut self) {
		unsafe {
			CloseHandle(self.0);
		}
	}
}
struct Descriptor(*mut c_void);
impl Drop for Descriptor {
	fn drop(&mut self) {
		unsafe {
			LocalFree(self.0);
		}
	}
}
pub(crate) fn current_sid() -> io::Result<String> {
	process_sid(unsafe { GetCurrentProcess() })
}
fn process_sid(process: HANDLE) -> io::Result<String> {
	unsafe {
		let mut token = ptr::null_mut();
		if OpenProcessToken(process, TOKEN_QUERY, &mut token) == 0 {
			return Err(error());
		}
		let token = Handle(token);
		let mut size = 0;
		GetTokenInformation(token.0, TokenUser, ptr::null_mut(), 0, &mut size);
		if size == 0 {
			return Err(error());
		}
		let mut data = vec![0u8; size as usize];
		if GetTokenInformation(token.0, TokenUser, data.as_mut_ptr().cast(), size, &mut size) == 0 {
			return Err(error());
		}
		let user = ptr::read_unaligned(data.as_ptr().cast::<TOKEN_USER>());
		let mut raw = ptr::null_mut();
		if ConvertSidToStringSidW(user.User.Sid, &mut raw) == 0 {
			return Err(error());
		}
		let mut len = 0;
		while *raw.add(len) != 0 {
			len += 1
		}
		let result = String::from_utf16_lossy(std::slice::from_raw_parts(raw, len));
		LocalFree(raw.cast());
		Ok(result)
	}
}
fn security(sid: &str) -> io::Result<Descriptor> {
	unsafe {
		let sddl = wide(&format!("D:P(A;;GA;;;{sid})"));
		let mut desc = ptr::null_mut();
		if ConvertStringSecurityDescriptorToSecurityDescriptorW(
			sddl.as_ptr(),
			1,
			&mut desc,
			ptr::null_mut(),
		) == 0
		{
			return Err(error());
		}
		Ok(Descriptor(desc))
	}
}
fn attrs(desc: &Descriptor) -> SECURITY_ATTRIBUTES {
	SECURITY_ATTRIBUTES {
		nLength: mem::size_of::<SECURITY_ATTRIBUTES>() as u32,
		lpSecurityDescriptor: desc.0,
		bInheritHandle: 0,
	}
}
#[derive(Clone)]
pub struct Names {
	sid: String,
	session: u32,
	mutex: Vec<u16>,
	pipe: Vec<u16>,
}
impl Names {
	pub fn new(channel: &str) -> io::Result<Self> {
		if !matches!(channel, "source" | "installed") {
			return Err(io::Error::new(io::ErrorKind::InvalidInput, "无效的应用渠道"));
		}
		let sid = current_sid()?;
		let mut session = 0;
		if unsafe { ProcessIdToSessionId(GetCurrentProcessId(), &mut session) } == 0 {
			return Err(error());
		}
		let key = format!("YaziPrivate-{sid}-{session}-{channel}");
		Ok(Self {
			sid,
			session,
			mutex: wide(&format!("Local\\{key}")),
			pipe: wide(&format!("\\\\.\\pipe\\{key}")),
		})
	}
}
fn verify_peer(pipe: HANDLE, names: &Names, client: bool) -> io::Result<()> {
	unsafe {
		let mut pid = 0;
		let get_pid = |p: &mut u32| {
			if client {
				GetNamedPipeClientProcessId(pipe, p)
			} else {
				GetNamedPipeServerProcessId(pipe, p)
			}
		};
		if get_pid(&mut pid) == 0 || pid == 0 {
			return Err(io::Error::new(io::ErrorKind::PermissionDenied, "无法确认管道对端进程"));
		}
		let raw = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid);
		if raw.is_null() {
			return Err(io::Error::new(io::ErrorKind::PermissionDenied, "无法检查管道对端"));
		}
		let process = Handle(raw);
		let mut session = 0;
		let mut code = 0;
		if ProcessIdToSessionId(pid, &mut session) == 0
			|| session != names.session
			|| GetExitCodeProcess(process.0, &mut code) == 0
			|| code != STILL_ACTIVE as u32
			|| process_sid(process.0).ok().as_deref() != Some(names.sid.as_str())
		{
			return Err(io::Error::new(io::ErrorKind::PermissionDenied, "管道对端身份或会话不符"));
		}
		let mut again = 0;
		if get_pid(&mut again) == 0
			|| again != pid
			|| GetExitCodeProcess(process.0, &mut code) == 0
			|| code != STILL_ACTIVE as u32
		{
			return Err(io::Error::new(io::ErrorKind::PermissionDenied, "管道对端已变化或退出"));
		}
		Ok(())
	}
}
pub enum Election {
	Primary(Primary),
	Secondary(Names),
}
pub struct Primary {
	_mutex: Handle,
	names: Names,
}
impl Names {
	pub fn elect(self) -> io::Result<Election> {
		unsafe {
			let desc = security(&self.sid)?;
			let a = attrs(&desc);
			let h = CreateMutexW(&a, 0, self.mutex.as_ptr());
			if h.is_null() {
				return Err(error());
			}
			let already = GetLastError() == ERROR_ALREADY_EXISTS;
			let h = Handle(h);
			if already {
				drop(h);
				Ok(Election::Secondary(self))
			} else {
				Ok(Election::Primary(Primary { _mutex: h, names: self }))
			}
		}
	}
}
#[derive(Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Request {
	pub id: String,
	pub path: Option<String>,
}
impl Request {
	fn validate(&self) -> io::Result<()> {
		if self.id.is_empty()
			|| self.id.len() > 128
			|| !self.id.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
		{
			return Err(io::Error::new(io::ErrorKind::InvalidInput, "请求 ID 无效"));
		}
		if let Some(path) = &self.path {
			if path.contains('\0')
				|| !std::path::Path::new(path).is_absolute()
				|| std::path::Path::new(path)
					.components()
					.any(|c| matches!(c, std::path::Component::ParentDir))
			{
				return Err(io::Error::new(io::ErrorKind::InvalidInput, "路径必须是绝对路径"));
			}
		}
		Ok(())
	}
}
#[derive(Debug, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Reply {
	pub id: String,
	pub status: String,
	pub message: String,
}
fn read_exact(h: HANDLE, buf: &mut [u8], deadline: Instant) -> io::Result<()> {
	let mut pos = 0;
	while pos < buf.len() {
		if Instant::now() >= deadline {
			return Err(io::Error::new(io::ErrorKind::TimedOut, "管道读取超时"));
		}
		let mut n = 0;
		let ok = unsafe {
			ReadFile(h, buf[pos..].as_mut_ptr(), (buf.len() - pos) as u32, &mut n, ptr::null_mut())
		};
		if ok != 0 && n > 0 {
			pos += n as usize;
			continue;
		}
		let code = unsafe { GetLastError() };
		if ok == 0 && code != ERROR_NO_DATA && code != ERROR_PIPE_LISTENING {
			return Err(error());
		}
		thread::sleep(Duration::from_millis(10));
	}
	Ok(())
}
fn write_all(h: HANDLE, buf: &[u8], deadline: Instant) -> io::Result<()> {
	let mut pos = 0;
	while pos < buf.len() {
		if Instant::now() >= deadline {
			return Err(io::Error::new(io::ErrorKind::TimedOut, "管道写入超时"));
		}
		let mut n = 0;
		let ok = unsafe {
			WriteFile(h, buf[pos..].as_ptr(), (buf.len() - pos) as u32, &mut n, ptr::null_mut())
		};
		if ok != 0 && n > 0 {
			pos += n as usize;
			continue;
		}
		let code = unsafe { GetLastError() };
		if ok == 0 && code != ERROR_NO_DATA && code != ERROR_PIPE_LISTENING {
			return Err(error());
		}
		thread::sleep(Duration::from_millis(10));
	}
	Ok(())
}
fn encode_frame<T: Serialize>(value: &T) -> io::Result<Vec<u8>> {
	let data = serde_json::to_vec(value).map_err(io::Error::other)?;
	if data.len() > MAX_FRAME {
		return Err(io::Error::new(io::ErrorKind::InvalidInput, "请求超过长度限制"));
	}
	Ok(data)
}
fn send_frame<T: Serialize>(h: HANDLE, value: &T, deadline: Instant) -> io::Result<()> {
	let data = encode_frame(value)?;
	write_all(h, &(data.len() as u32).to_le_bytes(), deadline)?;
	write_all(h, &data, deadline)
}
fn recv_frame<T: serde::de::DeserializeOwned>(h: HANDLE, deadline: Instant) -> io::Result<T> {
	let mut size = [0u8; 4];
	read_exact(h, &mut size, deadline)?;
	let size = u32::from_le_bytes(size) as usize;
	if size == 0 || size > MAX_FRAME {
		return Err(io::Error::new(io::ErrorKind::InvalidData, "管道消息长度无效"));
	}
	let mut data = vec![0; size];
	read_exact(h, &mut data, deadline)?;
	serde_json::from_slice(&data).map_err(io::Error::other)
}
impl Primary {
	pub fn serve_once(
		&self,
		wait: Duration,
		handler: impl FnOnce(Request) -> Reply,
	) -> io::Result<()> {
		self.serve_once_ready(wait, || {}, handler)
	}
	pub fn serve_once_ready(
		&self,
		wait: Duration,
		ready: impl FnOnce(),
		handler: impl FnOnce(Request) -> Reply,
	) -> io::Result<()> {
		unsafe {
			let desc = security(&self.names.sid)?;
			let a = attrs(&desc);
			let raw = CreateNamedPipeW(
				self.names.pipe.as_ptr(),
				PIPE_ACCESS_DUPLEX | FILE_FLAG_FIRST_PIPE_INSTANCE,
				PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_NOWAIT | PIPE_REJECT_REMOTE_CLIENTS,
				1,
				MAX_FRAME as u32,
				MAX_FRAME as u32,
				0,
				&a,
			);
			if raw == INVALID_HANDLE_VALUE {
				return Err(error());
			}
			let pipe = Handle(raw);
			ready();
			let deadline = Instant::now() + wait;
			loop {
				if ConnectNamedPipe(pipe.0, ptr::null_mut()) != 0 || GetLastError() == ERROR_PIPE_CONNECTED
				{
					break;
				}
				if GetLastError() != ERROR_PIPE_LISTENING {
					return Err(error());
				}
				if Instant::now() >= deadline {
					return Err(io::Error::new(io::ErrorKind::TimedOut, "等待连接超时"));
				}
				thread::sleep(Duration::from_millis(10));
			}
			verify_peer(pipe.0, &self.names, true)?;
			let deadline = Instant::now() + IO_TIMEOUT;
			let request: Request = recv_frame(pipe.0, deadline)?;
			request.validate()?;
			let id = request.id.clone();
			let reply = handler(request);
			if reply.id != id {
				return Err(io::Error::new(io::ErrorKind::InvalidData, "响应 ID 不匹配"));
			}
			let reply_deadline = Instant::now() + IO_TIMEOUT;
			send_frame(pipe.0, &reply, reply_deadline)?;
			let mut receipt = [0u8; 1];
			read_exact(pipe.0, &mut receipt, reply_deadline)?;
			if receipt != [0xAC] {
				return Err(io::Error::new(io::ErrorKind::InvalidData, "缺少响应收据"));
			}
			DisconnectNamedPipe(pipe.0);
			Ok(())
		}
	}
}
impl Names {
	pub fn request(&self, request: &Request, timeout: Duration) -> io::Result<Reply> {
		unsafe {
			request.validate()?;
			let deadline = Instant::now() + timeout;
			let h = loop {
				let raw = CreateFileW(
					self.pipe.as_ptr(),
					0xC0000000,
					0,
					ptr::null(),
					OPEN_EXISTING,
					0,
					ptr::null_mut(),
				);
				if raw != INVALID_HANDLE_VALUE {
					break Handle(raw);
				}
				let code = GetLastError();
				if code != ERROR_PIPE_BUSY && code != 2 {
					return Err(error());
				}
				if Instant::now() >= deadline {
					return Err(io::Error::new(io::ErrorKind::TimedOut, "主实例管道未就绪"));
				}
				thread::sleep(Duration::from_millis(10));
			};
			verify_peer(h.0, self, false)?;
			let mode = PIPE_READMODE_BYTE | PIPE_NOWAIT;
			if SetNamedPipeHandleState(h.0, &mode, ptr::null(), ptr::null()) == 0 {
				return Err(error());
			}
			send_frame(h.0, request, deadline)?;
			let reply: Reply = recv_frame(h.0, deadline)?;
			if reply.id != request.id {
				return Err(io::Error::new(io::ErrorKind::InvalidData, "响应 ID 不匹配"));
			}
			write_all(h.0, &[0xAC], deadline)?;
			Ok(reply)
		}
	}
}

#[cfg(test)]
mod tests {
	use super::*;
	use std::sync::mpsc;
	#[test]
	fn election_and_actual_pipe_round_trip() {
		let names = isolated_names(&format!("thread-{}", std::process::id()));
		let worker_names = names.clone();
		let (tx, rx) = mpsc::channel();
		std::thread::scope(|scope| {
			scope.spawn(move || {
				let primary = match worker_names.elect().unwrap() {
					Election::Primary(p) => p,
					_ => panic!("expected primary"),
				};
				tx.send(()).unwrap();
				primary
					.serve_once(Duration::from_secs(5), |r| Reply {
						id: r.id,
						status: "unsupported".into(),
						message: "尚未执行导航".into(),
					})
					.unwrap();
			});
			rx.recv().unwrap();
			assert!(matches!(names.clone().elect().unwrap(), Election::Secondary(_)));
			let request = Request { id: "test-1".into(), path: Some("G:\\test".into()) };
			let reply = names.request(&request, Duration::from_secs(5)).unwrap();
			assert_eq!(reply.status, "unsupported");
			assert_eq!(reply.id, request.id);
		});
	}
	#[test]
	fn invalid_channel_rejected() {
		assert!(Names::new("untrusted").is_err());
	}
	#[test]
	fn invalid_requests_rejected() {
		assert!(Request { id: "".into(), path: None }.validate().is_err());
		assert!(Request { id: "ok".into(), path: Some("relative".into()) }.validate().is_err());
		assert!(
			Request { id: "ok".into(), path: Some("G:\\base\\..\\file".into()) }.validate().is_err()
		);
		assert!(Request { id: "ok".into(), path: Some("G:\\bad\0name".into()) }.validate().is_err());
		assert!(Request { id: "ok".into(), path: Some("G:\\safe".into()) }.validate().is_ok());
	}
	fn isolated_names(key: &str) -> Names {
		let mut n = Names::new("source").unwrap();
		let name = format!("YaziPrivate-test-{}-{}", n.sid, key);
		n.mutex = wide(&format!("Local\\{name}"));
		n.pipe = wide(&format!("\\\\.\\pipe\\{name}"));
		n
	}
	#[test]
	fn subprocess_server_helper() {
		let Ok(key) = std::env::var("YAZI_SHELL_TEST_KEY") else {
			return;
		};
		let primary = match isolated_names(&key).elect().unwrap() {
			Election::Primary(p) => p,
			_ => panic!("expected primary"),
		};
		primary
			.serve_once(Duration::from_secs(8), |r| Reply {
				id: r.id,
				status: "unsupported".into(),
				message: "未执行导航".into(),
			})
			.unwrap();
	}
	#[test]
	fn separate_process_election_and_reply() {
		let key = format!("{}", std::process::id());
		let names = isolated_names(&key);
		let mut child = std::process::Command::new(std::env::current_exe().unwrap())
			.args(["--exact", "single_instance::tests::subprocess_server_helper", "--nocapture"])
			.env("YAZI_SHELL_TEST_KEY", &key)
			.stdout(std::process::Stdio::null())
			.stderr(std::process::Stdio::null())
			.spawn()
			.unwrap();
		let deadline = Instant::now() + Duration::from_secs(5);
		loop {
			match names.clone().elect().unwrap() {
				Election::Secondary(_) => break,
				Election::Primary(p) => drop(p),
			}
			if Instant::now() >= deadline {
				let _ = child.kill();
				let _ = child.wait();
				panic!("child did not acquire mutex");
			}
			thread::sleep(Duration::from_millis(10));
		}
		let req = Request { id: "process-test".into(), path: None };
		let reply = names.request(&req, Duration::from_secs(5)).unwrap();
		assert_eq!(reply.status, "unsupported");
		assert!(child.wait().unwrap().success());
		assert!(matches!(names.elect().unwrap(), Election::Primary(_)));
	}
	#[test]
	fn missing_server_times_out_and_oversized_frame_is_rejected() {
		let names = isolated_names(&format!("missing-{}", std::process::id()));
		let req = Request { id: "test".into(), path: None };
		assert_eq!(
			names.request(&req, Duration::from_millis(80)).unwrap_err().kind(),
			io::ErrorKind::TimedOut
		);
		let oversized = "x".repeat(MAX_FRAME + 1);
		assert_eq!(
			send_frame(ptr::null_mut(), &oversized, Instant::now() + Duration::from_secs(1))
				.unwrap_err()
				.kind(),
			io::ErrorKind::InvalidInput
		);
	}
	#[test]
	fn descriptor_contains_only_current_sid_allow_rule() {
		use windows_sys::Win32::Security::{
			Authorization::ConvertSecurityDescriptorToStringSecurityDescriptorW,
			DACL_SECURITY_INFORMATION,
		};
		let sid = current_sid().unwrap();
		let desc = security(&sid).unwrap();
		let mut raw = ptr::null_mut();
		let mut len = 0;
		assert_ne!(
			unsafe {
				ConvertSecurityDescriptorToStringSecurityDescriptorW(
					desc.0,
					1,
					DACL_SECURITY_INFORMATION,
					&mut raw,
					&mut len,
				)
			},
			0
		);
		let text =
			unsafe { String::from_utf16_lossy(std::slice::from_raw_parts(raw, (len - 1) as usize)) };
		unsafe {
			LocalFree(raw.cast());
		}
		assert!(text.contains(&sid));
		assert!(text.starts_with("D:P"));
		assert_eq!(text.matches("(A;").count(), 1);
	}
	#[test]
	fn utf8_frame_limit_counts_bytes() {
		let prefix = Request { id: "a".into(), path: Some("G:\\".into()) };
		let overhead = serde_json::to_vec(&prefix).unwrap().len();
		let fit = (MAX_FRAME - overhead) / 3;
		let good = Request { id: "a".into(), path: Some(format!("G:\\{}", "文".repeat(fit))) };
		let bad = Request { id: "a".into(), path: Some(format!("G:\\{}", "文".repeat(fit + 1))) };
		assert!(encode_frame(&good).unwrap().len() <= MAX_FRAME);
		assert_eq!(encode_frame(&bad).unwrap_err().kind(), io::ErrorKind::InvalidInput);
	}
	#[test]
	fn slow_client_cannot_block_indefinitely_and_second_times_out() {
		let names = isolated_names(&format!("slow-{}", std::process::id()));
		let worker_names = names.clone();
		let (tx, rx) = mpsc::channel();
		std::thread::scope(|scope| {
			let worker = scope.spawn(move || {
				let primary = match worker_names.elect().unwrap() {
					Election::Primary(p) => p,
					_ => panic!("expected primary"),
				};
				tx.send(()).unwrap();
				primary.serve_once(Duration::from_secs(5), |r| Reply {
					id: r.id,
					status: "unsupported".into(),
					message: String::new(),
				})
			});
			rx.recv().unwrap();
			let until = Instant::now() + Duration::from_secs(3);
			let slow = loop {
				let raw = unsafe {
					CreateFileW(
						names.pipe.as_ptr(),
						0xC0000000,
						0,
						ptr::null(),
						OPEN_EXISTING,
						0,
						ptr::null_mut(),
					)
				};
				if raw != INVALID_HANDLE_VALUE {
					break Handle(raw);
				}
				if Instant::now() >= until {
					panic!("pipe not ready");
				}
				thread::sleep(Duration::from_millis(10));
			};
			let req = Request { id: "other".into(), path: None };
			let start = Instant::now();
			let err = names.request(&req, Duration::from_millis(100)).unwrap_err();
			assert_eq!(err.kind(), io::ErrorKind::TimedOut);
			assert!(start.elapsed() < Duration::from_secs(1));
			let result = worker.join().unwrap();
			assert_eq!(result.unwrap_err().kind(), io::ErrorKind::TimedOut);
			drop(slow);
		});
	}
	#[test]
	fn peer_pid_lookup_failure_is_denied() {
		let names = isolated_names("bad-handle");
		assert_eq!(
			verify_peer(ptr::null_mut(), &names, true).unwrap_err().kind(),
			io::ErrorKind::PermissionDenied
		);
		assert_eq!(
			verify_peer(ptr::null_mut(), &names, false).unwrap_err().kind(),
			io::ErrorKind::PermissionDenied
		);
	}
	#[test]
	fn mismatched_peer_session_is_denied() {
		let names = isolated_names(&format!("session-{}", std::process::id()));
		let worker_names = names.clone();
		let (tx, rx) = mpsc::channel();
		std::thread::scope(|scope| {
			let worker = scope.spawn(move || {
				let primary = match worker_names.elect().unwrap() {
					Election::Primary(p) => p,
					_ => panic!("expected primary"),
				};
				tx.send(()).unwrap();
				primary.serve_once(Duration::from_secs(3), |r| Reply {
					id: r.id,
					status: "unsupported".into(),
					message: String::new(),
				})
			});
			rx.recv().unwrap();
			let mut wrong = names.clone();
			wrong.session = names.session.wrapping_add(1);
			let req = Request { id: "session-check".into(), path: None };
			assert_eq!(
				wrong.request(&req, Duration::from_secs(3)).unwrap_err().kind(),
				io::ErrorKind::PermissionDenied
			);
			assert!(worker.join().unwrap().is_err());
		});
	}
}
