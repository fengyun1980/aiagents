#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MiniQMT 桥接服务（在 Windows 上运行）

用途：飞牛上的股票分析应用运行在 Linux，无法加载 xtquant；本脚本跑在装了 QMT
的 Windows 机器上，把 xtquant 的「账户 / 持仓 / 委托」封装成 HTTP 接口，
由 NAS 端的 miniqmt_interface.py 调用。

依赖：Windows + QMT（券商版，已开通 miniQMT 权限）+ Python 3.9+
      pip install xtquant  （或使用 QMT 安装目录自带的 xtquant）

用法：
    1. 修改下面的 ACCOUNT_ID、USERDATA_MINI（QMT「极简模式」的 userdata_mini 目录）；
    2. python miniqmt_bridge.py
    3. 浏览器打开 http://127.0.0.1:58610/health 自检；
    4. NAS 端「环境配置 → MiniQMT」填写本机 IP 与端口 58610。

安全提示：接口无鉴权，请只在可信内网运行，勿暴露到公网。
"""

import json
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ======== 需要按实际情况修改 ========
ACCOUNT_ID = "你的资金账号"
USERDATA_MINI = r"C:\国金QMT交易端\userdata_mini"
PORT = 58610
# ===================================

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
    price_type = xtconstant.FIX_PRICE
    price = float(payload.get("price") or 0)

    with _lock:
        order_id = trader.order_stock(
            _account_obj(),
            payload["symbol"],
            side,
            int(payload["quantity"]),
            price_type,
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
    print(f"MiniQMT 桥接服务启动: http://0.0.0.0:{PORT}")
    print(f"xtquant 可用: {XTQUANT_AVAILABLE}  account={ACCOUNT_ID}")
    print(f"userdata_mini: {USERDATA_MINI}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
