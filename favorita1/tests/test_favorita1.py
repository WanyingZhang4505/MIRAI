from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from scipy import sparse

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
PROCESSED = ROOT / "processed"
sys.path.insert(0, str(SRC))

from dataset import load_favorita1, to_torch  # noqa: E402


@pytest.fixture(scope="module")
def bundle():
    if not (PROCESSED / "y.npy").is_file():
        pytest.skip("processed outputs missing; run python src/prepare.py first")
    data = load_favorita1(PROCESSED)
    meta = json.loads((PROCESSED / "meta.json").read_text())
    checks = json.loads((PROCESSED / "checks.json").read_text())
    nodes = pd.read_parquet(PROCESSED / "nodes.parquet")
    calendar = pd.read_parquet(PROCESSED / "calendar.parquet")
    events = pd.read_parquet(PROCESSED / "events_gt.parquet")
    return {
        "data": data,
        "meta": meta,
        "checks": checks,
        "nodes": nodes,
        "calendar": calendar,
        "events": events,
    }


def test_window_and_counts(bundle):
    meta = bundle["meta"]
    cal = bundle["calendar"]
    assert meta["T"] == 910
    assert meta["window_start"] == "2015-02-18"
    assert meta["window_end"] == "2017-08-15"
    assert len(cal) == 910
    assert cal.loc[0, "date"] == "2015-02-18"
    assert cal.loc[909, "date"] == "2017-08-15"
    assert meta["n_stores"] == 54
    assert meta["n_states"] == 16
    assert meta["n_cities"] == 22
    assert meta["n_families"] == 33
    assert meta["N_leaf"] == 726


def test_node_order_and_ids(bundle):
    nodes = bundle["nodes"]
    meta = bundle["meta"]
    assert list(nodes["node_id"]) == list(range(meta["N"]))
    levels = nodes["level"].tolist()
    order = {"root": 0, "state": 1, "city": 2, "leaf": 3}
    ranks = [order[x] for x in levels]
    assert ranks == sorted(ranks)
    for level in ("state", "city", "leaf"):
        names = nodes.loc[nodes["level"] == level, "name"].tolist()
        assert names == sorted(names)
    assert int(nodes.loc[0, "parent_id"]) == -1
    assert nodes["name"].is_unique


def test_collapse_single_child(bundle):
    nodes = bundle["nodes"]
    meta = bundle["meta"]
    merged = set(meta["merged_states"])
    assert len(merged) == 12
    merged_nodes = nodes[nodes["merged_state"]]
    assert set(merged_nodes["state"]) == merged
    assert set(merged_nodes["level"]) == {"city"}
    remaining_states = set(nodes.loc[nodes["level"] == "state", "state"])
    assert remaining_states.isdisjoint(merged)
    assert len(remaining_states) == 4


def test_loader_shapes(bundle):
    data = bundle["data"]
    meta = bundle["meta"]
    T, N, N_leaf = meta["T"], meta["N"], meta["N_leaf"]
    Fg = len(meta["features"]["x_global"]["names"])
    Fs = len(meta["features"]["x_static"]["names"])
    assert data["y"].shape == (T, N)
    assert data["y"].dtype == np.float32
    assert data["x_dyn"].shape == (T, N, 3)
    assert data["x_dyn"].dtype == np.float32
    assert data["x_global"].shape == (T, Fg)
    assert data["x_global"].dtype == np.float32
    assert data["mask"].shape == (T, N)
    assert data["mask"].dtype == bool
    assert data["x_static"].shape == (N, Fs)
    assert data["x_static"].dtype == np.float32
    assert data["edge_index"].shape == (2, 2 * (N - 1))
    assert data["edge_index"].dtype == np.int64
    assert data["edge_type"].shape == (2 * (N - 1),)
    assert data["edge_type"].dtype == np.int64
    assert set(np.unique(data["edge_type"])) <= {0, 1}
    assert data["S"].shape == (N, N_leaf)
    assert sparse.isspmatrix_csr(data["S"])
    assert data["leaf_ids"].shape == (N_leaf,)
    assert data["leaf_ids"].dtype == np.int64
    assert data["scale"].shape == (N, 2)
    assert data["scale"].dtype == np.float32


def test_sales_not_all_zero(bundle):
    y = bundle["data"]["y"]
    mask = bundle["data"]["mask"]
    assert float(y.sum()) > 0
    assert bool(mask.any())
    assert float(y[:, 0].max()) > 0


def test_S_matches_grouped_sum(bundle):
    data = bundle["data"]
    y = data["y"].astype(np.float64)
    S = data["S"].astype(np.float64)
    y_leaf = y[:, data["leaf_ids"]]
    y_all = (S @ y_leaf.T).T
    np.testing.assert_allclose(y_all, y, rtol=1e-5, atol=0.2)


def test_parent_equals_children(bundle):
    data = bundle["data"]
    nodes = bundle["nodes"]
    y = data["y"].astype(np.float64)
    children = {int(i): [] for i in nodes["node_id"]}
    for nid, pid in zip(nodes["node_id"], nodes["parent_id"]):
        if int(pid) >= 0:
            children[int(pid)].append(int(nid))
    for nid, kids in children.items():
        if not kids:
            continue
        err = np.max(np.abs(y[:, nid] - y[:, kids].sum(axis=1)))
        assert err < 0.2


