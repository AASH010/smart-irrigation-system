"""Stage 08 tests: the recommendation engine is a pure function; actual events come from the caller, never from the AI."""

import unittest

from irrigation_ai import recommendation as R
from irrigation_ai.runtime import MoistureForecast, TimeToStart

OK = dict(sensor_data_ok=True, pump_on=False, start_reached=False, stop_reached=False)


def tts(p10=20.0, p50=24.0, p90=30.0, probs=None, warnings=(), status="OK", reason=""):
    return TimeToStart(status, reason, p10, p50, p90, False, probs or {15: 0.2, 30: 0.8, 60: 0.99}, 24.0, "1.0.0", tuple(warnings))


FC = MoistureForecast({15: 40.0, 30: 36.0, 60: 30.0}, "x", "1.0.0")


class Engine(unittest.TestCase):
    def test_soon_when_likely_and_reliable(self):
        r = R.recommend(**OK, time_to_start=tts(), moisture_forecast=FC)
        self.assertEqual(r.type, R.WATERING_REQUIRED_SOON)
        self.assertFalse(r.is_actual_event)
        self.assertEqual(r.forecast_notice, R.FORECAST_NOTICE)
        self.assertEqual(r.model_versions["time_to_start"], "1.0.0")

    def test_no_action_when_not_near(self):
        self.assertEqual(R.recommend(**OK, time_to_start=tts(probs={15: 0.0, 30: 0.1, 60: 0.4})).type, R.NO_ACTION)

    def test_probability_boundary_is_inclusive(self):
        self.assertEqual(R.recommend(**OK, time_to_start=tts(probs={15: 0, 30: 0.6, 60: 1})).type, R.WATERING_REQUIRED_SOON)
        self.assertEqual(R.recommend(**OK, time_to_start=tts(probs={15: 0, 30: 0.5999, 60: 1})).type, R.NO_ACTION)

    def test_actual_events_do_not_need_the_ai(self):
        r = R.recommend(**{**OK, "start_reached": True}, time_to_start=None, ai_problem="ai_unavailable")
        self.assertEqual((r.type, r.is_actual_event), (R.WATERING_REQUIRED, True))
        r = R.recommend(**{**OK, "pump_on": True, "stop_reached": True}, time_to_start=None)
        self.assertEqual((r.type, r.is_actual_event), (R.STOP_WATERING, True))

    def test_actual_event_beats_a_prediction(self):
        self.assertEqual(R.recommend(**{**OK, "start_reached": True}, time_to_start=tts(probs={15: 0, 30: 0, 60: 0})).type, R.WATERING_REQUIRED)

    def test_stale_data_blocks_everything(self):
        r = R.recommend(sensor_data_ok=False, pump_on=False, start_reached=True, stop_reached=False, time_to_start=tts())
        self.assertEqual(r.type, R.INSUFFICIENT_DATA)
        self.assertEqual(r.reliability, "NONE")

    def test_no_prediction_means_insufficient_data_not_a_guess(self):
        self.assertEqual(R.recommend(**OK, time_to_start=None, ai_problem="insufficient_history").type, R.INSUFFICIENT_DATA)

    def test_wide_range_and_out_of_range_inputs_are_unreliable(self):
        self.assertEqual(R.recommend(**OK, time_to_start=tts(p10=5, p50=24, p90=80)).reason_code, "prediction_unreliable")
        r = R.recommend(**OK, time_to_start=tts(warnings=["soil_temperature_c = 70 is outside the training range"]))
        self.assertEqual((r.type, r.reliability), (R.INSUFFICIENT_DATA, "LOW"))

    def test_pump_running_means_no_prediction_alert(self):
        self.assertEqual(R.recommend(**{**OK, "pump_on": True}, time_to_start=tts()).type, R.NO_ACTION)

    def test_ai_off_leaves_only_the_actual_events(self):
        r = R.recommend(**OK, time_to_start=tts(), ai_enabled=False)
        self.assertEqual((r.type, r.reason_code), (R.NO_ACTION, "ai_disabled"))
        self.assertEqual(R.recommend(**{**OK, "start_reached": True}, time_to_start=tts(), ai_enabled=False).type, R.WATERING_REQUIRED)
        self.assertEqual(R.recommend(**{**OK, "pump_on": True, "stop_reached": True}, time_to_start=None, ai_enabled=False).type, R.STOP_WATERING)

    def test_early_warning_off_keeps_the_numbers_but_never_alerts(self):
        r = R.recommend(**OK, time_to_start=tts(), early_warning_enabled=False)
        self.assertEqual((r.type, r.reason_code), (R.NO_ACTION, "early_warning_disabled"))
        self.assertEqual(r.watering_need_probability[30], 0.8)
        self.assertEqual(R.recommend(**{**OK, "start_reached": True}, time_to_start=tts(), early_warning_enabled=False).type, R.WATERING_REQUIRED)

    def test_never_stop_soon_in_this_version(self):
        self.assertNotIn("STOP_WATERING_SOON", R.TYPES)

    def test_invalid_policy_is_refused(self):
        with self.assertRaises(ValueError):
            R.EngineConfig(soon_horizon_min=45)


if __name__ == "__main__":
    unittest.main()
