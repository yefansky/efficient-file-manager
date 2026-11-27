use std::{env, io::{self, Read}, path::PathBuf};
use serde_json::Value;
use yazi_scheduler::plugin::PluginInEntry;

#[tokio::main]
async fn main() -> Result<(),Box<dyn std::error::Error>> {
 let cfg=PathBuf::from(env::var_os("YAZI_CONFIG_HOME").ok_or("missing config")?);
 let state=PathBuf::from(env::var_os("YAZI_STATE_HOME").ok_or("missing state")?);
 let asset=PathBuf::from(env::var_os("YAZI_ASSET_HOME").ok_or("missing asset")?);
 let runtime=PathBuf::from(env::var_os("XDG_RUNTIME_DIR").ok_or("missing runtime")?);
 if !cfg.is_absolute() || !state.is_absolute() || !asset.is_absolute() || !runtime.is_absolute() {return Err("paths must be absolute".into());}
 let mut text=String::new();io::stdin().read_to_string(&mut text)?;if text.len()>1_000_000{return Err("request too large".into());}
 let wire:Value=serde_json::from_str(&text)?;let name=wire.get("plugin").and_then(Value::as_str).ok_or("missing plugin")?;
 if name.len()>80 || name.is_empty() || !name.bytes().all(|c|c.is_ascii_lowercase() || c.is_ascii_digit() || c==b'-') || name.starts_with('-') || name.ends_with('-') {return Err("invalid plugin name".into());}
 let context=wire.get("context").and_then(Value::as_object).ok_or("missing context")?;
 if context.get("version").and_then(Value::as_u64)!=Some(1) {return Err("unsupported context version".into());}
 let _events=yazi_headless::init_common()?;yazi_boot::init_default();yazi_config::try_init(true)?;yazi_dds::serve();yazi_plugin::setup().await?;
 let mut req=PluginInEntry{plugin:name.into(),..Default::default()};
 for key in ["version","active_side","source_dir","target_dir","selected_paths","active_tab_id","target_tab_id","mode"] {
  let value=context.get(key).ok_or("missing context field")?;let value=if let Some(v)=value.as_str(){v.to_owned()}else{value.to_string()};req.args.insert(key.into(),value.into());
 }
 let result=yazi_runner::Runner::entry(req.into()).await;
 yazi_dds::shutdown().await;
 match result {Ok(())=>{println!("plugin_completed=true");Ok(())},Err(e)=>Err(format!("plugin failed: {e}").into())}
}
