@echo off
chcp 65001 >nul
setlocal
set "BASE=G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs"
if defined YAZI_GUI_BASE set "BASE=%YAZI_GUI_BASE%"
set "YAZI_GUI_BASE=%BASE%"
set "TOOL=G:\tmp\yazi-windows\rustup\toolchains\1.99.0-x86_64-pc-windows-msvc\bin"
if defined YAZI_GUI_TOOL set "TOOL=%YAZI_GUI_TOOL%"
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
if not exist "%TEMP%" mkdir "%TEMP%" || goto fail
if not exist "%CARGO_TARGET_DIR%" mkdir "%CARGO_TARGET_DIR%" || goto fail
rem Mark incomplete before touching either artifact; failure cannot use stale binaries.
>"%BASE%\gui-build-in-progress" echo build in progress
if errorlevel 1 goto fail
if not exist "%TOOL%\cargo.exe" (
  echo 找不到本机 G 盘 Rust 工具链：%TOOL%
  goto fail
)
where python >nul 2>nul || (
  echo 找不到 Python 3，请先安装含 Tkinter 的 Python。
  goto fail
)
echo 正在离线构建 Yazi 文件服务，请稍候……
"%TOOL%\cargo.exe" build --offline --locked --manifest-path "gui-prototype\yazi-probe\Cargo.toml" --bin yazi_bridge
if errorlevel 1 goto fail
echo 正在离线构建适配插件运行器，请稍候……
"%TOOL%\cargo.exe" build --offline --locked --manifest-path "gui-prototype\plugin_context\Cargo.toml" --bin plugin_runner
if errorlevel 1 goto fail
python "gui-prototype\build_receipt.py" record || goto fail
echo 构建完成。日常启动请双击“高效文件管理器.bat”。
if not "%YAZI_GUI_NONINTERACTIVE%"=="1" pause >nul
exit /b 0
:fail
echo 构建失败；不会将未完成的结果视为可启动版本。
if not "%YAZI_GUI_NONINTERACTIVE%"=="1" pause >nul
exit /b 1
