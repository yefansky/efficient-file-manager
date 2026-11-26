# 桌面外壳原型（未完成）

这是 M2 的实验切片，不是可日用的文件管理器。运行需传入已构建的 Yazi 可执行文件绝对路径和可选目录，且调用者必须设置 `YAZI_SHELL_WEBVIEW_DATA` 为可写的绝对目录。程序不自动决定隔离策略；测试时调用者还须显式设置 `YAZI_CONFIG_HOME`、`YAZI_STATE_HOME`、`YAZI_ASSET_HOME`、`TEMP`、`TMP` 和 `XDG_RUNTIME_DIR`，并检查实际路径和权限。当前仅验证了 G 盘隔离测试路径，不应直接用真实数据试验。

Windows 下 portable-pty 0.9 会从注册表覆盖部分环境变量，宿主因此清空其命令环境并显式重传宿主当前环境；若调用者未隔离，子进程仍会使用调用者环境。WebView2 数据目录另由 `YAZI_SHELL_WEBVIEW_DATA` 指定。

依赖来源：Rust crates.io 锁定版本见 Cargo.lock；wry 0.58.1（Apache-2.0 或 MIT）、tao 0.38.0（Apache-2.0）、portable-pty 0.9.0（MIT）、base64 0.22.1、anyhow 1.0.105、serde 1.0.229、serde_json 1.0.154（均 MIT 或 Apache-2.0）。嵌入资源来自 npm 的 @xterm/xterm 6.0.0、@xterm/addon-fit 0.11.0、@xterm/addon-image 0.9.0；各自 MIT 许可证与资源放在 assets。以上仅为直接依赖声明，传递依赖许可证尚待发行前完整审计。

已验证：Rust 1.99 Windows 构建和 check；隔离测试中 WebView2 拉起一个 Yazi，原始 PTY 输出包含测试目录列表；临时测试页面注入 q 后子进程正常退出。测试页面已经恢复。后续代码调整只做了静态编译检查，尚需重跑。

未完成：真实可见窗口的键盘、中文、鼠标、缩放、长粘贴和图片/PDF；托盘、单实例、路径转发、Explorer 恢复；关闭等待、崩溃、流控及网络等失败路径的实测。输入写入失败后的未确认内容不能自动恢复。此原型不得作为阶段完成或发布依据。
