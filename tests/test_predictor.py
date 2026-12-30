import time

import numpy as np
import pytest

from app.ml.predictor import PredictiveMaintenanceEngine


def test_predict_healthy_vs_degraded_sensor_regimes():
    engine = PredictiveMaintenanceEngine()

    healthy = engine.predict(temp=68.0, vibration=1.4, rpm=2990.0, pressure=14.9)
    assert set(healthy.keys()) == {"predicted_rul", "anomaly_score", "is_anomaly"}
    assert isinstance(healthy["predicted_rul"], float)
    assert isinstance(healthy["anomaly_score"], float)
    assert isinstance(healthy["is_anomaly"], bool)
    assert 90.0 < healthy["predicted_rul"] <= 150.0
    assert healthy["anomaly_score"] >= 0.0
    assert healthy["is_anomaly"] is False

    degraded = engine.predict(temp=122.0, vibration=15.5, rpm=2480.0, pressure=10.1)
    assert 0.0 <= degraded["predicted_rul"] < 30.0
    assert degraded["predicted_rul"] < healthy["predicted_rul"]


def test_predict_matches_sklearn_isolation_forest_predictions(monkeypatch):
    engine = PredictiveMaintenanceEngine()
    rng = np.random.default_rng(2026)

    for _ in range(50):
        sample = [
            float(rng.uniform(-40.0, 500.0)),
            float(rng.uniform(0.0, 100.0)),
            float(rng.uniform(0.0, 50000.0)),
            float(rng.uniform(0.0, 500.0)),
        ]
        scaled = engine.scaler.transform(np.asarray([sample], dtype=np.float64))
        expected_is_anomaly = bool(engine.anomaly_model.predict(scaled)[0] == -1)

        result = engine.predict(*sample)
        assert result["is_anomaly"] is expected_is_anomaly

    for raw_score, expected_flag in [(-1e-9, True), (0.0, False), (1e-9, False)]:
        monkeypatch.setattr(
            engine.anomaly_model,
            "decision_function",
            lambda _x, score=raw_score: np.array([score], dtype=np.float64),
        )
        boundary_result = engine.predict(temp=80.0, vibration=3.0, rpm=2900.0, pressure=14.0)
        assert boundary_result["is_anomaly"] is expected_flag


def test_predict_single_pass_hot_path_benchmark(monkeypatch):
    engine = PredictiveMaintenanceEngine()
    original_decision_fn = engine.anomaly_model.decision_function
    decision_calls = 0

    def tracked_decision_function(scaled):
        nonlocal decision_calls
        decision_calls += 1
        return original_decision_fn(scaled)

    def forbidden_anomaly_predict(_scaled):
        raise AssertionError("Redundant IsolationForest.predict() must not run on hot path")

    monkeypatch.setattr(engine.anomaly_model, "decision_function", tracked_decision_function)
    monkeypatch.setattr(engine.anomaly_model, "predict", forbidden_anomaly_predict)

    iterations = 50
    start = time.perf_counter()
    for _ in range(iterations):
        res = engine.predict(temp=112.5, vibration=11.4, rpm=2610.0, pressure=11.1)
        assert 0.0 <= res["predicted_rul"] <= 150.0
    avg_latency_ms = ((time.perf_counter() - start) * 1000.0) / iterations

    assert decision_calls == iterations
    assert avg_latency_ms < 50.0


@pytest.mark.parametrize("bad_value", [float("nan"), float("inf"), float("-inf")])
@pytest.mark.parametrize("bad_index", [0, 1, 2, 3])
def test_predict_rejects_non_finite_sensor_values(monkeypatch, bad_value, bad_index):
    engine = PredictiveMaintenanceEngine()

    def forbidden_transform(_features):
        raise AssertionError("StandardScaler.transform() must not be called for non-finite inputs")

    monkeypatch.setattr(engine.scaler, "transform", forbidden_transform)

    args = [84.5, 4.2, 3200.0, 14.8]
    args[bad_index] = bad_value

    with pytest.raises(ValueError, match="finite numeric values"):
        engine.predict(*args)
