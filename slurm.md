# Slurm 作业状态

提交（在 `dataset_construction` 目录）：

```bash
sbatch submit.sbatch
```

返回 `Submitted batch job <JOBID>`。

## 看队列

```bash
squeue -u $USER
squeue -j <JOBID>
squeue --start -u $USER
```


`ST` 列：`PD` 排队，`R` 在跑，`CG` 正在退出。

## 看详情

```bash
scontrol show job <JOBID>
```

常用字段：`JobState`、`RunTime`、`TimeLimit`、`NodeList`、`StdOut`、`Reason`（排队原因）。

## 看历史（结束后也能查）

```bash
sacct -j <JOBID> --format=JobID,State,ExitCode,Elapsed,MaxRSS,NodeList
sacct -u $USER --starttime=today
sacct -u $USER -S 2026-12-20 -E 2026-12-21
```

`State`：`COMPLETED` 成功，`FAILED` 失败，`TIMEOUT` 到时，`CANCELLED` 被取消，`OUT_OF_MEMORY` 内存不够。

## 看输出

日志在 `dataset_construction/logs/slurm-<JOBID>.out`

```bash
tail -f logs/slurm-<JOBID>.out
```

## 取消

```bash
scancel <JOBID>
scancel -u $USER
```
