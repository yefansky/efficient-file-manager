# 本机 MCP

此服务把已启用的本机 API 包装成 stdio MCP，供 Agent 在后台读取状态、浏览目录和获取该实例自己的窗口截图。它不发送系统按键、不模拟鼠标、不激活窗口、不切换桌面，也不启动图形界面。

MCP 只连接 `127.0.0.1` 上由环境变量给出的端口，每个请求携带同一环境中的令牌。重定向和系统代理都会被拒绝；工具参数里没有 URL、令牌或输出路径。令牌不会写入工具结果或错误文本。

本服务不提供任意执行、删除、打开文件、复制移动、写文件或启动实例。截图以 PNG 图片内容返回，MCP 进程不在服务端落盘。

## 与隔离桌面启动配合

在实验室 gui-prototype 下运行。给后台实例单独准备两个目录、一个空闲端口和独立会话路径。下例在 G 盘的独立任务目录下使用已有构建的 yazi_bridge.exe，实际运行时把桥接路径替换成自己的可用路径。不要复用日常窗口的会话文件。

```powershell
$env:YAZI_GUI_API_TOKEN = python .\manager_cli.py token
$env:YAZI_GUI_API_PORT = '43129'
$env:YAZI_GUI_SESSION = 'G:\tmp\fm-check\session.json'
$env:YAZI_GUI_BRIDGE = 'G:\tmp\fm-check\yazi_bridge.exe'
$runner = Start-Process -FilePath (Get-Command python.exe).Source -WindowStyle Hidden -PassThru -ArgumentList 'isolated_desktop.py','app.py','G:\tmp\fm-check\left','G:\tmp\fm-check\right'
```

隔离运行器在新建的不可见桌面直接运行 app.py。等实例初始化完成，在同一环境执行 `python manager_cli.py status`，确认路径和加载状态后再操作。启用失败时检查日志，禁止退回交互桌面运行自动化。本机隔离环境曾遇到桥接程序从原构建路径启动失败，退出码 3221225794。在独立目录使用经校验一致的短路径副本已通过测试。仅将该副本用于后台测试，界面脚本仍来自实验室。

MCP 本身不执行 `launch`，也不修改 Cursor、Claude 或其他客户端配置。需要接入时，由使用者自行把 stdio 命令配进客户端，并保证该客户端进程能读到同一组 `YAZI_GUI_API_PORT` 与 `YAZI_GUI_API_TOKEN`。

## 启动 MCP

在已设置端口和令牌的环境中：

```powershell
python .\manager_mcp.py
```

进程使用本机已安装的 `mcp.server.fastmcp`，传输为 stdio。未设置或不合格的端口、令牌时，工具调用会失败，但服务仍可完成初始化和 `tools/list`。

## 工具

| 工具 | 作用 | 对应本机 API |
| --- | --- | --- |
| `status` | 读取布局、清单/浮览、左右栏路径、选中项和浮览状态 | `{"action":"status"}` |
| `list` | 列出指定栏当前目录可见项，`limit` 最大 200 | `{"action":"list","side":"left","offset":0,"limit":100}` |
| `navigate` | 把指定栏定位到绝对路径目录 | `{"action":"navigate","side":"left","path":"G:\\测试\\左"}` |
| `select` | 按名称选中一项 | `{"action":"select","side":"left","name":"示例.md"}` |
| `view` | 切换清单或浮览，`value` 为 `list` 或 `shelf` | `{"action":"view","value":"shelf"}` |
| `step` | 按当前视图向上下左右移动一项 | `{"action":"step","side":"left","value":"right"}` |
| `screenshot` | 返回该实例自身窗口的 PNG 图片 | `{"action":"screenshot"}` |

`list`、`navigate`、`select`、`step` 的 `side` 可为 `active`、`left` 或 `right`，默认 `active`。`step` 的 `direction` 为 `up`、`down`、`left` 或 `right`，发送给 API 时写入字段 `value`。

目录加载是异步的。定位或切换后先看 `status` 里的 `loading` 和路径，再 `list` 或 `screenshot`。浮览细节在 `status` 左右栏的 `shelf` 字段中，包括当前项、布局、可见位置和是否仍在动画。

截图由实例用自身窗口内容生成 PNG，API 以 base64 返回；MCP 解码后作为图片交给 Agent，不创建文件。需要把 PNG 存盘时，继续用 `manager_cli.py screenshot --out <尚不存在的绝对路径>`，不要让 MCP 代写。

接口细节、令牌保护和 CLI 命令见 [本机API与CLI.md](本机API与CLI.md)。
