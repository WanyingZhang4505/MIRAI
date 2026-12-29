"""在 Trillium CPU login node 的 tmux 里跑：只下载 GKG zip（英文流 + 翻译流），按月分批，不解压。
每下完一个月，自动 sbatch 一个筛选 job（filter_gkg.sh）；job 筛完会删掉这个月的 zip。

用法：python gkg/0_downlaod_gkg_data.py
断点续跑：直接重跑同一条命令。已筛完的月份（data/gkg_ec/YYYYMM.ec.tsv 存在）会跳过。
"""
import os, time, hashlib, subprocess, collections, requests
from concurrent.futures import ThreadPoolExecutor

START_DATE, END_DATE = 20150218, 20170831
ROOT = "/scratch/alicezh/mirai/MIRAI"
BASE = os.path.join(ROOT, "data")
ZIP_DIR = os.path.join(BASE, "gkg_zip")      # 每月一个子目录，筛完由 job 删除
EC_DIR = os.path.join(BASE, "gkg_ec")        # 筛选结果：每月一个 YYYYMM.ec.tsv
LOG_DIR = os.path.join(ROOT, "logs")
SBATCH = os.path.join(ROOT, "gkg", "filter_gkg.sh")
MASTERS = [
    "https://data.gdeltproject.org/gdeltv2/masterfilelist.txt",              # 英文流
    "https://data.gdeltproject.org/gdeltv2/masterfilelist-translation.txt",  # 翻译流（西语本地新闻）
]
WORKERS = 4          # 并发下载数；login node 是共享的，别开太大
MAX_PENDING = 31   # 不等筛选，一直下
AUTO_SUBMIT = False   # 下完一个月自动 sbatch；想手动提交就改成 False


def month_done(m):
    return os.path.exists(os.path.join(EC_DIR, f"{m}.ec.tsv"))


def pending_months():
    return sum(os.path.exists(os.path.join(ZIP_DIR, d, "_COMPLETE")) for d in os.listdir(ZIP_DIR))


def fetch(item, outdir):
    size, md5, url = item
    url = url.replace("http://", "https://", 1)
    path = os.path.join(outdir, os.path.basename(url))
    if os.path.exists(path) and os.path.getsize(path) == size:   # 已下载就跳过
        return None
    for _ in range(3):                                            # 失败重试 3 次
        try:
            with requests.get(url, stream=True, timeout=120) as r:
                if r.status_code == 404:                          # GDELT 偶尔缺文件
                    return "MISSING " + url
                if r.status_code != 200:
                    time.sleep(5)
                    continue
                h = hashlib.md5()
                with open(path + ".part", "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        h.update(chunk)
            if h.hexdigest() == md5:                              # 用 master list 里的 MD5 校验
                os.rename(path + ".part", path)
                return None
        except requests.RequestException:
            pass
        time.sleep(5)
    if os.path.exists(path + ".part"):
        os.remove(path + ".part")
    return "FAILED " + url


def main():
    for d in (ZIP_DIR, EC_DIR, LOG_DIR):
        os.makedirs(d, exist_ok=True)

    # master list 每行：大小 MD5 URL
    by_month = collections.defaultdict(list)
    for m in MASTERS:
        r = requests.get(m, timeout=300)
        print(m, r.status_code, flush=True)        # 翻译流清单不是 200 的话要先查原因
        if r.status_code != 200:
            continue
        for line in r.text.split("\n"):
            p = line.strip().split(" ")
            if len(p) != 3 or not p[2].endswith(".gkg.csv.zip"):
                continue
            day = int(os.path.basename(p[2])[:8])
            if START_DATE <= day <= END_DATE:
                by_month[str(day)[:6]].append((int(p[0]), p[1], p[2]))

    total_gb = sum(s for v in by_month.values() for s, _, _ in v) / 1e9
    print(f"{len(by_month)} months, {total_gb:.1f} GB to download in total", flush=True)

    for m in sorted(by_month):
        if month_done(m):
            print(m, "already filtered, skip", flush=True)
            continue
        outdir = os.path.join(ZIP_DIR, m)
        if os.path.exists(os.path.join(outdir, "_COMPLETE")):
            print(m, "downloaded, waiting for its filter job", flush=True)
            continue
        while pending_months() >= MAX_PENDING:     # 等筛选 job 腾出 scratch 空间
            time.sleep(120)

        os.makedirs(outdir, exist_ok=True)
        t0 = time.time()
        with ThreadPoolExecutor(WORKERS) as ex:
            bad = [x for x in ex.map(lambda it: fetch(it, outdir), by_month[m]) if x]
        gb = sum(s for s, _, _ in by_month[m]) / 1e9
        print(f"{m}: {len(by_month[m])} files, {gb:.1f} GB, {len(bad)} missing/failed, "
              f"{(time.time() - t0) / 3600:.2f} h", flush=True)
        with open(os.path.join(ZIP_DIR, "_failed.txt"), "a") as f:
            f.write("".join(x + "\n" for x in bad))
        open(os.path.join(outdir, "_COMPLETE"), "w").close()

        if AUTO_SUBMIT:
            subprocess.run(["sbatch", f"--job-name=gkg_{m}", f"--export=ALL,MONTH={m}", SBATCH], check=False)


if __name__ == "__main__":
    main()