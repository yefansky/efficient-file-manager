use std::{env,fs,path::PathBuf,time::Duration};
use yazi_scheduler::{Scheduler,plugin::PluginInEntry};

#[tokio::main]
async fn main()->Result<(),Box<dyn std::error::Error>> {
    let base=PathBuf::from(r"G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs");
    let root=PathBuf::from(env::var_os("PROBE_ISOLATED_ROOT").ok_or("missing root")?);
    if root.parent().map(fs::canonicalize).transpose()?!=Some(fs::canonicalize(&base)?) || !root.file_name().and_then(|s|s.to_str()).is_some_and(|s|s.starts_with("validation-") && s.len()==43 && s[11..].chars().all(|c|c.is_ascii_hexdigit())) {return Err("invalid isolated root".into());}
    for (k,v) in [("YAZI_CONFIG_HOME",root.join("config")),("YAZI_STATE_HOME",root.join("state")),("YAZI_ASSET_HOME",root.join("asset")),("XDG_RUNTIME_DIR",root.clone())] {if PathBuf::from(env::var_os(k).ok_or("missing env")?)!=v{return Err(format!("bad {k}").into());}}
    let args:Vec<String>=env::args().skip(1).collect(); if args.len()!=8{return Err("expected actual and expected side, source, target, selection".into());}
    let canonical_base=fs::canonicalize(&base)?;
    for idx in [1,2,5,6] {if !fs::canonicalize(&args[idx])?.starts_with(&canonical_base) {return Err("context path outside isolated base".into());}}
    for idx in [3,7] {if !args[idx].is_empty() && !fs::canonicalize(&args[idx])?.starts_with(&canonical_base){return Err("selected path outside isolated base".into());}}
    fs::create_dir(&root)?;let dir=root.join("config/plugins/context.yazi");fs::create_dir_all(&dir)?;
    fs::write(dir.join("main.lua"),br#"return { entry = function(self, job)
      local a = job.args
      assert(a.side == a.expected_side, 'side mismatch')
      assert(a.source == a.expected_source, 'source mismatch')
      assert(a.target == a.expected_target, 'target mismatch')
      assert(a.selected == a.expected_selected, 'selected mismatch')
    end }"#)?;
    let _events=yazi_headless::init_common()?;yazi_boot::init_default();yazi_config::try_init(true)?;yazi_dds::serve();yazi_plugin::setup().await?;
    let scheduler=Scheduler::serve();let mut req=PluginInEntry{plugin:"context".into(),..Default::default()};
    for (k,v) in ["side","source","target","selected","expected_side","expected_source","expected_target","expected_selected"].into_iter().zip(args) {req.args.insert(k.into(),v.into());}
    let ok=tokio::time::timeout(Duration::from_secs(10),scheduler.plugin_entry(req).future()).await?;
    println!("context_lua_assertions={ok}");scheduler.shutdown();yazi_dds::shutdown().await;
    if !ok{return Err("plugin rejected context".into());}Ok(())
}
