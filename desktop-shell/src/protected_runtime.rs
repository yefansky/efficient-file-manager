#![allow(dead_code)]
//! Private per-run DDS directory; cleanup is explicit after child exit.
use crate::single_instance::current_sid;
use std::{
	ffi::{OsStr, c_void},
	io, mem,
	os::windows::ffi::OsStrExt,
	path::{Path, PathBuf},
	ptr,
};
use windows_sys::Win32::{
	Foundation::{CloseHandle, HANDLE, INVALID_HANDLE_VALUE, LocalFree},
	Security::{
		Authorization::{
			ConvertSecurityDescriptorToStringSecurityDescriptorW,
			ConvertStringSecurityDescriptorToSecurityDescriptorW, GetNamedSecurityInfoW, GetSecurityInfo,
			SE_FILE_OBJECT,
		},
		Cryptography::{BCRYPT_USE_SYSTEM_PREFERRED_RNG, BCryptGenRandom},
		DACL_SECURITY_INFORMATION, OWNER_SECURITY_INFORMATION, SECURITY_ATTRIBUTES,
	},
	Storage::FileSystem::{
		CreateDirectoryW, CreateFileW, DELETE, FILE_ATTRIBUTE_TAG_INFO, FILE_DISPOSITION_INFO,
		FILE_FLAG_OPEN_REPARSE_POINT, FILE_READ_ATTRIBUTES, FILE_SHARE_DELETE, FILE_SHARE_READ,
		FILE_SHARE_WRITE, FileAttributeTagInfo, FileDispositionInfo, GetFileInformationByHandleEx,
		OPEN_EXISTING, SetFileInformationByHandle,
	},
	System::SystemServices::IO_REPARSE_TAG_AF_UNIX,
};
fn wide(s: &OsStr) -> Vec<u16> {
	s.encode_wide().chain(Some(0)).collect()
}
struct FileHandle(HANDLE);
impl Drop for FileHandle {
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
fn random_bytes<const N: usize>() -> io::Result<[u8; N]> {
	let mut bytes = [0u8; N];
	let status = unsafe {
		BCryptGenRandom(ptr::null_mut(), bytes.as_mut_ptr(), N as u32, BCRYPT_USE_SYSTEM_PREFERRED_RNG)
	};
	if status < 0 {
		return Err(io::Error::other(format!("系统随机数失败：0x{:08x}", status as u32)));
	}
	Ok(bytes)
}
fn create_directory(path: &Path, sid: &str) -> io::Result<()> {
	unsafe {
		let sddl = format!("O:{sid}D:P(A;OICI;FA;;;{sid})");
		let encoded = wide(OsStr::new(&sddl));
		let mut raw = ptr::null_mut();
		if ConvertStringSecurityDescriptorToSecurityDescriptorW(
			encoded.as_ptr(),
			1,
			&mut raw,
			ptr::null_mut(),
		) == 0
		{
			return Err(io::Error::last_os_error());
		}
		let descriptor = Descriptor(raw);
		let attrs = SECURITY_ATTRIBUTES {
			nLength: mem::size_of::<SECURITY_ATTRIBUTES>() as u32,
			lpSecurityDescriptor: descriptor.0,
			bInheritHandle: 0,
		};
		if CreateDirectoryW(wide(path.as_os_str()).as_ptr(), &attrs) == 0 {
			return Err(io::Error::last_os_error());
		}
		Ok(())
	}
}
fn verify_directory(path: &Path, sid: &str) -> io::Result<()> {
	unsafe {
		let metadata = std::fs::symlink_metadata(path)?;
		if !metadata.is_dir() || metadata.file_type().is_symlink() {
			return Err(io::Error::new(io::ErrorKind::PermissionDenied, "运行目录不是普通目录"));
		}
		let mut descriptor = ptr::null_mut();
		let code = GetNamedSecurityInfoW(
			wide(path.as_os_str()).as_ptr(),
			SE_FILE_OBJECT,
			OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
			ptr::null_mut(),
			ptr::null_mut(),
			ptr::null_mut(),
			ptr::null_mut(),
			&mut descriptor,
		);
		if code != 0 {
			return Err(io::Error::from_raw_os_error(code as i32));
		}
		let descriptor = Descriptor(descriptor);
		let mut raw = ptr::null_mut();
		let mut len = 0;
		if ConvertSecurityDescriptorToStringSecurityDescriptorW(
			descriptor.0,
			1,
			OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
			&mut raw,
			&mut len,
		) == 0
		{
			return Err(io::Error::last_os_error());
		}
		let actual =
			String::from_utf16_lossy(std::slice::from_raw_parts(raw, len.saturating_sub(1) as usize));
		LocalFree(raw.cast());
		let expected = format!("O:{sid}D:P(A;OICI;FA;;;{sid})");
		if actual != expected {
			return Err(io::Error::new(
				io::ErrorKind::PermissionDenied,
				format!("运行目录 ACL 不符合预期：{actual}"),
			));
		}
		Ok(())
	}
}
fn validate_socket_path(path: &Path) -> io::Result<()> {
	let text = path
		.to_str()
		.ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "DDS 路径不是有效 UTF-8"))?;
	let len = text.len();
	if len >= 108 {
		return Err(io::Error::new(
			io::ErrorKind::InvalidInput,
			format!(
				"DDS socket 路径 {len} 字节，必须少于 108 字节；请将 YAZI_SHELL_RUNTIME_BASE 指向更短的安全目录"
			),
		));
	}
	Ok(())
}
fn open_verified_socket(path: &Path, sid: &str, delete: bool) -> io::Result<FileHandle> {
	unsafe {
		let access = FILE_READ_ATTRIBUTES | 0x00020000 | if delete { DELETE } else { 0 };
		let raw = CreateFileW(
			wide(path.as_os_str()).as_ptr(),
			access,
			FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
			ptr::null(),
			OPEN_EXISTING,
			FILE_FLAG_OPEN_REPARSE_POINT,
			ptr::null_mut(),
		);
		if raw == INVALID_HANDLE_VALUE {
			return Err(io::Error::last_os_error());
		}
		let handle = FileHandle(raw);
		let mut info: FILE_ATTRIBUTE_TAG_INFO = mem::zeroed();
		if GetFileInformationByHandleEx(
			handle.0,
			FileAttributeTagInfo,
			(&mut info as *mut FILE_ATTRIBUTE_TAG_INFO).cast(),
			mem::size_of::<FILE_ATTRIBUTE_TAG_INFO>() as u32,
		) == 0
		{
			return Err(io::Error::last_os_error());
		}
		if info.ReparseTag != IO_REPARSE_TAG_AF_UNIX {
			return Err(io::Error::new(io::ErrorKind::PermissionDenied, "DDS 对象不是 AF_UNIX socket"));
		}
		let mut descriptor = ptr::null_mut();
		let code = GetSecurityInfo(
			handle.0,
			SE_FILE_OBJECT,
			DACL_SECURITY_INFORMATION,
			ptr::null_mut(),
			ptr::null_mut(),
			ptr::null_mut(),
			ptr::null_mut(),
			&mut descriptor,
		);
		if code != 0 {
			return Err(io::Error::from_raw_os_error(code as i32));
		}
		let descriptor = Descriptor(descriptor);
		let mut raw = ptr::null_mut();
		let mut len = 0;
		if ConvertSecurityDescriptorToStringSecurityDescriptorW(
			descriptor.0,
			1,
			DACL_SECURITY_INFORMATION,
			&mut raw,
			&mut len,
		) == 0
		{
			return Err(io::Error::last_os_error());
		}
		let actual =
			String::from_utf16_lossy(std::slice::from_raw_parts(raw, len.saturating_sub(1) as usize));
		LocalFree(raw.cast());
		if actual != format!("D:(A;ID;FA;;;{sid})") {
			return Err(io::Error::new(
				io::ErrorKind::PermissionDenied,
				format!("DDS socket DACL 不符合预期：{actual}"),
			));
		}
		Ok(handle)
	}
}
fn delete_verified_socket(handle: FileHandle) -> io::Result<()> {
	unsafe {
		let info = FILE_DISPOSITION_INFO { DeleteFile: true };
		if SetFileInformationByHandle(
			handle.0,
			FileDispositionInfo,
			(&info as *const FILE_DISPOSITION_INFO).cast(),
			mem::size_of::<FILE_DISPOSITION_INFO>() as u32,
		) == 0
		{
			return Err(io::Error::last_os_error());
		}
		drop(handle);
		Ok(())
	}
}
pub struct PrivateRuntime {
	root: PathBuf,
	client_id: u64,
}
impl PrivateRuntime {
	pub fn create(base: &Path) -> io::Result<Self> {
		if !base.is_absolute() {
			return Err(io::Error::new(io::ErrorKind::InvalidInput, "运行目录根必须为绝对路径"));
		}
		let sid = current_sid()?;
		verify_directory(base, &sid)
			.map_err(|e| io::Error::new(e.kind(), format!("运行目录根未通过所有者/DACL 检查：{e}")))?;
		let id = u64::from_le_bytes(random_bytes::<8>()?).max(1);
		let random = random_bytes::<16>()?;
		let suffix = random.iter().map(|b| format!("{b:02x}")).collect::<String>();
		let root = base.join(format!(".host-runtime-{suffix}"));
		validate_socket_path(&root.join("yazi+0").join(".dds.sock"))?;
		create_directory(&root, &sid)?;
		if let Err(e) = verify_directory(&root, &sid) {
			let _ = std::fs::remove_dir(&root);
			return Err(e);
		}
		// On this pinned Yazi Windows version, uid_or_zero() is 0 and DDS uses yazi+0.
		let child = root.join("yazi+0");
		if let Err(e) = create_directory(&child, &sid) {
			let _ = std::fs::remove_dir(&root);
			return Err(e);
		}
		if let Err(e) = verify_directory(&child, &sid) {
			let _ = std::fs::remove_dir(&child);
			let _ = std::fs::remove_dir(&root);
			return Err(e);
		}
		Ok(Self { root, client_id: id })
	}
	pub fn root(&self) -> &Path {
		&self.root
	}
	pub fn client_id(&self) -> u64 {
		self.client_id
	}
	pub fn verify_socket(&self) -> io::Result<()> {
		Self::verify_socket_at(&self.root)
	}
	pub fn verify_socket_at(root: &Path) -> io::Result<()> {
		let sid = current_sid()?;
		let child = root.join("yazi+0");
		verify_directory(root, &sid)?;
		verify_directory(&child, &sid)?;
		let _socket = open_verified_socket(&child.join(".dds.sock"), &sid, false)?;
		Ok(())
	}

