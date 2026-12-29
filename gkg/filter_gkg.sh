#!/bin/bash
#SBATCH --account=rrg-cglee
#SBATCH --job-name=filter_gkg
#SBATCH --time=00:30:00
#SBATCH --nodes=1
#SBATCH --gpus-per-node=1
#SBATCH --output=logs/%x_%j.out

# 由 0_downlaod_gkg_data.py 自动提交：sbatch --job-name=gkg_YYYYMM --export=ALL,MONTH=YYYYMM filter_gkg.sh
# 手动提交某个月：sbatch --job-name=gkg_201604 --export=ALL,MONTH=201604 gkg/filter_gkg.sh

cd /scratch/alicezh/mirai/MIRAI
/home/alicezh/miniconda3/envs/mirai/bin/python gkg/0_filter_gkg.py "$MONTH"