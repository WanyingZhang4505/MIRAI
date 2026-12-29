#!/bin/bash
#SBATCH --account=rrg-cglee
#SBATCH --job-name=merge_clean_gkg
#SBATCH --time=00:20:00
#SBATCH --nodes=1
#SBATCH --gpus-per-node=h100:1
#SBATCH --output=logs/%x_%j.out

set -euo pipefail
source /scratch/alicezh/mirai/MIRAI/env.sh
cd /scratch/alicezh/mirai/MIRAI
"$CONDA_PREFIX/bin/python" gkg/5_merge_txt.py
"$CONDA_PREFIX/bin/python" gkg/6_clean_txt.py
