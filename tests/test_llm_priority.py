"""뒤에서 도는 반입 일의 모델 호출은 낮은 우선순위(12-07)."""
from zzaimy.generate import llm_gate


def test_background_sets_priority_and_resets():
    assert llm_gate.priority() == 0
    with llm_gate.background():
        assert llm_gate.priority() == 10
    assert llm_gate.priority() == 0


def test_priority_only_when_enabled(monkeypatch):
    monkeypatch.delenv("ZZAIMY_LLM_PRIORITY", raising=False)
    assert not llm_gate.priority_on()
    monkeypatch.setenv("ZZAIMY_LLM_PRIORITY", "1")
    assert llm_gate.priority_on()
