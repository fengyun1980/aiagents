"""
iwencai 浏览器会话模块

使用 Playwright (Chromium) 启动真实浏览器获取 cookies，
解决 pywencai 因 TLS 指纹 / IP 限制被 iwencai 服务器
要求验证码 (CAPTCHA) 的问题。

工作原理：
1. 启动无头 Chrome 浏览器
2. 访问 iwencai.com 获取真实浏览器 cookies
3. 将 cookies 注入 pywencai 的请求头
4. pywencai 使用浏览器级别的会话发送查询

使用方式（在 safe_get 中自动调用）：
    from utils.iwencai_browser import get_browser_cookies
    cookies = get_browser_cookies()
    result = pywencai.get(query=..., cookie=cookies)
"""

import time
import logging

logger = logging.getLogger(__name__)

import os
from pathlib import Path

# 缓存浏览器 cookies（每次有效期为5分钟）
_cookie_cache = None
_cookie_time = 0
_COOKIE_TTL = 300  # 缓存时间（秒）

PROJECT_ROOT = Path(__file__).resolve().parent.parent
COOKIE_FILE = PROJECT_ROOT / ".iwencai_cookie.txt"
PROFILE_DIR = PROJECT_ROOT / ".iwencai_profile"
# 原生应用下代码目录只读、工作目录在数据目录，两处都要找
COOKIE_CANDIDATES = [COOKIE_FILE, Path.cwd() / ".iwencai_cookie.txt"]

# 问财网页当前使用的查询网关（返回 SSE，含 result_page 数据行）
GATEWAY_URL = "https://www.iwencai.com/gateway/aime/stream-query"
# 最近一次网关请求失败原因，供上层拼装用户可读提示
LAST_ERROR = ""


def read_saved_cookie():
    """只读取已保存的 Cookie（环境变量 / 本地文件），不会启动浏览器。"""
    env_cookie = os.getenv("IWENCAI_COOKIE", "").strip()
    if env_cookie:
        return env_cookie
    for path in COOKIE_CANDIDATES:
        try:
            if path.exists():
                saved = path.read_text(encoding="utf-8", errors="ignore").strip()
                if len(saved) > 20:
                    return saved
        except Exception:
            continue
    return ""


def _parse_sse_answer(text: str):
    """从 SSE 文本里抽出 result_page 组件的数据行。"""
    import json

    rows = []
    for line in text.split("\n"):
        line = line.strip()
        if not line.startswith("data:"):
            continue
        try:
            payload = json.loads(line[5:].strip())
        except Exception:
            continue
        if payload.get("answer_path") != "other/openAnswer":
            continue
        components = payload.get("section", {}).get("result_page", {}).get("components", []) or []
        for comp in components:
            rows.extend(comp.get("data", {}).get("datas", []) or [])
    return rows


