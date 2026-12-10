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


def test_looping_detects_repeated_tail_but_not_long_prose():
    """12-08: 한 요청이 같은 글을 9시간 넘게 되풀이 생성 — 끝 덩이가 최근 창 안에 여러 번이면 끊는다."""
    from zzaimy.app.doc_agent import looping
    unit = "본교는 반도체 특성화를 위해 교육과정을 개편하고 산학협력을 강화한다. " * 3
    assert looping((unit * 60)[-6000:])
    prose = "".join(f"{i}번째 문장은 서로 다른 내용을 담고 있으며 숫자 {i * 7}을 포함한다. " for i in range(300))
    assert not looping(prose[-6000:])
    assert looping(("─" * 6000))
    assert not looping("짧은 글")


def test_repetition_stall_retries_step_once_then_continues(monkeypatch):
    """12-10 v4 요청 33·41: 되풀이로 끊긴 걸음이 「서버에 닿지 못함」 으로 요청째 끝났다 — 한 번은 안내를 붙여 다시 청한다."""
    import json
    seen = []

    def fake_stream(client, messages, out_tokens, cuts, temperature, on_draft):
        seen.append((temperature, messages[-1]["content"]))
        if len(seen) == 1:
            raise doc_agent.StreamStalled("같은 글을 되풀이함(24018자째)")
        msg = json.dumps({"thought": "t", "action": "finish", "args": {"message": "끝"}}, ensure_ascii=False)
        return NS(choices=[NS(message=NS(content=msg, tool_calls=None), finish_reason="stop")])
    monkeypatch.setattr(doc_agent, "_stream_step", fake_stream)
    tools = [doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    ep = doc_agent.run(NS(model="m"), "써 줘", lambda: "상태", tools, on_draft=lambda t: None)
    assert ep.finished and ep.final_message == "끝"
    assert seen[1][0] == 0.7 and "되풀이" in seen[1][1]


def test_silent_stall_still_ends_request(monkeypatch):
    def fake_stream(*a, **k):
        raise doc_agent.StreamStalled("240초 동안 글이 오지 않음")
    monkeypatch.setattr(doc_agent, "_stream_step", fake_stream)
    tools = [doc_agent.Tool("finish", "끝", lambda a: "", final=True)]
    ep = doc_agent.run(NS(model="m"), "써 줘", lambda: "상태", tools, on_draft=lambda t: None)
    assert ep.stop == "unreachable"


def test_final_message_chinese_words_are_fixed(monkeypatch):
    """12-10: 마치는 말에 「填入」 같은 중국어가 섞였다 — 요청·도구 결과에 없는 한자 줄만 고친다."""
    from zzaimy.app import responder
    seen = {}

    def fake_fix(answer, given, client):
        seen["given"] = given
        return answer.replace("填入", "입력")
    monkeypatch.setattr(responder, "fix_foreign_han", fake_fix)
    assert doc_agent._fix_han("값을填入했습니다", "써 줘", [("c", "결과")], None) == "값을입력했습니다"
    assert "써 줘" in seen["given"] and "결과" in seen["given"]
    assert doc_agent._fix_han("한글만", "x", [], None) == "한글만"
