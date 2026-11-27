# Mermaid 离线预览实验

`mermaid_render.render_mermaid(source, cancelled=回调)` 返回 PNG 字节，发生错误时抛出 `MermaidError`，取消时抛出 `MermaidCancelled`，调用者应在预览中展示错误并保留原始源码；不要在 Tk 主线程直接调用，渲染通常需数秒。只读 Markdown，不自动下载资源。

本机资源：VS Code 扩展 `shd101wyy.markdown-preview-enhanced` 0.8.40 所附 `crossnote/dependencies/mermaid/mermaid.min.js`，SHA-256 `28fca7ae6ebc7ed7bb63bde63136a74bfef14f296a57e403657eeb8b32836073`。Mermaid 自身独立版本未能可靠提取；应用启动时不复制该资产，渲染时校验固定路径与哈希，扩展更新/卸载会明确失败，不能视为独立可分发方案。Mermaid 上游许可证为 [MIT](https://github.com/mermaid-js/mermaid/blob/develop/LICENSE)；该扩展自身声明 NCSA，bundle 另含多个第三方许可，若未来决定重新分发需逐项核对并携带许可。运行依赖既有 Python Playwright、Chrome；未下载或修改它们。

安全：20,000 字节上限；拒绝 Mermaid 配置指令、frontmatter、click 回调和危险 HTML；输入作为数据传递给固定脚本，Mermaid `securityLevel: strict`，禁止所有浏览器请求并施加 CSP。浏览器运行在无前台窗口的独立 worker 中，TEMP/TMP 和 Chrome 临时用户目录落本任务 G 盘隔离目录。限制图像尺寸、生成字节数和执行时长，超时仅终止本次进程树；失败不改源文档。首次启动通常几秒，建议上层异步、按内容缓存并丢弃过期预览。

本机测试 `python gui-prototype/test_mermaid_render.py`（事先设置 `PROTOTYPE_TEST_ROOT` 为 G 盘任务隔离目录）：中文 flowchart 与 sequence 生成有效 PNG；空/超长/语法错误、恶意指令被拒；模拟 timeout 检查终止树参数。另实测 0.3 秒超时，异常可见且临时目录无新增残留。未知 Mermaid 类型、过大图和严格模式不支持的动作可能失败并显示原因；不可声称覆盖所有 Mermaid 语法。页面截图来自无头浏览器，不等于真实前台视觉验收。

取消回调在渲染期间每约 0.1 秒检查；取消只终止此次 worker 及其浏览器后代。Windows 可能延迟释放浏览器配置文件句柄，终止后会短暂等待并限次重试清理；未能清理时明确报告保留路径。真实并行测试确认取消一张图不终止另一张图。
