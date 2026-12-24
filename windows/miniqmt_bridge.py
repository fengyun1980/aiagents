#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MiniQMT 桥接服务（Windows 侧）。

把 xtquant 的本地接口暴露成 HTTP/JSON，供飞牛 NAS 上的分析系统调用。
只依赖 Python 标准库；xtquant 由 QMT 客户端自带
（<QMT目录>\\bin.x64\\Lib\\site-packages\\xtquant）。

安全提示：本服务无鉴权，仅限内网或虚拟专网使用，切勿映射到公网。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

VERSION = "1.0.0"

# QMT 常见安装位置，--qmt-dir 未指定时按顺序探测
QMT_DEFAULT_DIRS = [
    r"D:\Program Files\QMT",
    r"D:\Program Files (x86)\QMT",
    r"C:\Program Files\QMT",
    r"C:\QMT",
    r"D:\QMT",
    r"E:\QMT",
]

_xt = {}
_xt_ok = False
_xt_checked_at = 0.0
_trader = None
_account = None
_account_id = ""
_userdata = ""
_qmt_dir = ""
_lock = threading.Lock()
_last_error = ""

# 委托状态码 → 中文（xtconstant 中的取值）
ORDER_STATUS = {
    48: "未报", 49: "待报", 50: "已报", 51: "已报待撤", 52: "部成待撤",
    53: "部撤", 54: "已撤", 55: "部成", 56: "已成", 57: "废单", 255: "未知",
}


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def detect_qmt_dir():
    """优先命令行，其次环境变量，最后扫常见安装目录。"""
    if _qmt_dir and os.path.isdir(_qmt_dir):
        return _qmt_dir
    env = os.environ.get("QMT_DIR", "")
    if env and os.path.isdir(env):
        return env
    for path in QMT_DEFAULT_DIRS:
        if os.path.isdir(path):
            return path
    return _qmt_dir or ""


def detect_userdata(qmt_dir):
    """userdata_mini 是 QMT 的本地数据目录，xtquant 首次连接会写会话文件。"""
    cands = []
    if qmt_dir:
        cands += [os.path.join(qmt_dir, "userdata_mini"), os.path.join(qmt_dir, "userdata")]
    cands += [r"D:\Program Files\QMT\userdata_mini"]
    for path in cands:
        if os.path.isdir(path):
            return path
    return cands[0] if cands else ""


def ensure_xtquant():
    """导入 xtquant；QMT 自带的包不在 sys.path 里，需要手动加。"""
    global _xt_checked_at, _xt_ok
    if _xt:
        return True
    # 30 秒内不重复尝试，避免每次请求都刷日志
    if _xt_checked_at and time.time() - _xt_checked_at < 30:
        return False
    _xt_checked_at = time.time()

    qmt = detect_qmt_dir()
    candidates = []
    if qmt:
        candidates += [
            os.path.join(qmt, "bin.x64", "Lib", "site-packages"),
            os.path.join(qmt, "bin.x64", "Lib"),
            os.path.join(qmt, "Lib", "site-packages"),
        ]
    candidates.append(r"D:\Program Files\QMT\bin.x64\Lib\site-packages")

    for path in candidates:
        if os.path.isdir(path) and path not in sys.path:
            sys.path.append(path)

    try:
        from xtquant import xtconstant
        from xtquant.xttrader import XtQuantTrader, XtQuantTraderCallback
        from xtquant.xttype import StockAccount
    except Exception as exc:  # noqa: BLE001
        _xt["error"] = f"xtquant 导入失败: {exc}"
        log(_xt["error"])
        return False

    _xt.update({
        "xtconstant": xtconstant,
        "XtQuantTrader": XtQuantTrader,
        "Callback": XtQuantTraderCallback,
        "StockAccount": StockAccount,
    })
    _xt_ok = True
    log(f"xtquant 已加载：{xtconstant.__file__}")
    return True


def normalize_symbol(symbol):
    """把 600000 / 600000.SH / sh600000 统一成 xtquant 要求的 600000.SH。"""
    code = str(symbol or "").strip().upper()
    if "." in code:
        return code
    for prefix in ("SH", "SZ", "BJ"):
        if code.startswith(prefix):
            code = code[len(prefix):]
            market = prefix
            return f"{code}.{market}"
    if code.startswith(("60", "68", "51", "58", "11")):
        return f"{code}.SH"
    if code.startswith(("00", "30", "12", "15", "16")):
        return f"{code}.SZ"
    if code.startswith(("43", "83", "87", "92")):
        return f"{code}.BJ"
    return f"{code}.SH"


