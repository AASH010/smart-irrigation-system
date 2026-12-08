"""Reproducible held-out evaluation used to choose the confidence threshold.

Re-trains the notebook's pipeline on a stratified split of ``train_data.csv``
and reports accuracy per confidence value for three input situations:

  full          every column present, as in the dataset
  assumed       only Soil Moisture + Temperature are live; Soil Humidity and
                Time are replaced by constants (the situation without context)
  sensors+ctx   the four core columns present (what the contract requires)

Run:  python 03_ai/src/evaluate_confidence.py
"""

from __future__ import annotations

import warnings
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.experimental import enable_iterative_imputer  # noqa: F401
from sklearn.impute import IterativeImputer
from sklearn.model_selection import train_test_split
from sklearn.neighbors import KNeighborsClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import MinMaxScaler

warnings.filterwarnings("ignore")

DATA = Path(__file__).resolve().parents[1] / "data" / "train_data.csv"
CORE = ["Soil Moisture", "Temperature", "Soil Humidity", "Time"]


def report(pipe, X, y, label):
    proba = pipe.predict_proba(X)
    pred, conf = proba.argmax(1), proba.max(1)
    print(f"{label}: accuracy {(pred == y.values).mean():.4f}")
    for value in sorted(set(np.round(conf, 3))):
        mask = np.round(conf, 3) == value
        print(f"   confidence {value:.3f}: n={mask.sum():5d} accuracy={(pred[mask] == y.values[mask]).mean():.4f}")


def main():
    df = pd.read_csv(DATA)
    df.columns = df.columns.str.strip()
    y = (df["Status"] == "ON").astype(int)
    X = df.drop(columns="Status")
    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.3, random_state=7, stratify=y)

    pipe = Pipeline([
        ("imputer", IterativeImputer(random_state=46)),
        ("scaler", MinMaxScaler((-1, 1))),
        ("knn", KNeighborsClassifier(n_neighbors=3)),
    ]).fit(X_train, y_train)

    report(pipe, X_test, y_test, "full")

    core = X_test.copy()
    for column in core.columns:
        if column not in CORE:
            core[column] = np.nan
    report(pipe, core, y_test, "sensors+ctx (4 core columns)")

    assumed = core.copy()
    assumed["Soil Humidity"] = X_train["Soil Humidity"].median()
    assumed["Time"] = X_train["Time"].median()
    report(pipe, assumed, y_test, "assumed (constants for Soil Humidity/Time)")


if __name__ == "__main__":
    main()
