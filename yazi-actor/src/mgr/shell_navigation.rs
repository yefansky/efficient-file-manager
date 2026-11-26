use crate::{Actor, act};
use anyhow::{Context, Result, bail};
use yazi_core::{Ctx, mgr::CdSource};
use yazi_parser::{VoidForm, mgr::ShellCommitForm};
use yazi_shared::{data::Data, id::Id, url::UrlBuf};
pub struct ShellContext;
impl Actor for ShellContext {
	type Form = VoidForm;
	const NAME: &str = "shell_context";
	fn act(cx: &mut Ctx, _: Self::Form) -> Result<Data> {
		if cx.tab != cx.tabs().cursor {
			bail!("context is not active tab")
		}
		Ok(Data::List(vec![
			cx.tab().id.to_string().into(),
			cx.tabs().navigation_epoch.to_string().into(),
			cx.cwd().to_string().into(),
		]))
	}
}
pub struct ShellCommit;
impl Actor for ShellCommit {
	type Form = ShellCommitForm;
	const NAME: &str = "shell_commit";
	fn act(cx: &mut Ctx, form: Self::Form) -> Result<Data> {
		if form.request.is_empty()
			|| form.request.len() > 128
			|| !form.request.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
		{
			bail!("invalid request id")
		}
		let tab: Id = form.tab.parse().context("invalid tab")?;
		let epoch: u64 = form.epoch.parse().context("invalid epoch")?;
		let deadline: u64 = form.deadline.parse().context("invalid deadline")?;
		let now = unsafe { windows_sys::Win32::System::SystemInformation::GetTickCount64() };
		if cx.tab != cx.tabs().cursor || cx.tab().id != tab || cx.tabs().navigation_epoch != epoch {
			bail!("active tab or navigation state changed")
		}
		let path = std::path::Path::new(&form.target);
		if !path.is_absolute()
			|| path.components().any(|c| matches!(c, std::path::Component::ParentDir))
		{
			bail!("invalid absolute path")
		}
		let url = UrlBuf::try_from(form.target).context("invalid target URL")?;
		cx.tabs_mut()
			.shell_requests
			.reserve(&form.request, deadline, now)
			.map_err(anyhow::Error::msg)?;
		let before = cx.cwd().clone();
		let committed = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
		let mut cd = yazi_parser::mgr::CdForm::from((url.clone(), CdSource::Cd));
		cd.shell_guard =
			Some(yazi_parser::mgr::ShellCdGuard { tab, epoch, deadline, committed: committed.clone() });
		let result = act!(mgr:cd,cx,cd);
		if committed.load(std::sync::atomic::Ordering::Acquire) {
			return Ok(Data::from(if result.is_ok() && *cx.cwd() == url {
				"navigated"
			} else {
				"navigated_with_error"
			}));
		}
		if result.is_ok() && before == url && *cx.cwd() == url {
			return Ok(Data::from("already_at_target"));
		}
		match result {
			Err(e) => Err(e),
			Ok(_) => bail!("target was not committed"),
		}
	}
}
