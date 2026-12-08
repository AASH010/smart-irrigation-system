"""Stage 07 tests (unittest style so they also run without pytest): input robustness, timing maths, and the frozen-model rules."""

import json
import math
import unittest
from pathlib import Path

import numpy as np

from soil_moisture_forecaster import robustness
from soil_moisture_forecaster.artifact import Forecaster, InputError
from soil_moisture_forecaster.timing import first_crossing, trend_path

ROOT = Path(__file__).resolve().parents[1]
MODEL = ROOT / "models" / "soil_moisture_forecaster" / "1.0.0"
REPORT = ROOT / "reports" / "stage07" / "evaluation_stage07.json"


class Robustness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fc = Forecaster.load(MODEL)

    def test_every_invalid_input_is_refused(self):
        result = robustness.run(self.fc)
        self.assertEqual(result["accepted_wrongly"], [])
        self.assertEqual(result["refused_correctly"], result["invalid_cases"])

    def test_valid_boundary_inputs_give_a_forecast_in_range(self):
        result = robustness.run(self.fc)
        self.assertEqual(result["valid_edge_failed"], [])
        self.assertEqual(result["valid_edge_ok"], result["valid_edge_cases"])

    def test_unusual_but_possible_temperature_is_a_warning_not_a_refusal(self):
        row = dict(robustness.VALID_ROW, soil_temperature_c=60.0)
        forecast = self.fc.predict(row, 30)
        self.assertTrue(any("soil_temperature_c" in w for w in forecast.warnings))

    def test_boolean_is_accepted_only_for_flags(self):
        self.fc.predict(dict(robustness.VALID_ROW, pump_state=True), 30)
        with self.assertRaises(InputError):
            self.fc.predict(dict(robustness.VALID_ROW, soil_temperature_c=True), 30)

    def test_forecast_is_deterministic(self):
        a = self.fc.predict(robustness.VALID_ROW, 30).moisture_pct
        b = self.fc.predict(dict(robustness.VALID_ROW), 30).moisture_pct
        self.assertEqual(a, b)
        self.assertTrue(math.isfinite(a))


class Timing(unittest.TestCase):
    def test_downward_crossing_is_interpolated(self):
        path = np.array([[50.0, 40.0, 30.0, 10.0]])
        self.assertAlmostEqual(first_crossing(path, np.array([35.0]), True)[0], 22.5)

    def test_no_crossing_is_nan(self):
        self.assertTrue(np.isnan(first_crossing(np.array([[50.0, 49.0, 48.0, 47.0]]), np.array([30.0]), True)[0]))

    def test_already_at_threshold_is_zero(self):
        self.assertEqual(first_crossing(np.array([[29.0, 28.0, 27.0, 26.0]]), np.array([30.0]), True)[0], 0.0)

    def test_upward_crossing(self):
        self.assertAlmostEqual(first_crossing(np.array([[60.0, 66.0, 72.0, 80.0]]), np.array([69.0]), False)[0], 22.5)

    def test_trend_path_is_clipped(self):
        p = trend_path(np.array([95.0]), np.array([2.0]))
        self.assertTrue((p <= 100).all())


class FrozenModelRules(unittest.TestCase):
    def test_stage07_never_touches_the_stage05_test_split(self):
        text = (ROOT / "src" / "soil_moisture_forecaster" / "stage07.py").read_text()
        self.assertNotIn("dataset-1.0.0", text.split('"""', 2)[2])  # the stage 05 dataset is only an optional CLI argument

    def test_model_artifact_is_unchanged_by_stage07(self):
        contract = json.loads((MODEL / "feature_contract.json").read_text())
        from soil_moisture_forecaster.data import sha256
        self.assertEqual(sha256(MODEL / "forecaster.joblib"), contract["model_sha256"])

    @unittest.skipUnless(REPORT.is_file(), "stage 07 report not generated")
    def test_report_matches_its_acceptance_checks(self):
        r = json.loads(REPORT.read_text())
        self.assertEqual(set(r["acceptance_checks"]), set(r["criteria"]))
        all_ok = all(r["acceptance_checks"].values())
        self.assertEqual(r["verdict"].startswith("ACCEPTED"), all_ok)


if __name__ == "__main__":
    unittest.main()
