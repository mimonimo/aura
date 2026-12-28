"""같은 이름 칸(「(2) 1단계 세부 추진계획#10·#16」) — 프로그램 1 칸에 프로그램 2 글이 들어가던 일(12-28 v4 1229 요청 24).

원인: 서브에게 준 칸 앞뒤 양식 글이 「… [이 자리에 쓴다] 2) 특성화 전담교원 …」 처럼 다음 프로그램 제목으로 끝나, 먼저 세우는 계획이
그 제목을 제 칸의 주제로 읽었다(계획 지시에는 칸 자리가 없었다). 칸 이름 풀기는 #번호를 지켰다(따옴표 갈래만 달라도 그 칸).
"""
from __future__ import annotations

from zzaimy.app import delegate
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_write as ww
from zzaimy.app.webhwp_edit_ops import match_field

UP = ["Ⅱ. 사업추진 계획", "2. 교육혁신 계획", "2.5. 우수 교원 확보 및 교원 역량강화", "2.5.2 프로그램별 추진계획"]
P1, P2 = "1) 특성화 분야 우수교직원 확보", "2) 특성화 전담교원 교수법·신기술 역량 강화"
F10, F16 = "절:(2) 1단계(’26~’27년) 세부 추진계획#10", "절:(2) 1단계(’26~’27년) 세부 추진계획#16"
PATHS = {"절:" + P1: UP, "절:(1) 5개년 추진계획(’26~’30년)#10": UP + [P1], F10: UP + [P1],
         "절:" + P2: UP, "절:(1) 5개년 추진계획(’26~’30년)#16": UP + [P2], F16: UP + [P2],
         "절:1) 반도체 직무모듈 교육모델 개발": UP[:2], "절:(2) 1단계(’26~’27년) 세부 추진계획#2": UP[:2] + ["1) 반도체 직무모듈 교육모델 개발"],
         "절:1) 특성화 교육과정 연계 유연학사제도 혁신": UP[:2],
         "절:(2) 1단계(’26~’27년) 세부 추진계획#8": UP[:2] + ["1) 특성화 교육과정 연계 유연학사제도 혁신"]}
P2_TEXT = ("(가) 1단계 목표\n① 정량 목표: 산업체 현장연수 교원 2명, AI특강 3건\n② 세부프로그램: 교원 신기술 연수, 특성화 전담교원 대상 "
           "AI 교수법 특강, 역량 진단\n| 세부프로그램 | 금액(천원) |\n|---|---|\n| 교원 신기술 연수 | 10,000 |")
P1_TEXT = ("(가) 1단계 목표\n① 정량 목표: 학연산 JA교원 12명 채용, MD과정 전담교원 12명 배치, 실습코디네이터 10명 채용\n"
           "② 세부프로그램: JA교원 확보(51,000천원), MD과정 전담교원 배치, 실습코디네이터 운영")


class HW:
    """작업본 없이 칸 이름·위 제목 사슬만 — HwpTools.resolve 와 같은 풀기(match_field)."""
    def _paths(self):
        return PATHS

    def _fields(self):
        return [{"name": n, "kind": "절", "text": ""} for n in PATHS]

    def resolve(self, name, kinds=("칸", "표", "절", "입력")):
        fl = list(PATHS)
        if name in fl:
            return name
        return match_field(fl, name, lambda n: n.split(":")[0] in kinds)[0]


def test_ascii_quote_name_keeps_number_tail_and_refuses_guess():
    """곧은 따옴표로 적어도 #번호 그대로 그 칸, #번호가 없거나 없는 번호면 고르지 않는다(추측 금지)."""
    names = list(PATHS)
    assert match_field(names, "(2) 1단계('26~'27년) 세부 추진계획#10")[0] == F10
    assert match_field(names, "(2) 1단계('26~'27년) 세부 추진계획#16")[0] == F16
    assert match_field(names, "(2) 1단계('26~'27) 세부 추진계획#16")[0] == F16          # 「년」 빠짐도 번호는 지킨다
    hit, hits = match_field(names, "(2) 1단계('26~'27년) 세부 추진계획")
    assert hit is None                                                                   # 번호 없음 — 셋 가운데 고르지 않는다
    assert match_field(names, "(2) 1단계('26~'27년) 세부 추진계획#22")[0] is None         # 없는 번호


