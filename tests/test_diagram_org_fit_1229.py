"""12-29 v4 1230 요청 36 — 조직도 마디 글이 상자 밖으로 잘림, 괄호 안 「:」 로 이름이 갈림."""
from zzaimy.app import diagram as dg
from zzaimy.app import diagram_svg as dsv


def test_colon_inside_parentheses_does_not_split_label():
    assert dg._parts("특성화사업추진위원회(위원장: 총장, 9명)") == ["특성화사업추진위원회(위원장: 총장, 9명)"]
    assert dg._parts("사업단: 사업 총괄") == ["사업단", "사업 총괄"]


def test_org_long_spine_label_shrinks_to_one_line():
    spec = dg.parse("틀: 조직\n- 총장\n  - 특성화사업추진위원회(위원장: 총장, 9명)\n  - 특성화사업단(산학협력단 아래)\n    - 인재양성팀\n    - 지원팀")
    svg = dsv.to_svg(spec)
    assert svg and "특성화사업단(산학협력단 아래)" in svg
    assert "특성화사업추진위원회(위원장: 총장, 9명)" in svg


def test_twin_diagrams_finds_near_same_specs(monkeypatch):
    a = {"no": 1, "spec": "제목: 비전 | 코어기업 채용 연계\n열: 목표\n- 충원율 100% | 취업률 90%\n- 학사구조 혁신 | 채용직결형 교육모델", "title": "비전", "near": "가"}
    b = {"no": 2, "spec": "제목: 비전 체계도\n열: 목표\n- 충원율 100% | 취업률 90%\n- 학사구조 혁신 | 채용직결형 교육모델", "title": "비전 체계도", "near": "나"}
    c = {"no": 3, "spec": "순환: 성과관리\n- 계획 | 지표 설정\n- 실행 | 프로그램 운영\n- 점검 | 월 1회", "title": "", "near": "다"}
    monkeypatch.setattr(dg, "find", lambda data, ledger=None: [a, b, c])
    tw = dg.twin_diagrams(b"")
    assert [(x["no"], y["no"]) for x, y, _ in tw] == [(1, 2)]


def test_diagram_op_reports_subheading_where_it_landed():
    """도식을 절 끝에 넣으면 바로 앞 소제목을 알린다 — 1.2 도식이 1.3 글 뒤에 놓였다(12-29 v4 1230 요청 39)."""
    import re as _re
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_write as ww
    from pathlib import Path
    p = Path("/Users/jun/aigen/aura/zzaimy-capstone/data/eval_sets/특성화2026_v4/runs/20261229-005115/turn_39.hwpx")
    if not p.exists():
        import pytest
        pytest.skip("회차 작업본 없음")
    _new, msg = eo.diagram_op(p.read_bytes(), {"spec": "흐름: 집행 단계\n계획 → 집행 → 점검", "at": {"field": "1. 5개년 재정집행 계획(’26년∼’30년)"}}, {})
    assert "› 1.1." in msg and "넣은 자리: 「" in msg
