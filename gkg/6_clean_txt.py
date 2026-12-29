"""清洗：去掉不是原文的页面，合并转载。

输入：data/gkg_text/gkg_articles.parquet
输出：data/gkg_text/gkg_clean.parquet          留下的文章；n_copies = 这篇稿子一共出现了几次（含自己）
      data/gkg_report/clean_monthly.csv        每月留下多少篇
      data/gkg_report/clean_dropped.csv        每种原因随机抽 30 条，用来抽查有没有误删

用法：python gkg/5_clean_text.py
"""
import os, re, csv, zlib, random, unicodedata
from collections import Counter, defaultdict
from urllib.parse import urlsplit, unquote
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from gkg_common import DATA, REPORT_DIR

SRC = os.path.join(DATA, "gkg_text", "gkg_articles.parquet")
OUT = os.path.join(DATA, "gkg_text", "gkg_clean.parquet")

MIN_CHARS = 250        # 正文少于这么多字符就不要（西语约 40 个词）
SLUG_MATCH_MIN = 0.5   # URL 里的标题词，至少有这么大比例要能在页面里找到
REPOST_SIM = 0.7       # 两篇内容相似度到这个值，算同一篇稿子
REPOST_DAYS = 3        # 而且发布时间相差不超过这么多天

ERROR_PAGE = re.compile(
    r"(p[aá]gina|noticia|art[ií]culo|contenido|nota)\s+(solicitad[ao]\s+)?no\s+(encontrad[ao]|existe|(est[aá]\s+)?disponible|ha\s+sido\s+encontrad[ao])"
    r"|no\s+(se\s+)?(ha\s+)?(podido\s+)?encontr\w+\s+(la\s+|esa\s+|esta\s+)?(p[aá]gina|noticia)"
    r"|p[aá]gina\s+n[aã]o\s+encontrada|page\s+introuvable|seite\s+nicht\s+gefunden"
    r"|page\s+(not\s+found|(cannot|can.t|could\s+not)\s+be\s+found)|\berror\s*404\b|\b404\s*(error|not\s+found|[-|:–]|$)"
    r"|403\s+forbidden|enable\s+javascript|domain\s+(name\s+)?(is\s+)?for\s+sale|sitio\s+(web\s+)?en\s+mantenimiento", re.I)
# 这几个词真新闻的标题里也会出现（比如推特账号被封），所以只在标题很短时才算
BLOCK_PAGE = re.compile(r"access\s+denied|acceso\s+denegado|just\s+a\s+moment|attention\s+required"
                        r"|(account|cuenta|site|sitio)\s+(has\s+been\s+|ha\s+sido\s+)?(suspended|suspendid[ao])", re.I)
HOME = {"", "index.php", "index.html", "index.htm", "index.asp", "index.aspx", "default.aspx", "home", "inicio", "portada", "es", "en"}
GENERIC = {"noticia", "noticias", "nota", "notas", "index", "html", "article", "articles", "articulo", "articulos",
           "story", "news", "node", "view", "option", "content", "module", "func", "user", "contenido"}


def fold(s):
    """去重音、转小写，只留 ASCII"""
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()


def split_url(u):
    try:
        return urlsplit(u)
    except ValueError:
        return urlsplit("")


def is_home(u):
    p = split_url(u)
    return not p.query and p.path.strip("/").lower() in HOME


def slug_words(u):
    """URL 里最像标题的那一段拆成词，比如 /noticia/comision-de-gobiernos-autonomos → comision, gobiernos, autonomos"""
    p, best = split_url(u), []
    for seg in re.split(r"[/&=]", unquote(p.path + "&" + p.query)):
        w = [t for t in re.findall(r"[a-z]{4,}", fold(seg)) if t not in GENERIC]
        if len(w) > len(best):
            best = w
    return best


def page_problem(url, title, text, page_urls, page_type):
    """这一页是不是原文？不是的话返回原因。"""
    if not text:
        return "empty"
    if ERROR_PAGE.search(title) or (len(text) < 600 and ERROR_PAGE.search(text)) \
            or (len(title) < 30 and BLOCK_PAGE.search(title)):
        return "error_page"
    if page_urls and page_type != "article" and all(map(is_home, page_urls)) and not is_home(url):
        return "redirected_home"
    if len(text) < MIN_CHARS:
        return "too_short"
    slug = slug_words(url)
    if len(slug) >= 4:
        body = fold(title + " " + text)
        if len(body) > 0.5 * len(text):          # 俄语、中文等的 URL 是音译，没法比，跳过
            words = set(re.findall(r"[a-z]{4,}", body))
            if sum(t in words for t in slug) < SLUG_MATCH_MIN * len(slug):
                return "other_page"
    return ""


