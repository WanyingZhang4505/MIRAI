"""第 3 步：解析 GKG 筛选结果。data/gkg_ec/YYYYMM.ec.tsv → data/gkg_parsed/YYYYMM.parquet（每篇文章一行）。

只做字段解析和派生特征，用途是选数据、对齐时间、去重、统计。
文中提到的地点（ec_share、ec_geo_level、ec_adm1、locations_raw）只用于选数据、基线、设计注入和分析，
不作为标签，也不作为模型输入。

用法：python gkg/1_parse_gkg.py [--workers 4] [YYYYMM ...]
已经解析过的月份会跳过，可以断点重跑；之后有新的 .ec.tsv 出来，重跑一次就会补上。
"""
import os, glob, argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import pyarrow as pa
import pyarrow.parquet as pq
from gkg_common import (EC_DIR, PARSED_DIR, EC_COLS, utc_to_local, normalize_url,
                        is_disaster, is_tax, is_price, is_crisis)

TONE_COLS = ["tone", "tone_pos", "tone_neg", "tone_polarity",
             "tone_act_density", "tone_self_density", "word_count"]

SCHEMA = pa.schema(
    [("gkg_id", pa.string()), ("is_translated", pa.bool_()), ("lang", pa.string()),
     ("pub_ts_utc", pa.timestamp("s")), ("pub_date_local", pa.date32()),
     ("source", pa.string()), ("is_ec_domain", pa.bool_()), ("url", pa.string()), ("url_norm", pa.string()),
     ("themes", pa.list_(pa.string())),
     ("has_disaster", pa.bool_()), ("has_tax", pa.bool_()), ("has_price", pa.bool_()), ("has_crisis", pa.bool_()),
     ("n_loc_mentions", pa.int32()), ("n_ec_mentions", pa.int32()), ("ec_share", pa.float32()),
     ("main_country", pa.string()), ("ec_geo_level", pa.string()), ("ec_adm1", pa.list_(pa.string())),
     ("persons", pa.list_(pa.string())), ("orgs", pa.list_(pa.string()))]
    + [(c, pa.float32()) for c in TONE_COLS]
    # 原始字符串保留（带字符偏移），后面做基线、设计注入、LLM 结构化时会用到
    + [("themes_raw", pa.string()), ("locations_raw", pa.string()),
       ("dates_raw", pa.string()), ("amounts_raw", pa.string()), ("translation_raw", pa.string())]
)


def uniq(seq):
    seen, out = set(), []
    for x in seq:
        if x and x not in seen:
            seen.add(x)
            out.append(x)
    return out


def names(raw):
    """'名字,偏移;名字,偏移;…' → 去重后的名字列表（主题、人物、机构都是这个格式）"""
    return uniq(b.rsplit(",", 1)[0] for b in raw.split(";") if b)


def parse_locations(raw):
    """块格式：类型#名称#国家#ADM1#ADM2#纬度#经度#FeatureID#偏移"""
    n = n_ec = 0
    countries, types, adm1 = Counter(), set(), []
    for b in raw.split(";"):
        f = b.split("#")
        if len(f) < 4:
            continue
        n += 1
        countries[f[2]] += 1
        if f[2] == "EC":
            n_ec += 1
            types.add(f[0])
            if len(f[3]) > 2:            # "EC" 只是国家级；"EC18" 这种才是省
                adm1.append(f[3])
    level = "city" if "4" in types else "province" if "5" in types else "country" if types else ""
    main = countries.most_common(1)[0][0] if countries else ""
    return n, n_ec, (n_ec / n if n else 0.0), main, level, uniq(adm1)


def parse_tone(raw):
    v = raw.split(",")
    out = []
    for i in range(7):
        try:
            out.append(float(v[i]))
        except (IndexError, ValueError):
            out.append(float("nan"))
    return out


def parse_lang(raw):
    for part in raw.split(";"):
        if part.startswith("srclc:"):
            return part[6:]
    return "eng"


def parse_row(c):
    r = dict(zip(EC_COLS, c))
    ts, d = utc_to_local(r["date"])
    themes = names(r["themes_raw"])
    n, n_ec, share, main, level, adm1 = parse_locations(r["locations_raw"])
    out = dict(
        gkg_id=r["gkg_id"], is_translated="-T" in r["gkg_id"], lang=parse_lang(r["translation_raw"]),
        pub_ts_utc=ts, pub_date_local=d,
        source=r["source"], is_ec_domain=r["source"].lower().endswith(".ec"),
        url=r["url"], url_norm=normalize_url(r["url"]),
        themes=themes,
        has_disaster=any(map(is_disaster, themes)), has_tax=any(map(is_tax, themes)),
        has_price=any(map(is_price, themes)), has_crisis=any(map(is_crisis, themes)),
        n_loc_mentions=n, n_ec_mentions=n_ec, ec_share=share,
        main_country=main, ec_geo_level=level, ec_adm1=adm1,
        persons=names(r["persons_raw"]), orgs=names(r["orgs_raw"]),
        themes_raw=r["themes_raw"], locations_raw=r["locations_raw"],
        dates_raw=r["dates_raw"], amounts_raw=r["amounts_raw"], translation_raw=r["translation_raw"],
    )
    out.update(zip(TONE_COLS, parse_tone(r["tone_raw"])))
    return out


def parse_month(m):
    src = os.path.join(EC_DIR, f"{m}.ec.tsv")
    dst = os.path.join(PARSED_DIR, f"{m}.parquet")
    if os.path.exists(dst):
        return m, "skip", 0, 0
    cols = {k: [] for k in SCHEMA.names}
    bad = 0
    with open(src, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            c = line.rstrip("\n").split("\t")
            if len(c) != len(EC_COLS):
                bad += 1
                continue
            try:
                row = parse_row(c)
            except ValueError:            # 时间戳之类格式不对的行
                bad += 1
                continue
            for k in cols:
                cols[k].append(row[k])
    table = pa.table(cols, schema=SCHEMA)
    pq.write_table(table, dst + ".part")
    os.replace(dst + ".part", dst)
    return m, "ok", table.num_rows, bad


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("months", nargs="*", help="只处理这些月份，比如 201604；不填就处理全部已有的 .ec.tsv")
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()
    os.makedirs(PARSED_DIR, exist_ok=True)
    months = a.months or sorted(os.path.basename(p)[:6] for p in glob.glob(os.path.join(EC_DIR, "*.ec.tsv")))
    with ProcessPoolExecutor(a.workers) as ex:
        for m, status, n, bad in ex.map(parse_month, months):
            print(f"{m}: {status}, {n} articles, {bad} bad rows", flush=True)


if __name__ == "__main__":
    main()