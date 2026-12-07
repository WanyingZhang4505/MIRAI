#!/bin/bash
#SBATCH --account=def-cglee
#SBATCH --job-name=gdelt_download
#SBATCH --time=00:20:00
#SBATCH --nodes=1
#SBATCH --gpus-per-node=h100:1
#SBATCH --output=logs/slurm-%j.out

cd /scratch/alicezh/mirai/MIRAI/dataset_construction
source /scratch/alicezh/mirai/MIRAI/env.sh
"$CONDA_PREFIX/bin/python" 1_download_kg_data.py
