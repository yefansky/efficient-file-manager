@echo off
chcp 65001 >nul
call "%~dp0启动图形原型.bat" %*
exit /b %errorlevel%
