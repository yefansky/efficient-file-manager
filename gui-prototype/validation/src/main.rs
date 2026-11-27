use std::{env, fs, path::PathBuf, time::Duration};
use yazi_scheduler::{Scheduler, file::{FileInCopy, FileInMove}};

async fn done(handle: yazi_scheduler::TaskHandle) -> Result<bool, Box<dyn std::error::Error>> {
    Ok(tokio::time::timeout(Duration::from_secs(8), handle.future()).await?)
}
#[tokio::main]
async fn main() -> Result<(), Box<dyn std::error::Error>> {
    let base = PathBuf::from(r"G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs");
    let root = PathBuf::from(env::var_os("PROBE_ISOLATED_ROOT").ok_or("missing root")?);
    if root.parent().map(fs::canonicalize).transpose()? != Some(fs::canonicalize(&base)?) || !root.file_name().and_then(|s| s.to_str()).is_some_and(|s| s.starts_with("validation-") && s[11..].chars().all(|c| c.is_ascii_hexdigit()) && s.len() == 43) { return Err("root must be a fresh direct validation case".into()); }
    for (k, expected) in [("YAZI_CONFIG_HOME", root.join("config")),("YAZI_STATE_HOME",root.join("state")),("YAZI_ASSET_HOME",root.join("asset")),("XDG_RUNTIME_DIR",root.clone())] { if PathBuf::from(env::var_os(k).ok_or("missing env")?) != expected { return Err(format!("bad {k}").into()); } }
    fs::create_dir(&root)?;
    let left=root.join("左 面板"); let right=root.join("右 面板"); fs::create_dir(&left)?; fs::create_dir(&right)?;
    let _events=yazi_headless::init_common()?; yazi_boot::init_default(); yazi_config::try_init(true)?; yazi_dds::serve(); yazi_plugin::setup().await?; let scheduler=Scheduler::serve();
    let a=left.join("a.txt"); fs::write(&a,b"source-a")?; let b=right.join("a.txt");
    let forward=done(scheduler.file_copy(FileInCopy::new(a.clone().into(),b.clone().into(),false,false))).await?; assert!(forward && fs::read(&a)?==b"source-a" && fs::read(&b)?==b"source-a");
    let x=right.join("reverse.txt"); let y=left.join("reverse.txt"); fs::write(&x,b"reverse")?;
    let reverse=done(scheduler.file_move(FileInMove::new(x.clone().into(),y.clone().into(),false))).await?; assert!(reverse && !x.exists() && fs::read(&y)?==b"reverse");
    let conflict=left.join("conflict.txt"); let occupied=right.join("conflict.txt"); fs::write(&conflict,b"new-data")?; fs::write(&occupied,b"keep-original")?;
    let no_force=done(scheduler.file_copy(FileInCopy::new(conflict.clone().into(),occupied.clone().into(),false,false))).await?; let files:Vec<_>=fs::read_dir(&right)?.map(|e| e.unwrap().path()).collect(); assert!(no_force && fs::read(&occupied)?==b"keep-original" && files.iter().any(|f|f != &occupied && fs::read(f).is_ok_and(|b|b==b"new-data")));
    let force=done(scheduler.file_copy(FileInCopy::new(conflict.clone().into(),occupied.clone().into(),false,true))).await?; assert!(force && fs::read(&occupied)?==b"new-data");
    let missing=left.join("missing.txt"); let missing_dest=right.join("missing.txt"); let failed=done(scheduler.file_copy(FileInCopy::new(missing.into(),missing_dest.clone().into(),false,false))).await?; assert!(!failed && !missing_dest.exists());
    let cancel_src=left.join("cancel.bin"); fs::write(&cancel_src,vec![7_u8; 32*1024*1024])?; let cancel_dst=right.join("cancel.bin"); let handle=scheduler.file_copy(FileInCopy::new(cancel_src.clone().into(),cancel_dst.clone().into(),false,false)); let accepted=scheduler.cancel(handle.id,false); let cancel_succeeded=done(handle).await?; assert!(accepted && !cancel_succeeded && fs::metadata(&cancel_src)?.len()==32*1024*1024); println!("forward_copy={forward} reverse_move={reverse} no_force_unique={no_force} force_overwrite={force} missing_failed={} cancel_accepted={accepted} cancel_completed={cancel_succeeded} cancel_destination_exists={}",!failed,cancel_dst.exists());
    scheduler.shutdown(); yazi_dds::shutdown().await; Ok(())
}
