"""Train/serve parity: the live features (PumpHistory over a short window) must equal the training features (whole experiment)."""

import random
import unittest

from irrigation_ai.features import PumpHistory, features_at, history_helpers, latest_features


def synthetic(n=400, seed=3):
    rng = random.Random(seed)
    ts = [1_780_000_000 + i * 60 + rng.randint(-2, 2) for i in range(n)]
    pump, on = [], False
    moist, m = [], 50.0
    for i in range(n):
        if i % 97 == 40:
            on = True
        if i % 97 == 55:
            on = False
        m += 0.8 if on else -0.3
        pump.append(on)
        moist.append(round(m + rng.gauss(0, 0.1), 1))
    return ts, moist, [24.0 + (i % 7) * 0.1 for i in range(n)], pump


class Parity(unittest.TestCase):
    def test_live_features_equal_training_features_at_every_step(self):
        ts, moist, temp, pump = synthetic()
        last_on, run_start = history_helpers(ts, pump)
        hist, window = PumpHistory(), []
        checked = 0
        for i in range(len(ts)):
            hist.update(ts[i], pump[i])
            window.append({"timestamp": ts[i], "soil_moisture_pct": moist[i], "soil_temperature_c": temp[i], "pump_state": pump[i]})
            window = [r for r in window if r["timestamp"] >= ts[i] - 1200]       # the runtime keeps only 20 minutes
            train = features_at(i, ts, moist, temp, pump, last_on, run_start, 60.0)
            live = latest_features(window, 60.0, hist)
            self.assertEqual(train is None, live is None)
            if train is not None:
                self.assertEqual(train, live, f"step {i}")
                checked += 1
        self.assertGreater(checked, 300)

    def test_without_history_the_window_only_features_differ_after_a_long_run(self):
        ts, moist, temp, pump = synthetic()
        last_on, run_start = history_helpers(ts, pump)
        i = 300
        window = [{"timestamp": ts[k], "soil_moisture_pct": moist[k], "soil_temperature_c": temp[k], "pump_state": pump[k]} for k in range(len(ts)) if ts[i] - 1200 <= ts[k] <= ts[i]]
        self.assertNotEqual(features_at(i, ts, moist, temp, pump, last_on, run_start, 60.0), latest_features(window, 60.0))

    def test_too_little_history_gives_no_features(self):
        w = [{"timestamp": 1000 + k * 60, "soil_moisture_pct": 40.0, "soil_temperature_c": 20.0, "pump_state": False} for k in range(5)]
        self.assertIsNone(latest_features(w, 60.0))


if __name__ == "__main__":
    unittest.main()
