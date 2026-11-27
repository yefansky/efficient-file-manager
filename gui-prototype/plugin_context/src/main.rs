use std::{env, fs, io::{self, Read}, path::PathBuf, time::Duration};
use serde_json::Value;
use yazi_scheduler::{Scheduler,plugin::PluginInEntry};

#[tokio::main]
async fn main()->Result<(),Box<dyn std::error::Error>> {
 let base=PathBuf::from(r"G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs");
 let root=PathBuf::from(env::var_os("PROBE_ISOLATED_ROOT").ok_or("missing root")?);
 if root.parent().map(fs::canonicalize).transpose()? != Some(fs::canonicalize(&base)?) || !root.file_name().and_then(|v|v.to_str()).is_some_and(|s|s.starts_with("adapter-") && s.len()==40 && s[8..].chars().all(|c|c.is_ascii_hexdigit())) {return Err("invalid isolation root".into());}
 for (key,expected) in [("YAZI_CONFIG_HOME",root.join("config")),("YAZI_STATE_HOME",root.join("state")),("YAZI_ASSET_HOME",root.join("asset")),("XDG_RUNTIME_DIR",root.clone())] {if PathBuf::from(env::var_os(key).ok_or("missing isolation env")?)!=expected{return Err(format!("invalid {key}").into());}}
 let mut body=String::new();io::stdin().read_to_string(&mut body)?;if body.len()>1_000_000{return Err("input too large".into());}
 let wire:Value=serde_json::from_str(&body)?;let payload=wire.get("payload").ok_or("missing payload")?;let expected=wire.get("expected").ok_or("missing expected")?;
 fs::create_dir(&root)?;let dir=root.join("config/plugins/context-adapter.yazi");fs::create_dir_all(&dir)?;
 fs::write(dir.join("main.lua"),br#"return { entry = function(self, job)
 local a=job.args
 assert(a.version == a.expected_version and a.version == '1', 'version mismatch')
 assert(a.active_side == a.expected_active_side and a.mode == a.expected_mode, 'side or mode mismatch')
 assert(a.source_dir == a.expected_source_dir and a.target_dir == a.expected_target_dir, 'directory mismatch')
 assert(a.active_tab_id == a.expected_active_tab_id and a.target_tab_id == a.expected_target_tab_id, 'tab mismatch')
 assert(a.selected_paths == a.expected_selected_paths, 'selection mismatch')
 end }"#)?;
 let _events=yazi_headless::init_common()?;yazi_boot::init_default();yazi_config::try_init(true)?;yazi_dds::serve();yazi_plugin::setup().await?;
 let scheduler=Scheduler::serve();let mut req=PluginInEntry{plugin:"context-adapter".into(),..Default::default()};
 for (prefix,obj) in [("",payload),("expected_",expected)] {
   for key in ["version","active_side","source_dir","target_dir","selected_paths","active_tab_id","target_tab_id","mode"] {
      let value=obj.get(key).ok_or("missing context key")?;
      let text=if let Some(v)=value.as_str(){v.to_owned()}else{value.to_string()};
      req.args.insert(format!("{prefix}{key}").into(),text.into());
   }
 }
 let ok=tokio::time::timeout(Duration::from_secs(10),scheduler.plugin_entry(req).future()).await?;
 println!("adapter_lua_assertions={ok}"); scheduler.shutdown();yazi_dds::shutdown().await;
 if !ok { return Err("context rejected".into()); } Ok(())
}