def _make_callback():
    """xtquant 回调本体只做日志，行情推送不需要，保持最小实现。"""

    class _Callback(_xt["Callback"]):
        def on_disconnected(self):
            log("与 QMT 的连接已断开")

        def on_order_error(self, order_error):
            log(f"委托报错：{order_error.order_id} {order_error.error_msg}")

        def on_cancel_error(self, cancel_error):
            log(f"撤单报错：{cancel_error.order_id} {cancel_error.error_msg}")

        def on_order_stock_async_response(self, response):
            log(f"异步委托响应：{response.order_id} {response.error_msg}")

    return _Callback()


def connect():
    """连接 QMT 并订阅资金账号；已连接则直接返回。"""
    global _trader, _account, _last_error
    if _trader is not None and _account is not None:
        return True, "已连接"

    if not ensure_xtquant():
        _last_error = _xt.get("error", "xtquant 未安装或导入失败")
        return False, _last_error

    userdata = detect_userdata(detect_qmt_dir())
    if not userdata or not os.path.isdir(userdata):
        _last_error = f"未找到 userdata_mini 目录（当前：{userdata or '未指定'}）"
        return False, _last_error
    if not _account_id:
        _last_error = "未指定资金账号（启动参数 --account）"
        return False, _last_error

    try:
        trader = _xt["XtQuantTrader"](userdata, int(time.time()))
        trader.register_callback(_make_callback())
        trader.start()
        result = trader.connect()
        if result != 0:
            _last_error = f"连接 QMT 失败（返回 {result}），请确认 QMT 已登录并处于极简模式"
            return False, _last_error
        account = _xt["StockAccount"](_account_id)
        sub = trader.subscribe(account)
        if sub != 0:
            _last_error = f"订阅资金账号失败（返回 {sub}），请检查账号 {_account_id} 是否正确"
            return False, _last_error
        _trader, _account = trader, account
        _last_error = ""
        log(f"已连接 QMT：{userdata}，账户 {_account_id}")
        return True, "已连接"
    except Exception as exc:  # noqa: BLE001
        _last_error = f"连接 QMT 异常: {exc}"
        log(_last_error)
        return False, _last_error


def http_error(message, status=503):
    return status, {"ok": False, "error": message}