def query_wencai_http(query: str, perpage: int = 50, timeout: int = 30):
    """直接请求问财查询网关，返回 DataFrame。

    这是原生应用环境下的首选通道：只需 Cookie，不依赖系统 node（pywencai 需要）
    也不需要 Chromium。官方旧接口 get-robot-data 目前对任何请求都 403，
    网页端已改走 gateway/aime/stream-query。
    """
    global LAST_ERROR
    import requests
    import pandas as pd

    LAST_ERROR = ""
    cookie = read_saved_cookie()
    if not cookie:
        LAST_ERROR = "未配置问财 Cookie（问财要求登录后才能查询）"
        print(f"[iwencai] ⚠️ {LAST_ERROR}")
        return None

    body = {
        "question": query,
        "default_fallback": False,
        "input_type": "click",
        "entity_info": {"device_type": "pc", "comefrom": None},
        "source": "ths_iwencai_pc_xuangu",
        "dialog_model": "CUSTOMER_AGENT",
        "version": "3.4.1",
        "agent_tools": [{"tool_id": "FinQuery", "tool_param": {"domain": "stock", "perpage": perpage}}],
        "events": [{"event_type": "user_input", "event_name": "normal_agent", "content": {}}],
        "add_info": {},
        "agent_id": "MaSzyUwyyl",
        "agent_name": "",
    }
    headers = {
        "accept": "text/event-stream",
        "content-type": "application/json",
        "x-source": "ths_iwencai_pc_xuangu",
        "origin": "https://www.iwencai.com",
        "referer": "https://www.iwencai.com/screener/result",
        "user-agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/150.0.0.0 Safari/537.36"
        ),
        "cookie": cookie,
    }

    try:
        resp = requests.post(GATEWAY_URL, json=body, headers=headers, timeout=(10, timeout))
    except Exception as e:
        LAST_ERROR = f"问财网关请求失败（{type(e).__name__}）"
        print(f"[iwencai] ❌ {LAST_ERROR}: {e}")
        return None

    if resp.status_code == 401:
        LAST_ERROR = "问财 Cookie 已失效（网关返回 401 未登录）"
        print(f"[iwencai] ❌ {LAST_ERROR}")
        return None
    if resp.status_code != 200:
        LAST_ERROR = f"问财网关返回 HTTP {resp.status_code}"
        print(f"[iwencai] ❌ {LAST_ERROR}: {resp.text[:200]}")
        return None

    rows = _parse_sse_answer(resp.text)
    if not rows:
        LAST_ERROR = "问财网关未返回股票列表（可能无匹配结果或指标受限）"
        print(f"[iwencai] ⚠️ {LAST_ERROR}")
        return None

    df = pd.DataFrame(rows)
    # 网关的指标列名与 pywencai 不同（如「成交额[20261214]」「归母净利润同比增长率」），
    # 补一份通用别名，避免界面显示 N/A
    if "净利润同比增长率" not in df.columns and "归母净利润同比增长率" in df.columns:
        df["净利润同比增长率"] = df["归母净利润同比增长率"]
    if "成交额" not in df.columns:
        amount_col = next((c for c in df.columns if "成交额" in str(c)), None)
        if amount_col:
            df["成交额"] = df[amount_col]
    print(f"[iwencai] ✅ 网关接口查询成功，共 {len(df)} 条")
    return df


def get_browser_cookies(force_refresh=False):
    """
    获取 iwencai 的有效 cookies。
    
    优先级：
    1. 环境变量 IWENCAI_COOKIE
    2. 本地缓存文件 .iwencai_cookie.txt
    3. 内存缓存（5分钟有效）
    4. Playwright 持久化浏览器会话 (.iwencai_profile)
    """
    global _cookie_cache, _cookie_time

    # 1. 优先读取环境变量
    env_cookie = os.getenv("IWENCAI_COOKIE", "").strip()
    if env_cookie:
        return env_cookie

    # 2. 读取本地 Cookie 保存文件
    if not force_refresh:
        for _cookie_path in COOKIE_CANDIDATES:
            if not _cookie_path.exists():
                continue
            try:
                saved_cookie = _cookie_path.read_text(encoding="utf-8").strip()
                if saved_cookie and len(saved_cookie) > 20:
                    _cookie_cache = saved_cookie
                    _cookie_time = time.time()
                    return saved_cookie
            except Exception:
                continue

    # 3. 如果内存缓存还在有效期内，直接返回
    now = time.time()
    if not force_refresh and _cookie_cache and (now - _cookie_time) < _COOKIE_TTL:
        return _cookie_cache
    
    print(f"[iwencai] 🚀 启动浏览器获取会话...")
    
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[iwencai] ⚠️ 未安装 playwright，无法获取浏览器 cookies")
        return ""
    
    try:
        with sync_playwright() as p:
            # 使用持久化上下文保存登录状态
            PROFILE_DIR.mkdir(exist_ok=True)
            context = p.chromium.launch_persistent_context(
                user_data_dir=str(PROFILE_DIR),
                headless=True,
                viewport={'width': 1280, 'height': 800},
                user_agent=(
                    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) '
                    'Chrome/120.0.0.0 Safari/537.36'
                ),
            )
            page = context.new_page()
            
            # 访问问财选股页面触发 cookie 设置
            page.goto('https://www.iwencai.com/screener', wait_until='load', timeout=30000)
            time.sleep(2)  # 等待 JS 设置 cookie
            
            # 获取所有 cookies
            cookies = context.cookies()
            cookie_str = '; '.join(
                f'{c["name"]}={c["value"]}'
                for c in cookies
            )
            
            context.close()
            
            if cookie_str:
                _cookie_cache = cookie_str
                _cookie_time = time.time()
                # 仅在获取到的 cookie 包含有效登录或未保存过时写入
                if not COOKIE_FILE.exists() or any(k in cookie_str for k in ['ticket', 'user=', 'escapename']):
                    try:
                        COOKIE_FILE.write_text(cookie_str, encoding="utf-8")
                    except Exception:
                        pass
                print(f"[iwencai] ✅ 成功获取浏览器会话")
                return cookie_str
            else:
                print(f"[iwencai] ⚠️ 浏览器未返回任何 cookies")
                return ""
            
    except Exception as e:
        print(f"[iwencai] ❌ 获取浏览器会话失败: {e}")
        return ""


