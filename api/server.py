#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""手机 App / 外部客户端的只读数据接口（零第三方依赖，仅用标准库）。

设计原则：
- 不引入 fastapi/flask，NAS 上现有 Python 直接能跑，免装包；
- 只读：所有查询都走 sqlite 只读连接，不会和 Streamlit 主程序抢写锁；
- 鉴权：Bearer Token，首次启动自动生成并写入数据目录 api_token.txt；
- 数据库路径与 Web 端一致（应用数据目录），由 AGENTSSTOCK_DATA_DIR 指定。

启动：python3 api/server.py --port 8504 --data-dir /vol1/@appdata/agentsstock
"""
import argparse
import json
import os
import re
import secrets
import sqlite3
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

API_VERSION = "1.0.0"

# 数据目录：优先命令行 > 环境变量 > 当前工作目录（fnOS 下 cmd/main 会 cd 到应用数据目录）
DATA_DIR = "."
TOKEN_FILE = "api_token.txt"
TOKEN = ""

DB_FILES = {
    "monitor": "stock_monitor.db",
    "low_price_bull": "low_price_bull_monitor.db",
    "portfolio": "portfolio_stocks.db",
    "longhubang": "longhubang.db",
    "smart_monitor": "smart_monitor.db",
}


class DbMissing(Exception):
    """数据库文件不存在：多半是还没在网页端产生过数据。"""


def db_path(name):
    return os.path.join(DATA_DIR, DB_FILES[name])


def query(name, sql, params=()):
    """只读查询，返回 dict 列表；库不存在时抛 DbMissing。"""
    path = db_path(name)
    if not os.path.isfile(path):
        raise DbMissing(DB_FILES[name])
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def load_env_config():
    """从 .env 读取非敏感的配置摘要（只返回是否配置，不返回明文）。"""
    info = {"model": "", "has_ai_key": False, "has_iwencai_cookie": False}
    env_file = os.environ.get("AGENTSSTOCK_ENV") or os.path.join(DATA_DIR, ".env")
    if not os.path.isfile(env_file):
        return info
    values = {}
    with open(env_file, "r", encoding="utf-8", errors="ignore") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            values[key.strip()] = val.strip().strip('"')
    info["model"] = values.get("DEFAULT_MODEL_NAME", "")
    info["has_ai_key"] = any(
        values.get(k) for k in ("DEEPSEEK_API_KEY", "ORCAROUTER_API_KEY", "NVIDIA_API_KEY")
    )
    info["has_iwencai_cookie"] = bool(values.get("IWENCAI_COOKIE"))
    return info


def ensure_token():
    """Token 持久化在数据目录，App 端填一次即可长期使用。"""
    global TOKEN
    env_token = os.environ.get("AGENTSSTOCK_API_TOKEN", "")
    if env_token:
        TOKEN = env_token
        return
    path = os.path.join(DATA_DIR, TOKEN_FILE)
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            TOKEN = fh.read().strip()
    if not TOKEN:
        TOKEN = secrets.token_urlsafe(24)
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(TOKEN)
            os.chmod(path, 0o600)
        except OSError:
            pass


# ---------------- 业务接口 ----------------

def api_health(_q):
    return {
        "ok": True,
        "api_version": API_VERSION,
        "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_dir": os.path.abspath(DATA_DIR),
        "config": load_env_config(),
    }


def api_summary(_q):
    def count(table, where=""):
        try:
            sql = f"select count(*) as c from {table}" + (f" where {where}" if where else "")
            return query(DB[table], sql)[0]["c"]
        except (DbMissing, KeyError, sqlite3.Error):
            return 0

    return {
        "watch_stocks": count("monitored_stocks", "status='holding'"),
        "sell_alerts": count("sell_alerts"),
        "portfolio": count("portfolio_stocks"),
        "smart_tasks": count("monitor_tasks", "enabled=1"),
        "ai_decisions": count("ai_decisions"),
        "longhubang_records": count("longhubang_records"),
    }


# 表 → 数据库名映射，供 count() 使用
DB = {
    "monitored_stocks": "low_price_bull",
    "sell_alerts": "low_price_bull",
    "portfolio_stocks": "portfolio",
    "monitor_tasks": "smart_monitor",
    "ai_decisions": "smart_monitor",
    "longhubang_records": "longhubang",
}


def api_signals(q):
    limit = min(int(q.get("limit", ["20"])[0] or 20), 100)
    alerts = query(
        "low_price_bull",
        "select stock_code, stock_name, alert_type, alert_reason, current_price, "
        "holding_days, alert_time from sell_alerts order by alert_time desc limit ?",
        (limit,),
    )
    return {"items": alerts, "count": len(alerts)}


def api_decisions(q):
    limit = min(int(q.get("limit", ["20"])[0] or 20), 100)
    rows = query(
        "smart_monitor",
        "select stock_code, stock_name, decision_time, trading_session, action, "
        "confidence, reasoning, position_size_pct, stop_loss_pct, take_profit_pct, risk_level "
        "from ai_decisions order by decision_time desc limit ?",
        (limit,),
    )
    return {"items": rows, "count": len(rows)}


def api_portfolio(_q):
    stocks = query(
        "portfolio",
        "select id, code, name, cost_price, quantity, note, created_at "
        "from portfolio_stocks order by id",
    )
    latest = {}
    try:
        for row in query(
            "portfolio",
            "select portfolio_stock_id, analysis_time, rating, confidence, current_price, "
            "target_price, take_profit, stop_loss, summary from portfolio_analysis_history "
            "order by analysis_time desc",
        ):
            latest.setdefault(row["portfolio_stock_id"], row)
    except sqlite3.Error:
        pass
    for s in stocks:
        info = latest.get(s["id"], {})
        s["latest_analysis"] = {
            k: info.get(k) for k in
            ("analysis_time", "rating", "confidence", "current_price",
             "target_price", "take_profit", "stop_loss", "summary")
        } if info else None
    return {"items": stocks, "count": len(stocks)}


def api_longhubang(q):
    limit = min(int(q.get("limit", ["20"])[0] or 20), 100)
    rows = query(
        "longhubang",
        "select date, stock_code, stock_name, youzi_name, list_type, buy_amount, "
        "sell_amount, net_inflow, concepts from longhubang_records "
        "where date = (select max(date) from longhubang_records) "
        "order by net_inflow desc limit ?",
        (limit,),
    )
    latest_date = rows[0]["date"] if rows else ""
    return {"date": latest_date, "items": rows, "count": len(rows)}


def api_watchlist(_q):
    try:
        stocks = query(
            "low_price_bull",
            "select stock_code, stock_name, buy_price, buy_date, holding_days, status "
            "from monitored_stocks order by id desc",
        )
    except DbMissing:
        stocks = []
    try:
        tasks = query(
            "smart_monitor",
            "select id, task_name, stock_code, stock_name, enabled, check_interval, "
            "auto_trade, stop_loss_pct, take_profit_pct from monitor_tasks order by id",
        )
    except DbMissing:
        tasks = []
    return {"low_price_bull": stocks, "smart_monitor": tasks}


ROUTES = [
    (re.compile(r"^/api/health$"), api_health, False),
    (re.compile(r"^/api/summary$"), api_summary, True),
    (re.compile(r"^/api/signals$"), api_signals, True),
    (re.compile(r"^/api/decisions$"), api_decisions, True),
    (re.compile(r"^/api/portfolio$"), api_portfolio, True),
    (re.compile(r"^/api/longhubang$"), api_longhubang, True),
    (re.compile(r"^/api/watchlist$"), api_watchlist, True),
]


def _json_default(value):
    """sqlite 里偶发的 BLOB 列（历史数据把价格存成了二进制）转成可读值。"""
    if isinstance(value, (bytes, bytearray)):
        if len(value) == 8:
            import struct
            return round(struct.unpack("<d", value)[0], 3)
        return value.decode("utf-8", "ignore")
    return str(value)


class Handler(BaseHTTPRequestHandler):
    server_version = f"AgentsStockAPI/{API_VERSION}"

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, default=_json_default).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-API-Token")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self._send(204, {})

    def do_GET(self):
        parsed = urlparse(self.path)
        for pattern, handler, need_token in ROUTES:
            if not pattern.match(parsed.path):
                continue
            if need_token and not self._auth_ok():
                self._send(401, {"error": "未授权：请填写正确的 API Token"})
                return
            try:
                self._send(200, handler(parse_qs(parsed.query)))
            except DbMissing as exc:
                self._send(503, {"error": f"数据库 {exc} 不存在，请先在网页端产生数据"})
            except sqlite3.Error as exc:
                self._send(500, {"error": f"数据库读取失败: {exc}"})
            except Exception as exc:  # 兜底：避免手机端只看到连接中断
                self._send(500, {"error": f"{type(exc).__name__}: {exc}"})
            return
        self._send(404, {"error": "接口不存在", "routes": [r[0].pattern for r in ROUTES]})

    def _auth_ok(self):
        auth = self.headers.get("Authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        token = token or self.headers.get("X-API-Token", "").strip()
        return bool(TOKEN) and secrets.compare_digest(token, TOKEN)

    def log_message(self, fmt, *args):
        # 只打一行，落到 streamlit.log 之外的标准输出
        print(f"[api] {self.address_string()} {fmt % args}")


def main():
    global DATA_DIR
    parser = argparse.ArgumentParser(description="AgentsStock 只读数据接口")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8504)
    parser.add_argument("--data-dir", default=os.environ.get("AGENTSSTOCK_DATA_DIR", "."))
    args = parser.parse_args()

    DATA_DIR = os.path.abspath(args.data_dir)
    ensure_token()

    server = ThreadingHTTPServer((args.host, args.port), Handler)
    print(f"[api] 监听 http://{args.host}:{args.port}  数据目录={DATA_DIR}")
    print(f"[api] Token={TOKEN}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("[api] 已停止")


if __name__ == "__main__":
    main()
