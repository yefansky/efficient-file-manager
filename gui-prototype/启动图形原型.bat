@echo off
chcp 65001 >nul
setlocal
set "BASE=G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs"
set "TOOL=G:\tmp\yazi-windows\rustup\toolchains\1.99.0-x86_64-pc-windows-msvc\bin"
set "CARGO_HOME=G:\tmp\yazi-windows\cargo"
if defined YAZI_GUI_CARGO_HOME set "CARGO_HOME=%YAZI_GUI_CARGO_HOME%"
set "RUSTUP_HOME=G:\tmp\yazi-windows\rustup"
set "CARGO_TARGET_DIR=%BASE%\target"
set "TEMP=%BASE%\tmp"
set "TMP=%TEMP%"
set "RUSTC=%TOOL%\rustc.exe"
set "RUSTDOC=%TOOL%\rustdoc.exe"
set "PYTHONDONTWRITEBYTECODE=1"
set "PATH=%TOOL%;%PATH%"
cd /d "%~dp0.." || goto fail
if not exist "%TOOL%\cargo.exe" (
  echo 找不到本机 G 盘 Rust 工具链：%TOOL%
  goto fail
)
where python >nul 2>nul || (
  echo 找不到 Python 3，请先安装含 Tkinter 的 Python。
  goto fail
)
python -c "import tkinter" >nul 2>nul || (
  echo 当前 Python 缺少 Tkinter，无法启动图形界面。
  goto fail
)
python -c "import pypinyin, markdown_it, PIL" >nul 2>nul || (
  echo 缺少 Python 依赖 pypinyin、markdown-it-py 或 Pillow，请先在 G 盘配置。
  goto fail
)
python -c "import pygments" >nul 2>nul || echo 提示：未安装 Pygments，代码预览将显示为纯文本。
if not exist "%TEMP%" mkdir "%TEMP%" || goto fail
if not exist "%CARGO_TARGET_DIR%" mkdir "%CARGO_TARGET_DIR%" || goto fail
echo 正在离线构建 Yazi 文件服务，请稍候……
"%TOOL%\cargo.exe" build --offline --locked --manifest-path "gui-prototype\yazi-probe\Cargo.toml" --bin yazi_bridge
if errorlevel 1 (
  echo 构建失败，不会运行旧版本。请保留上方错误信息。
  goto fail
)
set "YAZI_GUI_BRIDGE=%CARGO_TARGET_DIR%\debug\yazi_bridge.exe"
if not exist "%YAZI_GUI_BRIDGE%" (
  echo 构建完成但未找到 Yazi 文件服务。
  goto fail
)
set "YAZI_GUI_PLUGIN_CONFIG=%BASE%\plugin-config"
set "YAZI_GUI_PLUGIN_RUNTIME=%BASE%\plugin-runtime"
set "YAZI_GUI_SESSION=G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\运行数据\tabs.json"
if not exist "%YAZI_GUI_PLUGIN_CONFIG%\plugins" mkdir "%YAZI_GUI_PLUGIN_CONFIG%\plugins" || goto fail
if not exist "%YAZI_GUI_PLUGIN_RUNTIME%" mkdir "%YAZI_GUI_PLUGIN_RUNTIME%" || goto fail
echo 正在离线构建适配插件运行器，请稍候……
"%TOOL%\cargo.exe" build --offline --locked --manifest-path "gui-prototype\plugin_context\Cargo.toml" --bin plugin_runner
if errorlevel 1 (
  echo 插件运行器构建失败，不会运行旧版本。
  goto fail
)
set "YAZI_GUI_PLUGIN_RUNNER=%CARGO_TARGET_DIR%\debug\plugin_runner.exe"
if not exist "%YAZI_GUI_PLUGIN_RUNNER%" (
  echo 构建完成但未找到插件运行器。
  goto fail
)
if "%YAZI_GUI_BUILD_ONLY%"=="1" (
  echo Yazi 文件服务构建成功。
  exit /b 0
)
python "gui-prototype\app.py" %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo 启动失败，按任意键关闭窗口。
pause >nul
exit /b 1
