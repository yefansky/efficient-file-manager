use std::{
	fmt::{self, Debug},
	path::PathBuf,
	sync::OnceLock,
};

use anyhow::Result;
use ratatui_core::layout::Rect;
use yazi_emulator::{EMULATOR, Emulator};
use yazi_shim::cell::SyncCell;
use yazi_widgets::clear::ClearInventory;

use crate::drivers::{Driver, Drivers};

pub static ADAPTOR: Adapter = Adapter {
	driver: OnceLock::new(),
	shown: SyncCell::new(None),
	collision: SyncCell::new(false),
	shell_iip: OnceLock::new(),
};

#[derive(Default)]
pub struct Adapter {
	driver: OnceLock<Driver>,
	shown: SyncCell<Option<Rect>>,
	pub collision: SyncCell<bool>,
	shell_iip: OnceLock<()>,
}

impl Debug for Adapter {
	fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
		match self.driver.get() {
			Some(driver) => driver.fmt(f),
			None => f.write_str("Pending"),
		}
	}
}

impl Adapter {
	#[cfg(windows)]
	pub fn enable_shell_iip(&self) {
		let _ = self.shell_iip.set(());
	}

	pub async fn image_show<P>(&self, path: P, max: Rect) -> Result<Rect>
	where
		P: Into<PathBuf>,
	{
		EMULATOR.probe.wait().await;

		let driver = self.driver.get_or_init(|| {
			let driver = select_driver(&EMULATOR, self.shell_iip.get().is_some());
			driver.start();
			driver
		});
		driver.image_show(path, max).await
	}

	pub fn image_hide(&self) -> Result<()> {
		let Some(area) = self.shown.replace(None) else { return Ok(()) };
		match self.driver.get() {
			Some(driver) => driver.image_erase(area),
			None => Ok(()),
		}
	}

	pub fn shown_area(&self) -> Option<Rect> {
		self.shown.get()
	}

	pub(super) fn shown_store(&self, area: Rect) {
		self.shown.set(Some(area));
	}
}

inventory::submit! {
	ClearInventory {
		clear: |area| {
			let overlap = area.intersection(ADAPTOR.shown.get()?);
			if overlap.area() == 0 {
				return None;
			}

			ADAPTOR.driver.get()?.image_erase(overlap).ok();
			ADAPTOR.collision.set(true);
			Some(overlap)
		},
	}
}

fn select_driver(emu: &Emulator, shell_iip: bool) -> Driver {
	if cfg!(windows) && shell_iip && emu.mux.get().is_none() {
		Driver::Iip
	} else {
		Drivers::matches(emu)
	}
}

#[cfg(all(test, windows))]
mod shell_protocol_tests {
	use super::*;
	#[test]
	fn declaration_preserves_default_and_multiplexer() {
		let emu = Emulator::default();
		assert_eq!(select_driver(&emu, false), Drivers::matches(&emu));
		assert_eq!(select_driver(&emu, true), Driver::Iip);
		emu.mux.set(Some(yazi_emulator::Mux { sixel: false }));
		assert_eq!(select_driver(&emu, true), Drivers::matches(&emu));
	}
}
