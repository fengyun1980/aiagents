#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MiniQMT 桥接服务（在 Windows 上运行）

飞牛上的股票分析应用跑在 Linux，无法加载 xtquant。本脚本跑在装了 QMT 的
Windows 机器上，把 xtquant 的「账户 / 持仓 / 委托」封装成 HTTP 接口，
由 NAS 端 miniqmt_interface.py 调用。

首次运行：
    python miniqmt_bridge.py --setup      # 交互式填写账号与 QMT 目录，生成 bridge_config.json
    python miniqmt_bridge.py              # 启动服务，默认 0.0.0.0:58610

也可以直接双击同目录下的 start_miniqmt_bridge.bat（会检查依赖、放行端口、启动服务）。

安全提示：接口无鉴权，只应在可信内网运行，切勿映射到公网。
"""

import glob
import json
import os
import sys
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bridge_config.json")
DEFAULT_CONFIG = {"account_id": "", "userdata_mini": "", "port": 58610}


def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f) or {})
        except Exception as exc:
            print(f"[!] 读取 {CONFIG_FILE} 失败：{exc}")
    env_account = os.getenv("MINIQMT_ACCOUNT_ID")
    env_userdata = os.getenv("MINIQMT_USERDATA")
    env_port = os.getenv("MINIQMT_BRIDGE_PORT")
    if env_account:
        cfg["account_id"] = env_account
    if env_userdata:
        cfg["userdata_mini"] = env_userdata
    if env_port:
        cfg["port"] = int(env_port)
    return cfg


def detect_userdata():
    """在常见位置找 QMT 的 userdata_mini 目录，找不到返回空串。"""
    patterns = [
        r"C:\*\userdata_mini",
        r"C:\*\*\userdata_mini",
        r"D:\*\userdata_mini",
        r"D:\*\*\userdata_mini",
        r"C:\*\*\*\userdata_mini",
        r"D:\*\*\*\userdata_mini",
    ]
    for pattern in patterns:
        for path in glob.glob(pattern):
            if os.path.isdir(path):
                return path
    return ""


def run_setup():
    cfg = load_config()
    print("=" * 56)
    print(" MiniQMT 桥接服务配置")
    print("=" * 56)

    account = input(f"资金账号 [{cfg['account_id']}]: ").strip() or cfg["account_id"]

    guess = cfg["userdata_mini"] or detect_userdata()
    if guess:
        print(f"已自动找到 userdata_mini: {guess}")
    userdata = input(f"userdata_mini 目录 [{guess}]: ").strip() or guess

    port_text = input(f"监听端口 [{cfg['port']}]: ").strip()
    cfg.update({
        "account_id": account,
        "userdata_mini": userdata.replace('"', ""),
        "port": int(port_text) if port_text.isdigit() else cfg["port"],
    })

    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    print(f"\n[√] 已写入 {CONFIG_FILE}")
    print("    下一步：启动服务，并在 NAS 端「环境配置 → MiniQMT」填写本机 IP 与端口\n")


CONFIG = load_config()
ACCOUNT_ID = CONFIG["account_id"]
USERDATA_MINI = CONFIG["userdata_mini"]
PORT = int(CONFIG["port"])

try:
    from xtquant import xtconstant
    from xtquant.xttrader import XtQuantTrader
    from xtquant.xttype import StockAccount

    XTQUANT_AVAILABLE = True
except Exception as exc:  # 未装 xtquant 时仍可启动，便于先验证网络
    XTQUANT_AVAILABLE = False
    XTQUANT_IMPORT_ERROR = str(exc)

_lock = threading.Lock()
_trader = None
_account = None


def get_trader():
    """惰性初始化 xtquant 交易对象（首次调用时连接 QMT）。"""
    global _trader, _account
    if not XTQUANT_AVAILABLE:
        raise RuntimeError(f"xtquant 未安装或导入失败: {XTQUANT_IMPORT_ERROR}")
    if not USERDATA_MINI or not os.path.isdir(USERDATA_MINI):
        raise RuntimeError(f"userdata_mini 目录不存在：{USERDATA_MINI}，请运行 --setup 重新配置")
    if _trader is not None:
        return _trader

    trader = XtQuantTrader(USERDATA_MINI, int(datetime.now().timestamp()) % 100000)
    trader.start()
    connect_result = trader.connect()
    if connect_result != 0:
        raise RuntimeError(f"连接 QMT 失败（返回 {connect_result}），请确认 QMT 已登录且为极简模式")

    account = StockAccount(ACCOUNT_ID, "STOCK")
    trader.subscribe(account)
    _trader, _account = trader, account
    return trader


def _account_obj():
    get_trader()
    return _account


def handle_health(_payload):
    return {
        "ok": True,
        "account_id": ACCOUNT_ID,
        "xtquant": XTQUANT_AVAILABLE,
        "userdata_mini": USERDATA_MINI,
        "time": datetime.now().isoformat(timespec="seconds"),
    }


def handle_account(_payload):
    trader = get_trader()
    asset = trader.query_stock_asset(_account_obj())
    return {
        "ok": True,
        "account_id": ACCOUNT_ID,
        "total_assets": float(getattr(asset, "total_asset", 0) or 0),
        "available_cash": float(getattr(asset, "cash", 0) or 0),
        "market_value": float(getattr(asset, "market_value", 0) or 0),
        "frozen_cash": float(getattr(asset, "frozen_cash", 0) or 0),
    }


def handle_positions(_payload):
    trader = get_trader()
    rows = []
    for pos in trader.query_stock_positions(_account_obj()) or []:
        rows.append({
            "symbol": getattr(pos, "stock_code", ""),
            "quantity": int(getattr(pos, "volume", 0) or 0),
            "available": int(getattr(pos, "can_use_volume", 0) or 0),
            "cost_price": float(getattr(pos, "open_price", 0) or 0),
            "market_value": float(getattr(pos, "market_value", 0) or 0),
        })
    return {"ok": True, "positions": rows}


def handle_orders(_payload):
    trader = get_trader()
    rows = []
    for order in trader.query_stock_orders(_account_obj()) or []:
        rows.append({
            "order_id": str(getattr(order, "order_id", "")),
            "symbol": getattr(order, "stock_code", ""),
            "quantity": int(getattr(order, "order_volume", 0) or 0),
            "price": float(getattr(order, "price", 0) or 0),
            "status": str(getattr(order, "order_status", "")),
        })
    return {"ok": True, "orders": rows}


def handle_order(payload):
    trader = get_trader()
    action = str(payload.get("action", "buy")).lower()
    side = xtconstant.STOCK_BUY if action == "buy" else xtconstant.STOCK_SELL
    price = float(payload.get("price") or 0)

    with _lock:
        order_id = trader.order_stock(
            _account_obj(),
            payload["symbol"],
            side,
            int(payload["quantity"]),
            xtconstant.FIX_PRICE,
            price,
        )
    if order_id is None or int(order_id) <= 0:
        return {"ok": False, "message": f"下单被拒绝（order_id={order_id}）"}
    return {"ok": True, "order_id": str(order_id)}


def handle_cancel(payload):
    trader = get_trader()
    result = trader.cancel_order(_account_obj(), int(payload["order_id"]))
    return {"ok": result == 0, "message": "撤单成功" if result == 0 else f"撤单失败（返回 {result}）"}


ROUTES = {
    ("GET", "/health"): handle_health,
    ("GET", "/account"): handle_account,
    ("GET", "/positions"): handle_positions,
    ("GET", "/orders"): handle_orders,
    ("POST", "/order"): handle_order,
    ("POST", "/cancel"): handle_cancel,
}


class Handler(BaseHTTPRequestHandler):
    def _reply(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        handler = ROUTES.get(("GET", path))
        if not handler:
            return self._reply(404, {"ok": False, "message": f"未知接口 {path}"})
        try:
            self._reply(200, handler(None))
        except Exception as exc:
            self._reply(500, {"ok": False, "message": str(exc)})

    def do_POST(self):
        path = self.path.split("?")[0]
        handler = ROUTES.get(("POST", path))
        if not handler:
            return self._reply(404, {"ok": False, "message": f"未知接口 {path}"})
        length = int(self.headers.get("Content-Length") or 0)
        try:
            payload = json.loads(self.rfile.read(length) or b"{}")
            self._reply(200, handler(payload))
        except Exception as exc:
            self._reply(500, {"ok": False, "message": str(exc)})

    def log_message(self, fmt, *args):
        print(f"[{datetime.now():%H:%M:%S}] {fmt % args}")


if __name__ == "__main__":
    if "--setup" in sys.argv:
        run_setup()
        sys.exit(0)

    print(f"MiniQMT 桥接服务启动: http://0.0.0.0:{PORT}")
    print(f"xtquant 可用: {XTQUANT_AVAILABLE}  account={ACCOUNT_ID or '(未配置)'}")
    print(f"userdata_mini: {USERDATA_MINI or '(未配置)'}")
    print("提示：先运行 --setup 完成配置；用浏览器访问 /health 自检")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
