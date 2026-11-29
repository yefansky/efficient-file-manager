# 本机 API 和命令行

此接口用于本机调试某一个高效文件管理器窗口。默认关闭，不会影响原有双击启动入口。启用后只监听 `127.0.0.1` 的指定端口；每个请求都需要随机令牌，浏览器 Origin 请求被拒绝。接口可读取本机文件名、目录和界面状态，应像密码一样保护令牌和进程环境变量，不要通过聊天、截图或命令参数分享。

## 启动隔离实例

在 PowerShell 中进入 `gui-prototype` 目录，下面的路径按本机实际位置填写。使用新建的、与日常程序不同的标签会话路径和端口，以免占用或修改原会话。

```powershell
$env:YAZI_GUI_API_TOKEN = python .\manager_cli.py token
$env:YAZI_GUI_API_PORT = '43129'
python .\manager_cli.py launch --left 'G:\测试\左' --right 'G:\测试\右' --session 'G:\测试\api-session.json'
```

令牌只存在当前进程环境中，CLI 使用它连接；换一个 PowerShell 后要重新设置同一令牌。`launch` 异步启动；若端口被占用，GUI 状态栏会显示 API 启动失败。默认沿用源码版启动器的桥接程序位置，也可用 `--bridge` 或 `YAZI_GUI_BRIDGE` 指定；此命令不会下载依赖或构建。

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
python .\manager_cli.py logs
```

结果为 JSON。目录和预览加载异步进行，用 `status` 的 `loading` 和目录状态判断完成；`list` 每页最多 200 项，不会为 API 扫描额外内容。`preview-text` 返回当前预览文本的前 8192 个字符（可能仍在加载）；交互式 HTML 和表格预览不作为文本返回。`logs` 是最近 200 条接口调用及 GUI 导航、预览、插件、文件操作结果的脱敏内存记录，只含时间、事件类别、结果和有限的错误分类，不记录令牌、路径或文件正文；关闭程序后消失。详细错误仍显示在 GUI 中。也可通过 `manager-cli.bat` 调用相同命令。

HTML 预览可先查询 `status` 的 `html_preview.ready` 和 `error`；就绪后 `html-request` 请求只读的当前 DOM 序列化，再用 `html-result --offset 0 --limit 65536` 分页查询，每页最多 65536 个字符、整份快照最多 2 MiB，结果含是否还有下一页以及快照是否截断。该接口不执行任意 JavaScript；DOM 快照可能包含页面私有内容，只在鉴权的本机响应中返回，不写入日志。

`copy` / `move` 是对当前栏已选文件发起操作请求，**仍会弹出原有界面确认，只有用户确认才执行**。接口不绕过冲突检查或跨盘备份规则。文件操作的最终状态请查询 `status`，返回 accepted 不表示已复制或移动。

接口为 `POST http://127.0.0.1:<端口>/v1/call`，请求头 `Authorization: Bearer <令牌>`、`Content-Type: application/json`，请求体如 `{"action":"status"}`。本机有能力读取同一用户进程环境的程序仍可能取得令牌；不要在不可信的多用户环境启用。关掉对应 GUI 后服务停止。若返回 GUI busy，排查是否有尚未处理的模态确认框；请先查看界面状态，避免重复执行。
