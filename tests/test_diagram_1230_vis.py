"""12-29 v4 1230 그림 비교 — 단계 제목 줄, 빈 아래 칸, 들여쓰기 없는 조직도."""
from zzaimy.app import diagram as dg


def test_bare_line_after_untitled_kind_is_title():
    sp = dg.parse("단계:\n1단계 기반 구축('26~'27)\n- 규정 정비\n- 학과 개편\n- 의견수렴")
    sec = sp["sections"][0]
    assert sec["title"] == "1단계 기반 구축('26~'27)" and len(sec["items"]) == 3


def test_titled_kind_keeps_items():
    sp = dg.parse("단계: 로드맵\n- 가\n- 나\n- 다")
    assert [i["parts"] for i in sp["sections"][0]["items"]] == [["가"], ["나"], ["다"]]


def test_lone_first_root_heads_org_tree():
    roots = dg._tree(dg.parse("위계:\n- 총장\n- 위원회\n- 사업단\n  - 지원팀")["sections"][0]["items"])
    assert len(roots) == 1 and roots[0]["label"] == "총장" and [c["label"] for c in roots[0]["children"]] == ["위원회", "사업단"]


def test_parallel_units_stay_parallel():
    roots = dg._tree(dg.parse("위계:\n- 기획처\n  - 기획팀\n- 교무처\n  - 학사팀\n- 학생처")["sections"][0]["items"])
    assert [r["label"] for r in roots] == ["기획처", "교무처", "학생처"]


def test_roadmap_without_details_renders():
    assert dg.render("단계: 로드맵\n- 가\n- 나\n- 다")[:4] == b"\x89PNG"


def test_todo_split_keeps_thousands_comma():
    from zzaimy.app import diagram_svg as ds
    assert ds._todo_split("2026.10.~2027.02., 주관 추진단, 6,000천원") == ["2026.10.~2027.02.", "주관 추진단", "6,000천원"]
