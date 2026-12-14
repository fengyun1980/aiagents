"""
pywencai 安全调用辅助模块

解决 iwencai.com 服务器被屏蔽/返回 403 时
pywencai.get() 内部抛出 NoneType 异常的问题。

工作流程：
1. 先用 pywencai 直接调用（快速路径）
2. 失败后通过 Playwright 获取浏览器 cookies 重试（绕过 TLS 指纹限制）

💡 如遇选股失败，请在浏览器中登录 https://www.iwencai.com/screener
"""

import sys
import logging

logger = logging.getLogger(__name__)


def safe_get(query, loop=True, **kwargs):
    """
    安全调用 pywencai.get，捕获内部 NoneType 异常。
    
    自动降级：常规调用失败后，尝试用浏览器 cookies 重试。
    
    Args:
        query: 问财查询语句
        loop: 是否翻页获取全部数据
        **kwargs: 传递给 pywencai.get 的其它参数
        
    Returns:
        正常时返回 pywencai 结果，失败时返回 None
    """
    import pywencai
    from utils import iwencai_browser

    # 尝试1: 问财查询网关直连（只需 Cookie，不需要 node，也不需要 Chromium）
    try:
        gateway_df = iwencai_browser.query_wencai_http(query)
        if gateway_df is not None and not gateway_df.empty:
            return gateway_df
    except Exception as e:
        print(f"[pywencai] ⚠️ 网关通道异常: {type(e).__name__}: {e}")

    # 网关已明确判定未登录 / Cookie 失效时，其余通道也拿不到数据，直接返回
    gateway_error = iwencai_browser.LAST_ERROR
    if gateway_error and ("401" in gateway_error or "Cookie" in gateway_error):
        print(f"[pywencai] ⏭️ 跳过其余通道：{gateway_error}")
        print_login_guide()
        return None

    # pywencai 生成 hexin-v token 时要调用系统 node；没有 node 就走浏览器引擎
    has_node = node_available()
    if has_node:
        # 尝试2: pywencai 直接调用
        result = _try_call(query, loop, **kwargs)
        if result is not None:
            return result
        print(f"[pywencai] ⚠️ pywencai 调用受限，切换至问财浏览器实时引擎...")
    else:
        print("[pywencai] ⚠️ 未检测到 node 命令，pywencai 无法生成 hexin-v token，改用浏览器引擎...")

    # 尝试3: 用 Chromium 打开结果页抓数据流
    try:
        browser_df = iwencai_browser.query_wencai_browser(query)
        if browser_df is not None and not browser_df.empty:
            print(f"[pywencai] ✅ 浏览器引擎查询成功，共获取 {len(browser_df)} 条数据")
            return browser_df
    except Exception as e:
        print(f"[pywencai] ⚠️ 浏览器引擎异常: {type(e).__name__}: {e}")

    # 尝试4: 用提取的浏览器 cookies 重试 pywencai（无 node 时跑不通，跳过）
    if has_node:
        try:
            cookie_str = iwencai_browser.get_browser_cookies()
            if cookie_str:
                kwargs_with_cookie = dict(kwargs)
                kwargs_with_cookie['cookie'] = cookie_str
                result = _try_call(query, loop, **kwargs_with_cookie)
                if result is not None:
                    print(f"[pywencai] ✅ 会话重试成功，共获取 {len(result) if hasattr(result,'__len__') else '?'} 条数据")
                    return result
        except Exception as e:
            print(f"[pywencai] ⚠️ 会话重试异常: {type(e).__name__}: {e}")

    print(f"[pywencai] ❌ 查询未能获取到有效数据（可能为未登录、Cookie失效或涉及同花顺付费专享指标）")
    print(f"[pywencai] 诊断: gateway_error={gateway_error!r} cookie_configured={cookie_configured()} "
          f"node_available={has_node} browser_engine_ready={browser_engine_ready()}")
    print_login_guide()
    return None


def node_available():
    """pywencai 依赖系统 node 生成 hexin-v token，缺 node 时其请求必然失败。"""
    import shutil
    return shutil.which("node") is not None


