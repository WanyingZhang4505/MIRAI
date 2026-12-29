"""第 4 步：统计解析结果，用来定相关性阈值、确认主题列表。结果写到 data/gkg_report/。

用法：python gkg/2_report_gkg.py
统计按 URL 去重后的文章算。看完把 threshold_table.csv 和 theme_matched.csv 贴给我，或者自己定 3_select_gkg.py 的参数。
"""
import os, glob
from collections import Counter
import pandas as pd
import pyarrow.parquet as pq
from gkg_common import PARSED_DIR, REPORT_DIR, load_event_urls, is_disaster, is_tax, is_price, is_crisis

COLS = ["pub_date_local", "is_translated", "is_ec_domain", "ec_share", "ec_geo_level",
        "has_disaster", "has_tax", "has_price", "has_crisis", "source", "url_norm", "themes"]


def main():
    os.makedirs(REPORT_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(PARSED_DIR, "*.parquet")))
    theme_cnt, parts, seen = Counter(), [], set()
    for f in files:                                   # 逐月读，避免一次性把所有主题列表读进内存
        t = pq.read_table(f, columns=COLS).to_pandas()
        t = t[~t["url_norm"].isin(seen)].drop_duplicates("url_norm")
        seen.update(t["url_norm"])
        for th in t["themes"]:
            theme_cnt.update(th)
        parts.append(t.drop(columns=["themes"]))
    df = pd.concat(parts, ignore_index=True)
    df["month"] = pd.to_datetime(df["pub_date_local"]).dt.strftime("%Y-%m")
    df["flagged"] = df["has_disaster"] | df["has_tax"] | df["has_price"]
    df["in_event"] = df["url_norm"].isin(load_event_urls())
    out = lambda name: os.path.join(REPORT_DIR, name)

    # 每月条数
    df.groupby("month").agg(
        articles=("url_norm", "size"), translated=("is_translated", "sum"), ec_domain=("is_ec_domain", "sum"),
        disaster=("has_disaster", "sum"), tax=("has_tax", "sum"), price=("has_price", "sum"),
        in_event=("in_event", "sum"),
    ).to_csv(out("monthly_counts.csv"))

    # 阈值表：ec_share ≥ t 时各剩多少，用来定 EC_SHARE_MIN；not_in_event 约等于要抓的正文数
    rows = []
    for t in [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 1.0]:
        s = df[(df["ec_share"] >= t - 1e-6) | df["is_ec_domain"]]
        rows.append(dict(ec_share_min=t, articles=len(s), flagged=int(s["flagged"].sum()),
                         disaster=int(s["has_disaster"].sum()), tax=int(s["has_tax"].sum()),
                         price=int(s["has_price"].sum()),
                         city_or_province=int(s["ec_geo_level"].isin(["city", "province"]).sum()),
                         not_in_event=int((~s["in_event"]).sum()),
                         flagged_not_in_event=int((s["flagged"] & ~s["in_event"]).sum())))
    pd.DataFrame(rows).to_csv(out("threshold_table.csv"), index=False)

    # 主题：总体前 200，以及被各条规则命中的主题（确认规则有没有漏、有没有误伤）
    pd.DataFrame(theme_cnt.most_common(200), columns=["theme", "articles"]).to_csv(out("theme_top200.csv"), index=False)
    matched = [(rule, th, n) for th, n in theme_cnt.items()
               for rule, fn in (("disaster", is_disaster), ("tax", is_tax), ("price", is_price), ("crisis", is_crisis))
               if fn(th)]
    pd.DataFrame(sorted(matched, key=lambda x: (x[0], -x[2])), columns=["rule", "theme", "articles"]) \
        .to_csv(out("theme_matched.csv"), index=False)

    # 来源域名前 50
    src = df["source"].value_counts().head(50).rename_axis("source").reset_index(name="articles")
    src["is_ec_domain"] = src["source"].str.lower().str.endswith(".ec")
    src.to_csv(out("top_domains.csv"), index=False)

    print(f"{len(files)} months, {len(df)} unique articles; translated {df['is_translated'].mean():.1%}; "
          f".ec domain {df['is_ec_domain'].mean():.1%}; already in Event {df['in_event'].sum()}")
    print(pd.DataFrame(rows).to_string(index=False))
    print("reports written to", REPORT_DIR)


if __name__ == "__main__":
    main()