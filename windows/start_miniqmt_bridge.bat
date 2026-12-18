@echo off
chcp 65001 >nul
cd /d %~dp0
title MiniQMT 桥接服务

echo ============================================
echo  MiniQMT 桥接服务（供飞牛 NAS 调用）
echo ============================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [错误] 未找到 Python。请先安装 Python 3.9+，
    echo        安装时务必勾选 "Add python.exe to PATH"。
    pause
    exit /b 1
)

python -c "import xtquant" >nul 2>nul
if errorlevel 1 (
    echo [提示] 未检测到 xtquant，尝试用清华源安装...
    python -m pip install xtquant -i https://pypi.tuna.tsinghua.edu.cn/simple
    if errorlevel 1 (
        echo.
        echo [警告] xtquant 安装失败。若 QMT 已安装，可直接指定它的库目录：
        echo        set PYTHONPATH=QMT安装目录\bin.x64\Lib\site-packages
        echo        然后重新双击本文件。
        echo.
    )
)

if not exist bridge_config.json (
    echo [提示] 首次运行，先进行配置...
    python miniqmt_bridge.py --setup
)

echo.
echo [提示] 放行 TCP 58610（需要管理员权限，失败可忽略）
netsh advfirewall firewall add rule name="MiniQMT Bridge" dir=in action=allow protocol=TCP localport=58610 >nul 2>nul

echo.
echo 启动中... 关闭本窗口即停止服务
echo 自检地址: http://127.0.0.1:58610/health
echo.
python miniqmt_bridge.py
pause
