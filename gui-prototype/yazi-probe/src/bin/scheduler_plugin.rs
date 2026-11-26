use std::{env, fs, io, path::PathBuf, time::Duration};
use yazi_scheduler::{Scheduler, file::FileInCopy, plugin::PluginInEntry};

#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let root = PathBuf::from(env::var_os("PROBE_ISOLATED_ROOT").ok_or("missing PROBE_ISOLATED_ROOT")?);
    let base = PathBuf::from(r"G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs");
    if root.parent().map(fs::canonicalize).transpose()? != Some(fs::canonicalize(&base)?)
        || !root.file_name().and_then(|s| s.to_str()).is_some_and(|s| s.starts_with("case-") && s[5..].chars().all(|c| c.is_ascii_hexdigit())) {
        return Err("root must be a new case directory directly inside the designated G: task directory".into());
    }
    for (name, expected) in [("YAZI_STATE_HOME", root.join("state")), ("YAZI_ASSET_HOME", root.join("asset")), ("XDG_RUNTIME_DIR", root.clone())] {
        if PathBuf::from(env::var_os(name).ok_or("missing isolated environment")?) != expected { return Err(format!("{name} must be isolated").into()); }
    }
    let cfg = PathBuf::from(env::var_os("YAZI_CONFIG_HOME").ok_or("missing isolated config")?);
    if cfg != root.join("config") { return Err("config path must be inside probe root".into()); }
    fs::create_dir(&root)?;
    fs::create_dir_all(cfg.join("plugins/probe.yazi"))?;
    fs::write(cfg.join("plugins/probe.yazi/main.lua"), b"return { entry = function(self, job) assert(type(job) == 'table') end }")?;
    let source = root.join("中文 样本.txt");
    let dest = root.join("副本.txt");
    fs::write(&source, b"isolated sample")?;
    let _events = yazi_headless::init_common()?;
    yazi_boot::init_default();
    yazi_config::try_init(true)?;
    yazi_dds::serve();
    yazi_plugin::setup().await?;
    let scheduler = Scheduler::serve();
    let plugin = scheduler.plugin_entry(PluginInEntry { plugin: "probe".into(), ..Default::default() });
    let ok = tokio::time::timeout(Duration::from_secs(10), plugin.future()).await?;
    println!("plugin_entry={ok}");
    let copy = scheduler.file_copy(FileInCopy::new(source.clone().into(), dest.clone().into(), false, false));
    let ok_copy = tokio::time::timeout(Duration::from_secs(10), copy.future()).await?;
    let content = fs::read(&dest)?;
    println!("copy_complete={ok_copy}; bytes_equal={}", content == b"isolated sample");
    scheduler.shutdown();
    yazi_dds::shutdown().await;
    if !ok || !ok_copy || content != b"isolated sample" { return Err(io::Error::other("probe failed").into()); }
    Ok(())
}


