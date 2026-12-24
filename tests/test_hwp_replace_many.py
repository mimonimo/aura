"""여러 곳 지우기·바꾸기(11-20) — 6곳 지우기 요청에서 27B 가 읽기 도구만 되풀이하다 멈추던 일(운영 기록 713·714)의 고침.

- hwp_replace 가 items 목록으로 한 번에 여러 곳을 바꾸고, 곳마다 결과(바꿈·못 찾음)를 돌려준다.
- 각주·표가 든 문단(안에 문단이 든 문단)의 글도 바꾼다 — 예전엔 통째로 건너뛰어 「글자 모양 경계로 쪼개져 있다」 고 잘못 알렸다.
- 글 조각 안에 탭·줄바꿈 표시가 든 문단(「가)⇥본문」)의 글도 바꾼다.
- 잇달아 못 바꾼 쓰기 막기는 같은 글(겹치는 글)만 — 다른 곳을 지우는 걸음까지 막지 않는다.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest

from zzaimy.app import doc_agent
from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_templates as wt


def _doc() -> bytes:
    return wt.build(wt.GRANT["budget_change"])


def _sec(data: bytes) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode("utf-8")


def _put(data: bytes, xml: str) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for it in src.infolist():
            z.writestr(it, xml.encode("utf-8") if it.filename == "Contents/section0.xml" else src.read(it.filename))
    return out.getvalue()


def _plain_doc_with(sentence: str) -> bytes:
    """본문 첫 글 조각 뒤에 sentence 를 가진 글 조각을 하나 더 둔다(실제 문서처럼 한 문단 안 글)."""
    d = _doc()
    x = _sec(d)
    m = re.search(r"<hp:t>([^<]{2,})</hp:t>", x)
    assert m
    x = x[:m.end(1)] + sentence + x[m.end(1):]
    return _put(d, x)


def test_replace_inside_paragraph_with_footnote():
    """출처 각주가 달린 문단 — 안에 각주 문단이 들어 있어 예전엔 건너뛰었다(운영 714: 「학과별 수요를 반영해 단계적으로 추진함.」)."""
    d = _plain_doc_with(" 학과별 수요를 반영해 단계적으로 추진함.")
    d, _ = eo.footnote(d, {"after_text": "단계적으로 추진함.", "text": "출처: 기본계획"})
    x = _sec(d)
    assert "<hp:footNote " in x and "학과별 수요를 반영해" in x
    d2, msg = eo.replace_text(d, {"find": " 학과별 수요를 반영해 단계적으로 추진함.", "replace": ""})
    x2 = _sec(d2)
    assert "1곳을 바꿨다" in msg and "학과별 수요를 반영해" not in x2
    assert "출처: 기본계획" in x2 and "<hp:footNote " in x2            # 각주는 그대로
    assert eo.check_bytes(d2) == []


def test_replace_inside_footnote_and_table_cell_still_works():
    """안쪽 문단(각주 글·표 칸)의 글도 함께 바뀐다 — 바깥 문단을 다루면서 안쪽을 놓치지 않는다."""
    d = _plain_doc_with(" 바깥 글 가나다.")
    d, _ = eo.footnote(d, {"after_text": "바깥 글 가나다.", "text": "각주 안 가나다"})
    d2, msg = eo.replace_text(d, {"find": "가나다", "replace": "라마바"})
    x2 = _sec(d2)
    assert "가나다" not in x2 and "바깥 글 라마바." in x2 and "각주 안 라마바" in x2 and "2곳" in msg
    assert eo.check_bytes(d2) == []


def test_replace_text_in_run_with_tab_child():
    """「가)⇥본문」 처럼 글 조각 안에 탭 표시가 든 문단."""
    d = _doc()
    x = _sec(d)
    m = re.search(r"<hp:t>([^<]{2,})</hp:t>", x)
    x = x[:m.start()] + '<hp:t>가)<hp:tab width="1000" leader="0" type="1"/>시험 글을 지움.</hp:t>' + x[m.end():]
    d = _put(d, x)
    d2, msg = eo.replace_text(d, {"find": "시험 글을 지움.", "replace": ""})
    x2 = _sec(d2)
    assert "시험 글을 지움." not in x2 and '가)<hp:tab width="1000" leader="0" type="1"/></hp:t>' in x2 and "1곳" in msg


def test_replace_many_items_reports_each_place():
    d = _plain_doc_with(" 첫째 시험 글. 둘째 시험 글.")
    d2, msg = eo.replace_text(d, {"items": [{"find": " 첫째 시험 글."}, " 둘째 시험 글.", {"find": "없는 글"}]})
    x2 = _sec(d2)
    assert "첫째 시험 글" not in x2 and "둘째 시험 글" not in x2
    assert "3곳 가운데 2곳" in msg and "없는 글" in msg and "찾지 못했다" in msg
    with pytest.raises(eo.EditError) as e:
        eo.replace_text(d, {"items": ["없는 글 하나", "없는 글 둘"]})
    assert "없는 글 하나" in str(e.value) and "없는 글 둘" in str(e.value)
    # 각 항목의 replace 를 따른다(빠지면 지우기)
    d3, _ = eo.replace_text(d, {"items": [{"find": "첫째", "replace": "1번"}, {"find": "둘째"}]})
    assert "1번 시험 글." in _sec(d3) and "둘째" not in _sec(d3)


def test_replace_tool_desc_mentions_items():
    t = next(t for t in eo.TOOLS if t["name"] == "hwp_replace")
    assert "items" in t["desc"] and "items" in t["args"]


# ── 에이전트 루프: 잇달아 못 바꾼 쓰기 막기는 같은 글만 ──

def _client(replies):
    it = iter(replies)

    class C:
        def create(self, **kw):
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(it)))])
    return SimpleNamespace(model="m", client=SimpleNamespace(chat=SimpleNamespace(completions=C())))


def _step(action, **args):
    return json.dumps({"thought": "t", "action": action, "args": args}, ensure_ascii=False)


def test_noop_block_only_stops_same_target_not_a_new_place():
    ran = []

    def rep(a):
        ran.append(a["find"])
        return "바뀐 것 1곳" if a["find"].startswith("지표별") else f"바꾸지 않았다 — 「{a['find']}」 을 찾지 못했다(0곳)."
    tools = [doc_agent.Tool("hwp_replace", "찾아 바꾸기", rep, writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_replace", find="학과별 수요를 반영해 단계적으로 추진함.", replace=""),
               _step("hwp_replace", find="학과별 수요를 반영해", replace=""),
               _step("hwp_replace", find="단계적으로 추진함.", replace=""),
               _step("hwp_replace", find="단계적", replace=""),                  # 같은 글의 조각 — 막는다
               _step("hwp_replace", find="지표별 목표는 매 학기 점검함.", replace=""),   # 다른 곳 — 한다
               _step("finish", message="한 곳은 찾지 못했습니다")]
    ep = doc_agent.run(_client(replies), "「학과별 수요를 반영해 단계적으로 추진함.」과 「지표별 목표는 매 학기 점검함.」 지워 줘", lambda: "s", tools)
    assert "단계적" not in ran and "지표별 목표는 매 학기 점검함." in ran
    assert "아무것도 바꾸지 못했다" in ep.steps[3]["observation"]
    assert ep.finished and ep.writes >= 1


def test_repeat_note_points_to_write_tools_first():
    tools = [doc_agent.Tool("hwp_review", "다시 읽기", lambda a: "글"),
             doc_agent.Tool("hwp_fields", "칸 보기", lambda a: "칸"),
             doc_agent.Tool("hwp_replace", "찾아 바꾸기", lambda a: "1곳을 바꿨다", writes=True),
             doc_agent.Tool("finish", "끝", lambda a: a.get("message", ""), final=True)]
    replies = [_step("hwp_review"), _step("hwp_review"), _step("hwp_review"),
               _step("hwp_replace", items=["가"]), _step("finish", message="지웠습니다")]
    ep = doc_agent.run(_client(replies), "여러 곳 지워 줘", lambda: "s", tools)
    obs = ep.steps[2]["observation"]
    assert "hwp_replace" in obs and obs.index("hwp_replace") < obs.index("hwp_fields")
    assert ep.finished


def test_review_section_arg_reads_later_section():
    """hwp_review {section} — 인자 없는 다시 읽기가 결과 한도에 앞 절만 보이던 것(운영 713). 뒤쪽 절을 짚어 읽는다."""
    from zzaimy.app import doc_review
    from zzaimy.app.main import _review_scope
    assert _review_scope({}, "요청 글") == "요청 글"
    assert doc_review.asked_sections(_review_scope({"section": 5}, "")) == {5}
    assert doc_review.asked_sections(_review_scope({"section": "4. 세부 프로그램"}, "")) == {4}


def test_replace_absorbs_same_shape_tail_paren():
    """바꿀 글 끝 괄호와 같은 꼴 괄호가 찾은 자리 뒤에 이미 있으면 함께 바꾼다 — 12-08 대화 947 운영기간 「(3개월) (4개월) (3개월)」."""
    d = _plain_doc_with(" 2026. 03. 02. ~ 2026. 06. 13. (4개월) 운영")
    d2, msg = eo.replace_text(d, {"find": "2026. 03. 02. ~ 2026. 06. 13.", "replace": "2026. 09. 01. ~ 2026. 12. 15. (3개월)"})
    x = _sec(d2)
    assert "2026. 09. 01. ~ 2026. 12. 15. (3개월) 운영" in x
    assert "(4개월)" not in x


def test_replace_keeps_other_shape_paren():
    d = _plain_doc_with(" 2026. 03. 02. (월) 시작")
    d2, _ = eo.replace_text(d, {"find": "2026. 03. 02.", "replace": "2026. 09. 01. (3개월)"})
    assert "(3개월) (월) 시작" in _sec(d2)                 # 꼴이 다른 괄호는 그대로


def _heading_doc() -> bytes:
    p = lambda t: f'<hp:p id="1"><hp:run><hp:t>{t}</hp:t></hp:run></hp:p>'
    fp = lambda n, i: (f'<hp:p id="2"><hp:run><hp:ctrl><hp:fieldBegin id="{i}" type="CLICK_HERE" name="{n}" editable="1"><hp:parameters/></hp:fieldBegin></hp:ctrl>'
                       f'<hp:t>본문 입력</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="{i}" fieldid="{i}"/></hp:ctrl></hp:run></hp:p>')
    parts = [p("2.2. 자율성과지표"), fp("절:2.2. 자율성과지표", 1)]
    for i in (1, 2):
        parts += [p(f"2.2.{i}. 자율성과지표-{i} : OOO"), fp(f"절:2.2.{i}. 자율성과지표-{i} : OOO", 10 + i)]
    d = _doc()
    x = _sec(d)
    return _put(d, x.replace("</hs:sec>", "".join(parts) + "</hs:sec>"))


def test_scoped_replace_reaches_section_heading_and_renames_only_that_section():
    """절 범위로 제목의 OOO 를 바꾸면 그 절 제목 줄에서 바꾸고 그 절 이름만 고친다 — 범위 안(필드 문단부터)에 제목이 없어 0곳으로 끝나
    기안기 대기 명령만 네 번 넣었다(12-24 v4 회차 1224b 요청 1). 같은 OOO 를 가진 형제 절은 그대로."""
    d, msg = eo.replace_text(_heading_doc(), {"items": [
        {"find": "OOO", "replace": "코어기업 성과율", "scope": {"field": "2.2.1. 자율성과지표-1 : OOO"}},
        {"find": "OOO", "replace": "교육운영 지수", "scope": {"field": "2.2.2. 자율성과지표-2 : OOO"}}]})
    x = _sec(d)
    assert "2개 가운데 2곳" in msg or "2곳 가운데 2곳" in msg, msg
    assert "2.2.1. 자율성과지표-1 : 코어기업 성과율</hp:t>" in x and "2.2.2. 자율성과지표-2 : 교육운영 지수</hp:t>" in x
    assert 'name="절:2.2.1. 자율성과지표-1 : 코어기업 성과율"' in x and 'name="절:2.2.2. 자율성과지표-2 : 교육운영 지수"' in x


def test_deleting_check_markers_inside_sentences_is_refused():
    """문장 속 「[확인 필요]」 를 빈 글로 지우면 값 자리에 구멍이 남는다(「충원율은  연속 100%」「합계  원에서」) — 막고 값으로 바꾸거나
    문장을 고쳐 쓰게 한다(12-25 v4 1224b 요청 9: 7곳을 한 번에 지움). 구멍이 생기지 않는 지우기는 그대로 된다."""
    d = _plain_doc_with(" 충원율은 [확인 필요] 연속 100%이며, 2025년 합계 [확인 필요] 원에서 줄었다.")
    with pytest.raises(eo.EditError) as ex:
        eo.replace_text(d, {"find": "[확인 필요]", "replace": ""})
    assert "구멍" in str(ex.value) and "값으로 바꾸" in str(ex.value)
    d2 = _plain_doc_with(" 충원율은 연속 100%임(근거: 공시).")
    out, msg = eo.replace_text(d2, {"find": "(근거: 공시)", "replace": ""})
    assert "1곳을 바꿨다" in msg


def test_rewriting_own_part_table_is_not_a_duplicate():
    """소제목을 다시 쓰며 그 소제목에 든 표를 함께 넣으면 되풀이가 아니다 — 다른 소제목에 같은 표를 다시 적을 때만 되풀이(12-25 v4 1224b 요청 10)."""
    p = lambda t: f'<hp:p id="1"><hp:run><hp:t>{t}</hp:t></hp:run></hp:p>'
    d = _doc()
    tid = None
    x = _sec(d)
    parts = p("1.2. 대내 여건") + p("본문")
    x = x.replace("</hs:sec>", parts + "</hs:sec>")
    d = _put(d, x)
    from zzaimy.app import webhwp_edit_ops as eo2
    from zzaimy.app import webhwp_write as ww2
    merged = "2.1. 비전 및 목표\n본문\n\n| 구분 | 현재치 |\n|---|---|\n| 충원율 | 100% |\n\n2.2. 연계\n| 가 | 나 |\n|---|---|\n| 1 | 2 |\n"
    assert eo2.table_parts(ww2.parse_body(merged)) == ["2.1", "2.2"]          # 이은 글의 표마다 제 소제목(12-25 1224b 요청 13)
    assert eo2.table_parts(ww2.parse_body("### 1.2 대내 여건\n| a | b |\n|---|---|\n| 1 | 2 |")) == ["1.2"]
    assert eo2.table_parts(ww2.parse_body("본문만\n\n| a | b |\n|---|---|\n| 1 | 2 |")) == [""]
    sec = _sec(d)
    assert eo2._part_before(sec, len(sec)) == "1.2"
