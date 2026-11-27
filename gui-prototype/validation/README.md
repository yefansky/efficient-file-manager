# M11 隔离验证

运行环境：Windows，本机既有 G 盘 Cargo 缓存和 Rust 工具链。所有文件操作仅在任务临时根下新建随机目录，源码限制了写入目录；构建不联网。GUI 试验使用隐藏窗口和控件接口，不操纵用户鼠标键盘。

在产品仓库根目录，以下命令构建两个独立验证程序（先确认 `$base` 及祖先不是重解析点）：

```powershell
$base='G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs'
$bin='G:\tmp\yazi-windows\rustup\toolchains\1.99.0-x86_64-pc-windows-msvc\bin'
$env:CARGO_HOME='G:\tmp\yazi-windows\cargo'; $env:RUSTUP_HOME='G:\tmp\yazi-windows\rustup'
$env:CARGO_TARGET_DIR="$base\target"; $env:TEMP="$base\tmp"; $env:TMP=$env:TEMP
$env:RUSTC="$bin\rustc.exe"; $env:RUSTDOC="$bin\rustdoc.exe"; $env:PATH="$bin;$env:PATH"
& "$bin\cargo.exe" build --offline --locked --manifest-path gui-prototype/validation/Cargo.toml
```

调度器验证创建独立目录（仅在确认无重解析点时运行）：

```powershell
$cur=Get-Item -LiteralPath $base
while($cur){if($cur.Attributes -band [IO.FileAttributes]::ReparsePoint){throw 'reparse point'}; $cur=$cur.Parent}
$case=Join-Path $base ('validation-'+[guid]::NewGuid().ToString('N'))
$env:PROBE_ISOLATED_ROOT=$case; $env:YAZI_CONFIG_HOME=Join-Path $case 'config'
$env:YAZI_STATE_HOME=Join-Path $case 'state'; $env:YAZI_ASSET_HOME=Join-Path $case 'asset'; $env:XDG_RUNTIME_DIR=$case
& "$base\target\debug\m11-scheduler-validation.exe"
```

测试实际 GUI/Yazi 只读桥和隔离 Lua 插件时，先按产品启动说明构建桥；随后：

```powershell
$env:YAZI_GUI_BRIDGE="$base\target\debug\yazi_bridge.exe"
$env:M11_VFS_ROOT=$base; $env:PROTOTYPE_TEST_ROOT="$base\tmp"; $env:PYTHONDONTWRITEBYTECODE='1'
python gui-prototype/test_prototype.py
python gui-prototype/validation/test_gui_bridge.py
python gui-prototype/validation/test_context_gui.py
```

测试覆盖：两侧异步读取中文目录、切换和旧结果丢弃、服务异常及超时（超时为模拟）、GUI 快照经真实 Yazi Scheduler 交给隔离测试 Lua 插件，左右切换、旧快照不变、空选择和错误。调度器测试正反向复制移动、目标冲突时不强制会生成唯一名称、强制覆盖、缺失源及立即取消；取消在本次仅证明任务未完成且源完整，不保证正在进行 I/O 的取消总能清理部分目标。真实插件上下文、复杂插件、真实权限/SMB、高 DPI 和 IME、实际 UI 文件操作和确认均未验证。所有 case 样本保留供复核；本测试不执行目录清理。
