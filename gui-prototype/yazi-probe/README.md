# Yazi 文件服务独立探针

本实验直接调用 `yazi_vfs::engine::read_dir`，只枚举给定目录，不写入目录。它没有连接图形界面，不验证任务、插件或网络兼容性。

在仓库根目录，以已经安装并准备好的 Rust 工具链和 Cargo 缓存构建；首次应将 Cargo 缓存、工具链、构建目录和 TEMP/TMP 指向 G 盘。避免自动更新或下载：

```powershell
$env:CARGO_HOME='G:\tmp\yazi-windows\cargo'
$env:RUSTUP_HOME='G:\tmp\yazi-windows\rustup'
$bin='G:\tmp\yazi-windows\rustup\toolchains\1.99.0-x86_64-pc-windows-msvc\bin'
$env:RUSTC=Join-Path $bin 'rustc.exe'
$env:RUSTDOC=Join-Path $bin 'rustdoc.exe'
$env:CARGO_TARGET_DIR='G:\任务专用目录\target'
$env:TEMP='G:\任务专用目录\tmp'
$env:TMP=$env:TEMP
$env:PATH="$bin;$env:PATH"
New-Item -ItemType Directory -Force $env:CARGO_TARGET_DIR,$env:TEMP | Out-Null
& (Join-Path $bin 'cargo.exe') build --offline --locked --manifest-path gui-prototype/yazi-probe/Cargo.toml
& (Join-Path $env:CARGO_TARGET_DIR 'debug\m11-yazi-vfs-probe.exe') 'G:\需要枚举的隔离目录'
```

上述工具链路径和缓存仅适用于本机；其他机器应替换为已有离线工具链与缓存，缺失时命令会失败，不应自动下载。标准输出是 UTF-8 文件名，每行一个；错误写标准错误并返回非零。Windows 终端代码页可能影响显示，程序接口应以 UTF-8 字节解码。
