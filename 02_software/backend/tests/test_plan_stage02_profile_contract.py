"""AI plan stage 02: executable audit of the Plant Profile contract against the REAL backend."""

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from ai_dataset_simulator.matrix import DatasetConfig
from ai_dataset_simulator.writer import build_dataset
from database.app_database import get_app_connection
from services import event_log, settings_service as ss
from services.mode_manager import ModeManager
from tests.helpers import TEST_PROFILE

BACKEND = Path(__file__).resolve().parents[1]
CONTRACT = json.loads((BACKEND / "docs" / "ai_plan" / "plant_profile_contract.json").read_text())


def profile(**changes):
    return {**TEST_PROFILE, **changes}


def errors_of(**changes):
    return {e["field"] for e in ss.validate_profile(profile(**changes))}


# ---- the contract file describes exactly what the backend stores ------------------------------
def test_contract_fields_match_backend_fields():
    assert set(CONTRACT["fields"]) == set(ss._PROFILE_DB_FIELDS)
    assert set(ss.PROFILE_INPUT_FIELDS) <= set(CONTRACT["fields"])


def test_contract_roles_match_the_plan():
    roles = {k: v["role"] for k, v in CONTRACT["fields"].items()}
    for f in ("plant_type", "growth_stage", "soil_type", "growing_context"):
        assert roles[f] == "descriptive_metadata"
    assert roles["moisture_start_pct"] == roles["moisture_stop_pct"] == "core_threshold"
    for f in ("sensor_freshness_s", "max_runtime_s", "min_off_s"):
        assert roles[f] == "protection_limit"
    assert roles["daily_cap_s"] == "protection_limit_optional"
    assert roles["manual_assist_start_grace_s"] == roles["manual_assist_stop_grace_s"] == "manual_assist_grace"


# ---- validation rules documented in the contract are really enforced ---------------------------
@pytest.mark.parametrize("change,field", [
    ({"moisture_stop_pct": 35.0}, "moisture_stop_pct"),      # stop == start
    ({"moisture_stop_pct": 20.0}, "moisture_stop_pct"),      # stop < start
    ({"moisture_start_pct": 0}, "moisture_start_pct"),
    ({"moisture_start_pct": 100}, "moisture_start_pct"),
    ({"moisture_stop_pct": 100.5}, "moisture_stop_pct"),
    ({"moisture_start_pct": None}, "moisture_start_pct"),
    ({"moisture_start_pct": "35"}, "moisture_start_pct"),
    ({"moisture_start_pct": float("nan")}, "moisture_start_pct"),
    ({"sensor_freshness_s": 4}, "sensor_freshness_s"),
    ({"max_runtime_s": 0}, "max_runtime_s"),
    ({"min_off_s": 86401}, "min_off_s"),
    ({"manual_assist_start_grace_s": 1.5}, "manual_assist_start_grace_s"),
    ({"manual_assist_stop_grace_s": None}, "manual_assist_stop_grace_s"),
    ({"daily_cap_s": 60}, "daily_cap_s"),                    # below max_runtime_s
    ({"name": "   "}, "name"),
    ({"name": "x" * 81}, "name"),
    ({"plant_type": "x" * 501}, "plant_type"),
    ({"source": "robot"}, "source"),
])
def test_invalid_values_are_rejected(change, field):
    assert field in errors_of(**change)


def test_boundary_values_that_the_contract_allows_are_accepted():
    ok = profile(moisture_start_pct=0.1, moisture_stop_pct=100, sensor_freshness_s=5, max_runtime_s=1,
                 min_off_s=1, manual_assist_start_grace_s=86400, daily_cap_s=1 + 0, source="ai_suggested")
    ok["daily_cap_s"] = ok["max_runtime_s"]
    assert ss.validate_profile(ok) == []


def test_unknown_fields_and_the_ai_settings_are_not_profile_fields():
    for name in ("ai_forecast_horizon_minutes", "ai_enabled", "ai_early_warning_enabled"):
        assert name in {e["field"] for e in ss.validate_profile(profile(**{name: True}))}
        assert name not in CONTRACT["fields"]
    assert set(CONTRACT["ai_general_settings"]) == {"ai_enabled", "ai_early_warning_enabled"}
    assert {e["field"] for e in ss.validate_profile(profile(surprise=1))} == {"surprise"}


