"""合并：把抓到的正文接回 GKG 元数据，变成一张表，一行一篇。

正文来源：data/text_tmp/gkg_text_*.sqlite，加上 Event 那边抓过的 ec_text_*.sqlite
          （选中的 GKG 文章里，Event 抓过的 URL 当时跳过了，正文在 ec_text 里）
输出：    data/gkg_text/gkg_articles.parquet

用法：python gkg/4_merge_text.py
"""
import os, re, glob, html, sqlite3
import pyarrow as pa
import pyarrow.parquet as pq
from gkg_common import DATA, SELECT_DIR, TEXT_DIR, normalize_url

OUT_DIR = os.path.join(DATA, "gkg_text")
OUT = os.path.join(OUT_DIR, "gkg_articles.parquet")

# 带过来的元数据。地点字段（ec_adm1、ec_geo_level、locations_raw）故意不带，避免以后误喂给模型；
# 做基线或分析时，按 gkg_id 去 gkg_selected.parquet 里取。
META = ["gkg_id", "url", "url_norm", "source", "is_ec_domain", "lang", "is_translated",
        "pub_ts_utc", "pub_date_local", "ec_share", "themes",
        "has_disaster", "has_tax", "has_price", "has_crisis", "persons", "orgs", "tone"]

HEAD_CHARS = 40000   # 只读网页源码开头这么多字符，用来找页面自己声明的地址
CANONICAL = re.compile(r"<link\b[^>]*\brel\s*=\s*[\"']?canonical\b[^>]*>", re.I)
OG = re.compile(r"<meta\b[^>]*\b(?:property|name)\s*=\s*[\"']?og:(url|type)\b[^>]*>", re.I)


def attr(tag, name):
    m = re.search(r"\b" + name + r"\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))", tag, re.I)
    return html.unescape(next(g for g in m.groups() if g is not None)).strip() if m else ""


def page_info(head):
    """页面自己声明的地址（canonical、og:url）和类型（og:type）。清洗时用来识别跳转到首页的。"""
    urls, og_type = [], ""
    m = CANONICAL.search(head)
    if m:
        urls.append(attr(m.group(0), "href"))
    for m in OG.finditer(head):
        if m.group(1).lower() == "url":
            urls.append(attr(m.group(0), "content"))
        else:
            og_type = attr(m.group(0), "content").lower()
    return [u for u in urls if u], og_type


def load_scraped():
    scraped, n_rows = {}, {}
    for kind in ("gkg_text", "ec_text"):
        n_rows[kind] = 0
        for f in sorted(glob.glob(os.path.join(TEXT_DIR, f"{kind}_*.sqlite"))):
            con = sqlite3.connect(f"file:{f}?mode=ro&immutable=1", uri=True)
            try:
                rows = con.execute(f"SELECT URLID, Title, Text, substr(Html, 1, {HEAD_CHARS}) FROM sites_data")
                for url, title, text, head in rows:
                    n_rows[kind] += 1
                    k = normalize_url(url)
                    if k in scraped and (scraped[k][1] or not text):
                        continue
                    scraped[k] = (title or "", text or "", *page_info(head or ""), kind)
            except sqlite3.DatabaseError as e:
                print("skip", os.path.basename(f), e)
            finally:
                con.close()
        print(f"{kind}: {n_rows[kind]} scraped rows")
    return scraped


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    scraped = load_scraped()
    sel = pq.ParquetFile(os.path.join(SELECT_DIR, "gkg_selected.parquet"))
    writer, n, n_empty, used = None, 0, 0, set()
    for batch in sel.iter_batches(batch_size=50000, columns=META):
        keys = batch.column("url_norm").to_pylist()
        idx = [i for i, k in enumerate(keys) if k in scraped]
        if not idx:
            continue
        got = [scraped[keys[i]] for i in idx]
        used.update(keys[i] for i in idx)
        t = pa.Table.from_batches([batch]).take(pa.array(idx))
        for name, col, typ in (("title", 0, pa.string()), ("text", 1, pa.large_string()),
                               ("page_urls", 2, pa.list_(pa.string())), ("page_type", 3, pa.string()),
                               ("text_from", 4, pa.string())):
            t = t.append_column(name, pa.array([g[col] for g in got], typ))
        if writer is None:
            writer = pq.ParquetWriter(OUT + ".part", t.schema)
        writer.write_table(t)
        n += len(idx)
        n_empty += sum(not g[1].strip() for g in got)
    if writer is None:
        print("no scraped URL matches gkg_selected.parquet")
        return
    writer.close()
    os.replace(OUT + ".part", OUT)
    extra = sum(1 for k, v in scraped.items() if v[4] == "gkg_text" and k not in used)
    print(f"merged: {n} articles ({n_empty} with empty text) -> {OUT}")
    if extra:
        print(f"note: {extra} scraped GKG pages are not in gkg_selected.parquet (threshold changed after scraping?)")


if __name__ == "__main__":
    main()