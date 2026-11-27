@echo off
chcp 65001 >nul
if "%YAZI_GUI_BUILD_ONLY%"=="1" (
  call "%~dp0构建高效文件管理器.bat" %*
) else (
  call "%~dp0高效文件管理器.bat" %*
)
exit /b %errorlevel%
