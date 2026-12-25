# 本机 API 和命令行

此接口用于本机调试某一个高效文件管理器窗口。默认关闭，不会影响原有双击启动入口。启用后只监听 `127.0.0.1` 的指定端口；每个请求都需要随机令牌，浏览器 Origin 请求被拒绝。接口可读取本机文件名、目录和界面状态，应像密码一样保护令牌和进程环境变量，不要通过聊天、截图或命令参数分享。

CLI 通过本机 API 直接调用应用对象方法，不发送系统按键、不模拟鼠标、不激活窗口、不切换焦点，因此可以从后台操控单独实例，而不会抢占当前桌面的键鼠。

## 在后台运行自动化

先按 [不可见桌面启动步骤](本机MCP.md#与隔离桌面启动配合) 创建独立实例，后续可直接使用本页查询与控制命令。下方普通 launch 只隔离会话，可能显示窗口。

## 手动启动可见实例

在 PowerShell 中进入 `gui-prototype` 目录，下面的路径按本机实际位置填写。使用新建的、与日常程序不同的标签会话路径和端口，以免占用或修改原会话。

```powershell
$env:YAZI_GUI_API_TOKEN = python .\manager_cli.py token
$env:YAZI_GUI_API_PORT = '43129'
python .\manager_cli.py launch --left 'G:\测试\左' --right 'G:\测试\右' --session 'G:\测试\api-session.json'
```

令牌只存在当前进程环境中，CLI 使用它连接；换一个 PowerShell 后要重新设置同一令牌。`launch` 异步启动；若端口被占用，GUI 状态栏会显示 API 启动失败。默认沿用源码版启动器的桥接程序位置，也可用 `--bridge` 或 `YAZI_GUI_BRIDGE` 指定；此命令不会下载依赖或构建。

后台操控另一实例时，把该实例的端口和令牌写入当前进程环境，再调用下面的命令。不要对正在使用的日常窗口发送这些请求。

## 查询与控制

```powershell
python .\manager_cli.py status
python .\manager_cli.py --side left list --offset 0 --limit 100
python .\manager_cli.py --side left navigate 'G:\测试\左\子目录'
python .\manager_cli.py --side left select '示例.md'
python .\manager_cli.py --side left preview
python .\manager_cli.py preview-text
python .\manager_cli.py html-request
python .\manager_cli.py html-result
python .\manager_cli.py --side left new-tab
python .\manager_cli.py --side left tab 0
python .\manager_cli.py mode single
python .\manager_cli.py mode dual
python .\manager_cli.py view shelf
python .\manager_cli.py view list
python .\manager_cli.py --side left step right
python .\manager_cli.py --side left shelf
python .\manager_cli.py screenshot --out 'G:\测试\shot.png'
python .\manager_cli.py logs
```

结果为 JSON。目录和预览加载异步进行，用 `status` 的 `loading` 和目录状态判断完成；`list` 每页最多 200 项，不会为 API 扫描额外内容。`preview-text` 返回当前预览文本的前 8192 个字符（可能仍在加载）；交互式 HTML 和表格预览不作为文本返回。`logs` 是最近 200 条接口调用及 GUI 导航、预览、插件、文件操作结果的脱敏内存记录，只含时间、事件类别、结果和有限的错误分类，不记录令牌、路径或文件正文；关闭程序后消失。详细错误仍显示在 GUI 中。也可通过 `manager-cli.bat` 调用相同命令。

HTML 预览可先查询 `status` 的 `html_preview.ready` 和 `error`；就绪后 `html-request` 请求只读的当前 DOM 序列化，再用 `html-result --offset 0 --limit 65536` 分页查询，每页最多 65536 个字符、整份快照最多 2 MiB，结果含是否还有下一页以及快照是否截断。该接口不执行任意 JavaScript；DOM 快照可能包含页面私有内容，只在鉴权的本机响应中返回，不写入日志。

`copy` / `move` 是对当前栏已选文件发起操作请求，**仍会弹出原有界面确认，只有用户确认才执行**。接口不绕过冲突检查或跨盘备份规则。文件操作的最终状态请查询 `status`，返回 accepted 不表示已复制或移动。

## 浮览、逐项导航和截图

`view list` / `view shelf` 切换清单与浮览，对应界面上的「清单」「浮览」，两栏同步。`status.view` 为 `list` 或 `shelf`。

`step up|down|left|right` 按当前视图逐项移动选中项，直接调用栏或浮览对象的方法：

- 浮览中：左右移动一项，上下按当前布局换行，与方向键相同。
- 清单中：上下移动一行；左回到上级目录；右在选中目录时进入该目录。

`shelf` 返回当前栏浮览状态：`current` 当前项、`index`、`layout`（含 `per` / `rows` / `visible` 等）、`offset` 与 `visible` 可见位置（行列与坐标）、以及 `animating` 是否仍在动画。`status` 的左右栏在具备浮览对象时也会附带同样的 `shelf` 字段。

`screenshot --out <绝对路径>` 截取**该 API 实例自己的窗口**内容，输出 PNG。服务端使用 Windows `PrintWindow` 且标志为 `PW_RENDERFULLCONTENT`，再用 Pillow 编码；只使用本进程主窗口 HWND，不截桌面、不激活窗口、不切换焦点。失败时返回明确错误，不会改用桌面 BitBlt。响应里是 PNG 的 base64；**服务端不写任何截图文件**。CLI 把解码后的 PNG 写入尚不存在的新文件，目标已存在则拒绝覆盖。截图可能有数 MiB，CLI 会完整读取响应；请给 `--out` 一个绝对路径。

接口为 `POST http://127.0.0.1:<端口>/v1/call`，请求头 `Authorization: Bearer <令牌>`、`Content-Type: application/json`，请求体如 `{"action":"status"}`。截图请求体为 `{"action":"screenshot"}`。本机有能力读取同一用户进程环境的程序仍可能取得令牌；不要在不可信的多用户环境启用。关掉对应 GUI 后服务停止。若返回 GUI busy，排查是否有尚未处理的模态确认框；请先查看界面状态，避免重复执行。
