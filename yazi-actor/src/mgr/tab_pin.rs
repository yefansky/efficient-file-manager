use anyhow::Result;
use yazi_core::Ctx;
use yazi_macro::{render, succ};
use yazi_parser::VoidForm;
use yazi_shared::data::Data;

use crate::Actor;

pub struct TabPin;

impl Actor for TabPin {
	type Form = VoidForm;

	const NAME: &str = "tab_pin";

	fn act(cx: &mut Ctx, _: Self::Form) -> Result<Data> {
		cx.tab_mut().pinned = !cx.tab().pinned;
		succ!(render!());
	}
}
