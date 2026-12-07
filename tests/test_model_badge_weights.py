"""사이드바 모델 표시는 별칭이 아니라 실제로 올린 가중치 이름(12-07 「왜 항상 고정이지」)."""
from zzaimy.generate import model_config as mc


def test_status_reports_served_weights(monkeypatch):
    mc.reset_status_cache()
    monkeypatch.setattr(mc, "current", lambda: {"configured": True, "base_url": "http://x/v1", "model": "zzaimy-writer",
                                                "api_key": "", "source": "연결: 토르 02", "connection_id": "a"})
    monkeypatch.setattr(mc, "probe", lambda base_url=None, timeout=3.0: {"ok": True, "models": ["zzaimy-writer"],
                                                                         "roots": {"zzaimy-writer": "Qwen4-35B-A3B-FP8"}, "error": ""})
    st = mc.status()
    assert st["model"] == "zzaimy-writer" and st["weights"] == "Qwen4-35B-A3B-FP8"
    mc.reset_status_cache()
    monkeypatch.setattr(mc, "probe", lambda base_url=None, timeout=3.0: {"ok": True, "models": ["m"], "error": ""})
    assert mc.status()["weights"] == ""
    mc.reset_status_cache()
