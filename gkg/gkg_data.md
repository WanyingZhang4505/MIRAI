# GKG 下载 + 筛选（Trillium）
 
分工：login node 只下载（要外网，几乎不占 CPU）；compute node 只筛选（不要外网）。两边按月流水线并行，scratch 上最多压着 2 个月的 zip。
 
## 文件放置
```
/scratch/alicezh/mirai/MIRAI/gkg/0_downlaod_gkg_data.py
/scratch/alicezh/mirai/MIRAI/gkg/0_filter_gkg.py
/scratch/alicezh/mirai/MIRAI/gkg/filter_gkg.sh
```
 
## 跑之前
1. 改 `filter_gkg.sh`：Python 环境激活方式；需要的话填 `--account`。
2. 登录 **CPU** login node（`trillium.alliancecan.ca`），不要用 trillium-gpu：GPU login node 只能把 job 提交到 GPU 节点，筛选是纯 CPU 活。先确认它能连外网：
   ```bash
   curl -I http://data.gdeltproject.org/gdeltv2/masterfilelist.txt
   ```
3. 确认 scratch 配额够放 2 个月的 zip：脚本启动时会打印总 GB 数，除以月数（约 31）就是每月大小。
 
## 先测两天
把 `0_downlaod_gkg_data.py` 里的日期临时改成 `START_DATE, END_DATE = 20160416, 20160417`，跑一次：
```bash
python gkg/0_downlaod_gkg_data.py
```
检查：
- 两个 master list 都打印 200；
- `logs/gkg_201604_*.out` 里 kept > 0、bad-column rows 接近 0；
- `data/gkg_ec/201604.ec.tsv` 里能看到 GKGRECORDID 带 `-T` 的翻译记录；
- 记下下载用时（脚本会打印小时数），除以 2、再乘以 926 天，就是总下载时长的估算。
 
**测完删掉** `data/gkg_ec/201604.ec.tsv` 和 `201604_summary.tsv`，把日期改回来；否则正式跑时 2016-04 会被当成已完成而跳过。
 
## 正式跑
```bash
tmux new -s gkg
cd /scratch/alicezh/mirai/MIRAI
python gkg/0_downlaod_gkg_data.py 2>&1 | tee -a logs/gkg_download.log
# Ctrl-b d 退出 tmux；tmux attach -t gkg 回来看
```
中断了直接重跑同一条命令：已筛完的月份跳过，已下载的文件按大小跳过。
 
## 出问题时
- **某个月筛选 job 失败**：zip 会保留。看 `data/gkg_ec/YYYYMM_summary.tsv` 和 `logs/gkg_YYYYMM_*.out`，修好后手动提交：
  `sbatch --job-name=gkg_YYYYMM --export=ALL,MONTH=YYYYMM gkg/filter_gkg.sh`
  失败的月份会一直占着"待筛"名额，超过 2 个时下载会暂停等待。
- **下载失败或缺失的文件**：记在 `data/gkg_zip/_failed.txt`。要补某个月：删掉 `data/gkg_ec/YYYYMM.ec.tsv`，再重跑下载脚本。
- **某个月下完了但没提交 job**（比如脚本刚好在那一刻崩了）：手动提交这个月。
 
## 输出
- `data/gkg_ec/YYYYMM.ec.tsv`：tab 分隔，无表头，12 列依次是 GKGRECORDID, V2.1DATE, V2SOURCECOMMONNAME, V2DOCUMENTIDENTIFIER, V2ENHANCEDTHEMES, V2ENHANCEDLOCATIONS, V2ENHANCEDPERSONS, V2ENHANCEDORGANIZATIONS, V1.5TONE, V2.1ENHANCEDDATES, V2.1AMOUNTS, V2.1TRANSLATIONINFO。
- `data/gkg_ec/YYYYMM_summary.tsv`：每个 zip 的行数、保留数、列数异常数。
 
 