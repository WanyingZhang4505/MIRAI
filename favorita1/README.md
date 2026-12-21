# Favorita1

把 Kaggle Store Sales（`store-sales-time-series-forecasting`）处理成单棵层级树的日度 GNN 输入。新闻 embedding 不在这里计算。所有输出只写在本仓库的 `favorita1/processed/`。

## 环境

```bash
source /scratch/alicezh/mirai/MIRAI/env.sh
```

## 原始数据

把下面 5 个文件放进 `favorita1/raw/`：

- `train.csv`
- `stores.csv`
- `oil.csv`
- `holidays_events.csv`
- `transactions.csv`

如果目录为空，脚本会用 Kaggle 官方 API 下载竞赛 `store-sales-time-series-forecasting`。需要 `~/.kaggle/kaggle.json`（`chmod 600`）或环境变量 `KAGGLE_USERNAME`、`KAGGLE_KEY`。下载前请先在竞赛页面接受规则。计算节点通常没有外网，请在登录节点下载。

## 运行

```bash
source /scratch/alicezh/mirai/MIRAI/env.sh
cd /scratch/alicezh/mirai/MIRAI/favorita1
"$CONDA_PREFIX/bin/python" src/prepare.py
"$CONDA_PREFIX/bin/python" -m pytest tests -q
```

输出写在 `favorita1/processed/`。`src/dataset.py` 提供 `load_favorita1(processed_dir)`；环境里有 torch 时可用 `to_torch()`。

## 层级

`Total → state → city → city×family`。只有一个 city 的 state 默认与 city 合并（`collapse_single_child: true`）。`node_id` 是张量节点维下标，按 root、state、city、叶子排列。

时间窗为 2015-02-18 至 2017-08-15（含两端），`t=0` 对应 2015-02-18，时区 `America/Guayaquil`。
