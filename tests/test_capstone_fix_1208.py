"""12-08 대화 947(캡스톤 결과보고서 양식 점검) — 걸음 한도·지어낸 날짜·양식 값 행 지우기·대신 답 말투·「표N」 범위.

모두 합성 데이터다(표는 test_table_form_heads 의 꼴을 본뜬 합성 표)."""
from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

from zzaimy.app import doc_agent
from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app.korean_text import polite_end
from zzaimy.verify.numbers import unsupported_dates


def _client(replies, seen=None):
    it = iter(replies)

    class C:
        def create(self, **kw):
            if seen is not None:
                seen.append(kw["messages"][-1]["content"])
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(it)))])
    return SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=C())))


def _step(action, **args):
    return json.dumps({"thought": "t", "action": action, "args": args}, ensure_ascii=False)


def _edit_tools(calls):
    return [doc_agent.Tool("hwp_table_edit", "표 고치기", lambda a: calls.append(a) or f"표1: 칸 1개에 값을 넣었다 ({a.get('n')})", writes=True),
            doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]


# ── 1. 걸음 한도 ──
def test_limit_extends_while_workbook_keeps_changing():
    calls = []
    replies = [_step("hwp_table_edit", n=i) for i in range(5)] + [_step("finish", message="다섯 칸을 채웠습니다.")]
    ep = doc_agent.run(_client(replies), "칸 다섯 개 채워 줘", lambda: "s", _edit_tools(calls), max_steps=2, step_ceiling=10, max_writes=10)
    assert ep.finished and ep.final_message == "다섯 칸을 채웠습니다." and len(calls) == 5 and ep.extended >= 5


def test_limit_does_not_extend_past_ceiling_and_last_step_offers_finish():
    calls, seen = [], []
    replies = [_step("hwp_table_edit", n=i) for i in range(4)] + [_step("finish", message="두 칸을 채웠고 「제출 날짜」 가 남았습니다.")]
    ep = doc_agent.run(_client(replies, seen), "칸 채워 줘", lambda: "s", _edit_tools(calls), max_steps=2, step_ceiling=3)
    # 한도 2 → 3 으로 한 번 늘고(끝 3), 마지막 걸음에 finish 를 받는다(쓰기 도구는 더 못 쓴다)
    assert len(calls) == 3 and ep.finished and "남았습니다" in ep.final_message
    assert "아직 하지 못한 항목" in seen[-1] or "아직 하지 못한 항목" in seen[-2]


def test_without_ceiling_limit_is_fixed_but_finish_still_given_after_writes():
    calls, seen = [], []
    replies = [_step("hwp_table_edit", n=0), _step("hwp_table_edit", n=1), _step("hwp_table_edit", n=2),
               _step("finish", message="두 칸을 채웠습니다.")]
    ep = doc_agent.run(_client(replies, seen), "칸 채워 줘", lambda: "s", _edit_tools(calls), max_steps=2)
    # 마지막 걸음에 쓰기를 고르면 받지 않고 finish 를 다시 청한다
    assert len(calls) == 2 and ep.finished and ep.extended == 0 and "걸음 한도(2)" in seen[-2] and "finish" in seen[-1]


def test_last_step_finish_skips_review_gate():
    """마지막 걸음의 끝맺음은 마치기 전 다시 읽기로 돌려보내지 않는다 — 돌려보내면 끝맺음 없이 끊긴다."""
    calls = []
    replies = [_step("hwp_table_edit", n=0), _step("finish", message="한 칸을 채웠고 나머지는 남았습니다.")]
    ep = doc_agent.run(_client(replies), "칸 채워 줘", lambda: "s", _edit_tools(calls), max_steps=1,
                       review=lambda full=False: "다시 읽기: 문제 후보 1. …")
    assert ep.finished and "남았습니다" in ep.final_message


