"""Load the trusted KNN artifact and the feature contract.

``joblib.load`` executes pickled code, so the artifact is only loaded when
its SHA-256 matches the value pinned in ``feature_contract.json`` and it
lives inside the models directory. Version drift between training and
runtime (scikit-learn) is reported and, by default, refused.
"""

from __future__ import annotations

import hashlib
import json
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .schemas import FeatureContract, FeatureSpec, ModelCompatibilityError, ModelLoadError

CONTRACT_FILENAME = "feature_contract.json"


@dataclass
class LoadedModel:
    pipeline: Any
    contract: FeatureContract
    sha256: str
    trained_sklearn_version: str
    runtime_sklearn_version: str
    warnings: list[str] = field(default_factory=list)


def load_contract(models_dir: Path, filename: str = CONTRACT_FILENAME) -> FeatureContract:
    path = Path(models_dir) / filename
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelLoadError(f"Cannot read feature contract {path}: {exc}") from exc

    try:
        features = tuple(
            FeatureSpec(
                name=item["name"],
                source_type=item["source"]["type"],
                source_key=item["source"].get("key"),
                required=bool(item["required"]),
                include_in_inference=bool(item["include_in_inference"]),
                unit=item.get("unit", ""),
                verification=item.get("verification", ""),
                training_range=tuple(item["training_range"]) if item.get("training_range") else None,
                note=item.get("note", ""),
            )
            for item in raw["features"]
        )
        contract = FeatureContract(
            contract_version=int(raw["contract_version"]),
            model_name=raw["model_name"],
            model_file=raw["model_file"],
            model_sha256=raw["model_sha256"],
            trained_sklearn_version=raw["trained_sklearn_version"],
            classes=tuple(raw["classes"]),
            confidence_semantics=raw.get("confidence_semantics", ""),
            features=features,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ModelLoadError(f"Malformed feature contract: {exc}") from exc

    for feature in contract.features:
        if feature.source_type not in {"sensor", "context", "unavailable"}:
            raise ModelLoadError(f"Unknown source type for {feature.name!r}: {feature.source_type!r}")
    return contract


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _major_minor(version: str) -> tuple[str, str]:
    parts = version.split(".")
    return parts[0], parts[1] if len(parts) > 1 else "0"


def load_model(models_dir: Path, *, strict_version: bool = True, allow_unverified: bool = False) -> LoadedModel:
    models_dir = Path(models_dir).resolve()
    contract = load_contract(models_dir)

    model_path = (models_dir / contract.model_file).resolve()
    if models_dir not in model_path.parents:
        raise ModelLoadError("Model file must live inside the models directory.")
    if not model_path.is_file():
        raise ModelLoadError(f"Model file not found: {model_path.name}")

    actual = sha256_file(model_path)
    if actual != contract.model_sha256 and not allow_unverified:
        raise ModelLoadError(
            "Model hash does not match the contract (refusing to load an untrusted pickle). "
            f"expected {contract.model_sha256[:12]}..., found {actual[:12]}..."
        )

    try:
        import joblib
        import sklearn
    except ImportError as exc:  # pragma: no cover - environment problem
        raise ModelLoadError(f"scikit-learn/joblib are not installed: {exc}") from exc

    notes: list[str] = []
    if actual != contract.model_sha256:
        notes.append("model hash NOT verified (allow_unverified)")

    runtime_version = sklearn.__version__
    if _major_minor(runtime_version) != _major_minor(contract.trained_sklearn_version):
        message = (
            f"scikit-learn {runtime_version} differs from the training version "
            f"{contract.trained_sklearn_version}"
        )
        if strict_version:
            raise ModelCompatibilityError(message + " (pin scikit-learn or retrain; set AI_STRICT_SKLEARN_VERSION=0 to override)")
        notes.append(message)

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        try:
            bundle = joblib.load(model_path)
        except Exception as exc:  # noqa: BLE001
            raise ModelLoadError(f"Could not load the model: {type(exc).__name__}: {exc}") from exc
    notes.extend(sorted({str(w.message).splitlines()[0][:160] for w in caught if "version" in str(w.message).lower()}))

    if not isinstance(bundle, dict) or not {"pipeline", "features", "classes"} <= set(bundle):
        raise ModelLoadError("Model bundle must contain 'pipeline', 'features' and 'classes'.")

    if [str(name) for name in bundle["features"]] != contract.names:
        raise ModelLoadError("Model feature names/order do not match the feature contract.")

    classes = tuple(str(c) for c in bundle["classes"])
    if classes != contract.classes:
        raise ModelLoadError(f"Unexpected class order {classes}; expected {contract.classes}.")

    pipeline = bundle["pipeline"]
    if list(getattr(pipeline, "classes_", [])) != list(range(len(classes))):
        raise ModelLoadError("Pipeline classes_ do not match the expected 0/1 encoding.")

    return LoadedModel(
        pipeline=pipeline,
        contract=contract,
        sha256=actual,
        trained_sklearn_version=str(bundle.get("sklearn_version", contract.trained_sklearn_version)),
        runtime_sklearn_version=runtime_version,
        warnings=notes,
    )