	/// Only call after the Yazi child and all control helpers have exited.
	/// Never delete contents: only remove the verified directories if empty.
	pub fn cleanup(self) -> io::Result<()> {
		let sid = current_sid()?;
		let child = self.root.join("yazi+0");
		verify_directory(&self.root, &sid)?;
		verify_directory(&child, &sid)?;
		let socket = child.join(".dds.sock");
		match open_verified_socket(&socket, &sid, true) {
			Ok(handle) => delete_verified_socket(handle)?,
			Err(e) if e.kind() == io::ErrorKind::NotFound => {}
			Err(e) => return Err(e),
		}
		std::fs::remove_dir(child)?;
		std::fs::remove_dir(self.root)
	}
}
#[cfg(test)]
mod tests {
	use super::*;
	fn test_base() -> PathBuf {
		let suffix =
			random_bytes::<4>().unwrap().iter().map(|b| format!("{b:02x}")).collect::<String>();
		let base = std::env::temp_dir().join(format!("b{suffix}"));
		create_directory(&base, &current_sid().unwrap()).unwrap();
		base
	}
	#[test]
	fn checks_socket_utf8_bytes() {
		let good = PathBuf::from(format!("G:\\{}", "a".repeat(104)));
		let bad = PathBuf::from(format!("G:\\{}", "a".repeat(105)));
		assert!(validate_socket_path(&good).is_ok());
		assert!(validate_socket_path(&bad).is_err());
		let chinese = PathBuf::from(format!("G:\\{}", "文".repeat(35)));
		assert!(validate_socket_path(&chinese).is_err());
	}
	#[test]
	fn creates_and_verifies_private_runtime() {
		let root = test_base();
		let a = PrivateRuntime::create(&root).unwrap();
		let b = PrivateRuntime::create(&root).unwrap();
		assert_ne!(a.root(), b.root());
		assert_ne!(a.client_id(), 0);
		let sid = current_sid().unwrap();
		verify_directory(a.root(), &sid).unwrap();
		verify_directory(&a.root().join("yazi+0"), &sid).unwrap();
		a.cleanup().unwrap();
		b.cleanup().unwrap();
		std::fs::remove_dir(root).unwrap();
	}
	#[test]
	fn preserves_unexpected_files() {
		let base = test_base();
		let r = PrivateRuntime::create(&base).unwrap();
		let path = r.root().to_owned();
		let sentinel = path.join("yazi+0").join("unknown");
		std::fs::write(&sentinel, b"keep").unwrap();
		assert!(r.cleanup().is_err());
		assert!(sentinel.exists());
		std::fs::remove_file(sentinel).unwrap();
		std::fs::remove_dir(path.join("yazi+0")).unwrap();
		std::fs::remove_dir(path).unwrap();
		std::fs::remove_dir(base).unwrap();
	}
	#[test]
	fn rejects_ordinary_file_and_preserves_it() {
		let base = test_base();
		let runtime = PrivateRuntime::create(&base).unwrap();
		let fake = runtime.root().join("yazi+0").join(".dds.sock");
		std::fs::write(&fake, b"owned test fixture").unwrap();
		assert_eq!(runtime.verify_socket().unwrap_err().kind(), io::ErrorKind::PermissionDenied);
		let root = runtime.root().to_owned();
		assert!(runtime.cleanup().is_err());
		assert!(fake.exists());
		std::fs::remove_file(fake).unwrap();
		std::fs::remove_dir(root.join("yazi+0")).unwrap();
		std::fs::remove_dir(root).unwrap();
		std::fs::remove_dir(base).unwrap();
	}
	#[test]
	fn verifies_and_removes_real_socket() {
		let base = test_base();
		let runtime = PrivateRuntime::create(&base).unwrap();
		let root = runtime.root().to_owned();
		let socket = root.join("yazi+0").join(".dds.sock");
		let listener = uds_windows::UnixListener::bind(&socket).unwrap();
		drop(listener);
		runtime.verify_socket().unwrap();
		runtime.cleanup().unwrap();
		assert!(!root.exists());
		std::fs::remove_dir(base).unwrap();
	}

