"""第 5 步：按阈值选文章，生成要抓正文的 URL 列表。先跑 2_report_gkg.py，看完报告再改下面三个参数。

用法：python gkg/3_select_gkg.py
输出：data/gkg_selected/gkg_selected.parquet   选中的文章（按 URL 去重，保留最早的一条）
      data/text_tmp/gkg_urls.json              要抓正文的 URL：选中的，减去 Event 已经抓过的
"""
import os, glob, json
import pyarrow as pa
import pyarrow.parquet as pq
from gkg_common import PARSED_DIR, SELECT_DIR, TEXT_DIR, load_event_urls

EC_SHARE_MIN = 0.5        # 厄瓜多尔地点占文中全部地点的比例下限（看 threshold_table.csv 再定）
KEEP = "all"              # "all"：过阈值的都要；"flagged"：只要带 disaster / tax / price 标记的
EC_DOMAIN_ALWAYS = True   # .ec 本地媒体的文章不看 ec_share，一律保留


def main():
    os.makedirs(SELECT_DIR, exist_ok=True)
    files = sorted(glob.glob(os.path.join(PARSED_DIR, "*.parquet")))
    event = load_event_urls()
    out_path = os.path.join(SELECT_DIR, "gkg_selected.parquet")
    writer, seen, todo = None, set(), []
    n_sel = n_in_event = 0
    for f in files:                                   # 按月份顺序读，所以重复 URL 保留的是最早的一条
        t = pq.read_table(f)
        df = t.to_pandas()
        mask = df["ec_share"] >= EC_SHARE_MIN - 1e-6
        if EC_DOMAIN_ALWAYS:
            mask |= df["is_ec_domain"]
        if KEEP == "flagged":
            mask &= df["has_disaster"] | df["has_tax"] | df["has_price"]
        df = df[mask]
        df = df[~df["url_norm"].isin(seen)].drop_duplicates("url_norm")
        seen.update(df["url_norm"])
        if writer is None:
            writer = pq.ParquetWriter(out_path + ".part", t.schema)
        writer.write_table(pa.Table.from_pandas(df, schema=t.schema, preserve_index=False))
        n_sel += len(df)
        for u, un, dom, sh in zip(df["url"], df["url_norm"], df["is_ec_domain"], df["ec_share"]):
            if un in event:
                n_in_event += 1
            else:
                todo.append((not dom, -float(sh), u))   # .ec 本地媒体在前，同组内 ec_share 高的在前
    if writer is None:
        print("no parsed files in", PARSED_DIR)
        return
    todo.sort()
    urls = [u for _, _, u in todo]
    writer.close()
    os.replace(out_path + ".part", out_path)
    with open(os.path.join(TEXT_DIR, "gkg_urls.json"), "w") as f:
        json.dump(urls, f)
    print(f"selected {n_sel} articles (EC_SHARE_MIN={EC_SHARE_MIN}, KEEP={KEEP}, EC_DOMAIN_ALWAYS={EC_DOMAIN_ALWAYS})")
    print(f"already scraped in Event: {n_in_event}; to scrape: {len(urls)} -> {os.path.join(TEXT_DIR, 'gkg_urls.json')}")


if __name__ == "__main__":
    main()