def test_unique_leaf_path(bundle):
    nodes = bundle["nodes"]
    parent = nodes["parent_id"].to_numpy()
    leaves = nodes.loc[nodes["is_leaf"], "node_id"].to_numpy()
    for lid in leaves:
        seen = []
        cur = int(lid)
        while cur >= 0:
            assert cur not in seen
            seen.append(cur)
            cur = int(parent[cur])
        assert seen[-1] == 0
        assert seen.count(0) == 1


def test_closed_days_and_mask(bundle):
    cal = bundle["calendar"]
    data = bundle["data"]
    christmas = cal["date"].isin(["2015-12-25", "2016-12-25"])
    newyear = cal["date"].isin(["2016-01-01", "2017-01-01"])
    assert set(cal.loc[christmas, "is_closed_day"]) == {1}
    assert set(cal.loc[newyear, "is_closed_day"]) == {1}
    t_xmas = cal.index[christmas].tolist()
    assert np.allclose(data["y"][t_xmas], 0.0)
    assert not data["mask"][t_xmas].any()


def test_leaf_mask_before_first_sale(bundle):
    nodes = bundle["nodes"]
    cal = bundle["calendar"]
    data = bundle["data"]
    date_to_t = {d: i for i, d in enumerate(cal["date"])}
    leaves = nodes[nodes["is_leaf"]]
    for r in leaves.itertuples(index=False):
        if pd.isna(r.first_sale_date) or r.first_sale_date is None:
            assert not data["mask"][:, int(r.node_id)].any()
            continue
        t0 = date_to_t[str(r.first_sale_date)[:10]]
        if t0 > 0:
            assert not data["mask"][:t0, int(r.node_id)].any()


def test_split_and_scale(bundle):
    meta = bundle["meta"]
    data = bundle["data"]
    cal = bundle["calendar"]
    t1 = meta["split"]["train"][1]
    t2 = meta["split"]["val"][1]
    assert meta["split"]["train"] == [0, t1]
    assert meta["split"]["val"] == [t1, t2]
    assert meta["split"]["test"] == [t2, meta["T"]]
    assert cal.loc[t1 - 1, "date"] == "2016-12-31"
    assert cal.loc[t1, "date"] == "2017-01-01"
    assert cal.loc[t2 - 1, "date"] == "2017-04-30"
    assert cal.loc[t2, "date"] == "2017-05-01"
    y = data["y"].astype(np.float64)
    mask = data["mask"]
    scale = data["scale"].astype(np.float64)
    for nid in range(meta["N"]):
        vals = y[:t1, nid][mask[:t1, nid]]
        if vals.size == 0:
            continue
        assert abs(scale[nid, 0] - vals.mean()) < 0.2


def test_events_gt_rules(bundle):
    events = bundle["events"]
    nodes = bundle["nodes"]
    required = [
        "event_id",
        "date",
        "t",
        "type",
        "locale",
        "locale_name",
        "description",
        "node_ids",
        "level",
        "used_as_input",
        "is_clean_label",
    ]
    for col in required:
        assert col in events.columns
    quake = events[events["description"].str.startswith("Terremoto Manabi")]
    assert len(quake) > 0
    assert not quake["used_as_input"].any()
    assert not quake["is_clean_label"].any()
    national = events[(events["locale"] == "National") & (events["type"] != "Event")]
    if len(national):
        assert set(national["used_as_input"]) <= {True}
    regional_local = events[events["locale"].isin(["Regional", "Local"])]
    assert not regional_local["used_as_input"].any()
    root = 0
    city_ids = set(nodes.loc[nodes["level"] == "city", "node_id"])
    state_or_merged = set(nodes.loc[nodes["level"] == "state", "node_id"]) | set(
        nodes.loc[nodes["merged_state"], "node_id"]
    )
    for r in events.itertuples(index=False):
        ids = list(r.node_ids)
        if r.locale == "National":
            assert ids == [root]
        elif r.locale == "Local":
            assert ids[0] in city_ids
        elif r.locale == "Regional":
            assert ids[0] in state_or_merged


def test_checks_json_passed(bundle):
    checks = bundle["checks"]
    for key, val in checks.items():
        if isinstance(val, dict) and "ok" in val:
            assert val["ok"], key
    assert checks["S_vs_grouped_sum"]["max_abs_err_float64"] < 1e-6
    assert "max_abs_err_before_cast" in checks["float_cast"]
    assert "max_rel_err_after_cast" in checks["float_cast"]


def test_join_spec(bundle):
    js = bundle["meta"]["join_spec"]
    assert js["time_origin"] == "2015-02-18T00:00:00"
    assert js["timezone"] == "America/Guayaquil"
    assert js["unit"] == "day"
    assert js["news_node_edges"]["produced_here"] is False


def test_to_torch_optional(bundle):
    torch = pytest.importorskip("torch")
    converted = to_torch(bundle["data"])
    meta = bundle["meta"]
    assert tuple(converted["y"].shape) == (meta["T"], meta["N"])
    assert converted["S"].is_sparse
    assert tuple(converted["edge_index"].shape) == (2, 2 * (meta["N"] - 1))
    assert converted["mask"].dtype == torch.bool
