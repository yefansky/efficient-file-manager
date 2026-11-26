use std::path::PathBuf;

use clap::{
	Parser,
	builder::{StringValueParser, TypedValueParser},
};
use hashbrown::HashSet;
use yazi_shared::{id::Id, strand::StrandBuf};
use yazi_shim::CompactString;

#[derive(Debug, Default, Parser)]
#[command(name = "yazi")]
#[command(after_help = "See https://yazi-rs.github.io/docs/quick-start for a quick starter.")]
pub struct Args {
	/// Set the current working entry
	#[arg(index = 1, num_args = 1..=9)]
	pub entries: Vec<StrandBuf>,

	/// Write the cwd on exit to this file
	#[arg(long)]
	pub cwd_file: Option<PathBuf>,
	/// Write the selected files to this file on open fired
	#[arg(long)]
	pub chooser_file: Option<PathBuf>,

	/// Use the specified client ID, must be a globally unique number
	#[arg(long)]
	pub(crate) client_id: Option<Id>,
	/// Request the image protocol proven by the Windows desktop host.
	#[cfg(windows)]
	#[arg(long, value_parser = ["iip"], hide = true)]
	pub shell_image_protocol: Option<String>,

	/// Report the specified local events to stdout
	#[arg(long, default_value = "", hide_default_value = true, value_parser = events())]
	pub local_events: HashSet<CompactString>,
	/// Report the specified remote events to stdout
	#[arg(long, default_value = "", hide_default_value = true, value_parser = events())]
	pub remote_events: HashSet<CompactString>,

	/// Print version
	#[arg(short = 'V', long)]
	pub(crate) version: bool,
}

fn events() -> impl TypedValueParser<Value = HashSet<CompactString>> {
	StringValueParser::new()
		.map(|s| s.split(',').filter(|s| !s.is_empty()).map(CompactString::new).collect())
}

#[cfg(all(test, windows))]
mod shell_protocol_tests {
	use super::*;
	#[test]
	fn protocol_is_explicit_and_strict() {
		assert!(Args::try_parse_from(["yazi"]).unwrap().shell_image_protocol.is_none());
		assert_eq!(
			Args::try_parse_from(["yazi", "--shell-image-protocol", "iip"])
				.unwrap()
				.shell_image_protocol
				.as_deref(),
			Some("iip")
		);
		assert!(Args::try_parse_from(["yazi", "--shell-image-protocol", "sixel"]).is_err());
	}
}
