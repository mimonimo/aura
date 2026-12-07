"""작업 내역 진행 표시와 끊긴 요청 답의 문구 — 담당자가 아는 짧은 말, 문서는 번호 말고 제목, 긴 줄표 없이(12-07)."""

from zzaimy.app import doc_agent, webhwp_edit_ops
from zzaimy.app.main import _cut_short_summary, _left_sections_note, CUT_SHORT_TAIL


def test_step_labels_use_titles_not_numbers():
    lab = doc_agent._step_label
    assert lab("read_found", {"document": "55344"}) == "찾은 문서 이어서 읽는 중"
    assert lab("read_found", {"document": "(문서 55344)"}) == "찾은 문서 이어서 읽는 중"
    assert lab("read_found", {"document": "2026 사업 계획서"}) == "「2026 사업 계획서」 이어서 읽는 중"
    long = lab("read_found", {"document": "가" * 60})
    assert "…" in long and len(long) < 40
    # 도구가 show 를 주면 그것이 앞선다(번호 → 제목은 찾은 문서 목록을 가진 쪽이 안다)
    tool = doc_agent.Tool("read_found", "", lambda a: "", show=lambda a: "「공고문」 이어서 읽는 중")
    assert lab("read_found", {"document": "55344"}, tool) == "「공고문」 이어서 읽는 중"
    broken = doc_agent.Tool("read_found", "", lambda a: "", show=lambda a: 1 / 0)
    assert lab("read_found", {"document": "55344"}, broken) == "찾은 문서 이어서 읽는 중"


def test_step_labels_plain_words():
    lab = doc_agent._step_label
    assert lab("delegate_section", {"sections": ["1. 개요"] * 6}) == "6개 절 나눠 쓰는 중"
    assert lab("delegate_section", {"sections": ["1. 개요"]}) == "「1. 개요」 쓰는 중"
    assert lab("hwp_map", {}) == "문서 구조 살피는 중"
    assert lab("hwp_tables", {}) == "문서 속 표 살피는 중"
    assert lab("hwp_fields", {}) == "채울 칸과 절 살피는 중"
    assert lab("hwp_replace", {}) == "문구 바꾸는 중"
    assert lab("hwp_repeat_block", {}) == "과제·항목 칸 늘리는 중"
    banned = ("맡겨", "양식 지도", "견본 블록", "찾아 바꾸기", "—")
    names = list(webhwp_edit_ops.DOING) + ["read_found", "delegate_section", "hwp_fields", "hwp_tables", "hwp_form_create", "aggregate_facts"]
    for n in names:
        t = lab(n, {"sections": ["a", "b"], "group_by": ["월"], "title": "결과보고서"})
        assert t.endswith("중") and not any(b in t for b in banned), (n, t)
    assert all(not any(b in v for b in banned) for v in webhwp_edit_ops.LABELS.values())


def test_cut_short_answer_is_short_and_natural():
    steps = [{"action": "hwp_write", "observation": "「1. 개요」 을 썼다."},
             {"action": "hwp_write", "observation": "「2) 주제 선정」 을 썼다."}]
    got = _cut_short_summary(steps, steps)
    assert got == "이번 요청에서 「1. 개요」·「2) 주제 선정」을 썼습니다. " + CUT_SHORT_TAIL
    assert "—" not in got and "멈췄" not in got


def test_left_sections_note():
    assert _left_sections_note(6, 2, ["3. 추진", "4", "5", "6"]) == "절 6개 가운데 2개를 썼습니다. 남은 절 4개는 「계속 써 줘」라고 하시면 이어서 씁니다."
    none = _left_sections_note(6, 0, ["1. 개요", "2", "3", "4", "5", "6"])
    assert none.startswith("아직 쓴 절은 없습니다.") and "「1. 개요」부터 절 6개" in none
    assert "문서 기록" not in none and "—" not in none
