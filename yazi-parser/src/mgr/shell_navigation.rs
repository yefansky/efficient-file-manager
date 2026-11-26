use serde::Deserialize;
use yazi_shared::event::{ActionCow, FromAction};
#[derive(Debug, Deserialize)]
pub struct ShellCommitForm {
	pub target: String,
	pub tab: String,
	pub epoch: String,
	pub deadline: String,
	pub request: String,
}
impl<C> FromAction<C> for ShellCommitForm {
	fn from_action(a: ActionCow, _: &C) -> anyhow::Result<Self> {
		Ok(a.deserialize()?)
	}
}
