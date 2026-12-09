#!/bin/bash
#SBATCH --account=rrg-cglee
#SBATCH --job-name=gdelt_download
#SBATCH --time=01:00:00
#SBATCH --nodes=1
#SBATCH --gpus-per-node=h100:1
#SBATCH --output=logs/slurm-%j.out

cd /scratch/alicezh/mirai/MIRAI/data/kg_zip
mkdir -p ../kg_raw
find . -name "*.zip" | xargs -P 32 -I{} unzip -oq {} -d ../kg_raw

echo "zip: $(find . -name '*.zip' | wc -l)"
echo "raw: $(find ../kg_raw -type f | wc -l)"