	#[test]
	fn prepare_explicit_test_base() {
		let Ok(path) = std::env::var("YAZI_RUNTIME_TEST_BASE") else { return };
		let path = PathBuf::from(path);
		assert!(path.is_absolute());
		create_directory(&path, &current_sid().unwrap()).unwrap();
		verify_directory(&path, &current_sid().unwrap()).unwrap();
	}
	#[test]
	fn replacement_does_not_delete_new_socket() {
		let base = test_base();
		let runtime = PrivateRuntime::create(&base).unwrap();
		let root = runtime.root().to_owned();
		let socket = root.join("yazi+0").join(".dds.sock");
		let moved = root.join("yazi+0").join("moved.sock");
		let listener = uds_windows::UnixListener::bind(&socket).unwrap();
		drop(listener);
		let handle = open_verified_socket(&socket, &current_sid().unwrap(), true).unwrap();
		std::fs::rename(&socket, &moved).unwrap();
		let replacement = uds_windows::UnixListener::bind(&socket).unwrap();
		drop(replacement);
		delete_verified_socket(handle).unwrap();
		assert!(!moved.exists());
		assert!(socket.exists());
		runtime.cleanup().unwrap();
		std::fs::remove_dir(base).unwrap();
	}
	#[test]
	fn rejects_directory_junction() {
		use std::os::windows::process::CommandExt;
		let base = test_base();
		let runtime = PrivateRuntime::create(&base).unwrap();
		let root = runtime.root().to_owned();
		let link = root.join("yazi+0").join(".dds.sock");
		let target = base.join("junction-target");
		std::fs::create_dir(&target).unwrap();
		let status = std::process::Command::new("cmd.exe")
			.creation_flags(0x08000000)
			.args(["/C", "mklink", "/J"])
			.arg(&link)
			.arg(&target)
			.stdout(std::process::Stdio::null())
			.stderr(std::process::Stdio::null())
			.status()
			.unwrap();
		assert!(status.success(), "cannot create test junction");
		assert!(runtime.verify_socket().is_err());
		assert!(runtime.cleanup().is_err());
		assert!(target.exists());
		std::fs::remove_dir(&link).unwrap();
		std::fs::remove_dir(root.join("yazi+0")).unwrap();
		std::fs::remove_dir(root).unwrap();
		std::fs::remove_dir(target).unwrap();
		std::fs::remove_dir(base).unwrap();
	}
}
