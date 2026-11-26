use std::ops::{Deref, DerefMut};

use yazi_dds::Pubsub;
use yazi_macro::log_if_err;
use yazi_shared::id::Id;

use crate::tab::Tab;

pub struct Tabs {
	pub cursor: usize,
	pub navigation_epoch: u64,
	#[cfg(windows)]
	pub shell_requests: ShellRequestLedger,
	pub items: Vec<Tab>,
}

impl Default for Tabs {
	fn default() -> Self {
		Self {
			cursor: 0,
			navigation_epoch: 0,
			#[cfg(windows)]
			shell_requests: ShellRequestLedger::default(),
			items: vec![Default::default()],
		}
	}
}

impl Deref for Tabs {
	type Target = Vec<Tab>;

	fn deref(&self) -> &Self::Target {
		&self.items
	}
}

impl DerefMut for Tabs {
	fn deref_mut(&mut self) -> &mut Self::Target {
		&mut self.items
	}
}

impl Tabs {
	#[inline]
	pub fn idx(&self, id: Id) -> Option<usize> {
		self.items.iter().position(|tab| tab.id == id)
	}

	pub fn bump_navigation_epoch(&mut self) {
		self.navigation_epoch =
			self.navigation_epoch.checked_add(1).expect("navigation epoch exhausted");
	}
	pub fn set_idx(&mut self, idx: usize) {
		self.bump_navigation_epoch();
		// Reset the preview of the last active tab
		if let Some(active) = self.items.get_mut(self.cursor) {
			active.preview_mut().reset_image();
			active.preview.folder_lock = None;
		}

		self.cursor = idx;
		log_if_err!(Pubsub::pub_after_tab(self.active().id));
	}
}

impl Tabs {
	#[inline]
	pub(crate) fn active(&self) -> &Tab {
		&self[self.cursor]
	}

	#[inline]
	pub(super) fn active_mut(&mut self) -> &mut Tab {
		&mut self.items[self.cursor]
	}
}

#[cfg(windows)]
#[derive(Default)]
pub struct ShellRequestLedger {
	entries: std::collections::HashMap<String, u64>,
}
#[cfg(windows)]
impl ShellRequestLedger {
	pub fn reserve(&mut self, id: &str, deadline: u64, now: u64) -> Result<(), &'static str> {
		if deadline <= now || deadline > now.saturating_add(15000) {
			return Err("request deadline invalid or expired");
		}
		self.entries.retain(|_, until| *until > now);
		if self.entries.contains_key(id) {
			return Err("duplicate request; outcome may be unknown");
		}
		if self.entries.len() >= 128 {
			return Err("request ledger full");
		}
		self.entries.insert(id.to_owned(), deadline);
		Ok(())
	}
}
#[cfg(all(test, windows))]
mod shell_request_tests {
	use super::*;
	#[test]
	fn rejects_duplicates_and_expired_without_eviction() {
		let mut l = ShellRequestLedger::default();
		assert!(l.reserve("one", 101, 100).is_ok());
		assert!(l.reserve("one", 101, 100).is_err());
		assert!(l.reserve("late", 100, 100).is_err());
		assert!(l.reserve("future", 15101, 100).is_err());
		for n in 0..127 {
			assert!(l.reserve(&format!("{n}"), 101, 100).is_ok());
		}
		assert!(l.reserve("overflow", 101, 100).is_err());
		assert!(l.reserve("later", 103, 102).is_ok());
	}
}
