# -*- coding: utf-8 -*-
"""PDF 中文字体统一注册（reportlab）。

原生 Linux 应用里通常没有任何中文字体，各 PDF 模块原先只找 Windows 字体
（C:/Windows/Fonts/...），找不到就退回 Helvetica，于是中文全变成黑色方块。
这里改为：内置字体优先 → 系统常见路径 → Windows/macOS → 最后才降级，
保证任何平台上都能正常显示中文。
"""
import os
import re

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

FONT_NAME = "ChineseFont"

# 按优先级排列；.ttc 需要指定子字体序号
_FONT_CANDIDATES = [
    os.environ.get("AGENTSSTOCK_PDF_FONT", ""),           # 自定义字体
    os.path.join(BASE_DIR, "assets", "fonts", "wqy-microhei.ttc"),  # 随应用内置
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",     # Debian/飞牛
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "C:/Windows/Fonts/msyh.ttc",                          # Windows
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/System/Library/Fonts/PingFang.ttc",                 # macOS
]

_registered = None

# 允许把字体丢进应用数据目录（可写），无需改动安装包
_SCAN_DIRS = [
    os.path.join(BASE_DIR, "assets", "fonts"),
    os.environ.get("AGENTSSTOCK_FONT_DIR", ""),
    "/vol1/@appdata/agentsstock/fonts",
    "/usr/share/fonts",
    "/usr/local/share/fonts",
    os.path.expanduser("~/.fonts"),
]

_CJK_HINTS = ("wqy", "microhei", "zenhei", "notosanscjk", "notoserifcjk",
              "sourcehansans", "sourcehanserif", "droidsansfallback",
              "simhei", "simsun", "msyh", "pingfang", "uming", "ukai")


def _scan_fonts():
    """在常见目录里找任意中文字体，返回路径列表（避免写死发行版路径）。"""
    found = []
    for root_dir in _SCAN_DIRS:
        if not root_dir or not os.path.isdir(root_dir):
            continue
        for current, _dirs, files in os.walk(root_dir):
            for fname in files:
                lower = fname.lower()
                if not lower.endswith((".ttf", ".ttc", ".otf")):
                    continue
                if any(h in lower for h in _CJK_HINTS):
                    found.append(os.path.join(current, fname))
    return found


def register_cjk_font(name=FONT_NAME):
    """注册中文字体并返回字体名；全部失败时返回 Helvetica（会显示方框）。"""
    global _registered
    if _registered:
        return _registered

    for path in list(_FONT_CANDIDATES) + _scan_fonts():
        if not path or not os.path.isfile(path):
            continue
        try:
            kwargs = {"subfontIndex": 0} if path.lower().endswith(".ttc") else {}
            pdfmetrics.registerFont(TTFont(name, path, **kwargs))
            _registered = name
            print(f"[PDF] 中文字体: {path}")
            return name
        except Exception as exc:
            print(f"[PDF] 字体加载失败 {path}: {exc}")

    print("[PDF] 未找到中文字体，中文将显示为方框；"
          "可将 wqy-microhei.ttc 放到 assets/fonts/ 或设置 AGENTSSTOCK_PDF_FONT")
    _registered = "Helvetica"
    return _registered


# reportlab 内置字体无法绘制 emoji，标题里的表情会变成黑块，统一去掉
_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]"
)


def strip_emoji(text):
    """去掉 emoji 与变体选择符，避免 PDF 里出现黑块。"""
    if not isinstance(text, str):
        return text
    return _EMOJI_RE.sub("", text).strip()