def test_near_limit_notice_once_when_no_more_room():
    calls, seen = [], []
    replies = [_step("hwp_table_edit", n=i) for i in range(3)] + [_step("finish", message="끝.")]
    doc_agent.run(_client(replies, seen), "칸 채워 줘", lambda: "s", _edit_tools(calls), max_steps=3)
    assert sum("걸음이" in x and "남았다" in x for x in seen) == 1


def test_hwp_agent_ceiling_is_double_budget(monkeypatch):
    from zzaimy.app.webhwp_agent import HwpTools
    hw = HwpTools.__new__(HwpTools)
    monkeypatch.setattr(HwpTools, "step_budget", lambda self: 20)
    monkeypatch.delenv("ZZAIMY_AGENT_STEP_CEILING", raising=False)
    assert hw.step_ceiling() == 40
    monkeypatch.setenv("ZZAIMY_AGENT_STEP_CEILING", "64")
    assert hw.step_ceiling() == 64


# ── 2. 근거에 없는 날짜 ──
EV = ["운영기간 | 2025. 09. 01. ~ 2025. 12. 15.(3 개월)", "평균 3.5점"]


def test_invented_dates_are_flagged_but_year_shift_of_source_dates_is_not():
    today = dt.date(2026, 12, 8)
    assert unsupported_dates("2026. 03. 02. ~ 2026. 06. 13. (4개월)", EV, today) == ["2026. 03. 02", "2026. 06. 13"]
    assert unsupported_dates("2026. 09. 01. ~ 2026. 12. 15. (3개월)", EV, today) == []
    assert unsupported_dates("9월 1일부터 12월 15일까지", EV, today) == []
    assert unsupported_dates("제출 2026. 12. 08.", EV, today) == []            # 오늘 날짜
    assert unsupported_dates("만족도 3.5점, 2026. 00. 00 ~ 2026. 00.00.", EV, today) == []   # 소수·자리표시는 날짜가 아니다


def test_numbers_gate_blocks_invented_date_in_replace():
    from zzaimy.app.webhwp_agent import HwpTools
    hw = HwpTools.__new__(HwpTools)
    hw.db, hw.evidence = None, (lambda: list(EV))
    hw.fid = lambda: None
    why = hw.numbers_gate("2026. 03. 02. ~ 2026. 06. 13. (4개월)")
    assert why and why.startswith("근거에 없는 날짜") and "연도만 바꾼다" in why
    assert not (hw.numbers_gate("2026. 09. 01. ~ 2026. 12. 15.") or "").startswith("근거에 없는 날짜")


def test_replace_branch_returns_date_refusal():
    calls = []
    tools = eo.EditTools.__new__(eo.EditTools)
    tools.hw = SimpleNamespace(numbers_gate=lambda t: calls.append(t) or "근거에 없는 날짜: 「2026. 03. 02.」 — …")
    why = tools._numbers_check(1, "hwp_replace", {"items": [{"find": "2025. 09. 01.", "replace": "2026. 03. 02."}]})
    assert why.startswith("근거에 없는 날짜") and calls == ["2026. 03. 02."]


# ── 3. 서식 머리 행 아래 값 행 지우기 ──
def test_value_row_under_form_head_row_is_detected():
    from tests.test_table_form_heads import _build
    d, no = _build()
    assert eo.orphaned_head(d, no, 13, 1).startswith("산업체인사")
    assert eo.orphaned_head(d, no, 11, 1) == ""             # 학생 목록 행 — 머리 행 바로 아래가 아니다
    assert eo.orphaned_head(d, no, 12, 2) == ""             # 머리 행까지 함께 지우는 것(묶음째)은 보지 않는다
    assert not doc_agent.consented(eo.DELETE_CONSENT, "산업체인사는 이번엔 해당 없으니 비워 두고 머리 칸은 양식 그대로")
    assert doc_agent.consented(eo.DELETE_CONSENT, "산업체인사 행은 지워 줘")


