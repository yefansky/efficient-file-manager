@echo off
chcp 65001 >nul
setlocal
if not "%YAZI_GUI_BUILD_ONLY%"=="1" goto launch
call "%~dp0构建高效文件管理器.bat" %*
exit /b %errorlevel%
:launch
set "BASE=G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\测试临时\vfs"
if defined YAZI_GUI_BASE set "BASE=%YAZI_GUI_BASE%"
set "YAZI_GUI_BASE=%BASE%"
set "TEMP=%BASE%\tmp"
set "TMP=%TEMP%"
set "PYTHONDONTWRITEBYTECODE=1"
set "YAZI_GUI_BRIDGE=%BASE%\target\debug\yazi_bridge.exe"
set "YAZI_GUI_PLUGIN_RUNNER=%BASE%\target\debug\plugin_runner.exe"
set "YAZI_GUI_PLUGIN_CONFIG=%BASE%\plugin-config"
set "YAZI_GUI_PLUGIN_RUNTIME=%BASE%\plugin-runtime"
set "YAZI_GUI_SESSION=G:\private_brain\私人文件夹\mission\2026-11-26-我的私有文件管理器\tasks\2026-11-27-图形原型实施与验证\运行数据\tabs.json"
cd /d "%~dp0.." || goto fail
where python >nul 2>nul || (
  echo 找不到 Python 3，请检查本机 Python。
  goto fail
)
for /f "usebackq delims=" %%I in (`python -c "import pathlib,sys; print(pathlib.Path(sys.executable).with_name('pythonw.exe'))"`) do set "GUI_PYTHONW=%%I"
if not exist "%GUI_PYTHONW%" (
  echo 当前 Python 环境没有 pythonw，无法无控制台启动。
  goto fail
)
if not exist "%TEMP%" mkdir "%TEMP%" || goto fail
if not exist "%YAZI_GUI_PLUGIN_CONFIG%\plugins" mkdir "%YAZI_GUI_PLUGIN_CONFIG%\plugins" || goto fail
if not exist "%YAZI_GUI_PLUGIN_RUNTIME%" mkdir "%YAZI_GUI_PLUGIN_RUNTIME%" || goto fail
python "gui-prototype\build_receipt.py" verify || goto fail
if not "%YAZI_GUI_CHECK_ONLY%"=="1" goto run_gui
echo GUI Python: %GUI_PYTHONW%
exit /b 0
:run_gui
start "" /b "%GUI_PYTHONW%" "gui-prototype\gui_start.pyw" %*
if errorlevel 1 goto fail
exit /b 0
:fail
echo 启动失败；如需构建，请运行“构建高效文件管理器.bat”。
if not "%YAZI_GUI_NONINTERACTIVE%"=="1" pause >nul
exit /b 1
