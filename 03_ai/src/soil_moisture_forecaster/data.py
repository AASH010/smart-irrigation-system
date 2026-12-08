"""Loading a prepared dataset (``ai_dataset_simulator.prepare`` output) with integrity verification."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

from soil_moisture_forecaster.features import add_margins

SPLITS = ("train", "validation", "test")


class DatasetError(RuntimeError):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with Path(path).open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_manifest(dataset_dir: Path | str) -> dict:
    path = Path(dataset_dir) / "prepared_manifest.json"
    if not path.is_file():
        raise DatasetError(f"{dataset_dir} is not a prepared dataset (prepared_manifest.json missing)")
    return json.loads(path.read_text(encoding="utf-8"))


def verify(dataset_dir: Path | str) -> dict:
    """Refuse a dataset whose files differ from the checksums recorded when it was prepared."""
    root = Path(dataset_dir)
    manifest = read_manifest(root)
    for name, digest in manifest["checksums_sha256"].items():
        if not (root / name).is_file() or sha256(root / name) != digest:
            raise DatasetError(f"{name} does not match the dataset manifest checksum")
    return manifest


def load_split(dataset_dir: Path | str, split: str) -> pd.DataFrame:
    if split not in SPLITS:
        raise DatasetError(f"unknown split {split!r}")
    df = pd.read_csv(Path(dataset_dir) / f"{split}.csv")
    return add_margins(df)


def strided(df: pd.DataFrame, stride: int) -> pd.DataFrame:
    """Every ``stride``-th reading of each experiment (neighbouring samples are almost identical)."""
    return df if stride <= 1 else df[df["raw_seq"] % stride == 0]