def api_health():
    ok, msg = connect()
    return 200, {
        "ok": ok,
        "version": VERSION,
        "xtquant": _xt_ok,
        "account": _account_id,
        "userdata_mini": detect_userdata(detect_qmt_dir()),
        "qmt_dir": detect_qmt_dir(),
        "message": msg if not ok else "已连接 QMT",
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def api_account():
    ok, msg = connect()
    if not ok:
        return http_error(msg)
    with _lock:
        asset = _trader.query_stock_asset(_account)
    if asset is None:
        return http_error("查询资产失败：QMT 未返回数据")
    return 200, {
        "ok": True,
        "account_id": _account_id,
        "total_asset": round(float(getattr(asset, "total_asset", 0) or 0), 2),
        "cash": round(float(getattr(asset, "cash", 0) or 0), 2),
        "market_value": round(float(getattr(asset, "market_value", 0) or 0), 2),
        "frozen_cash": round(float(getattr(asset, "frozen_cash", 0) or 0), 2),
    }


def api_positions():
    ok, msg = connect()
    if not ok:
        return http_error(msg)
    with _lock:
        rows = _trader.query_stock_positions(_account) or []
    data = []
    for row in rows:
        data.append({
            "symbol": getattr(row, "stock_code", ""),
            "volume": int(getattr(row, "volume", 0) or 0),
            "can_use_volume": int(getattr(row, "can_use_volume", 0) or 0),
            "open_price": round(float(getattr(row, "open_price", 0) or 0), 3),
            "market_value": round(float(getattr(row, "market_value", 0) or 0), 2),
        })
    return 200, {"ok": True, "count": len(data), "positions": data}


def api_orders():
    ok, msg = connect()
    if not ok:
        return http_error(msg)
    with _lock:
        rows = _trader.query_stock_orders(_account) or []
    data = []
    for row in rows:
        status = int(getattr(row, "order_status", 0) or 0)
        data.append({
            "order_id": getattr(row, "order_id", 0),
            "symbol": getattr(row, "stock_code", ""),
            "side": "买入" if getattr(row, "order_type", 0) == 23 else "卖出",
            "volume": int(getattr(row, "order_volume", 0) or 0),
            "traded_volume": int(getattr(row, "traded_volume", 0) or 0),
            "price": round(float(getattr(row, "price", 0) or 0), 3),
            "status": ORDER_STATUS.get(status, str(status)),
            "remark": getattr(row, "order_remark", ""),
        })
    return 200, {"ok": True, "count": len(data), "orders": data}


def api_order(payload):
    ok, msg = connect()
    if not ok:
        return http_error(msg)

    symbol = normalize_symbol(payload.get("symbol"))
    action = str(payload.get("action", "buy")).lower()
    try:
        quantity = int(payload.get("quantity") or 0)
    except (TypeError, ValueError):
        return http_error("quantity 必须是整数", 400)
    if quantity <= 0:
        return http_error("quantity 必须大于 0", 400)

    xtconstant = _xt["xtconstant"]
    if action in ("buy", "b", "买入"):
        order_type = xtconstant.STOCK_BUY
    elif action in ("sell", "s", "卖出"):
        order_type = xtconstant.STOCK_SELL
    else:
        return http_error(f"未知的交易方向：{action}", 400)

    price_type = str(payload.get("price_type", "limit")).lower()
    price = payload.get("price")
    if price_type in ("market", "市价"):
        xt_price_type = xtconstant.LATEST_PRICE
        price = 0.0
    else:
        xt_price_type = xtconstant.FIX_PRICE
        if price in (None, "", 0):
            return http_error("限价单必须指定价格", 400)
        price = float(price)

    with _lock:
        order_id = _trader.order_stock(
            _account, symbol, order_type, quantity, xt_price_type, price,
            "agentsstock", str(payload.get("remark", "")),
        )
    if order_id is None or int(order_id) < 0:
        return http_error(f"下单被拒绝（order_id={order_id}）：资金不足、非交易时段或价格越界")
    log(f"下单成功：{symbol} {action} {quantity} @ {price} -> {order_id}")
    return 200, {"ok": True, "order_id": int(order_id), "symbol": symbol,
                 "action": action, "quantity": quantity, "price": price}


def api_cancel(payload):
    ok, msg = connect()
    if not ok:
        return http_error(msg)
    try:
        order_id = int(payload.get("order_id"))
    except (TypeError, ValueError):
        return http_error("order_id 必须是整数", 400)
    with _lock:
        result = _trader.cancel_order_stock(_account, order_id)
    if result is None or int(result) < 0:
        return http_error(f"撤单失败（返回 {result}），委托可能已成交或已撤销")
    return 200, {"ok": True, "order_id": order_id}


ROUTES = {
    "/health": api_health,
    "/account": api_account,
    "/positions": api_positions,
    "/orders": api_orders,
}
POST_ROUTES = {"/order": api_order, "/cancel": api_cancel}


class Handler(BaseHTTPRequestHandler):
    server_version = f"MiniQMTBridge/{VERSION}"

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def _path(self):
        return urlparse(self.path).path.rstrip("/") or "/"

    def do_OPTIONS(self):  # noqa: N802
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):  # noqa: N802
        fn = ROUTES.get(self._path())
        if not fn:
            return self._send(404, {"ok": False, "error": "接口不存在"})
        try:
            status, payload = fn()
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        self._send(status, payload)

    def do_POST(self):  # noqa: N802
        fn = POST_ROUTES.get(self._path())
        if not fn:
            return self._send(404, {"ok": False, "error": "接口不存在"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
            status, body = fn(payload)
        except json.JSONDecodeError:
            return self._send(400, {"ok": False, "error": "请求体不是合法 JSON"})
        except Exception as exc:  # noqa: BLE001
            return self._send(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        self._send(status, body)

    def log_message(self, fmt, *args):
        log(f"{self.address_string()} {fmt % args}")


def main():
    global _account_id, _userdata, _qmt_dir
    parser = argparse.ArgumentParser(description="MiniQMT HTTP 桥接服务")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址，默认 0.0.0.0")
    parser.add_argument("--port", type=int, default=58610)
    parser.add_argument("--account", default="", help="资金账号")
    parser.add_argument("--userdata", default="", help="userdata_mini 目录")
    parser.add_argument("--qmt-dir", default="", help="QMT 安装目录")
    parser.add_argument("--setup", action="store_true", help="仅打印探测结果")
    args = parser.parse_args()

    _account_id = args.account or os.environ.get("MINIQMT_ACCOUNT_ID", "")
    _qmt_dir = args.qmt_dir or ""
    _userdata = args.userdata or detect_userdata(detect_qmt_dir())

    log(f"QMT 目录：{detect_qmt_dir() or '未找到'}")
    log(f"userdata：{_userdata or '未找到'}")
    log(f"资金账号：{_account_id or '未指定'}")

    if args.setup:
        ok, msg = connect()
        print(json.dumps({"ok": ok, "message": msg, "xtquant": _xt_ok}, ensure_ascii=False))
        return 0 if ok else 2

    # 先尝试连一次，失败也照常启动，便于从 NAS 侧看到具体原因
    ok, msg = connect()
    if not ok:
        log(f"暂未连上 QMT：{msg}（服务仍会启动）")

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    log(f"监听 http://{args.host}:{args.port}")
    print(f"自检：浏览器打开 http://127.0.0.1:{args.port}/health", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("收到中断，退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