def test_section_context_marks_next_program_heading():
    """쓸 자리 뒤 양식 글의 다음 칸 제목은 「다음 칸 제목」 으로 표시하고 그 뒤 안내는 뺀다 — 서브가 다음 프로그램을 제 주제로 읽지 않게."""
    tail = P2 + "\n※ 작성방법: 프로그램별 2쪽 이내"
    out = ww._mark_next_head(tail, "절:" + P2)
    assert out.splitlines() == [ww.NEXT_HEAD, P2]
    # 다음 칸 이름이 #번호·곧은 따옴표로 달라도 같은 줄로 본다
    out = ww._mark_next_head("본 칸 예시 글\n(2) 1단계(’26~’27년) 세부 추진계획", "절:(2) 1단계('26~'27년) 세부 추진계획#10")
    assert out.splitlines() == ["본 칸 예시 글", ww.NEXT_HEAD, "(2) 1단계(’26~’27년) 세부 추진계획"]
    assert ww._mark_next_head("작성 예시", "절:" + P2) == "작성 예시"                    # 다음 칸 제목이 없으면 그대로
    # 작성방법 읽기(guide_of)는 쓸 자리 앞만 본다 — 표시가 붙어도 요구 요소는 그대로
    ctx = "※ 작성방법: 표로 작성\n[이 자리에 쓴다]\n" + ww._mark_next_head(tail, "절:" + P2)
    assert wa.needs_of(wa.guide_of(ctx)) == ["표"]


def test_plan_and_check_prompts_carry_place():
    """계획·점검·검색어 지시에도 칸 자리(위 제목 사슬)와 같은 과제의 다른 프로그램이 들어간다."""
    place, kids, others = delegate.field_place(HW(), F10)
    lines = delegate.place_lines({"place": place, "others": others})
    assert P1 in lines and "다른 프로그램" in lines and P2 in lines


def test_delegate_uses_real_names_for_siblings_order_and_program_check():
    """곧은 따옴표로 맡겨도 차례·함께 맡긴 절 요지·프로그램 확인은 작업본 이름으로 — 제 요지가 「다른 절 요지」 로 가지 않는다."""
    dl = delegate.Delegator.__new__(delegate.Delegator)
    dl.hw = HW()
    a16 = {"section": "(2) 1단계('26~'27년) 세부 추진계획#16", "gist": "x"}
    a10 = {"section": "(2) 1단계('26~'27년) 세부 추진계획#10", "gist": "y"}
    assert dl._canon(a10["section"]) == F10
    assert [x["gist"] for x in dl._doc_order([a16, a10])] == ["y", "x"]
    bad = [{"section": "(2) 1단계('26~'27년) 세부 추진계획#10",
            "gist": "프로그램2 특성화 전담교원 교수법 신기술 역량 연수 1단계 목표"}]
    assert "맡기지 않았다" in dl._program_mismatch(bad)                                  # 곧은 따옴표여도 프로그램 확인을 건너뛰지 않는다


def _tools():
    t = wa.HwpTools.__new__(wa.HwpTools)
    t._paths = lambda: PATHS
    t._asked_refs = lambda: []
    return t


def test_program_drift_flags_other_program_text_once():
    """같은 이름 칸에 다른 프로그램 글이면 한 번 돌려보내고(맞는 칸 이름까지), 같은 field 로 다시 쓰면 넣는다. 제 프로그램 글은 지난다."""
    assert wa.program_drift(PATHS, F10, P2_TEXT) == (P1, P2)
    assert wa.program_drift(PATHS, F10, P1_TEXT) is None
    assert wa.program_drift(PATHS, F16, P2_TEXT) is None
    assert wa.program_drift(PATHS, "절:" + P1, P2_TEXT) is None                         # 같은 이름 칸이 아니면 보지 않는다
    t = _tools()
    note = t._drift_note(F10, P2_TEXT)
    assert note.startswith("쓰지 않았다") and F16[2:] in note and P1[:10] in note
    assert t._drift_note(F10, P2_TEXT) == ""                                             # 두 번째는 넣는다


def test_place_check_refuses_number_and_under_conflict():
    """칸 이름(#10)과 under(프로그램 2)가 서로 다른 칸을 가리키면 말없이 바꿔 쓰지 않고 거절한다. 번호 없는 이름이면 under 로 고른다."""
    t = _tools()
    out = t.place_check(F10, {"under": P2})
    assert out.startswith("쓰지 않았다") and F16[2:] in out
    assert t.place_check(F16, {"under": P2}) == F16
    assert t.place_check("절:(2) 1단계(’26~’27년) 세부 추진계획", {"under": P2}) == F16
