"""조각 응답이 글 없이 멈추면 끊는다(12-07 Qwen4+MTP 15분 멈춤)."""
import time
from types import SimpleNamespace as NS

import pytest

from zzaimy.app import doc_agent, llm_budget


def test_stream_with_only_empty_chunks_raises_stalled(monkeypatch):
    monkeypatch.setenv("ZZAIMY_STREAM_STALL_S", "0.05")

    class _S:
        closed = False

        def __iter__(self):
            for _ in range(50):
                time.sleep(0.01)
                yield NS(choices=[NS(delta=NS(content=None), finish_reason=None)])

        def close(self):
            self.closed = True
    s = _S()
    monkeypatch.setattr(llm_budget, "create_fitted", lambda *a, **k: s)
    with pytest.raises(doc_agent.StreamStalled):
        doc_agent._stream_step(NS(_extra={}), [], 100, [], 0.2, lambda t: None)
    assert s.closed


def test_normal_stream_passes(monkeypatch):
    monkeypatch.setenv("ZZAIMY_STREAM_STALL_S", "5")

    def gen():
        for p in ['{"thought": "t", ', '"action": "finish", "args": {"message": "끝"}}']:
            yield NS(choices=[NS(delta=NS(content=p), finish_reason=None)])
    monkeypatch.setattr(llm_budget, "create_fitted", lambda *a, **k: gen())
    r = doc_agent._stream_step(NS(_extra={}), [], 100, [], 0.2, lambda t: None)
    assert '"finish"' in r.choices[0].message.content
