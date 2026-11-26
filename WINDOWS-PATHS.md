# Windows storage paths

The first two optional environment variables must be absolute paths. If unset, the upstream defaults apply; if set to a relative or empty path, startup fails with an error.

- `YAZI_STATE_HOME`: state and logs directory.
- `YAZI_ASSET_HOME`: package asset directory used by `ya pkg`.
- `YAZI_CONFIG_HOME`: configuration directory (upstream setting).

Preview files use `[preview].cache_dir` in `yazi.toml`. Its empty default uses a `yazi-<user id>` directory under the process temporary directory. Set `TEMP` and `TMP` to relocate the latter, or set `cache_dir` explicitly. These settings do not move existing data.
