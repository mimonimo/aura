"""다시 읽기 후보를 이번 요청에서 바뀐 절로 — 요청 글에 「3. …」 번호가 없을 때(12-30 v4 1231 요청 28)."""
from pathlib import Path

import pytest

from zzaimy.app import doc_review as dr

R = Path("/Users/jun/aigen/aura/zzaimy-capstone/data/eval_sets/특성화2026_v4/runs/20261229-121449")


@pytest.mark.skipif(not (R / "turn_28.hwpx").exists(), reason="회차 작업본(로컬 전용)이 없다")
def test_touched_sections_limit_candidates():
    before, now = (R / "turn_27.hwpx").read_bytes(), (R / "turn_28.hwpx").read_bytes()
    t = dr.changed_sections(before, now)
    assert t and all("대내·외" not in x for x in t)
    whole = dr.review(now, "3.1 나머지 프로그램 두 개 이어서 써 줘.")
    scoped = dr.review(now, "3.1 나머지 프로그램 두 개 이어서 써 줘.", touched=t)
    cands = lambda o: o.split("담당자가 이 문서를 받았을 때")[0]   # noqa: E731
    assert "대내·외 여건 분석" in cands(whole) and "하위 항목이 가) 다음" not in cands(scoped)
    assert "이번 요청에서 바뀐 절" in scoped


def test_changed_sections_same_doc_is_empty():
    if not (R / "turn_27.hwpx").exists():
        pytest.skip("회차 작업본 없음")
    b = (R / "turn_27.hwpx").read_bytes()
    assert dr.changed_sections(b, b) == set()


def test_period_header_row_is_not_values():
    hdr = ["구분", "1차년도('26)", "2차년도('27)", "3차년도('28)", "4차년도('29)", "5차년도('30)"]
    assert not any(dr._value_cell_head(c) for c in hdr)
    assert not any(dr._value_cell_head(c) for c in ["2026 하반기", "2027 1Q", "1단계('27)", "기준값('26.4.)"])
    assert sum(dr._value_cell_head(c) for c in ["2,161명", "2,140명", "70명"]) == 3


def test_diagram_where_uses_field_chain_not_inline_reference():
    """도식 넣은 자리 — 글 가운데의 다른 절 참조(「1.1. 정원 감축…」)가 아니라 그 절 필드의 위 제목 사슬(12-30 v4 1231 요청 30)."""
    if not (R / "turn_29.hwpx").exists():
        pytest.skip("회차 작업본 없음")
    from zzaimy.app import webhwp_edit_ops as eo
    spec = "제목: 추진전략 | 시험\n열: P1. 가\n- 하나 | 설명\n- 둘 | 설명\n열: P2. 나\n- 셋 | 설명\n- 넷 | 설명"
    msg = eo.diagram_op((R / "turn_29.hwpx").read_bytes(), {"spec": spec, "at": {"field": "(2) 1단계(’26~’27년) 세부 추진계획#2", "where": "end"}})[1]
    assert "2.1.2 프로그램별 추진계획" in msg and "1.1. 정원 감축" not in msg.split("앞 글")[0]
