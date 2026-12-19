@echo off
rem Starts the MT5 MCP server on Windows, speaking MCP on stdin/stdout (Linux: run-server, next to
rem this file). Claude Code runs this (see .mcp.json). Nothing here listens on the network.
setlocal
set "SERVER=%~dp0..\server\mt5_server.py"
set "PYTHON=%LOCALAPPDATA%\mt5-autopilot\python\python.exe"
if not defined MT5_AUTOTRADE_DIR set "MT5_AUTOTRADE_DIR=%USERPROFILE%\.mt5-autotrade"
set "MT5_STOP_FILE=%MT5_AUTOTRADE_DIR%\STOP"
if exist "%PYTHON%" goto run

rem Not installed yet: any Python starts the same server in "setup needed" mode, so Claude still has
rem the tools and can tell the user the next step.
set "MT5_SETUP_PROBLEM=its Python is not installed."
py -3 -c "" >nul 2>nul && (py -3 -u "%SERVER%" & exit /b)
python -c "" >nul 2>nul && (python -u "%SERVER%" & exit /b)
echo mt5 plugin: not set up on this computer yet. In Claude Code, run /mt5:setup. 1>&2
exit /b 1

:run
"%PYTHON%" -u "%SERVER%"
exit /b %ERRORLEVEL%
