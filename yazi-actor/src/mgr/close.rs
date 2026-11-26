use anyhow::Result;
use yazi_core::Ctx;
use yazi_macro::succ;
use yazi_parser::{mgr::CloseForm, spark::SparkKind};
use yazi_scheduler::NotifyProxy;
use yazi_shared::data::Data;

use crate::{Actor, act};

pub struct Close;

impl Actor for Close {
	type Form = CloseForm;

	const NAME: &str = "close";

	fn act(cx: &mut Ctx, Self::Form { opt }: Self::Form) -> Result<Data> {
		if cx.tab().pinned {
			succ!(NotifyProxy::push_warn("Pinned tab", "Unpin the tab before closing it (t p)."));
		}
		if cx.tabs().len() > 1 { act!(mgr:tab_close, cx, cx.tab) } else { act!(mgr:quit, cx, opt) }
	}

	fn hook(cx: &Ctx, _form: &Self::Form) -> Option<SparkKind> {
		cx.source().is_key().then_some(SparkKind::KeyClose)
	}
}
