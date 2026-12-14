@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

echo ================================================
echo   MiniQMT 桥接服务启动器（Windows）
echo ================================================

where python >nul 2>&1
if errorlevel 1 (
    echo [x] 未找到 python，请先安装 Python 3.9+ 并勾选 Add to PATH
    pause
    exit /b 1
)

python -c "import xtquant" >nul 2>&1
if errorlevel 1 (
    echo [*] 未检测到 xtquant，尝试安装...
    python -m pip install xtquant -i https://pypi.tuna.tsinghua.edu.cn/simple
    python -c "import xtquant" >nul 2>&1
    if errorlevel 1 (
        echo [!] pip 安装失败。若 QMT 自带 xtquant，请把其路径加入 PYTHONPATH：
        echo     例：set PYTHONPATH=C:\国金QMT交易端\bin.x64\Lib\site-packages
    )
)

echo [*] 放行 58610 端口（需要管理员权限，失败可忽略）
netsh advfirewall firewall add rule name="MiniQMT Bridge 58610" dir=in action=allow protocol=TCP localport=58610 >nul 2>&1

if not exist "bridge_config.json" (
    echo [*] 首次运行，进入配置向导
    python miniqmt_bridge.py --setup
)

echo [*] 启动桥接服务，保持本窗口开启...
python miniqmt_bridge.py
pause
