"""Load processed Favorita1 tensors."""

from __future__ import annotations

from pathlib import Path

import numpy as np
from scipy import sparse


ARRAY_FILES = {
    "y": "y.npy",
    "x_dyn": "x_dyn.npy",
    "x_global": "x_global.npy",
    "mask": "mask.npy",
    "x_static": "x_static.npy",
    "edge_index": "edge_index.npy",
    "edge_type": "edge_type.npy",
    "leaf_ids": "leaf_ids.npy",
    "scale": "scale.npy",
}


def load_favorita1(processed_dir):
    """Return a dict of numpy arrays (and CSR S) from processed_dir."""
    root = Path(processed_dir)
    data = {key: np.load(root / name) for key, name in ARRAY_FILES.items()}
    data["S"] = sparse.load_npz(root / "S.npz").tocsr()
    return data


def to_torch(data):
    """Convert core tensors to torch. Requires torch."""
    import torch

    out = dict(data)
    for key in ("y", "x_dyn", "x_global", "mask", "x_static", "edge_index"):
        out[key] = torch.from_numpy(np.ascontiguousarray(data[key]))
    S = data["S"].tocoo()
    indices = torch.tensor(np.vstack([S.row, S.col]), dtype=torch.int64)
    values = torch.tensor(S.data, dtype=torch.float32)
    out["S"] = torch.sparse_coo_tensor(indices, values, size=S.shape).coalesce()
    return out
