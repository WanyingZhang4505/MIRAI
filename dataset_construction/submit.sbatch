#!/bin/bash
#SBATCH --account=def-cglee
#SBATCH --job-name=gdelt_download
#SBATCH --time=00:20:00
#SBATCH --nodes=1
#SBATCH --output=logs/slurm-%j.out
# 提交后在登录节点看预计何时开始（START_TIME 列）：
#   squeue --start -u $USER
cd /scratch/alicezh/mirai/MIRAI/dataset_construction
source /home/alicezh/miniconda3/etc/profile.d/conda.sh
conda activate mirai
python 1_download_kg_data.py