# ---- 相似度：MinHash（连续 5 个词为一个片段，64 个哈希） ----
BANDS, ROWS = 16, 4
_rng = np.random.default_rng(0)
_A = _rng.integers(1, 2**63, BANDS * ROWS, dtype=np.uint64) | np.uint64(1)
_B = _rng.integers(0, 2**63, BANDS * ROWS, dtype=np.uint64)
_P = _rng.integers(1, 2**63, 5, dtype=np.uint64) | np.uint64(1)


def minhash(text):
    h = np.array([zlib.crc32(w.encode()) for w in re.findall(r"\w+", text.lower())[:2000]] or [0], dtype=np.uint64)
    if len(h) >= 5:
        h = sum(h[k:len(h) - 4 + k] * _P[k] for k in range(5))
    return ((h[None, :] * _A[:, None] + _B[:, None]) >> np.uint64(32)).min(axis=1).astype(np.uint32)


def main():
    t = pq.read_table(SRC)
    url, title, source = (t.column(c).to_pylist() for c in ("url", "title", "source"))
    text = [re.sub(r"\s+", " ", x).strip() for x in t.column("text").to_pylist()]
    page_urls, page_type = t.column("page_urls").to_pylist(), t.column("page_type").to_pylist()
    ts = t.column("pub_ts_utc").to_numpy().astype("datetime64[s]").astype(np.int64)
    n, day = len(text), 86400
    print(f"{n} articles in")

    reason = [page_problem(*x) for x in zip(url, title, text, page_urls, page_type)]

    # 同一个网站上，一模一样的正文出现在很多 URL 上：是模板页（cookie 提示、订阅提示之类），不是新闻，全部去掉
    key = [zlib.crc32(x.encode()) << 32 | zlib.adler32(x.encode()) for x in text]
    same = defaultdict(list)
    for i in range(n):
        if text[i]:
            same[source[i], key[i]].append(i)
    for g in same.values():
        if len(g) >= 5 or (len(g) >= 3 and ts[g].max() - ts[g].min() > 30 * day):
            for i in g:
                reason[i] = reason[i] or "boilerplate"

    # 转载：按发布时间从早到晚看，和前面某篇几乎一样就算转载，只留最早那篇
    exact, buckets, sig = {}, [defaultdict(list) for _ in range(BANDS)], {}
    copies = np.ones(n, dtype=np.int32)
    for i in np.argsort(ts, kind="stable").tolist():
        if reason[i]:
            continue
        first = exact.get(key[i])
        if first is None:
            s = minhash(text[i])
            keys = [s[b * ROWS:(b + 1) * ROWS].tobytes() for b in range(BANDS)]
            for b, k in enumerate(keys):
                for j in reversed(buckets[b][k] if k in buckets[b] else ()):
                    if ts[i] - ts[j] > REPOST_DAYS * day:
                        break
                    if (s == sig[j]).mean() >= REPOST_SIM:
                        first = j
                        break
                if first is not None:
                    break
        if first is not None:
            reason[i] = "repost"
            copies[first] += 1
            continue
        exact[key[i]], sig[i] = i, s
        for b, k in enumerate(keys):
            buckets[b][k].append(i)

    keep = [i for i in range(n) if not reason[i]]
    cols = [c for c in t.column_names if c not in ("text", "page_urls", "page_type", "url_norm")]
    out = t.select(cols).take(pa.array(keep))
    out = out.append_column("text", pa.array([text[i] for i in keep], pa.large_string()))
    out = out.append_column("n_copies", pa.array(copies[keep]))
    pq.write_table(out, OUT + ".part")
    os.replace(OUT + ".part", OUT)

    os.makedirs(REPORT_DIR, exist_ok=True)
    cnt = Counter(r or "kept" for r in reason)
    for r in ("empty", "error_page", "redirected_home", "too_short", "other_page", "boilerplate", "repost", "kept"):
        print(f"  {r:16s}{cnt[r]:8d}  {cnt[r] / n:6.1%}")
    month = Counter(str(d)[:7] for d in out.column("pub_date_local").to_pylist())
    with open(os.path.join(REPORT_DIR, "clean_monthly.csv"), "w") as f:
        f.write("month,articles\n" + "".join(f"{m},{c}\n" for m, c in sorted(month.items())))
    print("per month:", " ".join(f"{m}:{c}" for m, c in sorted(month.items())))

    rnd, rows = random.Random(0), defaultdict(list)
    for i in range(n):
        if reason[i] not in ("", "empty"):
            rows[reason[i]].append(i)
    pick = [(r, i) for r, g in rows.items() for i in rnd.sample(g, min(30, len(g)))]
    with open(os.path.join(REPORT_DIR, "clean_dropped.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["reason", "url", "title", "text_start"])
        w.writerows((r, url[i], title[i], text[i][:200]) for r, i in pick)
    print("->", OUT)


if __name__ == "__main__":
    main()