#!/bin/bash
# 第 6 步：在 login node 的 tmux 里跑，抓还能打开的 GKG URL 正文。
# 先跑：python gkg/4_probe_gkg_hosts.py
# 断点续跑：直接重跑这个脚本。已完成的块（有 gkg_done_i）会跳过；没跑完的块会从头重抓。
# 如果重新跑了 3_select_gkg.py 或 4_probe_gkg_hosts.py，先删掉
# data/text_tmp/gkg_chunks/ 和 data/text_tmp/gkg_done_* 再跑。
source /scratch/alicezh/mirai/MIRAI/env.sh
cd /scratch/alicezh/mirai/MIRAI
URLS=data/text_tmp/gkg_urls_live.json
CHUNK_DIR=data/text_tmp/gkg_chunks
PY="$CONDA_PREFIX/bin/python"

if [ ! -f "$URLS" ]; then
  echo "missing $URLS ; run: $PY gkg/4_probe_gkg_hosts.py"
  exit 1
fi

mkdir -p "$CHUNK_DIR"

# 按 live URL 的顺序切成每块 1000 条。live 列表更新后要重新切。
if [ ! -f "$CHUNK_DIR/_split_done" ] || [ "$URLS" -nt "$CHUNK_DIR/_split_done" ]; then
  rm -f "$CHUNK_DIR"/*.json "$CHUNK_DIR/_split_done"
  "$PY" - <<'EOF'
import json
urls = json.load(open("data/text_tmp/gkg_urls_live.json"))
for k in range(0, len(urls), 1000):
    json.dump(urls[k:k + 1000], open(f"data/text_tmp/gkg_chunks/{k // 1000 + 1}.json", "w"))
print(len(urls), "urls ->", (len(urls) + 999) // 1000, "chunks")
EOF
  touch "$CHUNK_DIR/_split_done"
fi

K=$(ls "$CHUNK_DIR"/*.json | wc -l)
echo "chunks=$K"
for i in $(seq 1 $K); do
  [ -f data/text_tmp/gkg_done_$i ] && continue
  echo "=== gkg chunk $i / $K  (已完成 $(ls data/text_tmp/gkg_done_* 2>/dev/null | wc -l)) ==="
  rm -f data/text_tmp/gkg_text_$i.sqlite
  "$PY" dataset_construction/_download_articles.py --total_processes 1 --current_process 1 \
        --output_db gkg_text_$i.sqlite --input_file $CHUNK_DIR/$i.json
  status=$?
  if [ $status -ne 0 ]; then
    echo "chunk $i failed with exit $status"
    exit $status
  fi
  ok=$("$PY" - <<EOF
import sqlite3
conn = sqlite3.connect("data/text_tmp/gkg_text_$i.sqlite")
print(conn.execute("select count(*) from sites_data").fetchone()[0])
EOF
)
  echo "chunk $i saved successes=$ok"
  touch data/text_tmp/gkg_done_$i
done
