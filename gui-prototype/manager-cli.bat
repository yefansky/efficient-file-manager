@echo off
python "%~dp0manager_cli.py" %*
exit /b %errorlevel%
