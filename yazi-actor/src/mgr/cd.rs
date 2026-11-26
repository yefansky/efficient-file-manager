use std::{mem, time::Duration};

use anyhow::Result;
use tokio::pin;
use tokio_stream::{StreamExt, wrappers::UnboundedReceiverStream};
use yazi_config::YAZI;
use yazi_core::{Ctx, mgr::CdSource};
use yazi_dds::Pubsub;
use yazi_fs::{
	op::FilesOp,
	path::{clean_url, expand_url},
};
use yazi_macro::{log_if_err, render, succ};
use yazi_parser::mgr::CdForm;
use yazi_proxy::{CmpProxy, MgrProxy};
use yazi_shared::{
	Debounce,
	data::Data,
	url::{AsUrl, UrlBuf, UrlLike},
};
use yazi_vfs::engine;
use yazi_widgets::input::InputEvent;

use crate::{Actor, act, input};

pub struct Cd;

impl Actor for Cd {
	type Form = CdForm;

	const NAME: &str = "cd";

	fn act(cx: &mut Ctx, form: Self::Form) -> Result<Data> {
		#[cfg(windows)]
		if let Some(guard) = &form.shell_guard {
			Self::check_shell_guard(cx, guard)?;
		}
		act!(mgr:escape_visual, cx)?;
		#[cfg(windows)]
		if let Some(guard) = &form.shell_guard {
			Self::check_shell_guard(cx, guard)?;
		}
		if form.interactive {
			return Self::cd_interactive(cx);
		} else if form.target == *cx.cwd() {
			succ!();
		}

		// Stash first so it's possible to access the original cwd in hooks
		act!(mgr:stash, cx, &form).ok();
		#[cfg(windows)]
		if let Some(guard) = &form.shell_guard {
			Self::check_shell_guard(cx, guard)?;
		}
		cx.tabs_mut().bump_navigation_epoch();

		// Take parent to history
		let tab = cx.tab_mut();
		if let Some(t) = tab.parent.take() {
			tab.history.insert(t);
		}

		// Current
		let rep = tab.history.remove_or(&form.target);
		let rep = mem::replace(&mut tab.current, rep);
		#[cfg(windows)]
		if let Some(guard) = &form.shell_guard {
			guard.committed.store(true, std::sync::atomic::Ordering::Release);
		}
		tab.history.insert(rep);

		// Parent
		if let Some(parent) = form.target.parent() {
			tab.parent = Some(tab.history.remove_or(parent));
		}

		log_if_err!(Pubsub::pub_after_cd(tab.id, tab.cwd()));
		act!(mgr:displace, cx)?;
		act!(mgr:hidden, cx).ok();
		act!(mgr:sort, cx).ok();
		act!(mgr:hover, cx)?;
		act!(mgr:refresh, cx)?;
		act!(app:title, cx).ok();
		succ!(render!());
	}
}

impl Cd {
	#[cfg(windows)]
	fn check_shell_guard(cx: &Ctx, guard: &yazi_parser::mgr::ShellCdGuard) -> Result<()> {
		use anyhow::bail;
		let now = unsafe { windows_sys::Win32::System::SystemInformation::GetTickCount64() };
		if now >= guard.deadline
			|| cx.tab != cx.tabs().cursor
			|| cx.tab().id != guard.tab
			|| cx.tabs().navigation_epoch != guard.epoch
		{
			bail!(
				"request expired or navigation changed before commit; selection or stash hooks may have changed"
			)
		}
		Ok(())
	}
	fn cd_interactive(cx: &mut Ctx) -> Result<Data> {
		let input = input!(cx, YAZI.input.cd(cx.cwd().as_url()))?;

		tokio::spawn(async move {
			let rx = Debounce::new(UnboundedReceiverStream::new(input), Duration::from_millis(50));
			pin!(rx);

			while let Some(result) = rx.next().await {
				match result {
					InputEvent::Submit(s) => {
						let Ok(url) = UrlBuf::try_from(s).map(expand_url) else { return };
						let Ok(url) = engine::absolute(&url).await else { return };
						let url = clean_url(url);

						let Ok(file) = engine::file(&url).await else { return };
						if file.is_dir() {
							return MgrProxy::cd(&url, CdSource::Cd);
						}

						if let Some((t, k)) = url.pair() {
							FilesOp::Upsert(t.into(), [(k.into(), file)].into()).emit();
						}
						MgrProxy::reveal(url);
					}
					InputEvent::Trigger(before, ticket) => {
						CmpProxy::trigger(before, ticket);
					}
					_ => break,
				}
			}
		});
		succ!();
	}
}
