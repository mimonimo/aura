"""막대 도식 — 단위가 다른 계열은 단위 묶음마다 나란한 그래프로(12-29 v4 1230 요청 27 그림 비교)."""
from __future__ import annotations

import io

from PIL import Image

from zzaimy.app import diagram as dg

TWO = ("막대: 연차별 목표\n- 구분 | 참여 기관 수(개소) | 만족도(%)\n"
       "- 1차 | 12 | 70\n- 2차 | 20 | 75\n- 3차 | 28 | 80")
ONE = ("막대: 연차별 목표\n- 구분 | 참여 학생(명) | 수료 학생(명)\n"
       "- 1차 | 120 | 90\n- 2차 | 150 | 110")


def test_two_units_split_into_two_groups():
    g = dg.bar_unit_groups(["참여 기관 수(개소)", "만족도(%)"], [["12", "70"], ["20", "75"]])
    assert g == [("개소", [0]), ("%", [1])]
    # 이름에 단위가 없으면 값 꼴(%)과 괄호 마지막 토막(「(’27, 명)」)에서
    g2 = dg.bar_unit_groups(["공급(’27, 명)", "비율"], [["30", "12%"], ["40", "15%"]])
    assert g2 == [("명", [0]), ("%", [1])]
    # 셋 넘는 묶음, 모르는 단위 계열은 따로 한 묶음
    g3 = dg.bar_unit_groups(["가(명)", "나(%)", "다(백만원)", "라"], [["1", "2", "3", "4"]])
    assert [u for u, _ in g3] == ["명", "%", "백만원", ""]


def test_one_unit_not_split(monkeypatch):
    assert dg.bar_unit_groups(["참여 학생(명)", "수료 학생(명)"], [["120", "90"]]) == [("", [0, 1])]
    # 아는 단위가 하나뿐이면(나머지 모름) 나누지 않는다 — 예전 그림 그대로
    assert len(dg.bar_unit_groups(["입학정원", "특성화 비율"], [["2,161", "26.7%"]])) == 1
    # 연도만 든 괄호는 단위가 아니다
    assert len(dg.bar_unit_groups(["공급('27)", "수요('28)"], [["1", "2"]])) == 1

    def boom(*a, **k):
        raise AssertionError("단위 하나인데 나눠 그렸다")
    monkeypatch.setattr(dg, "_chart_panels", boom)
    Image.open(io.BytesIO(dg.render(ONE))).verify()


def test_render_split_png(monkeypatch):
    calls = []
    orig = dg._chart_panels
    monkeypatch.setattr(dg, "_chart_panels", lambda *a, **k: calls.append(a[2]) or orig(*a, **k))
    png = dg.render(TWO)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    img = Image.open(io.BytesIO(png))
    assert img.size[0] == dg.W and img.size[1] > 200
    assert calls and len(calls[0]) == 2
    assert dg.spec_of_png(png).strip() == TWO.strip()


def test_four_groups_wrap_to_second_row():
    txt = ("막대: 넷\n- 구분 | 가(명) | 나(%) | 다(백만원) | 라(건)\n"
           "- 1차 | 10 | 70 | 300 | 4\n- 2차 | 12 | 75 | 320 | 5")
    one_row = dg.render("막대: 셋\n- 구분 | 가(명) | 나(%) | 다(백만원)\n- 1차 | 10 | 70 | 300\n- 2차 | 12 | 75 | 320")
    two_rows = dg.render(txt)
    h1 = Image.open(io.BytesIO(one_row)).size[1]
    h2 = Image.open(io.BytesIO(two_rows)).size[1]
    assert h2 > h1 * 1.5
