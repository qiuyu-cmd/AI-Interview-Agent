"""验证台的在线/离线约束。测试不访问外部模型。"""

from unittest.mock import Mock

from fastapi.testclient import TestClient

from scripts.security_lab import ADDRESS, build_app


def lab_client(run, *, mode="live", configured=True):
    app = build_app(run, mode=mode, model_name="test-model", configured=configured)
    return TestClient(app, base_url="http://" + ADDRESS, headers={"Origin": "http://" + ADDRESS})


def test_lab_missing_key_blocks_live_run():
    run = Mock()
    with lab_client(run, configured=False) as client:
        assert client.get("/ready").json()["configured"] is False
        assert client.post("/run/token").status_code == 503
    run.assert_not_called()


def test_lab_does_not_downgrade_when_model_fails():
    run = Mock(side_effect=RuntimeError("lab_model_failed"))
    with lab_client(run) as client:
        assert client.get("/ready").json()["mode"] == "live"
        assert client.post("/run/token?mode=local").status_code == 502
    run.assert_called_once_with("token", mode="live")


def test_lab_offline_does_not_require_credentials():
    run = Mock(return_value={"mode": "local", "model_calls": []})
    with lab_client(run, mode="local", configured=False) as client:
        assert client.post("/run/stage").json()["model_calls"] == []
    run.assert_called_once_with("stage", mode="local")


def test_lab_rejects_untrusted_or_unknown_requests():
    run = Mock()
    with lab_client(run) as client:
        assert client.post("/run/token", headers={"Origin": "https://example.org"}).status_code == 403
        assert client.post("/run/unknown").status_code == 404
    run.assert_not_called()
