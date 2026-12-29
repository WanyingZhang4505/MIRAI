#!/bin/bash
# 在 GPU login node 的 tmux 里跑：每 5 分钟检查一次，下完的月份提交筛选 job（每个月只交一次）
cd /scratch/alicezh/mirai/MIRAI
while true; do
  for d in data/gkg_zip/2*/; do
    m=$(basename "$d")
    if [ -f "$d/_COMPLETE" ] && [ ! -f "$d/_SUBMITTED" ]; then
      sbatch --job-name=gkg_$m --export=ALL,MONTH=$m gkg/filter_gkg.sh && touch "$d/_SUBMITTED"
    fi
  done
  sleep 300
done
