use std::{env, io, path::Path};
use yazi_fs::engine::{DirReader, FileHolder};
use yazi_shared::strand::StrandLike;

async fn list(path: &Path) -> io::Result<Vec<String>> {
    let mut reader = yazi_vfs::engine::read_dir(path).await?;
    let mut names = Vec::new();
    while let Some(entry) = reader.next().await? {
        names.push(entry.name().to_string_lossy().into_owned());
    }
    names.sort();
    Ok(names)
}

#[tokio::main]
async fn main() -> io::Result<()> {
    let path = env::args_os().nth(1).ok_or_else(|| io::Error::new(io::ErrorKind::InvalidInput, "expected path"))?;
    for name in list(Path::new(&path)).await? { println!("{name}"); }
    Ok(())
}
