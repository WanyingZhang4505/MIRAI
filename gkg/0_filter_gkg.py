"""在 compute node 上跑（由 filter_gkg.sh 调用）：筛选一个月的 GKG zip。
保留：WEB 来源、且 V2ENHANCEDLOCATIONS 里至少一个地点 CountryCode = EC 的行；27 列里留 12 列。
成功后：写出 data/gkg_ec/YYYYMM.ec.tsv 和 YYYYMM_summary.tsv，删掉这个月的 zip。
出错、或列数不对的行太多时：不删 zip，退出码非 0，先看 summary。

用法：python gkg/0_filter_gkg.py 201604
"""
import os, sys, io, glob, zipfile, shutil, functools
from concurrent.futures import ProcessPoolExecutor

BASE = "/scratch/alicezh/mirai/MIRAI/data"
ZIP_DIR = os.path.join(BASE, "gkg_zip")
EC_DIR = os.path.join(BASE, "gkg_ec")
# 保留的列（下标从 0 开始）：GKGRECORDID, V2.1DATE, V2SOURCECOMMONNAME, V2DOCUMENTIDENTIFIER,
# V2ENHANCEDTHEMES, V2ENHANCEDLOCATIONS, V2ENHANCEDPERSONS, V2ENHANCEDORGANIZATIONS,
# V1.5TONE, V2.1ENHANCEDDATES, V2.1AMOUNTS, V2.1TRANSLATIONINFO
KEEP = [0, 1, 3, 4, 8, 10, 12, 14, 15, 16, 24, 25]
MAX_BAD_COL_SHARE = 0.01   # 列数不是 27 的行超过 1%，说明列的假设错了，不删 zip


def has_ec(locs):
    # V2ENHANCEDLOCATIONS：块之间用 ; 分隔，块内用 # 分隔，第 3 个字段是 CountryCode
    return any(len(f) > 2 and f[2] == "EC" for f in (b.split("#") for b in locs.split(";")))


def filt(zpath, partdir):
    name = os.path.basename(zpath)
    out = os.path.join(partdir, name.replace(".csv.zip", ".ec.tsv"))
    if os.path.exists(out):
        return name, "skip", 0, 0, 0
    n = badcols = 0
    rows = []
    try:
        with zipfile.ZipFile(zpath) as z, z.open(z.namelist()[0]) as fh:
            for row in io.TextIOWrapper(fh, encoding="utf-8", errors="replace"):
                if not row.strip():
                    continue
                n += 1
                c = row.rstrip("\n").split("\t")
                if len(c) != 27:
                    badcols += 1
                    continue
                if c[2] == "1" and "#EC#" in c[10] and has_ec(c[10]):   # c[2] = 1 表示 WEB
                    rows.append("\t".join(c[i] for i in KEEP))
        with open(out + ".part", "w", encoding="utf-8") as f:
            f.write("".join(r + "\n" for r in rows))
        os.rename(out + ".part", out)
        return name, "ok", n, len(rows), badcols
    except Exception as e:
        return name, "error " + repr(e), n, 0, badcols


def main():
    m = sys.argv[1]
    zipdir = os.path.join(ZIP_DIR, m)
    partdir = os.path.join(EC_DIR, "_parts", m)
    os.makedirs(partdir, exist_ok=True)
    zips = sorted(glob.glob(os.path.join(zipdir, "*.gkg.csv.zip")))
    workers = min(96, int(os.environ.get("SLURM_CPUS_ON_NODE", os.cpu_count())))

    with ProcessPoolExecutor(workers) as ex:
        res = list(ex.map(functools.partial(filt, partdir=partdir), zips, chunksize=4))

    with open(os.path.join(EC_DIR, f"{m}_summary.tsv"), "w") as f:
        f.write("file\tstatus\trows\tkept\tbad_cols\n")
        f.writelines("\t".join(map(str, r)) + "\n" for r in res)

    errors = [r for r in res if r[1].startswith("error")]
    rows, kept, bad = (sum(r[i] for r in res) for i in (2, 3, 4))
    print(f"{m}: {len(zips)} zips, {rows} rows, {kept} kept, {bad} bad-column rows, {len(errors)} errors", flush=True)

    if not zips or errors or bad > MAX_BAD_COL_SHARE * max(rows, 1):
        sys.exit("有错误、没有 zip、或列数不对的行太多：zip 已保留，先看 summary")

    tmp = os.path.join(EC_DIR, f"{m}.ec.tsv.part")
    with open(tmp, "w", encoding="utf-8") as out:
        for p in sorted(glob.glob(os.path.join(partdir, "*.ec.tsv"))):
            with open(p, encoding="utf-8") as f:
                shutil.copyfileobj(f, out)
    os.rename(tmp, os.path.join(EC_DIR, f"{m}.ec.tsv"))
    shutil.rmtree(partdir)
    shutil.rmtree(zipdir)       # 筛完删 zip，给下一个月腾空间


if __name__ == "__main__":
    main()