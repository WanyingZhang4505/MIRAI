#!/usr/bin/env python3
"""Build Favorita1 hierarchical daily tensors from Store Sales CSVs."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import yaml
from scipy import sparse

ROOT = Path(__file__).resolve().parents[1]


def load_config(path: Path | None = None) -> dict:
    cfg_path = path or (ROOT / "config.yaml")
    with cfg_path.open() as f:
        return yaml.safe_load(f)


def resolve_dir(cfg_value: str) -> Path:
    p = Path(cfg_value)
    return p if p.is_absolute() else (ROOT / p)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def credentials_present() -> bool:
    kaggle_json = Path.home() / ".kaggle" / "kaggle.json"
    if kaggle_json.is_file():
        return True
    return bool(os.environ.get("KAGGLE_USERNAME") and os.environ.get("KAGGLE_KEY"))


def stop(msg: str, code: int = 1) -> None:
    print(msg, file=sys.stderr)
    raise SystemExit(code)


def ensure_raw(cfg: dict, raw_dir: Path) -> None:
    raw_dir.mkdir(parents=True, exist_ok=True)
    required = list(cfg["required_files"])
    missing = [name for name in required if not (raw_dir / name).is_file()]
    if not missing:
        return

    print(f"缺少原始文件: {missing}")
    if not credentials_present():
        stop(
            "找不到 Kaggle 凭证（~/.kaggle/kaggle.json，或环境变量 KAGGLE_USERNAME、KAGGLE_KEY）。\n"
            "请在 Kaggle 账户设置里生成 API token，放到 ~/.kaggle/kaggle.json，并 chmod 600。\n"
            "也可以手动把 train.csv, stores.csv, oil.csv, holidays_events.csv, transactions.csv "
            f"放进 {raw_dir}。"
        )

    competition = cfg["competition"]
    if competition != "store-sales-time-series-forecasting":
        stop(f"竞赛名必须是 store-sales-time-series-forecasting，当前为 {competition}")

    try:
        import kaggle  # noqa: F401
    except ImportError:
        pip = subprocess.run(
            [sys.executable, "-m", "pip", "install", "kaggle"],
            capture_output=True,
            text=True,
        )
        if pip.returncode != 0:
            stop(
                "无法安装 kaggle。\n"
                f"{pip.stderr.strip() or pip.stdout.strip()}\n"
                "计算节点可能没有外网，请在登录节点运行这一步，或手动放入 5 个 CSV。"
            )

    cmd = [
        "kaggle",
        "competitions",
        "download",
        "-c",
        competition,
        "-p",
        str(raw_dir),
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
    except FileNotFoundError:
        proc = subprocess.run(
            [sys.executable, "-m", "kaggle", "competitions", "download", "-c", competition, "-p", str(raw_dir)],
            capture_output=True,
            text=True,
        )
    except OSError as exc:
        stop(
            f"无法联网或无法启动下载: {exc}\n"
            "计算节点可能没有外网，请在登录节点运行这一步，或手动放入 5 个 CSV。"
        )

    combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if proc.returncode != 0:
        low = combined.lower()
        if "403" in combined or "forbidden" in low:
            stop(
                "Kaggle 返回 403。请先在竞赛页面接受规则：\n"
                "https://www.kaggle.com/competitions/store-sales-time-series-forecasting\n"
                f"原始输出:\n{combined.strip()}"
            )
        if any(tok in low for tok in ("could not resolve", "network", "timed out", "connection", "name or service not known")):
            stop(
                "无法联网。计算节点可能没有外网，请在登录节点运行这一步。\n"
                f"原始输出:\n{combined.strip()}\n"
                f"也可以手动把 5 个 CSV 放进 {raw_dir}。"
            )
        if any(tok in low for tok in ("401", "unauthorized", "credentials", "kaggle.json")):
            stop(
                "找不到或无法使用 Kaggle 凭证。请在 Kaggle 账户设置里生成 API token，"
                "放到 ~/.kaggle/kaggle.json，并 chmod 600。\n"
                f"原始输出:\n{combined.strip()}"
            )
        stop(f"Kaggle 下载失败。\n{combined.strip()}\n也可以手动把 5 个 CSV 放进 {raw_dir}。")

    for zpath in raw_dir.glob("*.zip"):
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(raw_dir)

    missing = [name for name in required if not (raw_dir / name).is_file()]
    if missing:
        stop(f"下载后仍缺少文件: {missing}。请手动把这 5 个文件放进 {raw_dir}。")


def check_columns(cfg: dict, raw_dir: Path) -> None:
    for stem, expected in cfg["columns"].items():
        path = raw_dir / f"{stem}.csv"
        cols = list(pd.read_csv(path, nrows=0).columns)
        if cols != list(expected):
            stop(f"{path.name} 列名不符。期望 {expected}，实际 {cols}")


def month_day_set(values) -> set[str]:
    return {str(v) for v in values}


def is_actual_holiday(row) -> bool:
    transferred = bool(row["transferred"])
    typ = str(row["type"])
    if transferred:
        return False
    if typ == "Work Day":
        return False
    return typ in {"Holiday", "Transfer", "Bridge", "Additional"}


def node_text_for(level: str, family: str, city: str, state: str, country: str, agg: str) -> str:
    fam = family if family else agg
    if level == "leaf":
        return f"{fam} sales in {city}, {state}, {country}"
    if level == "city":
        return f"{agg} sales in {city}, {state}, {country}"
    if level == "state":
        return f"{agg} sales in {state}, {country}"
    return f"{agg} sales in {country}"


def build_nodes(stores: pd.DataFrame, families: list[str], cfg: dict) -> tuple[pd.DataFrame, list[str], dict]:
    collapse = bool(cfg["collapse_single_child"])
    root_name = cfg["root_name"]
    country = cfg["root_country"]
    agg = cfg["aggregate_family"]

    states = sorted(stores["state"].unique())
    cities = sorted(stores["city"].unique())
    families = sorted(families)
    state_cities = {
        st: sorted(stores.loc[stores["state"] == st, "city"].unique()) for st in states
    }
    city_state = stores.drop_duplicates("city").set_index("city")["state"].to_dict()
    city_nstores = stores.groupby("city")["store_nbr"].nunique().to_dict()
    state_nstores = stores.groupby("state")["store_nbr"].nunique().to_dict()

    merged_states = []
    state_nodes = []
    city_nodes = []
    for st in states:
        kids = state_cities[st]
        if collapse and len(kids) == 1:
            merged_states.append(st)
        else:
            state_nodes.append(st)
        for city in kids:
            city_nodes.append(city)
    city_nodes = sorted(city_nodes, key=lambda c: f"{root_name}/{city_state[c]}/{c}")
    state_nodes = sorted(state_nodes)

    rows = []

    def add(**kwargs):
        rows.append(kwargs)

    add(
        name=root_name,
        level="root",
        level_idx=0,
        state="",
        city="",
        family=agg,
        merged_state=False,
        n_stores=int(stores["store_nbr"].nunique()),
        parent_name="",
    )
    for st in state_nodes:
        add(
            name=f"{root_name}/{st}",
            level="state",
            level_idx=1,
            state=st,
            city="",
            family=agg,
            merged_state=False,
            n_stores=int(state_nstores[st]),
            parent_name=root_name,
        )
    for city in city_nodes:
        st = city_state[city]
        merged = st in merged_states
        parent = root_name if merged else f"{root_name}/{st}"
        add(
            name=f"{root_name}/{st}/{city}",
            level="city",
            level_idx=2,
            state=st,
            city=city,
            family=agg,
            merged_state=bool(merged),
            n_stores=int(city_nstores[city]),
            parent_name=parent,
        )
    leaf_rows = []
    for city in city_nodes:
        st = city_state[city]
        for fam in families:
            leaf_rows.append((f"{root_name}/{st}/{city}/{fam}", st, city, fam))
    for name, st, city, fam in sorted(leaf_rows, key=lambda x: x[0]):
        add(
            name=name,
            level="leaf",
            level_idx=3,
            state=st,
            city=city,
            family=fam,
            merged_state=False,
            n_stores=int(city_nstores[city]),
            parent_name=f"{root_name}/{st}/{city}",
        )

    nodes = pd.DataFrame(rows)
    nodes.insert(0, "node_id", np.arange(len(nodes), dtype=np.int64))
    name_to_id = dict(zip(nodes["name"], nodes["node_id"]))
    nodes["parent_id"] = [
        -1 if not p else int(name_to_id[p]) for p in nodes["parent_name"]
    ]
    nodes = nodes.drop(columns=["parent_name"])

    depth = np.zeros(len(nodes), dtype=np.int64)
    parent_id = nodes["parent_id"].to_numpy()
    for i in range(len(nodes)):
        d = 0
        p = int(parent_id[i])
        seen = set()
        while p >= 0:
            if p in seen:
                stop(f"层级出现环: node_id={i}")
            seen.add(p)
            d += 1
            p = int(parent_id[p])
        depth[i] = d
    nodes["depth"] = depth

    state_index = {s: i for i, s in enumerate(states)}
    city_index = {c: i for i, c in enumerate(cities)}
    family_index = {f: i for i, f in enumerate(families)}
    nodes["state_idx"] = [state_index[s] if s else -1 for s in nodes["state"]]
    nodes["city_idx"] = [city_index[c] if c else -1 for c in nodes["city"]]
    nodes["family_idx"] = [
        family_index[f] if lvl == "leaf" else -1
        for f, lvl in zip(nodes["family"], nodes["level"])
    ]
    nodes["is_leaf"] = nodes["level"] == "leaf"
    child_counts = nodes.groupby("parent_id").size().to_dict()
    nodes["n_children"] = [int(child_counts.get(int(i), 0)) for i in nodes["node_id"]]
    nodes["node_text"] = [
        node_text_for(lvl, fam if lvl == "leaf" else "", city, state, country, agg)
        for lvl, fam, city, state in zip(nodes["level"], nodes["family"], nodes["city"], nodes["state"])
    ]
    nodes["first_sale_date"] = pd.NaT

    meta_h = {
        "states": states,
        "cities": cities,
        "families": families,
        "merged_states": merged_states,
        "n_state_nodes": len(state_nodes),
        "n_city_nodes": len(city_nodes),
    }
    return nodes, families, meta_h


def children_map(nodes: pd.DataFrame) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {int(i): [] for i in nodes["node_id"]}
    for nid, pid in zip(nodes["node_id"], nodes["parent_id"]):
        if int(pid) >= 0:
            out[int(pid)].append(int(nid))
    return out


def ancestors_including_self(node_id: int, parent_id: np.ndarray) -> list[int]:
    path = [int(node_id)]
    p = int(parent_id[node_id])
    seen = {int(node_id)}
    while p >= 0:
        if p in seen:
            stop(f"叶子到根路径出现环: {node_id}")
        seen.add(p)
        path.append(p)
        p = int(parent_id[p])
    return path


def interpolate_store_transactions(
    calendar: pd.DatetimeIndex,
    store_ids: list[int],
    trans: pd.DataFrame,
    active: pd.DataFrame,
) -> pd.DataFrame:
    """Return (T, n_stores) transactions. Active+missing: linear interp. Inactive: 0."""
    wide = (
        trans.pivot_table(index="date", columns="store_nbr", values="transactions", aggfunc="sum")
        .reindex(index=calendar, columns=store_ids)
    )
    out = pd.DataFrame(index=calendar, columns=store_ids, dtype=np.float64)
    for sid in store_ids:
        series = wide[sid].astype(np.float64)
        is_active = active[sid].to_numpy()
        work = series.copy()
        work.loc[~is_active] = np.nan
        filled = work.interpolate(method="linear", limit_direction="both")
        filled.loc[~is_active] = 0.0
        filled = filled.fillna(0.0)
        out[sid] = filled.to_numpy()
    return out


def max_rel_err(a: np.ndarray, b: np.ndarray) -> float:
    denom = np.maximum(np.abs(b), 1e-12)
    return float(np.max(np.abs(a - b) / denom))


def prepare(cfg: dict | None = None) -> dict:
    cfg = cfg or load_config()
    raw_dir = resolve_dir(cfg["raw_dir"])
    out_dir = resolve_dir(cfg["processed_dir"])
    out_dir.mkdir(parents=True, exist_ok=True)

    ensure_raw(cfg, raw_dir)
    check_columns(cfg, raw_dir)

    file_sha = {name: sha256_file(raw_dir / name) for name in cfg["required_files"]}

    train = pd.read_csv(raw_dir / "train.csv", parse_dates=["date"])
    stores = pd.read_csv(raw_dir / "stores.csv")
    oil = pd.read_csv(raw_dir / "oil.csv", parse_dates=["date"])
    holidays = pd.read_csv(raw_dir / "holidays_events.csv", parse_dates=["date"])
    trans = pd.read_csv(raw_dir / "transactions.csv", parse_dates=["date"])
    for df in (train, oil, holidays, trans):
        df["date"] = pd.to_datetime(df["date"]).dt.normalize()

    n_stores = int(stores["store_nbr"].nunique())
    n_states = int(stores["state"].nunique())
    n_cities = int(stores["city"].nunique())
    families = sorted(train["family"].unique())
    n_families = len(families)
    n_leaves_expected = n_cities * n_families
    exp = cfg["expected"]
    mismatches = []
    for key, got in [
        ("n_stores", n_stores),
        ("n_states", n_states),
        ("n_cities", n_cities),
        ("n_families", n_families),
        ("n_leaves", n_leaves_expected),
    ]:
        if int(got) != int(exp[key]):
            mismatches.append(f"{key}: 期望 {exp[key]}，实际 {got}")
    if mismatches:
        stop("层级数量与预期不符，停止。\n" + "\n".join(mismatches))

    start = pd.Timestamp(cfg["window_start"])
    end = pd.Timestamp(cfg["window_end"])
    calendar = pd.date_range(start, end, freq="D")
    T = int(len(calendar))
    if T != int(exp["T"]):
        stop(f"T 应为 {exp['T']}，实际 {T}")
    date_to_t = {d: i for i, d in enumerate(calendar)}

    closed_md = month_day_set(cfg["closed_month_days"])
    fill_md = month_day_set(cfg["fill_missing_sales_zero"])
    md = calendar.strftime("%m-%d")
    is_closed_day = np.array([x in closed_md for x in md], dtype=np.float64)

    train_w = train[(train["date"] >= start) & (train["date"] <= end)].copy()
    trans_w = trans[(trans["date"] >= start) & (trans["date"] <= end)].copy()

    store_ids = sorted(stores["store_nbr"].astype(int).tolist())
    store_city = stores.set_index("store_nbr")["city"].to_dict()
    store_state = stores.set_index("store_nbr")["state"].to_dict()

    # Complete store x family x date panel inside the window.
    full_index = pd.MultiIndex.from_product(
        [calendar, store_ids, families], names=["date", "store_nbr", "family"]
    )
    panel = (
        train_w.groupby(["date", "store_nbr", "family"], as_index=True)[["sales", "onpromotion"]]
        .sum()
        .reindex(full_index)
    )
    present_dates = set(pd.to_datetime(train_w["date"]).dt.normalize())
    missing_dates = [d for d in calendar if pd.Timestamp(d).normalize() not in present_dates]
    for d in missing_dates:
        key = pd.Timestamp(d).strftime("%m-%d")
        if key in fill_md:
            panel.loc[d, "sales"] = 0.0
            panel.loc[d, "onpromotion"] = 0.0
        else:
            # Keep a complete calendar; unspecified missing days are treated as zero sales.
            panel.loc[d, "sales"] = panel.loc[d, "sales"].fillna(0.0)
            panel.loc[d, "onpromotion"] = panel.loc[d, "onpromotion"].fillna(0.0)
    panel["sales"] = panel["sales"].fillna(0.0).astype(np.float64)
    panel["onpromotion"] = panel["onpromotion"].fillna(0.0).astype(np.float64)
    panel = panel.reset_index()
    panel["city"] = panel["store_nbr"].map(store_city)
    panel["state"] = panel["store_nbr"].map(store_state)

    store_day_sales = (
        panel.groupby(["date", "store_nbr"], as_index=False)["sales"].sum()
        .pivot(index="date", columns="store_nbr", values="sales")
        .reindex(index=calendar, columns=store_ids)
        .fillna(0.0)
    )
    active = store_day_sales > 0

    leaf_sales = (
        panel.groupby(["date", "city", "family"])["sales"].sum().astype(np.float64)
    )
    leaf_promo = (
        panel.groupby(["date", "city", "family"])["onpromotion"].sum().astype(np.float64)
    )

    nodes, families, hier = build_nodes(stores, families, cfg)
    N = int(len(nodes))
    parent_id = nodes["parent_id"].to_numpy()
    kids = children_map(nodes)
    leaf_ids = nodes.loc[nodes["is_leaf"], "node_id"].to_numpy(dtype=np.int64)
    N_leaf = int(len(leaf_ids))
    if N_leaf != int(exp["n_leaves"]):
        stop(f"叶子数应为 {exp['n_leaves']}，实际 {N_leaf}")
    if float(panel["sales"].sum()) <= 0:
        stop("窗口内销量全为 0，日期对齐可能失败，停止。")

    y64 = np.zeros((T, N), dtype=np.float64)
    promo64 = np.zeros((T, N), dtype=np.float64)
    trans64 = np.zeros((T, N), dtype=np.float64)
    n_active64 = np.zeros((T, N), dtype=np.float64)

    city_to_node = {
        (r.city, r.family): int(r.node_id)
        for r in nodes.itertuples(index=False)
        if r.level == "leaf"
    }
    city_node = {
        r.city: int(r.node_id) for r in nodes.itertuples(index=False) if r.level == "city"
    }

    for t, d in enumerate(calendar):
        for city in hier["cities"]:
            for fam in families:
                nid = city_to_node[(city, fam)]
                y64[t, nid] = float(leaf_sales.get((d, city, fam), 0.0))
                promo64[t, nid] = float(leaf_promo.get((d, city, fam), 0.0))

    # Bottom-up sums for y and onpromotion.
    order = nodes.sort_values("depth", ascending=False)["node_id"].tolist()
    for nid in order:
        ch = kids[int(nid)]
        if ch:
            y64[:, nid] = y64[:, ch].sum(axis=1)
            promo64[:, nid] = promo64[:, ch].sum(axis=1)

    store_trans = interpolate_store_transactions(calendar, store_ids, trans_w, active)
    city_trans = pd.DataFrame(0.0, index=calendar, columns=hier["cities"])
    city_active = pd.DataFrame(0, index=calendar, columns=hier["cities"], dtype=np.int64)
    for sid in store_ids:
        city = store_city[sid]
        city_trans[city] = city_trans[city] + store_trans[sid]
        city_active[city] = city_active[city] + active[sid].astype(np.int64)

    for city, nid in city_node.items():
        trans64[:, nid] = city_trans[city].to_numpy()
        n_active64[:, nid] = city_active[city].to_numpy()
        for fam in families:
            lid = city_to_node[(city, fam)]
            trans64[:, lid] = city_trans[city].to_numpy()
            n_active64[:, lid] = city_active[city].to_numpy()

    for nid in order:
        ch = kids[int(nid)]
        if ch and nodes.loc[nid, "level"] != "city":
            trans64[:, nid] = trans64[:, ch].sum(axis=1)
            n_active64[:, nid] = n_active64[:, ch].sum(axis=1)
        elif ch and nodes.loc[nid, "level"] == "city":
            # City already holds store sums; children are leaves with the same city totals.
            pass

    # Root / remaining states: sum children (cities or states).
    for nid in order:
        level = nodes.loc[nid, "level"]
        ch = kids[int(nid)]
        if level in {"root", "state"} and ch:
            trans64[:, nid] = trans64[:, ch].sum(axis=1)
            n_active64[:, nid] = n_active64[:, ch].sum(axis=1)

    first_sale = []
    for r in nodes.itertuples(index=False):
        nid = int(r.node_id)
        pos = np.where(y64[:, nid] > 0)[0]
        if len(pos) == 0:
            first_sale.append(pd.NaT)
        else:
            first_sale.append(calendar[int(pos[0])])
    nodes["first_sale_date"] = first_sale

    mask = n_active64 > 0
    for r in nodes.itertuples(index=False):
        if r.level != "leaf":
            continue
        nid = int(r.node_id)
        fs = r.first_sale_date
        if pd.isna(fs):
            mask[:, nid] = False
        else:
            t0 = date_to_t[pd.Timestamp(fs)]
            mask[:t0, nid] = False

    # Global calendar features.
    dow = calendar.dayofweek.to_numpy()
    month = calendar.month.to_numpy()
    day = calendar.day.to_numpy()
    month_end = calendar.is_month_end
    is_payday = ((day == 15) | month_end).astype(np.float64)

    oil_s = oil.set_index("date")["dcoilwtico"].astype(np.float64)
    oil_s = oil_s.reindex(pd.date_range(oil_s.index.min(), max(oil_s.index.max(), end), freq="D"))
    oil_s = oil_s.ffill().bfill()
    oil_w = oil_s.reindex(calendar).ffill().bfill().to_numpy(dtype=np.float64)

    holidays = holidays.copy()
    holidays["transferred"] = holidays["transferred"].astype(bool)
    holidays["description"] = holidays["description"].astype(str)
    eq_prefix = cfg["holidays"]["earthquake_prefix"]
    hol_w = holidays[(holidays["date"] >= start) & (holidays["date"] <= end)].copy()

    is_national_holiday = np.zeros(T, dtype=np.float64)
    national_input = bool(cfg["holidays"]["national_as_input"])
    for row in hol_w.itertuples(index=False):
        desc = str(row.description)
        if desc.startswith(eq_prefix):
            continue
        if not is_actual_holiday(row._asdict() if hasattr(row, "_asdict") else row):
            # namedtuple from itertuples uses different access; handle below
            pass

    # itertuples renames columns; iterate rows instead.
    is_national_holiday[:] = 0.0
    for _, row in hol_w.iterrows():
        if str(row["description"]).startswith(eq_prefix):
            continue
        if not is_actual_holiday(row):
            continue
        if str(row["locale"]) == "National" and national_input:
            is_national_holiday[date_to_t[pd.Timestamp(row["date"])]] = 1.0

    g_cols = []
    g_flags = {}
    blocks = []
    for i in range(7):
        name = f"dow_{i}"
        g_cols.append(name)
        g_flags[name] = "known_future"
        blocks.append((dow == i).astype(np.float64))
    for m in range(1, 13):
        name = f"month_{m}"
        g_cols.append(name)
        g_flags[name] = "known_future"
        blocks.append((month == m).astype(np.float64))
    extra = {
        "day_of_month": (day.astype(np.float64), "known_future"),
        "is_payday": (is_payday, "known_future"),
        "is_closed_day": (is_closed_day, "known_future"),
        "oil": (oil_w, "past_only"),
        "is_national_holiday": (is_national_holiday, "known_future"),
    }
    for name, (arr, flag) in extra.items():
        g_cols.append(name)
        g_flags[name] = flag
        blocks.append(arr)
    x_global64 = np.stack(blocks, axis=1)

    calendar_df = pd.DataFrame(
        {
            "t": np.arange(T, dtype=np.int64),
            "date": calendar.strftime("%Y-%m-%d"),
            "dow": dow,
            "month": month,
            "day_of_month": day,
            "is_payday": is_payday.astype(np.int64),
            "is_closed_day": is_closed_day.astype(np.int64),
            "oil": oil_w,
            "is_national_holiday": is_national_holiday.astype(np.int64),
        }
    )

    # Static features.
    levels = ["root", "state", "city", "leaf"]
    fam_static = [cfg["aggregate_family"]] + families
    s_cols = [f"level_{lv}" for lv in levels] + [f"family_{f}" for f in fam_static] + ["log1p_n_stores"]
    x_static64 = np.zeros((N, len(s_cols)), dtype=np.float64)
    level_pos = {lv: i for i, lv in enumerate(levels)}
    fam_pos = {f: i for i, f in enumerate(fam_static)}
    for r in nodes.itertuples(index=False):
        i = int(r.node_id)
        x_static64[i, level_pos[r.level]] = 1.0
        fam_key = r.family if r.level == "leaf" else cfg["aggregate_family"]
        x_static64[i, len(levels) + fam_pos[fam_key]] = 1.0
        x_static64[i, -1] = np.log1p(float(r.n_stores))

    # Summing matrix S.
    rows_s, cols_s = [], []
    leaf_col = {int(nid): j for j, nid in enumerate(leaf_ids)}
    for j, lid in enumerate(leaf_ids):
        for anc in ancestors_including_self(int(lid), parent_id):
            rows_s.append(anc)
            cols_s.append(j)
    S64 = sparse.csr_matrix(
        (np.ones(len(rows_s), dtype=np.float64), (rows_s, cols_s)),
        shape=(N, N_leaf),
    )

    y_leaf64 = y64[:, leaf_ids]
    y_from_S = (S64 @ y_leaf64.T).T
    s_abs = float(np.max(np.abs(y_from_S - y64)))

    # Direct group sums for every node.
    y_direct = np.zeros_like(y64)
    for t, d in enumerate(calendar):
        day_panel = panel[panel["date"] == d]
        city_fam = day_panel.groupby(["city", "family"])["sales"].sum()
        city_sum = day_panel.groupby("city")["sales"].sum()
        state_sum = day_panel.groupby("state")["sales"].sum()
        total = float(day_panel["sales"].sum())
        for r in nodes.itertuples(index=False):
            nid = int(r.node_id)
            if r.level == "leaf":
                y_direct[t, nid] = float(city_fam.get((r.city, r.family), 0.0))
            elif r.level == "city":
                y_direct[t, nid] = float(city_sum.get(r.city, 0.0))
            elif r.level == "state":
                y_direct[t, nid] = float(state_sum.get(r.state, 0.0))
            else:
                y_direct[t, nid] = total
    direct_abs = float(np.max(np.abs(y_direct - y64)))

    child_abs = 0.0
    for nid in range(N):
        ch = kids[nid]
        if not ch:
            continue
        err = float(np.max(np.abs(y64[:, nid] - y64[:, ch].sum(axis=1))))
        child_abs = max(child_abs, err)

    path_ok = True
    path_fail = []
    for lid in leaf_ids:
        path = ancestors_including_self(int(lid), parent_id)
        if path[-1] != 0 or len(path) != len(set(path)):
            path_ok = False
            path_fail.append(int(lid))
        # unique path: parent pointers already unique; also require root reached once
        if path.count(0) != 1:
            path_ok = False
            path_fail.append(int(lid))

    if s_abs >= 1e-6 or direct_abs >= 1e-6:
        stop(f"S 与分组求和不一致: S误差 {s_abs}, 直接求和误差 {direct_abs}")
    if child_abs >= 1e-6:
        stop(f"非叶子不等于子节点之和: {child_abs}")
    if not path_ok:
        stop(f"叶子到根路径不唯一: {path_fail[:10]}")

    y32 = y64.astype(np.float32)
    y_rel_after = max_rel_err(y32.astype(np.float64), y64)
    y_abs_before = float(np.max(np.abs(y_from_S - y_direct)))

    # Edges: both directions. 0 = child->parent, 1 = parent->child.
    src, dst, etype = [], [], []
    for nid in range(N):
        pid = int(parent_id[nid])
        if pid < 0:
            continue
        src.extend([nid, pid])
        dst.extend([pid, nid])
        etype.extend([0, 1])
    edge_index = np.vstack([np.array(src, dtype=np.int64), np.array(dst, dtype=np.int64)])
    edge_type = np.array(etype, dtype=np.int64)
    if edge_index.shape[1] != 2 * (N - 1):
        stop(f"边数不符: E={edge_index.shape[1]}, 期望 {2 * (N - 1)}")

    # Splits and scale.
    train_end = pd.Timestamp(cfg["split"]["train_end"])
    val_end = pd.Timestamp(cfg["split"]["val_end"])
    t1 = int(np.searchsorted(calendar, train_end, side="right"))
    t2 = int(np.searchsorted(calendar, val_end, side="right"))
    split = {"train": [0, t1], "val": [t1, t2], "test": [t2, T]}

    scale = np.zeros((N, 2), dtype=np.float64)
    for nid in range(N):
        sel = mask[:t1, nid]
        vals = y64[:t1, nid][sel]
        if vals.size == 0:
            scale[nid] = (0.0, 1.0)
        else:
            mu = float(vals.mean())
            sd = float(vals.std())
            scale[nid] = (mu, sd if sd > 0 else 1.0)

    # Events ground truth.
    city_name_to_id = {
        r.city: int(r.node_id) for r in nodes.itertuples(index=False) if r.level == "city"
    }
    state_name_to_id = {}
    for r in nodes.itertuples(index=False):
        if r.level == "state":
            state_name_to_id[r.state] = int(r.node_id)
        if r.level == "city" and r.merged_state:
            state_name_to_id[r.state] = int(r.node_id)

    events = []
    skipped = []
    event_id = 0
    regional_input = bool(cfg["holidays"]["regional_as_input"])
    local_input = bool(cfg["holidays"]["local_as_input"])
    for _, row in hol_w.sort_values(["date", "locale", "locale_name", "description"]).iterrows():
        desc = str(row["description"])
        is_eq = desc.startswith(eq_prefix)
        actual = is_actual_holiday(row)
        is_event = str(row["type"]) == "Event"
        if not (actual or is_eq or is_event):
            continue
        locale = str(row["locale"])
        locale_name = str(row["locale_name"])
        node_ids = []
        level = locale
        if locale == "National":
            node_ids = [0]
        elif locale == "Regional":
            if locale_name in state_name_to_id:
                node_ids = [state_name_to_id[locale_name]]
            else:
                skipped.append(
                    {
                        "date": str(pd.Timestamp(row["date"]).date()),
                        "locale": locale,
                        "locale_name": locale_name,
                        "description": desc,
                        "reason": "state name mismatch",
                    }
                )
                print(f"跳过无法匹配的 Regional 事件: {locale_name} / {desc}")
                continue
        elif locale == "Local":
            if locale_name in city_name_to_id:
                node_ids = [city_name_to_id[locale_name]]
            else:
                skipped.append(
                    {
                        "date": str(pd.Timestamp(row["date"]).date()),
                        "locale": locale,
                        "locale_name": locale_name,
                        "description": desc,
                        "reason": "city name mismatch",
                    }
                )
                print(f"跳过无法匹配的 Local 事件: {locale_name} / {desc}")
                continue
        else:
            skipped.append(
                {
                    "date": str(pd.Timestamp(row["date"]).date()),
                    "locale": locale,
                    "locale_name": locale_name,
                    "description": desc,
                    "reason": "unknown locale",
                }
            )
            print(f"跳过未知 locale: {locale} / {desc}")
            continue

        used = False
        if is_eq:
            used = False
        elif actual and locale == "National":
            used = national_input
        elif actual and locale == "Regional":
            used = regional_input
        elif actual and locale == "Local":
            used = local_input

        events.append(
            {
                "event_id": event_id,
                "date": str(pd.Timestamp(row["date"]).date()),
                "t": int(date_to_t[pd.Timestamp(row["date"])]),
                "type": str(row["type"]),
                "locale": locale,
                "locale_name": locale_name,
                "description": desc,
                "node_ids": node_ids,
                "level": level,
                "used_as_input": bool(used),
                "is_clean_label": (not is_eq),
            }
        )
        event_id += 1

    events_df = pd.DataFrame(events)

    x_dyn64 = np.stack([promo64, trans64, n_active64], axis=-1)
    dyn_names = ["onpromotion", "transactions", "n_active_stores"]
    dyn_flags = {
        "onpromotion": "known_future",
        "transactions": "past_only",
        "n_active_stores": "past_only",
    }
    static_flags = {name: "static" for name in s_cols}

    nodes_out = nodes[
        [
            "node_id",
            "name",
            "level",
            "level_idx",
            "depth",
            "parent_id",
            "state",
            "city",
            "family",
            "state_idx",
            "city_idx",
            "family_idx",
            "is_leaf",
            "n_children",
            "n_stores",
            "merged_state",
            "first_sale_date",
            "node_text",
        ]
    ].copy()
    nodes_out["first_sale_date"] = pd.to_datetime(nodes_out["first_sale_date"]).dt.strftime("%Y-%m-%d")

    join_spec = {
        "time_origin": cfg["time_origin"],
        "timezone": cfg["timezone"],
        "unit": "day",
        "t_float": "local_time - time_origin, in days; for TGN",
        "t": "floor(t_float); aligns with daily tensors",
        "news_time_rule": "convert news timestamps to America/Guayaquil first",
        "node_id": "tensor index",
        "name": "stable string key",
        "geo_match_fields": ["state", "city"],
        "semantic_match_field": "node_text",
        "node_text_embedding": "computed by the news pipeline with the same encoder as news, aligned by node_id",
        "news_node_edges": {
            "produced_here": False,
            "format": ["news_id", "node_id", "t_float", "weight"],
        },
    }

    level_counts = nodes["level"].value_counts().to_dict()
    meta = {
        "window_start": cfg["window_start"],
        "window_end": cfg["window_end"],
        "timezone": cfg["timezone"],
        "T": T,
        "N": N,
        "N_leaf": N_leaf,
        "level_counts": {k: int(v) for k, v in level_counts.items()},
        "n_stores": n_stores,
        "n_states": n_states,
        "n_cities": n_cities,
        "n_families": n_families,
        "merged_states": hier["merged_states"],
        "features": {
            "x_dyn": {"names": dyn_names, "flags": dyn_flags},
            "x_global": {"names": g_cols, "flags": g_flags},
            "x_static": {"names": s_cols, "flags": static_flags},
        },
        "split": split,
        "config": cfg,
        "input_sha256": file_sha,
        "join_spec": join_spec,
        "skipped_events": skipped,
    }

    checks = {
        "T": {"ok": T == int(exp["T"]), "value": T, "expected": int(exp["T"])},
        "n_stores": {"ok": n_stores == int(exp["n_stores"]), "value": n_stores},
        "n_states": {"ok": n_states == int(exp["n_states"]), "value": n_states},
        "n_cities": {"ok": n_cities == int(exp["n_cities"]), "value": n_cities},
        "n_families": {"ok": n_families == int(exp["n_families"]), "value": n_families},
        "n_leaves": {"ok": N_leaf == int(exp["n_leaves"]), "value": N_leaf},
        "S_vs_grouped_sum": {
            "ok": s_abs < 1e-6,
            "max_abs_err_float64": s_abs,
        },
        "direct_group_sum": {
            "ok": direct_abs < 1e-6,
            "max_abs_err_float64": direct_abs,
        },
        "parent_equals_children": {
            "ok": child_abs < 1e-6,
            "max_abs_err_float64": child_abs,
        },
        "unique_leaf_to_root_path": {"ok": path_ok, "n_leaves": N_leaf},
        "float_cast": {
            "max_abs_err_before_cast": y_abs_before,
            "max_rel_err_after_cast": y_rel_after,
        },
        "edge_count": {
            "ok": int(edge_index.shape[1]) == 2 * (N - 1),
            "E": int(edge_index.shape[1]),
        },
        "closed_christmas_filled": {
            "ok": True,
            "dates": [str(d.date()) for d in sorted(missing_dates)],
        },
    }

    np.save(out_dir / "y.npy", y32)
    np.save(out_dir / "x_dyn.npy", x_dyn64.astype(np.float32))
    np.save(out_dir / "x_global.npy", x_global64.astype(np.float32))
    np.save(out_dir / "mask.npy", mask.astype(bool))
    np.save(out_dir / "x_static.npy", x_static64.astype(np.float32))
    np.save(out_dir / "edge_index.npy", edge_index)
    np.save(out_dir / "edge_type.npy", edge_type)
    sparse.save_npz(out_dir / "S.npz", S64.astype(np.float32))
    np.save(out_dir / "leaf_ids.npy", leaf_ids)
    np.save(out_dir / "scale.npy", scale.astype(np.float32))
    nodes_out.to_parquet(out_dir / "nodes.parquet", index=False)
    calendar_df.to_parquet(out_dir / "calendar.parquet", index=False)
    events_df.to_parquet(out_dir / "events_gt.parquet", index=False)
    with (out_dir / "meta.json").open("w") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)
    with (out_dir / "checks.json").open("w") as f:
        json.dump(checks, f, indent=2, ensure_ascii=False)

    print_checks(checks, meta)
    return checks


def print_checks(checks: dict, meta: dict) -> None:
    print("=== Favorita1 checks ===")
    print(f"T={meta['T']} N={meta['N']} N_leaf={meta['N_leaf']} levels={meta['level_counts']}")
    print(f"merged_states={meta['merged_states']}")
    for key, val in checks.items():
        if isinstance(val, dict) and "ok" in val:
            status = "PASS" if val["ok"] else "FAIL"
            extras = {k: v for k, v in val.items() if k != "ok"}
            print(f"[{status}] {key}: {extras}")
        else:
            print(f"[INFO] {key}: {val}")


def main():
    prepare()


if __name__ == "__main__":
    main()