def browser_engine_ready():
    """浏览器兜底引擎是否可用：playwright 已装且 Chromium 已下载。"""
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        return False
    try:
        import os
        with sync_playwright() as p:
            return os.path.exists(p.chromium.executable_path)
    except Exception:
        return False


def cookie_configured():
    """是否已配置问财 Cookie（环境变量或本地文件），与 iwencai_browser 的读取顺序一致。"""
    import os
    if os.getenv("IWENCAI_COOKIE", "").strip():
        return True
    try:
        from utils.iwencai_browser import COOKIE_CANDIDATES
    except Exception:
        return False
    for path in COOKIE_CANDIDATES:
        try:
            if path.exists() and len(path.read_text(encoding="utf-8", errors="ignore").strip()) > 20:
                return True
        except Exception:
            continue
    return False


def failure_hint():
    """查询全部失败时给用户的可操作提示（各选股模块共用）。"""
    try:
        from utils.iwencai_browser import LAST_ERROR
    except Exception:
        LAST_ERROR = ""
    if not cookie_configured():
        return ("问财接口需要登录：未检测到 Cookie。请打开「环境配置 → 同花顺问财 iwencai」，"
                "粘贴浏览器 Cookie 保存后重试")
    if LAST_ERROR:
        return (f"问财查询失败：{LAST_ERROR}。请重新登录问财后更新 Cookie；"
                "仍失败请到侧边栏「运行日志」查看 [iwencai] 输出")
    if not node_available() and not browser_engine_ready():
        return ("问财查询失败：网关未返回数据，系统也没有 Node.js / Chromium 兜底通道。"
                "请到侧边栏「运行日志」查看 [iwencai] 输出定位原因")
    return ("问财查询失败：网关未返回数据。请稍后重试；"
            "仍然失败请到侧边栏「运行日志」查看 [iwencai] 输出")


def print_login_guide():
    """打印详细的同花顺问财登录及获取Cookie操作指引"""
    print("\n" + "=" * 75)
    print("💡【同花顺问财选股 - 登录与获取 Cookie 操作指引】")
    print("=" * 75)
    print("问财选股接口限制未登录用户的访问。请选择以下任意一种方法完成配置：\n")
    print("【方法 1：一键终端扫码登录（推荐，全自动识别保存）】")
    print("  在项目根目录下打开命令行终端，运行：")
    print("      python login_iwencai.py")
    print("  系统会自动弹出同花顺登录窗口，扫码或密码登录后将自动抓取并保存凭证。\n")
    print("【方法 2：从已登录的 Chrome 浏览器复制 Cookie（免二次扫码）】")
    print("  1. 用 Chrome 浏览器打开并登录：https://www.iwencai.com/screener")
    print("  2. 按键盘 F12 打开开发者工具，切换到「Network」(网络) 标签页")
    print("  3. 键盘按 F5 刷新一下页面")
    print("  4. 在左侧请求列表中点击最上方任意一条请求（如 screener）")
    print("  5. 在右侧窗口点击「Headers」(标头) -> 往下滚动找到「Request Headers」(请求标头)")
    print("  6. 找到「Cookie:」行，右键选择「Copy value」(复制值)")
    print("  7. 将复制的 Cookie 完整粘贴保存到项目根目录下的 .iwencai_cookie.txt 文件中，")
    print("     或者在 .env 文件中设置：IWENCAI_COOKIE=你的Cookie内容")
    print("=" * 75 + "\n")


def _try_call(query, loop=True, **kwargs):
    """内部调用 pywencai.get，捕获异常"""
    import pywencai
    try:
        result = pywencai.get(query=query, loop=loop, **kwargs)
        return result
    except AttributeError as e:
        # 打印到 stdout：原生应用下会落到 streamlit.log，便于从「运行日志」排查
        print(f"[pywencai] ⚠️ 接口返回结构异常（常见于 403/验证码）: {e}")
        return None
    except Exception as e:
        print(f"[pywencai] ⚠️ 调用异常: {type(e).__name__}: {e}")
        return None
