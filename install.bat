@echo off
rem Installs StrataBundle: Python if it is missing, then PolyStrata and the model. Run it again to continue after a stop.
setlocal
title StrataBundle installer
cd /d "%~dp0"
if not exist install.py (
  echo Extract the whole zip first: right-click it, choose Extract All, then run install.bat in the new folder.
  pause
  exit /b 1
)
call :findpy
if defined PY goto go
echo Python 3.10 or newer is not installed. Installing Python 3.12 for your user account...
winget install -e --id Python.Python.3.12 --scope user --silent --source winget --accept-package-agreements --accept-source-agreements --disable-interactivity
call :findpy
if defined PY goto go
echo.
echo Python could not be installed automatically.
echo Install Python 3.12 from https://www.python.org/downloads/ and run install.bat again.
pause
exit /b 1

:go
%PY% install.py %*
set "RC=%errorlevel%"
echo.
pause
exit /b %RC%

:findpy
set "PY="
for %%P in ("py -3" "python" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe") do if not defined PY call :try %%P
exit /b 0
:try
set "T=%~1"
if exist "%T%" set T="%T%"
%T% -c "import sys; sys.exit(sys.version_info < (3,10))" >nul 2>nul && set PY=%T%
exit /b 0
