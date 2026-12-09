#!/bin/bash
#SBATCH --account=rrg-cglee
#SBATCH --job-name=gdelt_download
#SBATCH --time=00:30:00
#SBATCH --nodes=1
#SBATCH --gpus-per-node=h100:1
#SBATCH --output=logs/slurm-%j.out

source /scratch/alicezh/mirai/MIRAI/env.sh
cd /scratch/alicezh/mirai/MIRAI/dataset_construction
"$CONDA_PREFIX/bin/python" 2_post_cleaned_data_operation.py