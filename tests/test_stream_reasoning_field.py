"""새 vLLM 은 생각 글을 delta.reasoning 으로 보낸다 — 조각 응답 읽기가 그 칸도 생각 글로 센다(12-23 토르 vLLM 확인)."""
from types import SimpleNamespace as NS

from zzaimy.generate.client import delta_thought


def test_delta_thought_reads_both_field_names():
    assert delta_thought(NS(reasoning="생각")) == "생각"
    assert delta_thought(NS(reasoning_content="옛 칸")) == "옛 칸"
    assert delta_thought(NS(content="본문")) is None
    assert delta_thought(None) is None


def test_stream_step_counts_reasoning_chunks(monkeypatch):
    from zzaimy.app import doc_agent, llm_budget

    def chunk(**delta):
        return NS(choices=[NS(delta=NS(**delta), finish_reason=None)])

    class _S:
        def __iter__(self):
            yield chunk(reasoning="표 칸을 먼저 본다. " * 10)
            yield chunk(content='{"thought": "t", "action": "finish", "args": {}}')
        def close(self):
            pass

    monkeypatch.setattr(llm_budget, "create_fitted", lambda *a, **k: _S())
    resp = doc_agent._stream_step(object(), [], 100, [], 0.2, lambda d: None)
    assert '"finish"' in resp.choices[0].message.content
    assert doc_agent._STEP_IO.out_chars > 100            # 생각 글도 글 길이에 든다(되풀이·멈춤 감시가 본다)
    assert doc_agent._STEP_IO.open_s is not None
