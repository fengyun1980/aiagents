@echo off
setlocal enableextensions
chcp 65001 >nul
title MiniQMT Bridge (agentsstock)
cd /d "%~dp0"

rem ==== 按你的环境改这三处即可 ====
set "QMT_DIR=D:\Program Files\QMT"
set "ACCOUNT=331504223991"
set "PORT=58610"
rem ================================

set "USERDATA=%QMT_DIR%\userdata_mini"
if not exist "%USERDATA%" set "USERDATA=%QMT_DIR%\userdata"
set "XTPATH=%QMT_DIR%\bin.x64\Lib\site-packages"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
    echo [ERROR] Python 3 not found. Install Python 3.8-3.12 and check "Add to PATH".
    pause
    exit /b 1
)

set "PYTHONPATH=%XTPATH%;%PYTHONPATH%"
set "PYTHONIOENCODING=utf-8"

echo [1/4] Checking QMT directory...
if not exist "%QMT_DIR%" (
    echo [ERROR] QMT dir not found: %QMT_DIR%
    pause
    exit /b 1
)
if not exist "%USERDATA%" (
    echo [ERROR] userdata_mini not found: %USERDATA%
    echo         Run QMT once and log in "极简模式" so the folder gets created.
    pause
    exit /b 1
)
echo     QMT_DIR   = %QMT_DIR%
echo     userdata  = %USERDATA%

echo [2/4] Checking xtquant...
%PY% -c "import xtquant; print('    xtquant OK:', xtquant.__file__)"
if errorlevel 1 (
    echo [ERROR] xtquant import failed. Expected at: %XTPATH%
    echo         Make sure the folder exists, otherwise use QMT built-in python.
    pause
    exit /b 1
)

echo [3/4] Opening firewall port %PORT% ...
netsh advfirewall firewall show rule name="MiniQMT Bridge" >nul 2>nul
if errorlevel 1 (
    netsh advfirewall firewall add rule name="MiniQMT Bridge" dir=in action=allow protocol=TCP localport=%PORT% profile=any >nul 2>nul
    if errorlevel 1 echo     [WARN] Need Administrator to add firewall rule. Right click this bat -> Run as administrator.
)

echo [4/4] Starting bridge on 0.0.0.0:%PORT% ...
echo     Self test: http://127.0.0.1:%PORT%/health
echo.
%PY% "%~dp0miniqmt_bridge.py" --host 0.0.0.0 --port %PORT% --account %ACCOUNT% --userdata "%USERDATA%" --qmt-dir "%QMT_DIR%"
echo.
echo Bridge stopped. Press any key to close.
pause >nul
