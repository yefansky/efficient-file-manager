# GUI 适配型插件上下文实验

这里是独立验证工件，不是通用 Yazi 插件入口。`contract.PluginContext.from_snapshot(dict)` 验证并冻结版本 1 的 GUI 上下文；`as_payload()` 返回可序列化对象。字段：活动侧 `left/right`、源和目标的绝对目录、源侧选中路径数组、源/目标标签 ID、模式 `dual/focus`。路径与标签均为快照；模式或导航改变后必须重新取快照。当前接口不检查磁盘是否仍存在，也不授予插件写操作。

受控验证程序 `m11-context-adapter` 只在 G 盘任务临时目录新建随机 `adapter-<uuid>` 并创建自带的 Lua 测试插件，经真实 Yazi Scheduler 调用。由 Python 测试把上下文和期望值送给插件；不是任意第三方插件发现和调用入口，不读取叶帆插件配置、不开放 GUI 命令或文件操作。Lua 获得的 `job.args` 字段为字符串，其中 `selected_paths` 是 JSON 数组文本；本实验不能伪称它是原生 `cx` 或原生 tab `Scope`。Rust 校验固定目录并拒绝已有目标；样本保留在任务临时区。

按本机既有 G 盘缓存离线构建并运行：

```powershell
$base='G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs'
$bin='G:\tmp\yazi-windows\rustup\toolchains\1.99.0-x86_64-pc-windows-msvc\bin'
$env:CARGO_HOME='G:\tmp\yazi-windows\cargo'; $env:RUSTUP_HOME='G:\tmp\yazi-windows\rustup'
$env:CARGO_TARGET_DIR="$base\target"; $env:TEMP="$base\tmp"; $env:TMP=$env:TEMP
$env:RUSTC="$bin\rustc.exe"; $env:RUSTDOC="$bin\rustdoc.exe"; $env:PATH="$bin;$env:PATH"
& "$bin\cargo.exe" build --offline --locked --manifest-path gui-prototype/plugin_context/Cargo.toml
$env:M11_VFS_ROOT=$base; $env:PYTHONDONTWRITEBYTECODE='1'
python gui-prototype/plugin_context/test_contract.py
python gui-prototype/plugin_context/test_yazi_adapter.py
```

在真实 Scheduler/Lua 测试中，左右侧、双栏/专注模式、多选、中文标签、错误反例通过；仅为受控插件和构造的上下文，并非产品实际 GUI 联调。上游原生插件可读取 `cx.tab` 并发出 `ya.emit` 等动作，`cx` 由 `yazi-actor/src/lives/lives.rs` 将真实 `yazi_core::Ctx` 注入，见 `yazi-core/src/context.rs`；`yazi-fm/src/app/app.rs` 持有 Core/终端及事件循环。因此任意现有插件要兼容，需要先提供真实核心 tab 身份、生命周期、双栏映射与事件双向路由，逐类处理同步/异步插件和终端预览，再用真实用户插件验证。不能将本适配协议当作该兼容性已实现。

## 明确声明协议的插件：发现与主动运行

实验性 Python API：

```python
from plugin_context.contract import PluginContext
from plugin_context.runner import PluginRunner

ctx = PluginContext.from_snapshot(snapshot)  # 包括 active_tab_id、target_tab_id 和 mode
runner = PluginRunner(executable, dedicated_config_root, g_drive_runtime_root)
names = runner.discover()                  # 只发现，不执行
# 用户明确选择并接受提示后，在后台线程中执行：
result = runner.run(names[0], ctx)
```

专用配置目录的 `plugins/<kebab-name>.yazi/` 下需要 `main.lua` 和 `gui-context.json`（内容 `{"api":"gui-context-v1"}`），这份显式声明不保证插件诚实或安全。`entry(self, job)` 从 `job.args` 读取与契约同名的字符串字段；`version` 是字符串 `"1"`，`selected_paths` 是 UTF-8 JSON 数组文本。成功、错误、超时均显式返回；运行器启动真实 Yazi Runner、配置和事件系统，运行状态放每次独立 G 盘目录。它还没有接入 GUI，不自动读取叶帆已有 Yazi 配置。

**插件仍以用户系统权限执行，不是沙箱。** 插件可读写文件、启动进程或联网；不得因使用独立配置/状态目录而说“只读”或“安全隔离”。UI 在执行前必须明确显示插件名和该风险，并由用户主动选择；长任务用后台线程，超时终止进程也不保证插件自行启动的子进程被终止。原生 `cx`/`ya.emit` 无 GUI 事件承载，声明此协议的插件必须主动适配，不能以此执行或承诺兼容任意现成插件。

附加 `python gui-prototype/plugin_context/test_runner.py` 覆盖真实声明发现、主动执行、选中路径传入、非法名称/未声明插件拒绝及 Lua 错误；测试使用 G 盘隔离配置和样本。构建命令仍以 `--offline --locked` 指向本目录 Cargo.toml，产生 `plugin_runner.exe`。

本机双击入口已将适配插件配置与运行状态分别设在 `G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs\plugin-config` 和同级 `plugin-runtime`，启动时创建，前者的 `plugins` 为插件发现目录。安装适配插件须由用户将可信插件目录及声明文件放入 `plugin-config\plugins\<name>.yazi`；不要把整个既有 Yazi 用户配置直接覆盖进去。启动脚本为 GUI 导出 `YAZI_GUI_PLUGIN_CONFIG`、`YAZI_GUI_PLUGIN_RUNTIME` 和 `YAZI_GUI_PLUGIN_RUNNER`，并在启动界面前离线构建 runner；构建失败停止启动。
