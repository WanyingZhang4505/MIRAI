#!/bin/bash
#SBATCH --account=rrg-cglee
#SBATCH --job-name=gdelt_clean
#SBATCH --time=02:00:00
#SBATCH --nodes=1
#SBATCH --gpus-per-node=h100:1
#SBATCH --output=logs/slurm-%j.out

source /scratch/alicezh/mirai/MIRAI/env.sh
cd /scratch/alicezh/mirai/MIRAI
"$CONDA_PREFIX/bin/python" dataset_construction/_download_articles.py --total_processes 1 --current_process 1 \
  --output_db ec_text.sqlite --input_file data/text_tmp/ec_urls.json