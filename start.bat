@echo off
rem Starts StrataBundle and, if it is not running yet, the model. Run install.bat once before this.
setlocal
title StrataBundle
cd /d "%~dp0"
set "PY="
for %%P in ("py -3" "python" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe") do if not defined PY call :try %%P
if not defined PY (
  echo Run install.bat first.
  pause
  exit /b 1
)
%PY% app\server.py %*
if errorlevel 1 pause
exit /b

:try
set "T=%~1"
if exist "%T%" set T="%T%"
%T% -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul && set PY=%T%
exit /b 0
