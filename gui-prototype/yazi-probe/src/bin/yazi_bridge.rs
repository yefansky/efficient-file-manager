use std::{io::{self, BufRead, Write}, path::Path};
use serde_json::{json, Value};
use yazi_fs::engine::{DirReader, FileHolder};
use yazi_shared::strand::StrandLike;

async fn request(value: &Value) -> Result<Value, String> {
    if value.get("op").and_then(Value::as_str) != Some("list") {
        return Err("不支持的操作".into());
    }
    let input = value.get("path").and_then(Value::as_str).ok_or("缺少目录路径")?;
    let path = Path::new(input);
    if !path.is_absolute() { return Err("目录路径必须是绝对路径".into()); }
    let folder = std::fs::canonicalize(path).map_err(|e| format!("无法打开目录：{e}"))?;
    let folder_text = folder.to_str().ok_or("目录路径无法以 Unicode 表示")?;
    let mut reader = yazi_vfs::engine::read_dir(&folder).await.map_err(|e| format!("无法读取目录：{e}"))?;
    let mut entries = Vec::new();
    while let Some(entry) = reader.next().await.map_err(|e| format!("读取目录中断：{e}"))? {
        let strand = entry.name();
        let name = std::str::from_utf8(strand.encoded_bytes()).map_err(|_| "目录包含无法以 Unicode 表示的文件名")?.to_owned();
        let full = folder.join(&name);
        let kind = entry.file_type().await.map_err(|e| format!("读取文件类型失败：{name}: {e}"))?;
        let is_dir = if kind == yazi_fs::stat::StatType::Link {
            match yazi_vfs::engine::stat(&full).await {
                Ok(stat) => stat.is_dir(),
                Err(e) if e.kind() == io::ErrorKind::NotFound => false,
                Err(e) => return Err(format!("读取链接目标失败：{name}: {e}")),
            }
        } else { kind.is_dir() };
        entries.push(json!({"name":name, "path":full.to_str().ok_or("文件路径无法以 Unicode 表示")?, "is_dir":is_dir}));
    }
    Ok(json!({"path": folder_text, "entries": entries}))
}

#[tokio::main]
async fn main() -> io::Result<()> {
    let stdin = io::stdin();
    let mut stdout = io::BufWriter::new(io::stdout().lock());
    for line in stdin.lock().lines() {
        let line = line?;
        let parsed = serde_json::from_str::<Value>(&line);
        let (id, result) = match parsed {
            Ok(value) => {
                let id = value.get("id").filter(|v| v.is_u64()).cloned().unwrap_or(Value::Null);
                let result = if id.is_null() { Err("id 必须是非负整数".to_string()) } else { request(&value).await };
                (id, result)
            }
            Err(e) => (Value::Null, Err(format!("无效 JSON：{e}"))),
        };
        let response = match result {
            Ok(mut data) => { data["id"] = id; data["ok"] = json!(true); data },
            Err(error) => json!({"id":id,"ok":false,"error":error}),
        };
        serde_json::to_writer(&mut stdout, &response)?;
        writeln!(stdout)?;
        stdout.flush()?;
    }
    Ok(())
}