# ---- versioning: every save is a new immutable version -----------------------------------------
def test_each_save_creates_a_new_version_and_old_versions_never_change():
    v1 = ss.save_profile(profile(), actor="t")
    v2 = ss.save_profile(profile(moisture_start_pct=30.0, source="ai_suggested"), actor="t")
    assert (v1["version"], v2["version"]) == (1, 2)
    assert ss.get_active_profile()["version"] == 2
    history = ss.list_profile_versions()
    assert [h["version"] for h in history] == [2, 1]
    assert history[1]["moisture_start_pct"] == 35.0 and history[1]["source"] == "user"
    assert history[0]["source"] == "ai_suggested" and history[0]["profile_id"] == v1["profile_id"] == "default"


def test_an_invalid_save_creates_nothing():
    ss.save_profile(profile(), actor="t")
    with pytest.raises(ss.ProfileValidationError):
        ss.save_profile(profile(moisture_stop_pct=10.0), actor="t")
    assert [h["version"] for h in ss.list_profile_versions()] == [1]


def test_profile_changes_are_audited_with_old_and_new_values():
    ss.save_profile(profile(), actor="t")
    ss.save_profile(profile(moisture_stop_pct=65.0), actor="t")
    conn = get_app_connection()
    try:
        rows = conn.execute("SELECT details_json FROM system_events WHERE event_type = ? ORDER BY seq", ("PROFILE_UPDATED",)).fetchall()
    finally:
        conn.close()
    details = json.loads(rows[-1]["details_json"])
    assert details["version"] == 2 and details["changed_fields"] == ["moisture_stop_pct"]
    assert details["old"]["moisture_stop_pct"] == 60.0 and details["new"]["moisture_stop_pct"] == 65.0


# ---- completeness before AUTO ------------------------------------------------------------------
def make_modes():
    ai = SimpleNamespace(readiness=lambda: (True, []))
    return ModeManager(controller=SimpleNamespace(), ai=ai, alerts=SimpleNamespace(), clock=lambda: 1_790_000_000.0)


def test_auto_is_blocked_until_a_valid_profile_exists():
    modes = make_modes()
    ready, blockers = modes.auto_readiness()
    assert not ready and "plant_profile_missing" in blockers
    with pytest.raises(ss.ProfileValidationError):
        ss.save_profile({"name": "incomplete", "moisture_start_pct": 30}, actor="t")
    assert "plant_profile_missing" in modes.auto_readiness()[1]
    ss.save_profile(profile(), actor="t")
    assert "plant_profile_missing" not in modes.auto_readiness()[1]


def test_a_stored_profile_is_always_complete():
    saved = ss.save_profile({k: v for k, v in profile().items() if k != "daily_cap_s"}, actor="t")
    active = ss.get_active_profile()
    for field in ("moisture_start_pct", "moisture_stop_pct", "sensor_freshness_s", "max_runtime_s", "min_off_s",
                  "manual_assist_start_grace_s", "manual_assist_stop_grace_s"):
        assert active[field] is not None, field
    assert active["daily_cap_s"] is None and saved["daily_cap_s"] is None  # optional stays null, never 0


# ---- descriptive fields do not influence limits or the AI --------------------------------------
def test_descriptive_fields_do_not_change_effective_limits():
    ss.save_profile(profile(plant_type="a", growth_stage="b", soil_type="c", growing_context="d"), actor="t")
    first = ss.effective_limits()
    ss.save_profile(profile(plant_type="x", growth_stage="y", soil_type="z", growing_context="w"), actor="t")
    assert ss.effective_limits() == first
    assert not ({"plant_type", "growth_stage", "soil_type", "growing_context", "notes", "name"} & set(first))


# ---- experimental values never reach the real profile ------------------------------------------
def test_dataset_generation_does_not_touch_the_backend_profile(tmp_path):
    ss.save_profile(profile(), actor="t")
    before = ss.list_profile_versions()
    build_dataset(DatasetConfig(experiments_per_scenario=2, duration_min=150), tmp_path, "x")
    assert ss.list_profile_versions() == before and ss.get_active_profile()["name"] == "Test bed"


def test_generator_code_never_imports_the_backend_database_or_settings():
    forbidden = {"services.settings_service", "database", "services.event_log", "repositories"}
    for path in (BACKEND / "ai_dataset_simulator").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                assert not any(name == f or name.startswith(f + ".") for f in forbidden), (path.name, name)
