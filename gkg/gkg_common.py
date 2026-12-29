"""GKG 处理共用的路径和小工具。之后处理 Event 时也直接 import 这里的函数，保证两边标准一致。"""
import os, json
from datetime import datetime, timedelta
from urllib.parse import urlsplit, urlunsplit

ROOT = os.environ.get("MIRAI_ROOT", "/scratch/alicezh/mirai/MIRAI")
DATA = os.path.join(ROOT, "data")
EC_DIR = os.path.join(DATA, "gkg_ec")            # 筛选输出：YYYYMM.ec.tsv
PARSED_DIR = os.path.join(DATA, "gkg_parsed")    # 解析输出：YYYYMM.parquet
REPORT_DIR = os.path.join(DATA, "gkg_report")    # 统计报告
SELECT_DIR = os.path.join(DATA, "gkg_selected")  # 选中的文章
TEXT_DIR = os.path.join(DATA, "text_tmp")        # 正文相关（和 Event 共用）
EVENT_URLS = os.path.join(TEXT_DIR, "ec_urls.json")

# .ec.tsv 的 12 列（无表头）
EC_COLS = ["gkg_id", "date", "source", "url", "themes_raw", "locations_raw",
           "persons_raw", "orgs_raw", "tone_raw", "dates_raw", "amounts_raw", "translation_raw"]

ECUADOR_UTC_OFFSET = timedelta(hours=-5)   # 厄瓜多尔本土 UTC−5，没有夏令时


def utc_to_local(ts14):
    """'YYYYMMDDHHMMSS'（UTC）→ (UTC datetime, 厄瓜多尔本地日期)"""
    t = datetime.strptime(ts14, "%Y%m%d%H%M%S")
    return t, (t + ECUADOR_UTC_OFFSET).date()


def normalize_url(u):
    """去重、和 Event 对齐用：去空白，不区分 http/https，域名小写，去 www.，去结尾斜杠和 #片段，保留 ?参数。"""
    u = u.strip()
    try:
        p = urlsplit(u)
    except ValueError:
        return u.lower()
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return urlunsplit(("", host, p.path.rstrip("/"), p.query, ""))


def load_event_urls(path=EVENT_URLS):
    """读 Event 已经抓过正文的 URL（ec_urls.json），返回规范化后的集合。"""
    if not os.path.exists(path):
        print("not found:", path)
        return set()
    with open(path) as f:
        obj = json.load(f)
    if isinstance(obj, dict):
        vals = list(obj.values())
        items = vals if vals and all(isinstance(v, str) and v.startswith("http") for v in vals[:100]) else list(obj.keys())
    else:
        items = obj
    urls = []
    for x in items:
        if isinstance(x, str):
            urls.append(x)
        elif isinstance(x, dict):
            for k in ("url", "URL", "SOURCEURL", "source_url"):
                if k in x:
                    urls.append(x[k])
                    break
    out = {normalize_url(u) for u in urls}
    print(f"Event URLs loaded: {len(out)} (from {type(obj).__name__})")
    return out


# 主题规则。注意：TAX_ 开头的主题是分类表（TAX_FNCACT、TAX_ETHNICITY…），不是税。
TAX_EXACT = {"ECON_TAXATION", "EPU_POLICY_TAX", "EPU_CATS_TAXES"}
PRICE_EXACT = {"TAX_ECON_PRICE", "ECON_INFLATION", "WB_442_INFLATION", "SHORTAGE", "FOOD_SECURITY"}


def is_disaster(t):
    return t.startswith("NATURAL_DISASTER")


def is_tax(t):
    return t in TAX_EXACT or (t.startswith("WB_") and "TAX" in t)


def is_price(t):
    return t in PRICE_EXACT or (t.startswith("ECON_") and t.endswith("PRICE"))


def is_crisis(t):
    return t.startswith("CRISISLEX")