def query_wencai_browser(query: str, timeout_ms: int = 15000):
    """
    通过 Chromium 浏览器引擎直接向同花顺问财实时选股接口查询，
    解析返回的数据流并转换成 pandas DataFrame。
    绕过旧版 pywencai 的 403 屏蔽与老旧 API 弃用问题。
    """
    import urllib.parse
    import json
    import pandas as pd

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[iwencai-browser] ⚠️ 未安装 playwright，无法使用浏览器选股")
        return None

    raw_cookies = get_browser_cookies()
    cookies_to_add = []
    if raw_cookies:
        for item in raw_cookies.split(';'):
            if '=' in item:
                name, val = item.strip().split('=', 1)
                for dom in ['.iwencai.com', '.10jqka.com.cn']:
                    cookies_to_add.append({
                        'name': name.strip(),
                        'value': val.strip(),
                        'domain': dom,
                        'path': '/'
                    })

    encoded_query = urllib.parse.quote(query)
    target_url = f"https://www.iwencai.com/screener/result?w={encoded_query}&querytype=stock"

    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(
                headless=True,
                args=['--disable-blink-features=AutomationControlled', '--no-sandbox']
            )
            context = browser.new_context(
                user_agent=(
                    'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                    'AppleWebKit/537.36 (KHTML, like Gecko) '
                    'Chrome/120.0.0.0 Safari/537.36'
                ),
            )
            context.add_init_script(
                "delete Object.getPrototypeOf(navigator).webdriver;\n"
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
            )
            if cookies_to_add:
                context.add_cookies(cookies_to_add)

            page = context.new_page()

            datas_result = []

            def on_response(res):
                if 'stream-query' in res.url:
                    try:
                        body = res.text()
                        for line in body.split('\n'):
                            if line.startswith('data:'):
                                d = json.loads(line[5:])
                                if d.get('answer_path') == 'other/openAnswer':
                                    comps = d.get('section', {}).get('result_page', {}).get('components', [])
                                    for comp in comps:
                                        datas = comp.get('data', {}).get('datas', [])
                                        if datas:
                                            datas_result.extend(datas)
                    except Exception:
                        pass

            page.on('response', on_response)

            try:
                page.goto(target_url, wait_until='domcontentloaded', timeout=timeout_ms)
                # 动态等待数据流返回（最多等待 8 秒，一旦获取到数据立刻返回）
                start_w = time.time()
                while time.time() - start_w < 8:
                    if datas_result:
                        break
                    page.wait_for_timeout(300)
            except Exception as e:
                logger.debug(f"页面加载超时或等待中止: {e}")

            browser.close()

            if datas_result:
                df = pd.DataFrame(datas_result)
                print(f"[iwencai-browser] ✅ 成功获取到 {len(df)} 只股票数据")
                return df
            else:
                logger.warning(f"[iwencai-browser] 查询未能返回股票列表（可能为付费受限或无匹配结果）")
                return None

    except Exception as e:
        print(f"[iwencai-browser] ❌ 浏览器选股执行异常: {e}")
        if "Executable doesn't exist" in str(e) or "playwright install" in str(e):
            print("[iwencai-browser] 💡 Chromium 未安装，请在应用 venv 中执行: "
                  "python -m playwright install chromium")
        return None

