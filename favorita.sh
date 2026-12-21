#!/bin/bash
#SBATCH --account=rrg-cglee
#SBATCH --job-name=favorita_date_clean
#SBATCH --time=00:30:00
#SBATCH --nodes=1
#SBATCH --gpus-per-node=h100:1
#SBATCH --output=logs/slurm-%j.out

source /scratch/alicezh/mirai/MIRAI/env.sh
cd /scratch/alicezh/mirai/MIRAI/favorita1
"$CONDA_PREFIX/bin/python" src/prepare.py
"$CONDA_PREFIX/bin/python" -m pytest tests -q