def test_delete_rows_dispatch_checks_head_row_and_consent():
    src = (__import__("pathlib").Path(eo.__file__)).read_text(encoding="utf-8")
    blk = src[src.index('if name == "hwp_table_edit" and str(a.get("op") or "") == "delete_rows":'):]
    blk = blk[:blk.index('if name == "hwp_table_view"')]
    assert "orphaned_head(" in blk and "consented(DELETE_CONSENT" in blk and "바꾸지 않았다" in blk


# ── 4. 대신 답 말투·내용 ──
def test_polite_end_follows_final_consonant():
    assert polite_end("고치려던 행이 맞는지 본다") == "고치려던 행이 맞는지 봅니다"
    assert polite_end("칸을 바꾼다") == "칸을 바꿉니다"
    assert polite_end("2곳을 바꿨다") == "2곳을 바꿨습니다"
    assert polite_end("값을 넣는다") == "값을 넣습니다"
    assert polite_end("빈 칸이다") == "빈 칸입니다"
    assert polite_end("표3을 만들었다(6행×5열)") == "표3을 만들었습니다(6행×5열)"
    assert polite_end("확인 필요") == "확인 필요"


def test_cut_short_lines_are_net_changes_without_agent_notes():
    from zzaimy.app.main import _change_lines
    steps = [
        {"changed": True, "observation": "표8: 칸 1개에 값을 넣었다 · 바꾼 칸: 1행 「과 제 명」 9열: 「0 개 / 0 명」→「1 개 / 4 명」 — 고치려던 행이 맞는지 본다 · 이 표에 남은 양식 자리: …"},
        {"changed": True, "observation": "4곳 가운데 2곳을 바꿨다.\n- 바꿈: 「□ 교과목 (교과목명)」 → 「■ 교과목 (캡스톤디자인)」 1곳을 바꿨다.\n- 못 바꿈: 「x」 을 찾지 못했다(0곳)."},
        {"changed": True, "observation": "표8: 칸 2개에 값을 넣었다 · 바꾼 칸: 10행 「」 5열: 「2437037」→「가나다」; 10행 「」 8열: 「라마바」→「사아자」 — 고치려던 행이 맞는지 본다"},
        {"changed": True, "observation": "표8: 칸 2개에 값을 넣었다 · 바꾼 칸: 10행 「」 5열: 「가나다」→「2437037」; 10행 「」 8열: 「사아자」→「라마 바」 — 고치려던 행이 맞는지 본다"},
        {"changed": True, "observation": "표8: 13행부터 1행을 지웠다 — 지금 17행×9열. [표8 보기 검사] 문제 없음."},
    ]
    out = _change_lines(steps)
    assert out == ["표8 1행 9열: 「0 개 / 0 명」 → 「1 개 / 4 명」", "「□ 교과목 (교과목명)」 → 「■ 교과목 (캡스톤디자인)」 로 바꿈",
                   "표8 10행 8열: 「라마바」 → 「라마 바」", "표8: 13행부터 1행을 지웠습니다"]
    assert not any("본다" in x or "봅니다" in x or "습니다" in x and "본" in x for x in out)


# ── 5. 「표N」 범위 ──
def test_replace_scope_accepts_table_number():
    from tests.test_table_form_heads import _build
    d, no = _build()
    d2, msg = eo.replace_text(d, {"find": "□ 교과목 (교과목명)", "replace": "■ 교과목 (캡스톤디자인)", "scope": {"field": f"표{no}"}})
    assert "1곳을 바꿨다" in msg
    d3, _ = eo.replace_text(d, {"find": "□ 교과목 (교과목명)", "replace": "■ 교과목 (캡스톤디자인)", "scope": {"table": no}})
    assert d3 == d2
    try:
        eo.replace_text(d, {"find": "□ 교과목", "replace": "■ 교과목", "scope": {"field": "표99"}})
        assert False
    except eo.EditError as e:
        assert "표99 가 없다" in str(e)
