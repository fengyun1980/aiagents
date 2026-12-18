#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MiniQMT 桥接服务（运行在 Windows，供飞牛 NAS 上的股票应用调用）。

为什么需要它：xtquant 只有 Windows 版，且必须和本机 QMT 交易终端（极简模式）
通信；NAS 是 Linux，装不了 QMT。所以这里在 Windows 上起一个很小的 HTTP 服务，
把「查资产 / 查持仓 / 查委托 / 下单 / 撤单」暴露成 JSON 接口，NAS 端通过
http://Windows_IP:58610 调用。

只用 Python 标准库 + xtquant，无需 Flask：
    python miniqmt_bridge.py --setup      # 首次配置（自动探测 QMT 目录）
    python miniqmt_bridge.py              # 启动服务
    python miniqmt_bridge.py --port 58610 --account 你的资金账号

安全提示：接口没有鉴权，只能跑在可信内网，绝对不要映射到公网。
"""
import argparse
import glob
import json
import os
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

VERSION = "1.0.0"
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_FILE = os.path.join(BASE_DIR, "bridge_config.json")

CONFIG = {
    "account_id": "",
    "userdata_mini": "",
    "port": 58610,
    "price_type": "limit",   # limit=限价（推荐） / market=最新价
}

_xt = {}
_xt_checked_at = 0.0
_trader = None
_account = None
_lock = threading.Lock()


def log(msg):
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(os.path.join(BASE_DIR, "bridge.log"), "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


# ---------------- 配置 ----------------

def load_config():
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as fh:
                CONFIG.update(json.load(fh))
        except (OSError, ValueError) as exc:
            log(f"配置文件读取失败，使用默认值: {exc}")
    CONFIG["account_id"] = os.environ.get("XT_ACCOUNT", CONFIG["account_id"])
    CONFIG["userdata_mini"] = os.environ.get("XT_USERDATA", CONFIG["userdata_mini"])
    if os.environ.get("XT_PORT"):
        CONFIG["port"] = int(os.environ["XT_PORT"])


def save_config():
    with open(CONFIG_FILE, "w", encoding="utf-8") as fh:
        json.dump(CONFIG, fh, ensure_ascii=False, indent=2)
    log(f"配置已保存: {CONFIG_FILE}")


def detect_userdata():
    """在常见盘符里找 QMT 的 userdata_mini 目录。"""
    names = ("userdata_mini", "userdata")
    hints = ("qmt", "国金", "国泰", "中信", "华泰", "招商", "广发", "东方", "银河", "xtquant")
    found = []
    for drive in ("C:\\", "D:\\", "E:\\", "F:\\"):
        if not os.path.isdir(drive):
            continue
        for name in names:
            pattern = os.path.join(drive, "*", name)
            found.extend(glob.glob(pattern))
            pattern = os.path.join(drive, "*", "*", name)
            found.extend(glob.glob(pattern))
    # 优先挑路径里带券商/QMT 关键字的
    found.sort(key=lambda p: (not any(h in p.lower() for h in hints), len(p)))
    return found


def setup_wizard():
    print("=== MiniQMT 桥接配置 ===")
    candidates = detect_userdata()
    if candidates:
        print("自动探测到以下 QMT 数据目录：")
        for i, path in enumerate(candidates[:6], 1):
            print(f"  {i}. {path}")
    default_userdata = candidates[0] if candidates else ""

    account = input(f"资金账号 [{CONFIG['account_id']}]: ").strip() or CONFIG["account_id"]
    if not account.isdigit():
        print("提示：资金账号一般是纯数字，例如 12345678")

    prompt = f"userdata_mini 目录 [{default_userdata or '例如 D:\\国金QMT\\userdata_mini'}]: "
    userdata = input(prompt).strip().strip('"') or default_userdata
    if userdata and not os.path.isdir(userdata):
        print("警告：该目录不存在，请确认 QMT 已安装且路径正确")

    port = input(f"监听端口 [{CONFIG['port']}]: ").strip() or str(CONFIG["port"])
    CONFIG.update({
        "account_id": account,
        "userdata_mini": userdata,
        "port": int(port),
    })
    save_config()
    print("配置完成。启动命令：python miniqmt_bridge.py")


# ---------------- xtquant 连接 ----------------

def ensure_xtquant():
    """导入 xtquant；QMT 自带的话把它的 site-packages 加进搜索路径。"""
    global _xt_checked_at
    if _xt:
        return True
    # 30 秒内不再重复尝试，避免每次请求都刷日志
    if _xt_checked_at and time.time() - _xt_checked_at < 30:
        return False
    _xt_checked_at = time.time()
    candidates = []
    userdata = CONFIG.get("userdata_mini", "")
    if userdata:
        root = os.path.dirname(userdata)
        candidates += [
            os.path.join(root, "bin.x64", "Lib", "site-packages"),
            os.path.join(root, "bin.x64", "Lib"),
        ]
    for path in candidates:
        if path and os.path.isdir(path) and path not in sys.path:
            sys.path.append(path)
    try:
        from xtquant import xtconstant
        from xtquant.xttrader import XtQuantTrader
        from xtquant.xttype import StockAccount

        _xt.update(constant=xtconstant, trader_cls=XtQuantTrader, account_cls=StockAccount)
        return True
    except Exception as exc:
        log(f"xtquant 未安装或导入失败: {exc}")
        return False


def connect_trader():
    """建立与 QMT 终端的连接（QMT 必须已启动并登录「极简模式」）。"""
    global _trader, _account
    if _trader is not None:
        return True, "已连接"
    if not ensure_xtquant():
        return False, "xtquant 未安装或导入失败（QMT 安装目录下 bin.x64/Lib/site-packages 里应有 xtquant）"
    userdata = CONFIG.get("userdata_mini", "")
    if not userdata or not os.path.isdir(userdata):
        return False, f"userdata_mini 目录无效: {userdata!r}，请重新运行 --setup"

    for attempt in range(2):
        session_id = int(time.time() * 1000) % 100000000 + attempt
        trader = _xt["trader_cls"](userdata, session_id)
        try:
            trader.start()
        except Exception as exc:
            return False, f"启动交易线程失败: {exc}"
        code = trader.connect()
        if code != 0:
            log(f"连接 QMT 失败（返回 {code}），重试…")
            time.sleep(1)
            continue
        account = _xt["account_cls"](CONFIG["account_id"], "STOCK")
        trader.subscribe(account)
        _trader, _account = trader, account
        log(f"已连接 QMT，账户 {CONFIG['account_id']}")
        return True, "已连接"
    return False, "连接 QMT 失败（返回非 0）：请确认 QMT 已登录、且为「极简模式」"


def _query_asset():
    return _trader.query_stock_asset(_account)


def _query_positions():
    return _trader.query_stock_positions(_account) or []


def _query_orders():
    return _trader.query_stock_orders(_account) or []


# ---------------- 业务处理 ----------------

def handle_health():
    ok, msg = connect_trader()
    return {
        "ok": ok,
        "version": VERSION,
        "xtquant": bool(_xt),
        "account": CONFIG.get("account_id", ""),
        "userdata_mini": CONFIG.get("userdata_mini", ""),
        "message": msg,
        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def handle_account():
    asset = _query_asset()
    if asset is None:
        return {"ok": False, "error": "查询资产失败（QMT 可能未登录）"}
    return {
        "ok": True,
        "account_id": CONFIG.get("account_id", ""),
        "total_assets": float(getattr(asset, "total_asset", 0) or 0),
        "available_cash": float(getattr(asset, "cash", 0) or 0),
        "market_value": float(getattr(asset, "market_value", 0) or 0),
        "frozen_cash": float(getattr(asset, "frozen_cash", 0) or 0),
    }


def handle_positions():
    rows = []
    for p in _query_positions():
        rows.append({
            "symbol": getattr(p, "stock_code", ""),
            "quantity": int(getattr(p, "volume", 0) or 0),
            "available": int(getattr(p, "can_use_volume", 0) or 0),
            "cost_price": float(getattr(p, "open_price", 0) or 0),
            "market_value": float(getattr(p, "market_value", 0) or 0),
        })
    return {"ok": True, "items": rows, "count": len(rows)}


def handle_orders():
    rows = []
    for o in _query_orders():
        rows.append({
            "order_id": str(getattr(o, "order_id", "")),
            "symbol": getattr(o, "stock_code", ""),
            "quantity": int(getattr(o, "order_volume", 0) or 0),
            "traded": int(getattr(o, "traded_volume", 0) or 0),
            "price": float(getattr(o, "price", 0) or 0),
            "status": int(getattr(o, "order_status", 0) or 0),
            "action": "buy" if int(getattr(o, "order_type", 0) or 0) in (23, 0) else "sell",
            "time": str(getattr(o, "order_time", "")),
        })
    return {"ok": True, "items": rows, "count": len(rows)}


def handle_order(payload):
    symbol = str(payload.get("symbol", "")).strip()
    action = str(payload.get("action", "buy")).lower()
    quantity = int(payload.get("quantity", 0) or 0)
    price = float(payload.get("price", 0) or 0)
    price_type = str(payload.get("price_type", CONFIG.get("price_type", "limit"))).lower()

    if not symbol or quantity <= 0:
        return {"ok": False, "error": "symbol/quantity 参数无效"}
    if quantity % 100 != 0:
        return {"ok": False, "error": "A 股买入数量必须是 100 的整数倍"}
    if price_type == "limit" and price <= 0:
        return {"ok": False, "error": "限价单必须给出 price"}

    const = _xt["constant"]
    side = const.STOCK_BUY if action == "buy" else const.STOCK_SELL
    xt_price_type = const.FIX_PRICE if price_type == "limit" else const.LATEST_PRICE
    order_id = _trader.order_stock(_account, symbol, side, quantity, xt_price_type, price, "agentsstock", "")
    if order_id is None or int(order_id) <= 0:
        return {"ok": False, "error": f"下单被拒绝（order_id={order_id}），检查资金、交易时段或价格"}
    log(f"下单成功 {action} {symbol} {quantity}@{price} order_id={order_id}")
    return {"ok": True, "order_id": str(order_id), "message": f"委托已提交，订单号 {order_id}"}


def handle_cancel(payload):
    order_id = int(payload.get("order_id", 0) or 0)
    if order_id <= 0:
        return {"ok": False, "error": "order_id 无效"}
    code = _trader.cancel_order_stock(_account, order_id)
    ok = code == 0
    return {"ok": ok, "message": "撤单成功" if ok else f"撤单失败（返回 {code}）"}


ROUTES = {
    "/health": ("GET", lambda: handle_health()),
    "/account": ("GET", handle_account),
    "/positions": ("GET", handle_positions),
    "/orders": ("GET", handle_orders),
}


class Handler(BaseHTTPRequestHandler):
    server_version = f"MiniQMTBridge/{VERSION}"

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path not in ROUTES:
            self._send(404, {"ok": False, "error": "接口不存在"})
            return
        if not _lock.acquire(timeout=10):
            self._send(503, {"ok": False, "error": "交易接口忙，请稍后重试"})
            return
        try:
            ok, msg = connect_trader()
            if not ok and path != "/health":
                self._send(503, {"ok": False, "error": msg})
                return
            self._send(200, ROUTES[path][1]())
        except Exception as exc:
            self._send(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            _lock.release()

    def do_POST(self):
        path = urlparse(self.path).path.rstrip("/")
        if path not in ("/order", "/cancel"):
            self._send(404, {"ok": False, "error": "接口不存在"})
            return
        length = int(self.headers.get("Content-Length", 0) or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8"))
        except ValueError:
            self._send(400, {"ok": False, "error": "请求体不是合法 JSON"})
            return
        if not _lock.acquire(timeout=10):
            self._send(503, {"ok": False, "error": "交易接口忙，请稍后重试"})
            return
        try:
            ok, msg = connect_trader()
            if not ok:
                self._send(503, {"ok": False, "error": msg})
                return
            result = handle_order(payload) if path == "/order" else handle_cancel(payload)
            self._send(200 if result.get("ok") else 400, result)
        except Exception as exc:
            self._send(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        finally:
            _lock.release()

    def log_message(self, fmt, *args):
        log(f"{self.address_string()} {fmt % args}")


def main():
    parser = argparse.ArgumentParser(description="MiniQMT 桥接服务")
    parser.add_argument("--setup", action="store_true", help="交互式配置")
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--account", default=None)
    parser.add_argument("--userdata", default=None)
    args = parser.parse_args()

    load_config()
    if args.setup:
        setup_wizard()
        return
    if args.port:
        CONFIG["port"] = args.port
    if args.account:
        CONFIG["account_id"] = args.account
    if args.userdata:
        CONFIG["userdata_mini"] = args.userdata

    if not CONFIG["account_id"]:
        print("尚未配置资金账号，先执行：python miniqmt_bridge.py --setup")
        sys.exit(1)

    ok, msg = connect_trader()
    if ok:
        log(f"QMT 已连接，账户 {CONFIG['account_id']}")
    else:
        log(f"暂未连上 QMT：{msg}（服务仍会启动，NAS 端可看到具体原因）")

    server = ThreadingHTTPServer(("0.0.0.0", CONFIG["port"]), Handler)
    log(f"监听 http://0.0.0.0:{CONFIG['port']}，账户 {CONFIG['account_id']}")
    print(f"自检：浏览器打开 http://127.0.0.1:{CONFIG['port']}/health")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("已停止")


if __name__ == "__main__":
    main()
