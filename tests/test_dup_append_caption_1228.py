"""12-28 v4 1229 요청 10 — 덧붙이기 글 중간에 절에 이미 있는 소제목(1.2.)을 다시 넣어 1.2 덩이가 둘이 된 것, 표만 지워 캡션 줄이 남은 것."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

from tests.test_delegate import _work
from tests.test_hwp_clear import _hwpx, _p, _table
from zzaimy.app import webhwp
from zzaimy.app import webhwp_agent as wa
from zzaimy.app import webhwp_edit_ops as eo

A_ = "지역 산업 인력 수요가 늘어 실무 인재 양성이 시급하다고 분석함."
B_ = "충원율이 꾸준히 높게 유지되어 안정적인 모집 기반을 갖춤."
C_ = "졸업생 취업률이 전국 평균을 웃돌아 현장 맞춤 교육의 성과를 보여 줌."
TBL = "| 구분 | 2024 | 2025 |\n|---|---|---|\n| 충원율 | 98.1 | 99.0 |"


def test_append_with_existing_subheading_in_the_middle_is_returned(tmp_path, monkeypatch):
    """캡션·표로 시작한 덧붙이기 글 중간에 절에 이미 있는 「1.2.」 가 있으면 쓰지 않고 까닭과 세 갈래 길을 돌려준다."""
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=128)
    monkeypatch.setattr(wa.HwpTools, "_watched", lambda self, fid: False)
    assert hw.write({"field": secs[0], "text": f"1.1. 대외 여건\n{A_}\n\n1.2. 대내 여건\n{B_}"}).startswith("「")
    before = hw.current_body(secs[0])
    out = hw.write({"field": secs[0], "append": True,
                    "text": f"<표> 표21. 충원율·취업률 추이\n\n{TBL}\n\n1.2. 대내 여건 분석\n가. 강점\n{C_}"})
    assert out.startswith("쓰지 않았다") and "1.2. 대내 여건 분석" in out and "hwp_revise" in out, out
    assert hw.current_body(secs[0]) == before
    # 소제목 줄 없이 새 내용만이면 그대로 덧붙는다
    assert hw.write({"field": secs[0], "append": True, "text": f"<표> 표21. 충원율 추이\n\n{TBL}\n\n{C_}"}).startswith("「")
    body = hw.current_body(secs[0])
    assert body.count("1.2. 대내 여건") == 1 and C_ in body


def test_dup_subheads_rules():
    prev = f"1.1. 대외 여건\n{A_}\n1.2. 대내 여건\n{B_}\n1.2.1. 강점\n{B_}"
    # 첫 줄이 덩이를 바꾸는 소제목이면 그 아래 번호(1.2.1)와 바로 다음 줄의 같은 머리는 덩이에 드는 것
    assert wa._dup_subheads(prev, f"1.2. 대내 여건\n1.2 대내 여건\n{C_}\n1.2.1. 강점\n{C_}", "1.2") == []
    assert wa._dup_subheads(prev, f"1.2. 대내 여건\n{C_}\n1.1. 대외 여건\n{A_}", "1.2") == ["1.1. 대외 여건"]
    # 표 줄·도식 블록 안, 수치(1.2%)·절에 없는 번호는 보지 않는다
    assert wa._dup_subheads(prev, f"{C_}\n| 1.2. 대내 | 값 |\n```도식\n1.2. 대내\n```\n1.2% 늘었다\n1.3. 종합") == []
    assert wa._dup_subheads(prev, f"{C_}\n**1.2. 대내 여건**\n{C_}") == ["**1.2. 대내 여건**"]


def _sec(data: bytes) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode()


def _plain(data: bytes) -> list[str]:
    x = _sec(data)
    return [eo._text(m.group(0)) for m in re.finditer(r"<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?</hp:p>", x, re.S) if eo._text(m.group(0))]


def test_delete_table_takes_its_caption_above():
    doc = _hwpx(_p("1.2. 대내 여건", 1) + _p("&lt;표 7&gt; 충원율·취업률 추이", 2) + _table([["구분", "값"], ["충원율", "98"]], 100)
                + _p("충원율은 꾸준히 높다.", 3) + _p("&lt;표 8&gt; 취업률", 4) + _table([["구분", "값"], ["취업률", "70"]], 200))
    out, msg = eo.table_edit(doc, {"table": 1, "op": "delete_table"})
    assert "「<표 7> 충원율·취업률 추이」 도 함께 지웠다" in msg, msg
    left = _plain(out)
    assert "<표 7> 충원율·취업률 추이" not in left and "충원율은 꾸준히 높다." in left and "<표 8> 취업률" in left
    assert "1.2. 대내 여건" in left and len(eo.list_tables(eo._Doc(out))) == 1


def test_delete_table_keeps_text_that_is_not_a_caption():
    # 문장 속에서 표를 가리킨 줄, 80자 넘는 줄, 앞 표의 아래 캡션일 수 있는 줄은 남긴다
    long_ = "&lt;표 3&gt; " + "가" * 90
    for before in ("&lt;표 3&gt; 은 충원율 추이를 보여 준다", long_, "충원율 추이는 다음과 같다"):
        doc = _hwpx(_p(before, 2) + _table([["구분", "값"], ["충원율", "98"]], 100))
        out, msg = eo.table_edit(doc, {"table": 1, "op": "delete_table"})
        assert "캡션" not in msg and before.replace("&lt;", "<").replace("&gt;", ">") in _plain(out)
    doc = _hwpx(_table([["가", "1"]], 100) + _p("[표 1] 앞 표", 2) + _table([["나", "2"]], 200))
    out, msg = eo.table_edit(doc, {"table": 2, "op": "delete_table"})
    assert "캡션" not in msg and "[표 1] 앞 표" in _plain(out)


def test_delete_table_takes_caption_below_only_where_doc_puts_captions_below():
    # 논문 판처럼 캡션이 표 아래인 문서 — 지운 표 아래 캡션만, 다음 표 캡션은 남긴다
    doc = _hwpx(_p("본문", 1) + _table([["가", "1"]], 100) + _p("[표 1-1] 가 표", 2) + _p("글", 3)
                + _table([["나", "2"]], 200) + _p("[표 1-2] 나 표", 4) + _p("글", 5)
                + _table([["다", "3"]], 300) + _p("[표 1-3] 다 표", 6))
    out, msg = eo.table_edit(doc, {"table": 2, "op": "delete_table"})
    left = _plain(out)
    assert "[표 1-2] 나 표" not in left and "[표 1-1] 가 표" in left and "[표 1-3] 다 표" in left, (msg, left)
    # 캡션이 표 위인 문서에서는 표 아래의 캡션 꼴 줄(다음 표의 것일 수 있다)을 지우지 않는다
    doc = _hwpx(_p("&lt;표 1&gt; 충원율", 1) + _table([["가", "1"]], 100) + _p("&lt;표 2&gt; 나", 2) + _p("글", 3)
                + _p("&lt;표 3&gt; 다", 4) + _table([["다", "3"]], 300))
    out, msg = eo.table_edit(doc, {"table": 1, "op": "delete_table"})
    left = _plain(out)
    assert "<표 1> 충원율" not in left and "<표 2> 나" in left and "<표 3> 다" in left


def test_delete_table_caption_holding_open_field_keeps_paragraph():
    # 절 칸이 캡션 문단에서 열리면 문단은 두고 글만 비운다(칸 짜임이 깨지지 않게)
    cap = ('<hp:p id="2" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
           '<hp:ctrl><hp:fieldBegin id="77" type="CLICK_HERE" name="절:1. 개요"/></hp:ctrl><hp:t>&lt;표 7&gt; 추이</hp:t></hp:run></hp:p>')
    end = ('<hp:p id="3" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0">'
           '<hp:t>끝</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="77"/></hp:ctrl></hp:run></hp:p>')
    doc = _hwpx(_p("머리", 1) + cap + _table([["가", "1"]], 100) + end)
    out, msg = eo.table_edit(doc, {"table": 1, "op": "delete_table"})
    x = _sec(out)
    assert "도 함께 지웠다" in msg and "추이" not in x and 'fieldBegin id="77"' in x and 'beginIDRef="77"' in x


def test_delete_table_with_caption_is_undoable(tmp_path, monkeypatch):
    """에이전트 길(hwp_table_edit)로 표·캡션을 지운 뒤 hwp_undo 로 둘 다 돌아온다."""
    app, db, hw, secs = _work(tmp_path, monkeypatch, sid=129)
    monkeypatch.setattr(wa.HwpTools, "_watched", lambda self, fid: False)
    assert hw.write({"field": secs[0], "text": f"{A_}\n\n<표> 충원율 추이\n\n{TBL}\n\n{B_}"}).startswith("「")
    raw = Path(webhwp.get(db, hw.fid())["path"]).read_bytes()
    tables = eo.list_tables(eo._Doc(raw))
    no = next(t["no"] for t in tables if "충원율" in str(t.get("head")) or "구분" in str(t.get("head")))
    xml0 = "".join(zipfile.ZipFile(io.BytesIO(raw)).read(n).decode() for n in zipfile.ZipFile(io.BytesIO(raw)).namelist() if n.startswith("Contents/section"))
    assert "충원율 추이" in eo._text(xml0)
    cap_line = next(ln for ln in hw.current_body(secs[0]).splitlines() if "충원율 추이" in ln)
    out = eo.EditTools(hw).run("hwp_table_edit", {"table": no, "op": "delete_table"})
    assert "함께 지웠다" in out, out
    assert "충원율 추이" not in hw.current_body(secs[0]) and A_ in hw.current_body(secs[0]) and B_ in hw.current_body(secs[0])
    assert "AURA 가 고치기 전" in eo.EditTools(hw).run("hwp_undo", {})
    assert cap_line in hw.current_body(secs[0])
