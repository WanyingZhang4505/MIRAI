#!/bin/bash
cd /scratch/alicezh/mirai/MIRAI
URLS=data/text_tmp/ec_urls.json
N=$(python -c "import json;print(len(json.load(open('$URLS'))))")
K=$(( (N + 999) / 1000 ))          # 块数，每块约 1000 条
echo "N=$N, chunks=$K"

for i in $(seq 1 $K); do
  [ -f data/text_tmp/done_$i ] && continue
  echo "=== chunk $i / $K  (已完成 $(ls data/text_tmp/done_* 2>/dev/null | wc -l)) ==="
  rm -f data/text_tmp/ec_text_$i.sqlite
  python dataset_construction/_download_articles.py --total_processes $K --current_process $i \
        --output_db ec_text_$i.sqlite --input_file $URLS \
    && touch data/text_tmp/done_$i
done