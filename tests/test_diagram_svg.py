"""도식 틀(SVG) — 「틀: …」 도식 글이 틀 그림이 되고, SVG 원문을 PNG 에 담는다(12-14)."""
import pytest

from zzaimy.app import diagram as dg, diagram_svg as ds

STRAT = """틀: 추진전략
제목: 추진전략 | 산학 공동 교육 강화
열: 운영주체별 역할
- 총괄 | 사업단
- 운영 | 학과
순환: PDCA 운영
- P 계획 | 수요조사
- D 운영 | 공동 교과
- C 점검 | 만족도 점검
- A 환류 | 차년도 반영
열: 성과관리
- 성과 | 채용 연계율
아래: 정기점검으로 지속가능성 확보"""


def test_parse_keeps_template_and_unparse_round_trip():
    sp = dg.parse(STRAT)
    assert sp["template"] == "추진전략" and [s["kind"] for s in sp["sections"]] == ["column", "cycle", "column"]
    assert dg._unparse(sp).startswith("틀: 추진전략")


@pytest.mark.parametrize("name,text", [
    ("strategy", STRAT),
    ("hub", "틀: 허브\n제목: 직속 | 사업단\n열: 기획처\n- 규정 검토\n열: 학사처\n- 교육과정\n아래: 협업"),
    ("steps", "틀: 단계\n단계: 절차\n- STEP 1 | 계획 | 분석·수렴\n- STEP 2 | 심의 | 의결"),
    ("beforeafter", "틀: 전후\n열: AS-IS\n- 분절 운영\n열: TO-BE\n- 공동 운영"),
    ("org", "틀: 조직\n위계: 조직\n- 총장\n  - 평가위원회\n  - 사업단\n    - 운영팀\n    - 성과팀"),
])
def test_each_template_builds_svg(name, text):
    sp = dg.parse(text)
    assert ds.template_of(sp["template"]) == name
    svg = ds.to_svg(sp)
    assert svg and svg.startswith("<svg") and "</svg>" in svg


def test_unknown_template_falls_back_to_default_picture():
    sp = dg.parse("틀: 없는틀\n열: 가\n- 하나\n- 둘")
    assert ds.to_svg(sp) is None
    assert dg.render("틀: 없는틀\n열: 가\n- 하나\n- 둘").startswith(b"\x89PNG")


@pytest.mark.skipif(not ds.rasterizer(), reason="rsvg-convert 없음")
def test_render_embeds_svg_source():
    png = dg.render(STRAT)
    assert png.startswith(b"\x89PNG") and b"aura-svg" in png
    assert "틀: 추진전략" in (dg.spec_of_png(png) or "")


def test_too_tall_template_falls_back(monkeypatch):
    """틀 그림도 높이 상한(MAX_H)을 지킨다 — 넘으면 None(기본 그림으로)."""
    sp = dg.parse("틀: 전후\n열: AS-IS\n- 분절 운영\n- 수요 미흡\n열: TO-BE\n- 공동 운영")
    assert ds.to_svg(sp)
    monkeypatch.setattr(dg, "MAX_H", 100)
    assert ds.to_svg(sp) is None
