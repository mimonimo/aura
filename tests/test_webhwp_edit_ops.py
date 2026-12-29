"""기안기 편집 도구 — 파일 직접 고치기(페이지 설정·표 만들기·표 편집·쪽 번호·머리말·쪽 나누기·글자·각주·그림·찾아 바꾸기)와
열린 기안기 명령 줄(넣기·가져가기·결과·허용 목록 밖 거절), 판 남기기·실패 시 원본 유지, 도구 정의."""
from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests.test_webhwp import _login, _setup
from zzaimy.app import webhwp, webhwp_agent as wa
from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_templates as wt


def _doc() -> bytes:
    return wt.build(wt.GRANT["budget_change"])


def _sec(data: bytes) -> str:
    return zipfile.ZipFile(io.BytesIO(data)).read("Contents/section0.xml").decode("utf-8")


def _ok(data: bytes) -> bytes:
    assert eo.check_bytes(data) == []
    return data


def test_page_setup_landscape_margins():
    d, msg = eo.page_setup(_doc(), {"paper": "B5", "orientation": "가로", "margin": "좁게", "margins_mm": {"left": 12.5}})
    _ok(d)
    pp = re.search(r"<hp:pagePr\b.*?</hp:pagePr>", _sec(d), re.S).group(0)
    assert 'landscape="NARROWLY"' in pp and f'width="{eo.hu(182)}"' in pp and f'height="{eo.hu(257)}"' in pp
    assert f'left="{eo.hu(12.5)}"' in pp and f'top="{eo.hu(10)}"' in pp and f'header="{eo.hu(10)}"' in pp
    assert "가로" in msg and eo.current_page(d)["paper"] == "B5"
    with pytest.raises(eo.EditError):
        eo.page_setup(_doc(), {"paper": "A9"})
    with pytest.raises(eo.EditError):
        eo.page_setup(_doc(), {})


def test_table_insert_and_edit():
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": [["구분", "금액"], ["가", "1"]], "widths": [3, 1]})
    _ok(d)
    no = int(re.search(r"표(\d+)", msg).group(1))
    t = eo.list_tables(eo._Doc(d))[no - 1]
    assert (t["rows"], t["cols"], t["head"]) == (2, 2, "구분 | 금액")
    # 절 필드 바로 뒤에 들어갔다(다음 절 제목보다 앞)
    x = _sec(d)
    assert x.find('name="절:1. 변경 사유"') < x.find(">구분<") < x.find(">2. 변경 내역<")
    tb = {"head": "구분"}
    d, _ = eo.table_edit(d, {"table": tb, "op": "add_rows", "row": 2, "count": 2})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "add_cols", "col": 1, "where": "left"})
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "merge", "cells": [2, 2, 3, 3], "overwrite": True})   # 열마다 다른 글을 한 칸으로 — 12-12 부터 overwrite 로 뜻을 밝힌다
    _ok(d)
    assert "4행×3열" in msg
    tbl = eo._Table(_sec(d)[eo.list_tables(eo._Doc(d))[no - 1]["s"]:eo.list_tables(eo._Doc(d))[no - 1]["e"]])
    big = tbl.covering(1, 1)
    assert (big["r"], big["c"], big["rs"], big["cs"]) == (1, 1, 2, 2) and len(tbl.cells) == 12 - 3
    assert 'rowCnt="4"' in tbl.to_xml() and 'colCnt="3"' in tbl.to_xml()
    # 합친 칸에 걸친 범위는 거절, 나누면 다시 4칸
    with pytest.raises(eo.EditError):
        eo.table_edit(d, {"table": tb, "op": "merge", "cells": [1, 2, 2, 2]})
    d, _ = eo.table_edit(d, {"table": tb, "op": "split", "cells": [2, 2]})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "split", "cells": [1, 1], "cols": 2})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [2, 1], "values": [["가", "나"]]})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "delete_rows", "row": 4})
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "delete_cols", "col": 2})
    _ok(d)
    assert "3행×3열" in msg
    d, _ = eo.table_edit(d, {"table": tb, "op": "widths", "widths": [1, 2, 1]})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "shade", "row": 2, "fill": "노랑"})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "head", "rows": 1})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "align", "col": 3, "align": "오른쪽"})
    _ok(d)
    assert "#FFF2CC" in zipfile.ZipFile(io.BytesIO(d)).read("Contents/header.xml").decode()
    view = eo.table_view(d, {"table": tb})
    assert view.startswith(f"표{no} — 3행×3열") and "가 1" in view   # 합친 칸의 글은 문단 사이를 띄워 이어 보이고 풀어도 첫 칸에 남는다
    with pytest.raises(eo.EditError):
        eo.table_edit(d, {"table": tb, "op": "delete_rows", "row": 1, "count": 9})


def test_page_number_header_footer_break_footnote():
    d, _ = eo.page_number(_doc(), {"position": "아래 가운데", "dash": True, "start": 3})
    d, _ = eo.page_number(_ok(d), {"position": "위 오른쪽", "format": "I"})
    x = _sec(_ok(d))
    assert x.count("<hp:pageNum ") == 1 and 'pos="TOP_RIGHT" formatType="ROMAN_CAPITAL"' in x and 'page="3"' in x
    d, _ = eo.header_footer(d, {"header": "영남이공대학교", "footer": "대외비"})
    d, _ = eo.header_footer(_ok(d), {"header": "새 머리말"})
    x = _sec(_ok(d))
    assert x.count("<hp:header ") == 1 and "새 머리말" in x and "대외비" in x
    d, _ = eo.page_break(d, {"field": "절:2. 변경 내역"})
    x = _sec(_ok(d))
    assert re.search(r'<hp:p\b[^>]*pageBreak="1"[^>]*>(?:(?!</hp:p>).)*2\. 변경 내역', x, re.S)
    d, msg = eo.footnote(d, {"field": "칸:사업명", "text": "근거: 협약서"})
    x = _sec(_ok(d))
    assert "<hp:footNote " in x and "근거: 협약서" in x and "각주 1)" in msg


def test_text_style_replace_picture():
    d, msg = eo.text_style(_doc(), {"scope": "all", "font": "맑은 고딕", "pt": 11, "line_spacing": 170})
    _ok(d)
    hdr = zipfile.ZipFile(io.BytesIO(d)).read("Contents/header.xml").decode()
    assert hdr.count('face="맑은 고딕"') == len(re.findall(r"<hh:fontface\b", hdr)) and 'height="1100"' in hdr
    assert 'value="170"' in hdr and "문단" in msg
    d, msg = eo.text_style(d, {"scope": {"field": "절:1. 변경 사유"}, "align": "가운데", "indent_mm": -3})
    _ok(d)
    d, msg = eo.replace_text(d, {"find": "변경", "replace": "조정"})
    _ok(d)
    assert "곳을 바꿨다" in msg and "조정 사유" in _sec(d) and 'name="절:1. 변경 사유"' in _sec(d)
    with pytest.raises(eo.EditError):
        eo.replace_text(d, {"find": "없는 낱말"})
    png = io.BytesIO()
    from PIL import Image
    Image.new("RGB", (200, 100), (10, 20, 30)).save(png, "PNG")
    d2, msg = eo.picture(d, png.getvalue(), {"width_mm": 60, "at": {"after_text": "조정 사유"}})
    _ok(d2)
    z = zipfile.ZipFile(io.BytesIO(d2))
    assert any(n.startswith("BinData/image") for n in z.namelist()) and "<hp:pic " in _sec(d2)
    with pytest.raises(eo.EditError):
        eo.picture(d, b"not an image", {})


def test_apply_saves_version_and_keeps_original_on_failure(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    fid = webhwp.add(db, base, "기획처", "편집.hwpx", _doc(), owner="kim")
    p = Path(webhwp.get(db, fid)["path"])
    before = p.read_bytes()
    out = eo.apply(db, base, fid, lambda d: eo.page_setup(d, {"orientation": "가로"}))
    assert "가로" in out and p.read_bytes() != before
    vers = webhwp._versions(p.parent / ".판", p)
    assert vers and vers[-1].read_bytes() == before                       # 고치기 전 판
    assert webhwp.meta(db, fid)["saved_by"] == "AURA"
    # 실패(없는 필드) — 파일 그대로
    now = p.read_bytes()
    out = eo.apply(db, base, fid, lambda d: eo.table_insert(d, {"at": {"field": "없는 절"}, "rows": 2, "cols": 2}))
    assert out.startswith("바꾸지 않았다") and p.read_bytes() == now
    # 점검을 통과하지 못하는 결과 — 파일 그대로
    out = eo.apply(db, base, fid, lambda d: (d.replace(b"PK", b"PK", 1)[:-40], "망가짐"))
    assert out.startswith("바꾸지 않았다") and p.read_bytes() == now
    # 되돌리기 — AURA 가 고치기 전으로
    assert "되돌렸다" in eo.undo(db, base, fid) and p.read_bytes() == before


def test_apply_holds_file_lock_from_read_to_save(tmp_path, monkeypatch):
    """AURA 의 읽고-고쳐-저장 사이에 다른 저장(칸 밖 글 살리기·칸 글 써 넣기)이 끼면 옛 판으로 덮는다 — 같은 파일 잠금 안에서 한다(11-13)."""
    from zzaimy.app import webhwp_coedit as ce
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    fid = webhwp.add(db, base, "기획처", "편집.hwpx", _doc(), owner="kim")
    seen = []

    def fn(d):
        seen.append(ce.file_lock(fid).locked())
        return eo.page_setup(d, {"orientation": "가로"})
    assert "가로" in eo.apply(db, base, fid, fn)
    assert seen == [True] and not ce.file_lock(fid).locked()


def test_live_queue_take_report_and_reject(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    from tests.test_webhwp import _hwpx, _up
    fid = _up(kim, app, "기획처", "명령.hwpx", _hwpx())
    with pytest.raises(eo.EditError):
        eo.push(db, fid, "file_open", {})
    with pytest.raises(eo.EditError):
        eo.push(db, fid, "table_row", {"where": "아래"})                   # 표 동작은 field 가 있어야
    assert not eo.steps_allowed([["run", "FileSave"]]) and not eo.steps_allowed([["exec", "PrintDocument", {}]])
    c = eo.push(db, fid, "page_setup", {"orientation": "가로", "margin": "좁게"})
    assert c["steps"][0][:2] == ["exec", "PageSetup"] and c["steps"][0][2]["PageDef.Landscape"] == 1
    assert not eo.editor_open(db, fid)
    # 명령 줄에 직접 허용 밖 단계를 써 넣어도 편집 화면에 넘기지 않는다
    import json
    v = json.loads(db.get_setting(f"webhwp_cmd:{fid}"))
    v["items"].append({"id": 99, "action": "x", "label": "x", "steps": [["run", "FileSaveAs"]], "by": "AURA", "at": v["items"][0]["at"], "status": "new"})
    db.set_setting(f"webhwp_cmd:{fid}", json.dumps(v))
    got = kim.get(f"/hwp/{fid}/cmd").json()["cmds"]
    assert [g["id"] for g in got] == [c["id"]] and eo.editor_open(db, fid)
    assert kim.get(f"/hwp/{fid}/cmd").json()["cmds"] == []                # 가져간 것은 다시 오지 않는다
    assert webhwp.meta(db, fid).get("aura_undo")                         # 넘기기 전 판
    assert kim.post(f"/hwp/{fid}/cmd/{c['id']}", json={"ok": True}).json()["ok"]
    assert eo.status(db, fid, c["id"])["status"] == "done"
    ps = kim.get(f"/hwp/{fid}/page-setup").json()
    assert "A4" in ps["papers"] and "좁게" in ps["presets"]


def test_edit_tools_and_live_tool(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    assert "작업본이 없다" in et.run("hwp_page_setup", {"margin": "좁게"})
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "편집 도구 시험"})
    assert "페이지 설정" in et.run("hwp_page_setup", {"orientation": "가로", "margin": "좁게"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 3, "cols": 2})
    assert "을 만들었다" in out
    no = re.search(r"표(\d+)", out).group(1)
    assert "4행" in et.run("hwp_table_edit", {"table": no, "op": "add_rows", "row": 1})
    assert "합쳤다" in et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [1, 1, 1, 2]})
    assert "바꾸지 않았다" in et.run("hwp_table_edit", {"table": no, "op": "nope"})
    assert "곳" in et.run("hwp_replace", {"find": "변경"})
    assert "되돌렸다" in et.run("hwp_undo", {})
    # 기안기가 닫혀 있으면 두었다가 열면 이어서
    out = et.run("hwp_live", {"action": "page_number", "params": {"position": "아래 가운데"}})
    assert out.startswith("기안기를 열면 이어서 합니다")
    assert "보내지 않았다" in et.run("hwp_live", {"action": "print", "params": {}})
    # 도구 정의 — 이름·설명·인자 꼴, doc_agent.Tool 로 잇기
    from zzaimy.app import doc_agent
    tools = eo.doc_tools(hw, doc_agent.Tool)
    assert [t.name for t in tools] == [t["name"] for t in eo.TOOLS]
    for t in eo.TOOLS:
        assert t["name"].startswith("hwp_") and "args" in t["desc"] and isinstance(t["args"], dict) and t["label"]
    assert set(eo.LIVE_ACTIONS) <= set(re.findall(r"([a-z_]+)\(", next(t["desc"] for t in eo.TOOLS if t["name"] == "hwp_live")))


def test_landscape_refits_full_width_tables():
    """가로로 바꾸면 본문 폭에 맞춘 표도 새 본문 폭으로(열 비율 유지)."""
    from zzaimy.app import webhwp_edit_ops as eo
    sec = ('<hp:pagePr landscape="WIDELY" width="59528" height="84186"><hp:margin left="8504" right="8504" gutter="0"/></hp:pagePr>'
           '<hp:tbl><hp:sz width="42520" height="100"/><hp:tc><hp:cellSz width="21260" height="10"/></hp:tc>'
           '<hp:tc><hp:cellSz width="21260" height="10"/></hp:tc></hp:tbl>'
           '<hp:tbl><hp:sz width="10000" height="100"/><hp:tc><hp:cellSz width="10000" height="10"/></hp:tc></hp:tbl>')
    old = eo._text_width(sec)
    land = sec.replace('landscape="WIDELY"', 'landscape="NARROWLY"')
    new = eo._text_width(land)
    assert old == 42520 and new == 84186 - 17008
    out, n = eo._refit_tables(land, old, new)
    assert n == 1 and f'<hp:sz width="{new}"' in out and '<hp:sz width="10000"' in out


def test_stale_table_number_after_table_count_changes(tmp_path, monkeypatch):
    """표를 넣거나 빼 번호가 밀린 뒤 옛 번호로 부르면 막고 지금 번호를 알린다(11-13 8차: 표4 를 그림으로 바꾼 뒤 옛 표5 를 부른다는 것이 다른 표를 뺌)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 56, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "번호 밀림 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "values": [["가", "나"], ["1", "2"]]})
    a_no = int(re.search(r"표(\d+)", out).group(1))
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "values": [["마", "바"], ["5", "6"]]})
    c_no = int(re.search(r"표(\d+)", out).group(1))
    assert c_no == a_no + 1
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "start"}, "values": [["다", "라"], ["3", "4"]]})
    b_no = int(re.search(r"표(\d+)", out).group(1))
    assert b_no <= a_no and "번호가 밀렸다" in out
    # 새로 만든 표의 번호는 결과가 알려 준 지금 번호라 그대로 쓴다
    assert "3행" in et.run("hwp_table_edit", {"table": b_no, "op": "add_rows", "row": 1})
    # 옛 번호(마|바 표)로 부르면 막고 지금 번호를 알린다
    out = et.run("hwp_table_edit", {"table": c_no, "op": "add_rows", "row": 1})
    assert out.startswith("넣지 않았다") and f"지금 표{c_no + 1}" in out
    # 그 번호를 다시 본 뒤에는 지금 번호로 받아들인다
    et.run("hwp_table_view", {"table": c_no})
    assert "넣었다" in et.run("hwp_table_edit", {"table": c_no, "op": "add_rows", "row": 1})
    # 표 수가 바뀐 뒤 지금 번호 표의 첫 행(머리 글)을 고치고 같은 번호를 다시 불러도 막지 않는다(12-05 54차 G: 여섯 번 막힘)
    et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "start"}, "values": [["사", "아"], ["7", "8"]]})
    out = et.run("hwp_table_edit", {"table": 1, "op": "set_cells", "start": [1, 2], "values": [["확인 필요"]], "overwrite": True})
    assert not out.startswith("넣지 않았다"), out
    out = et.run("hwp_table_edit", {"table": 1, "op": "set_cells", "start": [2, 2], "values": [["확인 필요"]], "overwrite": True})
    assert "번호가 밀렸다" not in out, out
    # hwp_tables 로 지금 번호를 다시 본 뒤에는 그 번호로 부른다(12-06 69차 F: 다시 본 빈 표3 을 못 지워 끝까지 남음)
    et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "start"}, "values": [["자", "차"], ["9", "0"]]})
    hw.tables({})
    out = et.run("hwp_table_edit", {"table": c_no + 1, "op": "add_rows", "row": 1})
    assert "번호가 밀렸다" not in out, out


def test_set_cells_keeps_header_row_when_start_left_at_top():
    # 11-15 실사용: 출장 보고 경비 표 「항목 | 금액(원) | 비고」 머리줄에 첫 값 행이 덮였다(시작 칸 [1, 1])
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": [["항목", "금액(원)", "비고"], ["", "", ""], ["", "", ""]]})
    tb = {"head": "항목"}
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [1, 1], "values": [["교통비", "확인 필요", ""], ["숙박비", "확인 필요", ""]]})
    _ok(d)
    assert "머리줄" in msg
    t = eo.list_tables(eo._Doc(d))[int(re.search(r"표(\d+)", msg).group(1)) - 1] if re.search(r"표(\d+)", msg) else None
    x = _sec(d)
    assert x.find(">항목<") < x.find(">교통비<") < x.find(">숙박비<") and ">금액(원)<" in x
    # 머리줄을 다시 적어 보낸 값 줄은 버린다
    d2, msg2 = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": [["항목", "금액"], ["", ""]]})
    d2, msg2 = eo.table_edit(_ok(d2), {"table": {"head": "항목"}, "op": "set_cells", "start": [1, 1], "values": [["항목", "금액"], ["교통비", "1"]]})
    assert "머리줄과 같아" in msg2 and _sec(d2).count(">항목<") == 1
    # overwrite 면 그대로(머리줄을 일부러 고치는 경우)
    d3, _ = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [1, 1], "values": [["구분", "금액", "비고"]], "overwrite": True})
    assert ">구분<" in _sec(d3)


def test_set_cells_marker_cell_filled_with_item_name():
    # 11-19 특성화 4.2 사업비 표: 번호만 박힌 칸 「①」「2.」 에 「① 규정 및 …」 을 넣는 것을 라벨 덮기로 보고 통째로 거절했다
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"},
                                    "values": [["사업 과제명", "예산", "프로그램", "예산"], ["1.", "", "①", ""], ["2.", "", "②", ""]]})
    tb = {"head": "사업 과제명"}
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [2, 1],
                                    "values": [["1. 정원감축 체계 구축", "20", "① 규정 정비", "4"], ["2. 산학협력 체계", "276", "② 현장직무 교육", "220"]]})
    _ok(d)
    x = _sec(d)
    assert ">1. 정원감축 체계 구축<" in x and ">② 현장직무 교육<" in x and ">276<" in x
    # 번호로 시작하지 않는 값은 여전히 막는다(라벨 「계열 수」 를 값으로 덮던 것)
    d2, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": [["대학 현황 구분", "값"], ["계열 수", ""]]})
    with pytest.raises(eo.EditError):
        eo.table_edit(_ok(d2), {"table": {"head": "대학 현황 구분"}, "op": "set_cells", "start": [2, 1], "values": [["9", ""]]})


def test_set_cells_one_column_count_must_match_filled_rows():
    """채워진 행에 한 열만 넣는데 값 수가 다르면 막는다 — 한 칸씩 밀린 월별 표(11-21 결과보고서 3차)."""
    rows = [["월", "활동", "인원"]] + [[f"{m}월", f"활동{m}", ""] for m in range(3, 8)]
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    tb = {"head": "월"}
    with pytest.raises(eo.EditError, match="어긋난다"):
        eo.table_edit(d, {"table": tb, "op": "set_cells", "start": [2, 3], "values": [["1"], ["2"], ["3"], ["4"], ["5"], ["6"]]})
    d2, _ = eo.table_edit(d, {"table": tb, "op": "set_cells", "start": [2, 3], "values": [["1"], ["2"], ["3"], ["4"], ["5"]]})
    assert "6행: 7월 | 활동7 | 5" in eo.table_view(d2, {"table": tb})


def test_set_cells_refuses_unit_mismatch_and_does_not_shift_onto_filled_row():
    # 34차 A 한번에(11-24): 월별 집행액을 「참여 인원(명)」 열에 넣었고, 머리줄을 「집행액(원)」 으로 바꾸려던 쓰기가 아래로 밀려 3월 값을 덮었다
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": [["월", "참여 인원(명)", "집행액(원)"], ["", "", ""], ["", "", ""]]})
    tb = {"head": "월"}
    with pytest.raises(eo.EditError, match="사람·건 수 열"):
        eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [2, 1], "values": [["3월", "8,000,000원 (6.0%)", ""]]})
    with pytest.raises(eo.EditError, match="금액 열"):
        eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [2, 3], "values": [["24명"]]})
    d, _ = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [2, 1], "values": [["3월", "24", "8,000,000"], ["4월", "42명", "19,500,000원"]]})
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "start": [1, 2], "values": [["참여자(명)"]]})
    x = _sec(d)
    assert "아래 행부터" not in msg and ">참여자(명)<" in x and ">24<" in x


def test_live_steps_accept_section_names_without_prefix(tmp_path, monkeypatch):
    """「2. 코드 설명」 처럼 접두사(절:) 없이 쓴 이름도 편집 화면 단계에서는 실제 필드 이름으로 — 화면이 「필드를 찾지 못했습니다」 로
    실패해 같은 글을 여러 번 다시 보냈다(11-28 구구단 문서)."""
    from tests.test_webhwp import _up
    from tests.test_webhwp_form_create import DESIGN
    from zzaimy.app import webhwp_form_create as fc
    app = _setup(tmp_path, monkeypatch)
    db = app.state.db
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    clean, _ = fc.validate(DESIGN)
    fid = _up(kim, app, "기획처", "양식.hwpx", fc.build(clean))
    full = next(n for n in eo.field_names(eo._Doc(Path(webhwp.get(db, fid)["path"]).read_bytes())) if n.startswith("절:"))
    c = eo.push(db, fid, "insert_text", {"field": full[2:], "text": "가) 글"})
    assert ["field", full, False] in c["steps"] or any(st[:2] == ["field", full] for st in c["steps"])


def test_command_queue_writers_hold_the_queue_lock():
    """명령 줄을 고치는 함수는 문서마다 잠금을 잡는다 — 함수를 끼워 넣다 push 의 @_queued 가 다른 함수로 옮겨 간 일(11-28 보안 검토)."""
    assert hasattr(eo.push, "__wrapped__")
    assert not hasattr(eo._resolve_step_fields, "__wrapped__")


def test_landscape_refit_table_is_not_reported_as_too_wide():
    # 11-28 시나리오 202: 가로로 바꾸며 본문 폭에 맞춘 표를 보기 검사가 「본문의 110%라 넘친다」 로 잘못 알려 표를 여섯 번 고쳤다
    from zzaimy.app import webhwp_lint as wl
    d, _ = eo.table_insert(_doc(), {"values": [["구분", "내용"], ["가", "나"]]})
    d, msg = eo.page_setup(d, {"orientation": "가로"})
    assert "새 폭으로" in msg
    sec = _sec(d)
    tbl = re.search(r"<hp:tbl\b.*?</hp:tbl>", sec, re.S).group(0)
    assert not [p for p in wl.table_problems(tbl, sec) if p.startswith("폭이")]
    bw, bh = wl._body_box(sec)
    assert bw > bh                                   # 가로 쪽은 폭이 높이보다 넓다
    wide = re.sub(r'(<hp:sz width=")(\d+)', lambda m: f"{m.group(1)}{int(int(m.group(2)) * 1.2)}", tbl, count=1)
    assert [p for p in wl.table_problems(wide, sec) if p.startswith("폭이")]


def test_set_cells_reports_row_label_of_changed_cell():
    """45차 B 기본: 운영위원회 행을 고치려다 한 행 위(평생교육 네트워크)를 4회→3회로 바꾸고 몰랐다 — 바꾼 칸의 행 이름·옛 값을 보인다."""
    rows = [["추진 과제", "운영 횟수", "참석자(명)"], ["평생교육 네트워크", "4회", "83명"], ["사업 운영위원회", "1회", "15명"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    d2, msg = eo.table_edit(d, {"table": {"head": "추진 과제"}, "op": "set_cells", "start": [2, 2], "values": [["3회"]]})
    assert "바꾼 칸: 2행 「평생교육 네트워크」·「운영 횟수」: 「4회」→「3회」" in msg, msg


def test_picture_grid_with_captions():
    # 활동 사진처럼 여러 장을 cols 장씩 테두리 없는 표에, 그림마다 아래 설명 한 줄(12-02 사용자: Claude 결과물처럼 2×2 + 설명)
    from PIL import Image
    imgs = []
    for k in range(3):
        b = io.BytesIO()
        Image.new("RGB", (400, 300), (10 * k, 20, 30)).save(b, "PNG")
        imgs.append(b.getvalue())
    d, msg = eo.picture(_doc(), imgs, {"layout": "격자", "cols": 2, "captions": ["오리엔테이션", "참가자들", "최종 발표"],
                                       "at": {"after_text": "변경 사유"}})
    _ok(d)
    x = _sec(d)
    m = re.search(r'<hp:tbl\b[^>]*rowCnt="2"[^>]*colCnt="2"', x)
    assert m and "2열 격자" in msg and x.count("<hp:pic ") == 3
    tbl = x[m.start():x.find("</hp:tbl>", m.start())]
    assert all(c in tbl for c in ("오리엔테이션", "참가자들", "최종 발표")) and tbl.index("오리엔테이션") < tbl.index("참가자들")
    with pytest.raises(eo.EditError):
        eo.picture(_doc(), imgs, {"layout": "격자", "cols": "두"})


def test_long_text_does_not_clobber_short_value_cell_and_cell_view_shows_all():
    # 「마지막 문단을 줄여 줘」 의 글이 학번 칸에 들어갔다(12-03 시나리오 C) — 짧은 값 칸을 긴 글로 덮으면 멈추고, 칸 하나의 글 전체를 볼 수 있게
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "2400000"], ["본문", "첫 문단\n둘째 문단\n마지막 문단"]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if "학번" in x["head"]][0]
    with pytest.raises(eo.EditError, match="짧은 값"):
        eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 2], "values": [["줄인 글 " * 20]]})
    view = eo.table_view(d, {"table": t["no"], "cell": [2, 2]})
    assert "문단 3개" in view and "[3] 마지막 문단" in view


def test_picture_remove_from_grid_by_caption_and_number():
    # 「두 번째 사진은 빼 줘」 — 설명 글만 지우고 사진을 뺐다고 답하던 것(12-03 시나리오 B)
    from PIL import Image
    imgs = []
    for k in range(2):
        b = io.BytesIO()
        Image.new("RGB", (300, 200), (10 * k, 20, 30)).save(b, "PNG")
        imgs.append(b.getvalue())
    d, _ = eo.picture(_doc(), imgs, {"layout": "격자", "captions": ["오리엔테이션", "최종 발표"], "at": {"after_text": "변경 사유"}})
    d2, msg = eo.picture_remove(d, {"which": "최종 발표"})
    _ok(d2)
    x = _sec(d2)
    assert x.count("<hp:pic ") == 1 and "최종 발표" not in x and "오리엔테이션" in x and "남은 그림 1장" in msg
    t2 = [t for t in eo.list_tables(eo._Doc(d2)) if "오리엔테이션" in t["head"]][0]
    assert t2["cols"] * t2["rows"] == 1 or "<hp:pic" in x                     # 한 장 남은 격자에 빈 칸이 남지 않는다(12-05 52차 B)
    assert (t2["rows"], t2["cols"]) != (1, 2)
    d3, msg3 = eo.picture_remove(d2, {"which": 1})
    _ok(d3)
    assert "<hp:pic " not in _sec(d3) and "오리엔테이션" not in _sec(d3)          # 빈 격자 표는 표째 빠진다
    with pytest.raises(eo.EditError):
        eo.picture_remove(d3, {"which": 1})


def test_picture_remove_accepts_picture_label_as_number():
    """「그림 2」 도 차례 — 넣기 알림이 그렇게 짚는다(12-26 v4 1226 요청 2)."""
    from PIL import Image
    imgs = []
    for k in range(2):
        b = io.BytesIO()
        Image.new("RGB", (300, 200), (10 * k, 20, 30)).save(b, "PNG")
        imgs.append(b.getvalue())
    d, _ = eo.picture(_doc(), imgs[:1], {"at": {"after_text": "변경 사유"}})
    d, _ = eo.picture(d, imgs[1:], {"at": {"after_text": "변경 사유"}})
    assert _sec(d).count("<hp:pic ") == 2
    d2, _ = eo.picture_remove(d, {"which": "그림 2"})
    _ok(d2)
    assert _sec(d2).count("<hp:pic ") == 1
    with pytest.raises(eo.EditError) as e:
        eo.picture_remove(d2, {"which": "그림 5"})
    assert "(설명 없음)" not in str(e.value)


def test_dup_picture_groups_finds_same_image_placed_twice():
    """같은 그림 두 번 — 끝맺음 점검이 짚는다(12-26 v4 1226 요청 2)."""
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (300, 200), (40, 20, 30)).save(b, "PNG")
    d0 = _doc()
    d, _ = eo.picture(d0, [b.getvalue()], {"at": {"after_text": "변경 사유"}})
    assert eo.dup_picture_groups(d, d0) == []
    d2, _ = eo.picture(d, [b.getvalue()], {"at": {"after_text": "변경 사유"}})
    g = eo.dup_picture_groups(d2, d0)
    assert len(g) == 1 and len(g[0]) == 2 and g[0][0].startswith("그림 1")
    assert eo.dup_picture_groups(d2, d2) == []                                    # 앞서부터 있던 겹침은 이번 일이 아니다


def test_set_paragraph_changes_one_paragraph_and_shrink_is_guarded():
    # 「느낀 점을 늘려 줘」 에 칸 전체를 다시 쓰다 1001자가 444자가 됐다(12-03 시나리오 A) — 문단 하나만 바꾸는 길과 줄여 덮기 막기
    long_ = "\n".join([f"{k}번째 문단 " + "가나다라마바사 " * 12 for k in range(1, 6)])
    d, _ = eo.table_insert(_doc(), {"values": [["본문"], [long_]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("본문")][0]
    d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 5, "text": "5번째 문단을 늘린 글 " + "하하하 " * 40})
    _ok(d2)
    v = eo.table_view(d2, {"table": t["no"], "cell": [2, 1]})
    assert "문단 5개" in v and "[1] 1번째 문단" in v and "5번째 문단을 늘린 글" in v and "다른 문단은 그대로" in msg
    with pytest.raises(eo.EditError, match="줄여 덮"):
        eo.table_edit(d2, {"table": t["no"], "op": "set_cells", "start": [2, 1], "values": [["짧게 다시 쓴 글 " * 5]]})
    d3, _ = eo.table_edit(d2, {"table": t["no"], "op": "set_cells", "start": [2, 1], "values": [["짧게 다시 쓴 글 " * 5]], "shrink": True})
    _ok(d3)


def test_set_paragraph_splits_lines_into_paragraphs():
    long_ = "\n".join([f"{k}번째 문단 " + "가나다라마바사 " * 12 for k in range(1, 4)])
    d, _ = eo.table_insert(_doc(), {"values": [["본문"], [long_]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("본문")][0]
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 1, "text": "새 첫 문단\n새 둘째 문단"})
    _ok(d2)
    v = eo.table_view(d2, {"table": t["no"], "cell": [2, 1]})
    assert "문단 4개" in v and "[1] 새 첫 문단" in v and "[2] 새 둘째 문단" in v and "[3] 2번째 문단" in v


def test_set_paragraph_rewrite_does_not_pile_up_and_writes_into_cleared_cell():
    # 본문 전체를 1번 문단 자리에 거듭 넣어 옛 줄이 쌓이고(2→6→10→14), 칸을 비운 뒤엔 「문단 0개」 로 막혔다(12-03 시나리오 C)
    d, _ = eo.table_insert(_doc(), {"values": [["본문"], ["안내 문구"]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("본문")][0]
    body = "\n".join(f"{k}번째 문단 " + "가나다라마바사 " * 6 for k in range(1, 5))
    for _ in range(3):
        d, msg = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 1, "text": body})
    v = eo.table_view(d, {"table": t["no"], "cell": [2, 1]})
    assert "문단 4개" in v and v.count("2번째 문단") == 1 and "이제 그 칸 문단 4개" in msg
    d, _ = eo.clear_items(d, {"ids": [f"표{t['no']}:2,1"]})
    d, msg = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 1, "text": body})
    assert "문단 4개" in eo.table_view(d, {"table": t["no"], "cell": [2, 1]})


def test_replace_miss_points_to_table_cell():
    # 칸 글이 줄로 나뉘어 찾아 바꾸기가 못 찾으면 그 칸과 set_cells 인자를 짚는다(12-03 20차 E: 팀명 칸 예시 글)
    d, _ = eo.table_insert(_doc(), {"values": [["팀명", "팀번호 기재 후 팀명 기재\nex) 우리사이팀"]], "at": {"after_text": "변경 사유"}})
    with pytest.raises(eo.EditError, match="set_cells, start: \\[1, 2\\]"):
        eo.replace_text(d, {"find": "팀번호 기재 후 팀명 기재 ex) 우리사이팀", "replace": "코드온"})


def test_set_paragraph_on_covered_merge_spot_points_to_real_cells():
    # 「학번」 라벨(1~2열 합침)의 2열을 짚어 라벨이 값으로 바뀌었다(12-03 21차 B) — 덮인 자리는 멈추고 그 행 칸을 알린다
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "", "2400000", "성명"], ["본문", "", "", ""]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("학번")][0]
    d, _ = eo.table_edit(d, {"table": t["no"], "op": "merge", "cells": [1, 1, 1, 2]})
    # 12-06: 라벨 다음 칸(보이는 칸 차례로도 2번째)이 분명하면 그 값 칸으로 고쳐 넣고 알린다 — 라벨은 그대로
    d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [1, 2], "para": 1, "text": "2400123"})
    tb = eo._Table(eo._table_xml(eo._Doc(d2), [x for x in eo.list_tables(eo._Doc(d2)) if x["no"] == t["no"]][0]))
    assert [eo._cell_text(tb, 0, c) for c in (0, 2)] == ["학번", "2400123"] and "1행 3열에 넣었다" in msg
    assert "덮인 자리" in eo.table_view(d, {"table": t["no"], "cell": [1, 2]})
    # 라벨 셋째 열(보이는 칸 차례와 실제 열이 다른 칸)은 지금처럼 멈춘다
    d3, _ = eo.table_insert(_doc(), {"values": [["학번", "", "", "2400000", "성명"]], "at": {"after_text": "변경 사유"}})
    t3 = [x for x in eo.list_tables(eo._Doc(d3)) if x["head"].startswith("학번")][0]
    d3, _ = eo.table_edit(d3, {"table": t3["no"], "op": "merge", "cells": [1, 1, 1, 3]})
    with pytest.raises(eo.EditError, match="덮인 자리"):
        eo.table_edit(d3, {"table": t3["no"], "op": "set_paragraph", "cell": [1, 3], "para": 1, "text": "2400123"})


def test_set_cells_row_starting_inside_merged_label_writes_nothing():
    # 「학번」(1~2열 합침) 행에 start 2열로 넣어 라벨이 「확인 필요」, 값 자리가 「성명」 이 됐다(12-04 G 39차) — 쓰지 않고 그 행 칸을 알린다
    d, _ = eo.table_insert(_doc(), {"values": [["프로그램명", "", "가", "", ""], ["학번", "", "2400000", "성명", "홍길동"]],
                                    "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("프로그램명")][0]
    d, _ = eo.table_edit(d, {"table": t["no"], "op": "merge", "cells": [2, 1, 2, 2]})
    # 12-06 운영 828번 인자: 보이는 칸 차례로 센 2번째 칸(=라벨 다음 칸)부터 넣는다 — 라벨은 그대로, 값 열 순서도 그대로
    d1, msg1 = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 2], "values": [["확인 필요", "성명", "확인 필요"]]})
    tb1 = eo._Table(eo._table_xml(eo._Doc(d1), [x for x in eo.list_tables(eo._Doc(d1)) if x["no"] == t["no"]][0]))
    assert [eo._cell_text(tb1, 1, c) for c in range(5)] == ["학번", "", "확인 필요", "성명", "확인 필요"]
    assert "start: [2, 3]" in msg1
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 3], "values": [["확인 필요", None, "확인 필요"]]})
    tb = eo._Table(eo._table_xml(eo._Doc(d2), [x for x in eo.list_tables(eo._Doc(d2)) if x["no"] == t["no"]][0]))
    assert [eo._cell_text(tb, 1, c) for c in range(5)] == ["학번", "", "확인 필요", "성명", "확인 필요"]
    # 여러 행(850번 인자)은 쓰지 않고 줄을 나눈 호출을 그대로 적는다
    with pytest.raises(eo.EditError, match=r'"start": \[2, 3\], "values": \[\["2400000", "홍길동"\]\]'):
        eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 2], "values": [["가나"], ["2400000", "홍길동"]]})


def test_set_paragraph_refuses_stale_index_but_allows_expanding_same_paragraph():
    # 문단을 나누는 동안 번호가 밀려 다른 문단 자리에 「느낀 점」 글을 넣어 같은 글이 두 번 들어갔다(12-04 A 39차)
    body = "첫날에는 오리엔테이션이 진행되었고 역할을 나누어 개발을 시작했다.\n이번 대회를 통해 느낀 점은 무엇을 만들지 정하는 것이 더 어렵다는 것이었다."
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "2400000"], ["본문", body]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if "학번" in x["head"]][0]
    with pytest.raises(eo.EditError, match="번호가 밀렸는지"):
        eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 2], "para": 1,
                          "text": "이번 대회를 통해 느낀 점은 무엇을 만들지 정하는 것이 더 어렵다는 것이었다. 멘토 검토로 사용자 눈으로 보게 되었다."})
    d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 2], "para": 2,
                                "text": "이번 대회를 통해 느낀 점은 무엇을 만들지 정하는 것이 더 어렵다는 것이었다. 멘토 검토로 사용자 눈으로 보게 되었다."})
    assert "멘토 검토" in eo.table_view(d2, {"table": t["no"], "cell": [2, 2]})


def test_kept_form_values_lists_unchanged_value_cells_after_body_written():
    # 본문을 다 쓰고도 머리 표의 프로그램명이 양식 예시로 남았다(12-04 G 40차) — 라벨 옆 값 칸이 양식 그대로면 보인다(판단은 27B)
    d, _ = eo.table_insert(_doc(), {"values": [["프로그램명", "AID 전환 바이브톤"], ["학번", "2400000"], ["본문", "사진을 첨부하여 자유롭게 작성"]],
                                    "at": {"after_text": "변경 사유"}})
    st = eo.unit_texts(d)
    assert eo.kept_form_values(d, st) == []                # 아직 쓴 글이 없다
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("프로그램명")][0]
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [3, 2], "values": [["봉사활동을 했다. " * 40]], "overwrite": True})
    got = eo.kept_form_values(d2, st)
    assert any("AID 전환 바이브톤" in x and "프로그램명" in x for x in got) and not any("「프로그램명」(" in x for x in got)


def test_drop_blank_rows_keeps_header_filled_rows_and_label_rows():
    # 공통 양식 표의 예비 행이 채우고 남아 다 빈 행으로 끝났다(12-03 22차 D) — 값 든 행이 있는 표에서 다 빈 행만 지운다
    d, _ = eo.table_insert(_doc(), {"values": [["일자", "내용"], ["8.4.", "파이썬 기초"], ["", ""], ["8.6.", "발표"], ["", ""], ["합계", ""]],
                                    "at": {"after_text": "변경 사유"}})
    d2, n = eo.drop_blank_rows(d)
    _ok(d2)
    t = [x for x in eo.list_tables(eo._Doc(d2)) if x["head"].startswith("일자")][0]
    assert n == 2 and t["rows"] == 4                       # 머리줄·8.4.·8.6.·합계(라벨만 든 행은 남김)
    d3, _ = eo.table_insert(_doc(), {"values": [["일자", "내용"], ["", ""], ["", ""]], "at": {"after_text": "변경 사유"}})
    assert eo.drop_blank_rows(d3)[1] == 0                  # 값 든 행이 없는 표는 그대로


def test_set_cells_reports_value_dropped_by_merged_cell():
    # 「학번」(1~2열 합침) 다음 값이 덮인 2열로 가 말없이 사라졌다(12-03 24차 B) — 넣지 않은 값과 다음 칸을 알린다
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "", "2400000", "성명"], ["본문", "", "", ""]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("학번")][0]
    d, _ = eo.table_edit(d, {"table": t["no"], "op": "merge", "cells": [1, 1, 1, 2]})
    d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 1], "values": [["학번", "2400123"]]})
    assert "넣지 않은 값 「2400123」" in msg and "start: [1, 3]" in msg


def test_drop_blank_rows_only_touches_changed_tables_when_start_given():
    # 큰 양식(표 16개)이라 건너뛰던 것 — 요청 시작 때 표 글을 주면 손댄 표만 정리하고 그대로인 견본 표는 남긴다(12-03 25차 E)
    d, _ = eo.table_insert(_doc(), {"values": [["견본", "값"], ["", ""], ["가", "1"]], "at": {"after_text": "변경 사유"}})
    start = eo.table_texts(d)
    d2, _ = eo.table_insert(d, {"values": [["일자", "내용"], ["8.4.", "기초"], ["", ""]], "at": {"after_text": "변경 사유"}})
    d3, n = eo.drop_blank_rows(d2, max_tables=0, keep_texts=start)
    heads = {x["head"].split(" | ")[0]: x["rows"] for x in eo.list_tables(eo._Doc(d3))}
    assert n == 1 and heads.get("일자") == 2 and heads.get("견본") == 3


def test_set_paragraph_same_text_is_reported_as_no_change():
    d, _ = eo.table_insert(_doc(), {"values": [["본문"], ["첫 문단\n마지막 문단이다. 두 문장이다."]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("본문")][0]
    with pytest.raises(eo.EditError, match="바뀐 것이 없다"):
        eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 2, "text": "마지막 문단이다. 두 문장이다."})


def test_verified_totals_accepts_recomputed_sum_only():
    # 담당자가 고친 값(42→45)으로 다시 더한 합계 180 을 근거 없다고 막았다(12-03 29차 F) — 같은 열 합과 꼭 맞는 합계만 셈이 맞는 값
    grid = {(0, 0): "월", (0, 1): "참여 인원(명)", (1, 0): "3월", (1, 1): "24", (2, 0): "6월", (2, 1): "42", (3, 0): "9월", (3, 1): "111",
            (4, 0): "합계", (4, 1): "177"}
    ok = eo._verified_totals(grid, {}, 3, 2, [["45"], [None], ["180"]])
    assert ok == {"180"}
    assert eo._verified_totals(grid, {}, 3, 2, [["45"], [None], ["999"]]) == set()


def test_group_sums_accepts_per_name_totals_from_another_table():
    # 월별 표의 진로 멘토링 행(45·35)을 묶어 더한 80 을 프로그램별 표에 넣지 못했다(12-03 30차 F)
    monthly = {(0, 0): "월", (0, 1): "프로그램", (0, 2): "참여 인원(명)", (1, 0): "6월", (1, 1): "진로 멘토링", (1, 2): "45",
               (2, 0): "9월", (2, 1): "진로 멘토링", (2, 2): "35", (3, 0): "4월", (3, 1): "AI 활용 워크숍", (3, 2): "31"}
    got = eo._group_sums([["진로 멘토링", "80", "5"], ["AI 활용 워크숍", "99"]], [monthly])
    assert ("진로 멘토링", "80") in got and ("AI 활용 워크숍", "99") not in got


def test_set_cells_reports_old_value_left_outside_table():
    # 합계 177→180 을 고치고 개요 글의 「177명」 이 남았다(12-03 30차 F) — 옛 값이 표 밖에 남으면 알린다
    d, _ = eo.table_insert(_doc(), {"values": [["구분", "인원"], ["합계", "177"]], "at": {"after_text": "변경 사유"}})
    d, _ = eo.replace_text(d, {"find": "변경 사유", "replace": "변경 사유 참여 인원 177명"})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("구분")][0]
    _d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 2], "values": [["180"]]})
    assert "옛 값이 이 표 밖에 남았다: 「177」 1곳" in msg


def test_replace_refuses_appending_value_to_label_cell():
    # 「학번」→「학번 2400123」 으로 머리 칸만 고치고 값 칸 2400000 이 남았다(12-03 31차 B)
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "2400000"], ["성명", "홍길동"]], "at": {"after_text": "변경 사유"}})
    with pytest.raises(eo.EditError, match="머리 칸"):
        eo.replace_text(d, {"find": "학번", "replace": "학번 2400123"})
    d2, _ = eo.replace_text(d, {"find": "2400000", "replace": "2400123"})
    assert "2400123" in eo._text(" ".join(eo._Doc(d2).secs.values()))


def test_column_sums_after_edit():
    grid = {(0, 0): "프로그램", (0, 1): "인원", (1, 0): "가", (1, 1): "42", (2, 0): "나", (2, 1): "58", (3, 0): "다", (3, 1): "77", (4, 0): "합계", (4, 1): "177"}
    assert eo._column_sums(grid, 4, 2, [["45"]]) == {1: "145"}


def test_request_row_misses_finds_unedited_target_row():
    d, _ = eo.table_insert(_doc(), {"values": [["월", "프로그램", "인원"], ["6월", "진로 멘토링", "42"], ["9월", "진로 멘토링", "35"]],
                                    "at": {"after_text": "변경 사유"}})
    q = "진로 멘토링 6월 참여 인원을 45명으로 고치고 합계도 맞춰 줘."
    miss = eo.request_row_misses(d, q)
    assert miss and "6월" in miss[0][1]
    d2, _ = eo.replace_text(d, {"find": "42", "replace": "45"})
    assert eo.request_row_misses(d2, q) == []


def test_memo_text_is_not_cell_text():
    # 칸에 단 메모(주석) 글이 칸 글로 읽혀 바꿔도 안 바뀐 것처럼 보였다(12-03 32차 E)
    x = ('<hp:p><hp:run><hp:ctrl><hp:fieldBegin id="1" type="MEMO" name=""><hp:parameters cnt="0"/><hp:subList><hp:p><hp:run><hp:ctrl>'
         '<hp:fieldBegin id="2" type="CLICK_HERE" name="문단:1"><hp:parameters cnt="0"/></hp:fieldBegin></hp:ctrl><hp:t>팀명 기재 ex) 우리사이팀</hp:t>'
         '<hp:ctrl><hp:fieldEnd beginIDRef="2"/></hp:ctrl></hp:run></hp:p></hp:subList></hp:fieldBegin></hp:ctrl><hp:t>코드온</hp:t></hp:run></hp:p>')
    assert eo._text(x) == "코드온"


def test_set_cells_refuses_scattered_cells_arg():
    d, _ = eo.table_insert(_doc(), {"values": [["구분", "인원"], ["가", "1"], ["합계", "1"]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("구분")][0]
    with pytest.raises(eo.EditError, match="함께 주지 않는다"):
        eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 2], "values": [["2"]], "cells": [[3, 2, "2"]]})
    d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "cells": [[2, 2, "2"], [3, 2, "2"]]})
    assert msg.startswith("떨어진 칸 2개 가운데 2개를 넣었다")


def test_replace_refuses_multi_paragraph_text():
    # 본문 810자를 찾아 바꾸기로 넣어 한 문단으로 뭉쳤다(12-04 A 41차) — 여러 문단 글은 문단 도구로
    with pytest.raises(eo.EditError, match="여러 문단"):
        eo.replace_text(_doc(), {"find": "변경 사유", "replace": "첫 문단\n둘째 문단\n셋째 문단"})


def test_kept_form_values_flags_unchanged_document_title():
    # 머리 표 값은 고쳤으나 문서 맨 앞 제목(표 첫 칸)이 양식 예시 행사명으로 남았다(12-04 G 46차) — 문서 제목도 보인다
    d, _ = eo.table_insert(_doc(), {"values": [["프로그램명", "AID"], ["본문", "자유롭게 작성"]], "at": {"after_text": "변경 사유"}})
    first = next(u for u in eo._units(eo._Doc(d)) if u["text"].strip())
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("프로그램명")][0]
    body = [["봉사활동을 했다. " * 40]]
    st_short = eo.unit_texts(d)
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 2], "values": body, "overwrite": True})
    assert not any("(문서 제목)" in x for x in eo.kept_form_values(d2, st_short))   # 첫 글이 짧은 라벨(「사업명」)이면 제목이 아니다
    d, _ = eo.replace_text(d, {"find": first["text"], "replace": "2026학년도 AID 전환 바이브톤 경진대회 보고서"})
    st = eo.unit_texts(d)
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 2], "values": body, "overwrite": True})
    assert any("(문서 제목)" in x and "AID 전환" in x for x in eo.kept_form_values(d2, st))


def test_set_cells_refuses_non_number_in_id_label_cell():
    # 학번 칸을 「컴퓨터정보과 16명 · 간호학과 12명」 으로 채웠다(12-04 G 47차) — 번호 칸에는 번호나 「확인 필요」 만
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "2400000", "성명", "홍길동"], ["본문", "자유롭게", "", ""]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("학번")][0]
    with pytest.raises(eo.EditError, match="번호가 들어간다"):
        eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 2], "values": [["컴퓨터정보과 16명 · 간호학과 12명"]], "overwrite": True})
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 2], "values": [["확인 필요", "성명", "김철수"]], "overwrite": True})
    d3, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 2], "values": [["2400123"]], "overwrite": True})
    assert "2400123" in eo.table_view(d3, {"table": t["no"]})


def test_set_cells_refuses_covering_form_label_between_filled_value_cells():
    # 학번 값(2열)·성명 값(4열)을 [1,2] 에서 이어 넣어 사이 「성명」 라벨이 「확인 필요」 가 됐다(12-04 G 48차)
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "2400000", "성명", "홍길동"], ["본문", "자유롭게", "", ""]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("학번")][0]
    with pytest.raises(eo.EditError, match="칸마다 따로"):
        eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 2], "values": [["확인 필요", "확인 필요"]]})
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [1, 4], "values": [["확인 필요"]]})
    v = eo.table_view(d2, {"table": t["no"]})
    assert "성명" in v and "홍길동" not in v


def test_kept_form_values_lists_emptied_label_cells_and_free_form_cells():
    # 머리 값을 다 비우고 개조식 본문으로 끝냈다(12-05 G 50차) — 라벨 옆 빈 칸·자유 작성 칸의 개조식을 다시 읽기 후보로
    d, _ = eo.table_insert(_doc(), {"values": [["기간", "2026. 11. 26."], ["성명", "홍길동"], ["본문", "사진을 첨부하여 자유롭게 작성하여 주세요."]],
                                    "at": {"after_text": "변경 사유"}})
    st = eo.unit_texts(d)
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("기간")][0]
    body = "\n".join(["1. 개요", "가. 활동 단체: 별빛나눔 봉사 동아리", "나. 활동 장소: 요양원", "다. 참여 학생: 28명", "라. 활동 내용: 스마트폰 교실"] * 8)
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [3, 2], "values": [[body]], "overwrite": True})
    d2, _ = eo.clear_items(d2, {"ids": [f"표{t['no']}:1,2"]})
    got = eo.kept_form_values(d2, st)
    assert any("빈 칸(「기간」)" in x for x in got) and not any("(「성명」)" in x and "홍길동" not in x for x in got if "빈 칸" in x)
    assert eo.free_form_cells(d2, st) == [f"표{t['no']}:3,2"]


def test_cell_memo_paragraphs_are_not_cell_paragraphs():
    # 칸 메모(주석) 속 안내 문단이 칸 문단으로 보이고, 그 반쪽 문단을 바꾸면 파일이 깨졌다(12-05 51차 E: 운영기간 칸 「웰폼드 아님」)
    d, _ = eo.table_insert(_doc(), {"values": [["운영기간"], ["0000.00.00.~0000.00.00."]], "at": {"after_text": "변경 사유"}})
    memo = ('<hp:ctrl><hp:fieldBegin id="9" type="MEMO" name="" editable="1" dirty="1" zorder="1" fieldid="9">'
            '<hp:parameters cnt="1" name=""><hp:stringParam name="ID">memo1</hp:stringParam></hp:parameters>'
            '<hp:subList id="" textDirection="HORIZONTAL" lineWrap="BREAK" vertAlign="TOP">'
            '<hp:p id="1" paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0"><hp:t>※ 운영기간을 기재</hp:t></hp:run></hp:p>'
            '<hp:p id="2" paraPrIDRef="0" styleIDRef="0"><hp:run charPrIDRef="0"><hp:t>ex) 2025.9.1.~2025.12.19.</hp:t></hp:run></hp:p>'
            '</hp:subList></hp:fieldBegin></hp:ctrl>')
    end = '<hp:ctrl><hp:fieldEnd beginIDRef="9" fieldid="9"/></hp:ctrl>'
    z = zipfile.ZipFile(io.BytesIO(d))
    x = _sec(d).replace("<hp:t>0000.00.00.~0000.00.00.</hp:t>", f"{memo}<hp:t>0000.00.00.~0000.00.00.</hp:t>{end}", 1)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as w:
        for n in z.namelist():
            w.writestr(n, x if n == "Contents/section0.xml" else z.read(n))
    d = _ok(buf.getvalue())
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("운영기간")][0]
    v = eo.table_view(d, {"table": t["no"], "cell": [2, 1]})
    assert "문단 1개" in v and "운영기간을 기재" not in v
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 1, "text": "2026. 3. ~ 2026. 11."})
    _ok(d2)
    assert "2026. 3. ~ 2026. 11." in _sec(d2) and 'type="MEMO"' in _sec(d2)


def test_kept_form_values_skips_header_rows_and_flags_bullet_only_cells():
    # 12-05 51차 E: 머리줄·설문 보기(①②)·단위 글까지 68곳이 올라 비어 남은 「목 적」(글머리표 ❏❏ 만) 칸이 묻혔다
    d, _ = eo.table_insert(_doc(), {"values": [["목 적", "❏❏"], ["소 속", "직위(직급)"], ["보기", "①"], ["기간", "2025. 9. 1.~12. 19."],
                                               ["본문", "사진을 첨부하여 자유롭게 작성"]], "at": {"after_text": "변경 사유"}})
    st = eo.unit_texts(d)
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("목 적")][0]
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [5, 2], "values": [["봉사활동을 했다. " * 40]], "overwrite": True})
    got = eo.kept_form_values(d2, st)
    assert any("글머리표만 남은 빈 칸(「목 적」)" in x for x in got)
    assert any("2025. 9. 1." in x and "기간" in x for x in got)
    assert not any("직위" in x or "①" in x for x in got)


def test_drop_blank_rows_survives_unreadable_table_and_keeps_section_slots():
    # 12-05 51차 E: 칸을 못 읽는 표 하나에서 EditError 가 나 정리 전체가 멈춰 팀 구성표의 예비 행 6개가 남았다
    d, _ = eo.table_insert(_doc(), {"values": [["순번", "성명"], ["1", "이몽룡"], ["", ""], ["", ""]], "at": {"after_text": "변경 사유"}})
    real = eo._Table

    def flaky(xml):
        if "이몽룡" not in xml:
            raise eo.EditError("칸이 없는 표다.")
        return real(xml)
    eo._Table = flaky
    try:
        d2, n = eo.drop_blank_rows(d, keep_texts=set())
    finally:
        eo._Table = real
    _ok(d2)
    assert n == 2


def test_role_value_problem_refuses_org_name_in_person_cell():
    # 12-05 52차 E: 결재 칸 「학과(계열)장 :」 에 학과장 이름 대신 「컴퓨터정보과」
    assert eo.role_value_problem("칸:학과(계열)장 :#2", "컴퓨터정보과")
    assert eo.role_value_problem("담당교수", "컴퓨터정보과")
    assert not eo.role_value_problem("학과(계열)장 :", "홍길동")
    assert not eo.role_value_problem("학과(계열)장 :", "확인 필요")
    assert not eo.role_value_problem("소 속", "컴퓨터정보과")
    assert not eo.role_value_problem("성명", "김지원")
    d, _ = eo.table_insert(_doc(), {"values": [["담당교수 :", "홍길동"], ["학과(계열)장 :", ""]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("담당교수")][0]
    with pytest.raises(eo.EditError, match="사람 이름 칸"):
        eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 2], "values": [["컴퓨터정보과"]]})


def test_table_field_names_follow_current_table_numbers():
    # 12-05 53차 D: 작성방법 상자를 떼 표 번호가 당겨졌는데 필드 이름은 「표12:성과지표」 로 남아, table 12(운영 사진 표)에 성과 값을 넣었다
    from zzaimy.app import webhwp_fields as wf
    from zzaimy.app import webhwp_write as ww
    d, f = wf.fieldize(wt.build(wt.GRANT["budget_change"]))
    assert any(x["name"].startswith("표4:") for x in f)
    secs = [x["name"] for x in f if x["name"].startswith("절:")]
    d2, got = ww.drop_guides(d, secs)                      # 다 쓴 절로 보고 상자를 뗀다
    tabs = eo.list_tables(eo._Doc(_ok(d2)))
    t = [x for x in tabs if x["head"].startswith("비목")][0]
    assert got and t["no"] < 4 and all(fn.startswith(f"표{t['no']}:") for fn in t["fields"] if fn.startswith("표"))
    assert eo.renumber_table_fields(d2) == (d2, 0)


def test_caption_note_flags_caption_unrelated_to_file_name():
    # 12-05 55차 G: 파일 「멘토링」「최종발표」 에 설명 「스마트폰 교실」「생신 잔치」
    assert "멘토링" in eo.caption_note(["멘토링.png", "최종발표.png"], ["스마트폰 교실", "생신 잔치"])
    assert eo.caption_note(["멘토링.png", "최종발표.png"], ["저녁 멘토링", "최종 발표"]) == ""
    assert eo.caption_note(["IMG_2031.jpg"], ["오리엔테이션"]) == ""


def test_kept_form_values_skips_list_table_header_but_keeps_person_rows():
    # 12-05 58차 F: 목록표 머리줄 「결과물명 | 형태 | 활용처」 의 「형태」 를 「결과물명」 의 예시값으로 짚었다
    d, _ = eo.table_insert(_doc(), {"values": [["결과물명", "형태", "활용처"], ["", "", ""]], "at": {"after_text": "변경 사유"}})
    d, _ = eo.table_insert(d, {"values": [["성명", "홍길동", "소속", "컴퓨터정보과"], ["학과", "컴퓨터정보과", "직위", "교수"], ["본문", "", "", ""]],
                               "at": {"after_text": "변경 사유"}})
    st = eo.unit_texts(d)
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("성명")][0]
    d2, _ = eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [3, 2], "values": [["봉사활동을 했다. " * 40]], "overwrite": True})
    got = eo.kept_form_values(d2, st)
    assert not any("형태" in x for x in got)
    assert any("홍길동" in x for x in got)


def test_set_cells_single_long_text_on_covered_spot_of_wide_body_cell():
    # 12-06 운영 837번: 본문 칸(1×5 합침)의 덮인 3열을 짚어 막혔다 — 행에 그 칸 하나뿐이고 글이면 그 칸으로
    d, _ = eo.table_insert(_doc(), {"values": [["학번", "2400000", "성명", "홍길동"], ["본문 안내", "", "", ""]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("학번")][0]
    d, _ = eo.table_edit(d, {"table": t["no"], "op": "merge", "cells": [2, 1, 2, 4]})
    body = "다음 날 아침 8시, 시연 링크와 발표 자료를 제출하고 오전에 최종 발표를 진행하였다."
    d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 3], "para": 1, "text": body})
    assert "2행 1열에 넣었다" in msg and "최종 발표" in eo.table_view(d2, {"table": t["no"], "cell": [2, 1]})
    with pytest.raises(eo.EditError, match="덮인 자리"):     # 짧은 값은 뜻이 분명하지 않다 — 지금처럼 멈춘다
        eo.table_edit(d, {"table": t["no"], "op": "set_cells", "start": [2, 3], "values": [["확인 필요"]]})


def test_set_paragraph_empty_text_deletes_paragraph_or_clears_last():
    # 12-06 운영 829번: set_paragraph 빈 글 → 「hwp_replace 로」 → 「set_cells 로」 → 바뀐 것 없음, 걸음 한도까지 맴돌았다
    d, _ = eo.table_insert(_doc(), {"values": [["본문"], ["2026학년도 바이브톤 경진대회 프로그램 보고서\n프로그램 보고서"]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("본문")][0]
    d2, msg = eo.table_edit(d, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 2, "text": ""})
    _ok(d2)
    v = eo.table_view(d2, {"table": t["no"], "cell": [2, 1]})
    assert "문단 1개" in v and "[1] 2026학년도" in v and "을 지웠다" in msg
    d3, msg3 = eo.table_edit(d2, {"table": t["no"], "op": "set_paragraph", "cell": [2, 1], "para": 1, "text": ""})
    _ok(d3)
    assert "문단 자리는 둠" in msg3 and "2026학년도" not in eo.table_view(d3, {"table": t["no"], "cell": [2, 1]})
    assert eo.list_tables(eo._Doc(d3))[t["no"] - 1]["rows"] == 2


def test_replace_delete_refuses_when_it_breaks_other_sentences():
    # 71차 G(12-06): 표 칸 글을 지운다며 scope 없이 지워 본문이 「(토)에는 를 열어」·「13.() ~ 29.()」 로 깨졌다 — 되돌리고 칸 비우기를 알린다
    d, _ = eo.replace_text(_doc(), {"find": "변경 사유", "replace": "변경 사유 9월 13일(토)에는 말벗 활동을 열어 함께 지냈다"})
    d, _ = eo.table_insert(d, {"values": [["날짜", "활동 내용"], ["9월 13일", "말벗 활동"]], "at": {"after_text": "함께 지냈다"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("날짜")][0]
    with pytest.raises(eo.EditError, match=f'hwp_clear {{"ids": \\["표{t["no"]}:2,2"\\]}}'):
        eo.replace_text(d, {"find": "말벗 활동", "replace": ""})
    # 실제 사례 꼴(items·scope 가 찾을 글 그대로) — 깨지는 항목만 못 바꾸고 나머지는 바꾼다
    d2, msg = eo.replace_text(d, {"items": [{"find": "말벗 활동", "replace": "", "scope": {"text": "말벗 활동"}},
                                            {"find": "활동 내용", "replace": "", "scope": {"text": "활동 내용"}}]})
    assert "못 바꿈" in msg and "말벗 활동을 열어" in eo._text(" ".join(eo._Doc(d2).secs.values()))
    # 문장을 깨지 않는 지우기(출처 괄호 여러 곳)는 그대로
    d3, _ = eo.replace_text(_doc(), {"find": "변경 사유", "replace": "변경 사유 (출처: 메모)"})
    d3, msg3 = eo.replace_text(d3, {"find": "(출처: 메모)", "replace": ""})
    assert "곳을 바꿨다" in msg3


def test_replace_miss_across_paragraphs_points_to_set_paragraph():
    # 12-06 운영 829번: 칸 문단 경계를 넘는 찾기 → set_cells(문단마다 누름틀이라 「바뀐 것이 없다」) → 맴돎. 문단 고치기를 가리킨다
    d, _ = eo.table_insert(_doc(), {"values": [["본문"], ["2026학년도 바이브톤 경진대회 프로그램 보고서\n프로그램 보고서"]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("본문")][0]
    with pytest.raises(eo.EditError, match="set_paragraph, cell: \\[2, 1\\]"):
        eo.replace_text(d, {"find": "프로그램 보고서 프로그램 보고서", "replace": "프로그램 보고서"})


def test_scattered_cells_in_one_call(tmp_path, monkeypatch):
    """12-10 v4: 한 행씩 건너뛴 칸을 칸마다 한 걸음씩 넣었다 — cells [[행, 열, 값], …] 로 한 번에, 쓰기는 한 번으로 센다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "떨어진 칸 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 5, "cols": 2})
    no = re.search(r"표(\d+)", out).group(1)
    w0 = hw.writes
    out = et.run("hwp_table_edit", {"table": no, "op": "set_cells", "cells": [[2, 1, "가 항목"], [4, 2, "나 항목"], [9, 9, "밖"]]})
    assert out.startswith("떨어진 칸 3개 가운데 2개를 넣었다"), out
    assert hw.writes == w0 + 1
    view = et.run("hwp_table_view", {"table": no})
    assert "가 항목" in view and "나 항목" in view
    assert "바꾸지 않았다" in et.run("hwp_table_edit", {"table": no, "op": "set_cells", "cells": [[1, 1]]})
    # 수치 관문은 칸마다 — 근거에 없는 수가 든 칸만 빠진다, 인자로 관문을 끌 수 없다
    hw.evidence = lambda: ["예산은 120,000천원이다."]
    out = et.run("hwp_table_edit", {"table": no, "op": "set_cells", "_gated": True,
                                    "cells": [[3, 1, "120,000"], [3, 2, "987,654"]]})
    assert "1개를 넣었다" in out and "987,654" in out.split("수치 관문에 걸려 뺀 칸")[1]


def test_column_guard_blocks_only_near_miss():
    """한 열 값 수가 채워진 행 수와 한두 개만 다를 때가 밀림 — 위 몇 행만 채우는 것은 막지 않는다(12-10 v4 요청 1)."""
    class T:
        nr, nc = 12, 3
    def ct(tb, r, c):
        return "x" if c == 1 and 1 <= r <= 11 else ""
    import pytest
    orig = eo._cell_text
    eo._cell_text = ct
    try:
        eo._check_column_count(T(), 1, 0, [["a"], ["b"], ["c"], ["d"]])          # 11행 가운데 위 4행 — 통과
        with pytest.raises(eo.EditError):
            eo._check_column_count(T(), 1, 0, [[str(i)] for i in range(12)])     # 12개를 11행에 — 밀림
    finally:
        eo._cell_text = orig


def test_cells_gate_cannot_be_bypassed_by_op_spelling(tmp_path, monkeypatch):
    """보안 검토(12-10): op 앞뒤 빈칸으로 칸별 관문 길을 비켜 가도 cells 값은 수치 관문을 지난다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "관문 시험"})
    no = re.search(r"표(\d+)", et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 3, "cols": 2})).group(1)
    hw.evidence = lambda: ["예산은 120,000천원이다."]
    for op in (" set_cells", "set_cells "):
        out = et.run("hwp_table_edit", {"table": no, "op": op, "cells": [[2, 2, "987,654"]]})
        assert out.startswith("넣지 않았다") and "987,654" in out, out
        out = et.run("hwp_table_edit", {"table": no, "op": op, "start": [2, 2], "values": [["987,654"]]})
        assert out.startswith("넣지 않았다"), out
    out = et.run("hwp_table_edit", {"table": no, "op": " delete_rows ", "row": 2, "count": 1})
    assert "op 는" not in out                                  # 빈칸 붙은 op 도 같은 op 로 읽고 같은 점검을 지난다


def test_cell_view_shows_column_heads():
    """12-10 v4 요청 5: 값 칸이 어느 머리 밑인지 칸을 하나씩 열어 보다 걸음 한도 — 칸 보기에 그 행 칸마다 열 머리를 붙인다."""
    d, _ = eo.table_insert(_doc(), {"values": [["구분", "인원", "금액"], ["가", "3명", "1,000원"]], "at": {"after_text": "변경 사유"}})
    t = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("구분")][0]
    out = eo.table_view(d, {"table": t["no"], "cell": [2, 3]})
    assert "(머리 금액)" in out and "2열 「3명」[머리 인원]" in out


def test_scattered_cells_build_gate_evidence_once(tmp_path, monkeypatch):
    """12-10 v4 10회차 요청 16: 떨어진 칸마다 근거(DB·문서 표·셈)를 새로 만들어 다른 화면 요청까지 2~4초씩 붙잡았다 — 한 번만."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "근거 한 번"})
    no = re.search(r"표(\d+)", et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 4, "cols": 2})).group(1)
    calls = []
    hw.evidence = lambda: calls.append(1) or ["예산은 120,000천원, 인원 30명이다."]
    out = et.run("hwp_table_edit", {"table": no, "op": "set_cells", "cells": [[2, 2, "120,000"], [3, 2, "30명"], [4, 2, "987,654"]]})
    assert "2개를 넣었다" in out and "987,654" in out
    assert len(calls) == 1, calls
    et.run("hwp_table_edit", {"table": no, "op": "set_cells", "start": [2, 1], "values": [["120,000"]]})
    assert len(calls) == 2                                  # 묶음 밖 호출은 그때그때 새 근거


def test_table_insert_notes_similar_form_table_even_when_cells_do_not_fit(tmp_path, monkeypatch):
    """머리가 겹치는 서식 표가 있는데 칸 자리를 못 맞춰도 새 표 전에 한 번 알린다(12-11 v4 10회차 요청 41·42)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "서식 표 알림 시험"})
    monkeypatch.setattr(eo, "form_table_for", lambda d, s, r: {"no": 7, "k": 5, "fill": 0.34, "head": "영역 | 과제 | 프로그램"})
    monkeypatch.setattr(eo, "fit_form_table", lambda d, n, r: None)
    monkeypatch.setattr(eo.EditTools, "_target_section", lambda self, fid, name, a: "절:1. 변경 사유")
    args = {"at": {"field": "1. 변경 사유", "where": "end"}, "values": [["영역", "과제"], ["가", "나"]]}
    out = et.run("hwp_table_insert", args)
    assert out.startswith("아직 만들지 않았다") and "표7" in out and "new_table: true" in out
    assert "을 만들었다" in et.run("hwp_table_insert", {**args, "new_table": True})


def test_new_table_next_to_sample_form_table_warns_once(tmp_path, monkeypatch):
    """견본 행(OOO)이 든 서식 표와 머리가 같은 새 표는 new_table 이어도 한 번 알린다 — 견본 표가 남던 것(12-11 v4 회차 11 요청 1)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "견본 표 알림 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "values": [["영역", "과제", "프로그램"], ["①", "1. OOO", "① OOO"]], "new_table": True})
    no = int(re.search(r"표(\d+)", out).group(1))
    monkeypatch.setattr(eo, "form_table_for", lambda d, s, r: {"no": no, "k": 3, "fill": 0.3, "head": "영역 | 과제 | 프로그램"})
    monkeypatch.setattr(eo.EditTools, "_target_section", lambda self, fid, name, a: "절:1. 변경 사유")
    args = {"at": {"table": no, "where": "after"}, "values": [["영역", "과제", "프로그램"], ["정원", "체계 구축", "규정 정비"]], "new_table": True}
    got = et.run("hwp_table_insert", args)
    assert got.startswith("아직 만들지 않았다") and f"표{no}" in got and "rebuild" in got
    assert "을 만들었다" in et.run("hwp_table_insert", args)          # 같은 호출을 다시 부르면 만든다
    monkeypatch.setattr(eo, "form_table_for", lambda d, s, r: None)


def test_merge_many_ranges_in_one_call(tmp_path, monkeypatch):
    """칸 합치기 여러 곳을 한 번에(12-11 v4 10회차 요청 41: 한 곳씩 25번에 쓰기 한도)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "여러 곳 합치기 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 5, "cols": 3})
    no = re.search(r"표(\d+)", out).group(1)
    w0 = hw.writes
    got = et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 3, 1], [4, 1, 5, 1], [2, 2, 2, 3]]})
    assert "범위 3곳을 합쳤다" in got and "5행×3열" in got
    assert hw.writes - w0 <= 1


def test_rebuild_body_keeps_head_and_merges_groups(tmp_path, monkeypatch):
    """묶음 틀 양식 표의 본문을 자료대로 다시 짠다 — 머리줄은 두고 묶음 열은 위 단계 안에서만 합친다(12-11 v4 10회차 요청 41·42)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "본문 다시 짜기 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["과제", "프로그램", "비목"], ["", "", ""], ["", "", ""]]})
    no = re.search(r"표(\d+)", out).group(1)
    vals = [["가", "ㄱ", "인건비"], ["가", "ㄱ", "운영비"], ["가", "ㄴ", "운영비"], ["나", "ㄴ", "운영비"]]
    got = et.run("hwp_table_edit", {"table": no, "op": "rebuild", "head_rows": 1, "values": vals, "merge_cols": [1, 2]})
    assert "본문을 4행으로" in got and "5행×3열" in got, got
    view = et.run("hwp_table_view", {"table": no})
    assert "과제" in view.splitlines()[1]
    assert "가[합침 3×1]" in view and "ㄱ[합침 2×1]" in view
    assert "ㄴ[합침" not in view                                   # 「가」 의 ㄴ 과 「나」 의 ㄴ 은 다른 묶음


def test_rebuild_turns_ditto_marks_into_vertical_merge(tmp_path, monkeypatch):
    """rebuild 값의 「〃」 은 글자로 남기지 않고 위 칸과 세로로 합친다 — merge_cols 를 주지 않아도(12-22 v4 요청 16: 42칸이 「〃」 로 남음)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 58, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "같음 표시 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["연도", "학과", "정원"], ["", "", ""]]})
    no = re.search(r"표(\d+)", out).group(1)
    vals = [["1차년도", "기계과", "40"], ["〃", "전기과", "40"], ["〃", "전자과", "30"], ["2차년도", "기계과", "40"]]
    got = et.run("hwp_table_edit", {"table": no, "op": "rebuild", "head_rows": 1, "values": vals})
    view = et.run("hwp_table_view", {"table": no})
    assert "〃" not in view and "1차년도[합침 3×1]" in view, view
    assert "40[합침" not in view                                   # 같은 값이어도 「〃」 가 아니면 합치지 않는다


def test_rebuild_and_appended_rows_follow_form_group_column(tmp_path, monkeypatch):
    """양식이 세로로 합쳐 둔 열(「구분」)은 merge_cols 없이도 rebuild 에서 합치고, 뒤에 덧붙여 채운 행도 같은 값이면 그 묶음에 잇는다
    (12-24 v4 회차 1224b 요청 6: 4-3 교과목 표 160행에 「기초·공통」 이 줄마다 되풀이). 숫자 칸은 같은 값이어도 합치지 않는다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 59, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "묶음 열 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["구분", "교과목", "학점"], ["", "", ""], ["", "", ""], ["", "", ""]]})
    no = re.search(r"표(\d+)", out).group(1)
    et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 4, 1]]})          # 양식의 묶음(구분 3×1)
    got = et.run("hwp_table_edit", {"table": no, "op": "rebuild", "head_rows": 1,
                                    "values": [["기초 공통", "CAD", "3"], ["기초 공통", "공작법", "3"], ["전공 기초", "C기초", "3"]]})
    assert "양식이 세로로 합쳐 둔 1열" in got, got
    et.run("hwp_table_edit", {"table": no, "op": "add_rows", "row": 4, "where": "below", "count": 2})
    got2 = et.run("hwp_table_edit", {"table": no, "op": "set_cells", "start": [5, 1],
                                     "values": [["전공 기초", "파이썬", "3"], ["전공 심화", "JSP", "3"]]})
    view = et.run("hwp_table_view", {"table": no})
    assert "기초 공통[합침 2×1]" in view and "전공 기초[합침 2×1]" in view, view
    assert "3[합침" not in view and "같은 값 1곳을 세로로 합쳤다" in got2


def test_merge_refuses_mixing_different_columns(tmp_path, monkeypatch):
    """여러 행·여러 열을 한 칸으로 합칠 때 열마다 글이 다르면 막는다 — 과제 명칭과 예산이 한 칸에 섞이지 않게(12-12 요청 41)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 57, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "합치기 막기 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["과제", "예산", "비목"], ["가", "14", "인건비"], ["가", "14", "운영비"]]})
    no = re.search(r"표(\d+)", out).group(1)
    got = et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 3, 2]]})
    assert "섞인다" in got and "overwrite: true" in got
    assert "합쳤다" in et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 3, 1], [2, 2, 3, 2]]})


def test_step_show_names_place_and_action():
    """진행 표시 — 표 고치기는 무엇을 하는지(칸 채우기·행 늘리기), 구조 보기는 어느 절인지(12-14 사용자)."""
    from zzaimy.app import webhwp_edit_ops as eo
    class HW:
        def fid(self): return None
    et = eo.EditTools(HW())
    assert et.show("hwp_table_edit", {"table": 3, "op": "set_cells"}) == "표 · 칸 채우는 중"
    assert et.show("hwp_table_edit", {"table": 3, "op": "add_rows"}) == "표 · 행 늘리는 중"
    assert et.show("hwp_map", {"under": "절:3. 추진 일정"}) == "「3. 추진 일정」 구조 살피는 중"


def test_guide_box_body_refused():
    """작성방법 안내 상자 글을 본문으로 바꾸면 본문이 상자 안에 들어간다 — 막고 hwp_write 로 안내(12-14 사용자)."""
    from zzaimy.app.webhwp_edit_ops import guide_box_body
    body = "본 사업은 AI 융합 분야 실무인재 양성을 위해 3개 학과 재학생을 대상으로 운영하며 현장맞춤 교육과정을 통해 인재를 기른다."
    assert guide_box_body({"items": [{"find": "【작성방법】 사업의 배경을 쓴다.", "replace": body}]})
    assert guide_box_body({"find": "【작성방법】 사업의 배경", "replace": "【작성방법】 사업의 배경과 목표"}) is None
    assert guide_box_body({"find": "추진 체계", "replace": body}) is None


def test_editor_insert_into_empty_section_uses_write_path():
    """빈 절에 화면으로 글 넣기는 hwp_write 와 같은 길로(12-14 간트 도식 글이 평문으로 들어감). 절이 아니면 그대로."""
    from zzaimy.app import webhwp_edit_ops as eo, webhwp_coedit as ce
    calls = []

    class HW:
        db = None
        def write(self, a):
            calls.append(a); return "「3. 추진 일정」 을 썼다"
    et = eo.EditTools(HW())
    orig_r, orig_s = eo._resolve_step_fields, ce.state
    try:
        eo._resolve_step_fields = lambda db, fid, steps: [["field", "절:3. 추진 일정" if "추진" in steps[0][1] else steps[0][1]]]
        ce.state = lambda db, fid, names: {n: {"text": ""} for n in names}
        assert et._body_write(1, "3. 추진 일정", "열: 3월 | 4월\n- 멘토링 | ██ | ██").startswith("「3. 추진 일정」")
        assert calls and calls[0]["field"] == "절:3. 추진 일정"
        assert et._body_write(1, "칸:사업명", "AI") == ""
        # 글이 있는 절에 여러 문단 넣기 = 잇기(append) — 관문을 돌아 기안기 줄에 걸던 길(12-25 1224b 요청 14). 짧은 한 줄은 화면으로
        ce.state = lambda db, fid, names: {n: {"text": "2.1. 비전"} for n in names}
        calls.clear()
        assert et._body_write(1, "3. 추진 일정", "2.3. 로드맵\n1단계 기반 구축").startswith("「3. 추진 일정」")
        assert calls[0].get("append") is True
        assert et._body_write(1, "3. 추진 일정", "한 낱말") == ""
    finally:
        eo._resolve_step_fields, ce.state = orig_r, orig_s


def test_scattered_cells_match_one_by_one_and_skip_failed_cell():
    """떨어진 칸은 문서를 한 번만 열고 묶는다(12-22) — 칸마다 따로 넣은 결과와 글이 같고, 못 넣은 칸(표 밖)은 앞 상태 그대로 둔다."""
    rows = [["구분", "1차년도", "2차년도"], ["가", "", ""], ["나", "", ""]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    cells = [[2, 2, "10"], [9, 9, "넘침"], [3, 3, "20"]]
    got, msg = eo.table_edit(d, {"table": {"head": "구분"}, "op": "set_cells", "cells": cells})
    one = d
    for r, c, v in cells:
        try:
            one, _ = eo.table_edit(one, {"table": {"head": "구분"}, "op": "set_cells", "start": [r, c], "values": [[v]]})
        except eo.EditError:
            pass
    norm = lambda b: re.sub(r'(<hp:p\b[^>]*?)\bid="\d+"', r'\1id="X"', _sec(b))
    assert norm(got) == norm(one)
    assert "3개 가운데 2개" in msg and "9행 9열: 넣지 않았다" in msg
    _ok(got)


def test_replace_number_does_not_match_inside_longer_number():
    """「3년」 을 바꿀 때 「2023년」 끝의 「3년」 은 건드리지 않는다(12-22 v4 요청 9: 「2022023~2025년」)."""
    rows = [["구분", "내용"], ["충원율", "2023년 100%"], ["기간", "최근 3년 평균"], ["금액", "13,553원"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    d2, msg = eo.replace_text(d, {"find": "3년", "replace": "2023~2025년"})
    x = _sec(d2)
    assert "2023년 100%" in x and "최근 2023~2025년 평균" in x and "2022023" not in x, msg
    with pytest.raises(eo.EditError, match="토막으로만|칸 글에 있다"):
        eo.replace_text(d, {"find": "553원", "replace": "500원"})       # 「13,553원」 의 토막이 아니라 수 전체로만
    _ok(d2)


def test_match_field_accepts_straight_quotes_and_missing_period_parens():
    """「('26~'27년)」(곧은 따옴표)나 기간 괄호를 뺀 이름도 하나로 맞으면 그 필드(12-22 v4 요청 25)."""
    from zzaimy.app.webhwp_edit_ops import match_field
    names = ["절:(2) 1단계(’26~’27년) 세부 추진계획#10", "절:(1) 5개년 추진계획(’26~’30년)#10", "절:(2) 1단계(’26~’27년) 세부 추진계획#11"]
    assert match_field(names, "(2) 1단계('26~'27년) 세부 추진계획#10")[0] == names[0]
    assert match_field(names, "(2) 1단계 세부 추진계획#10")[0] == names[0]
    assert match_field(names, "(2) 1단계 세부 추진계획")[0] is None


def test_merge_conflict_names_cell_and_exact_fix(tmp_path, monkeypatch):
    """세로로 합친 영역 열 끝 행(소계)을 가로로 합치려다 막히면 걸린 칸과 나누고 다시 합칠 인자를 알린다 —
    같은 알림으로 세 걸음을 맴돌다 소계 행을 못 합쳤다(12-22 v4 요청 40·41). 알린 대로 하면 합쳐진다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "합치기 충돌 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 5, "cols": 3})
    no = re.search(r"표(\d+)", out).group(1)
    et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 5, 1]]})
    got = et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[5, 1, 5, 2]]})
    assert "걸린 칸: 2행 1열" in got and '"split", cells: [2, 1]' in got and "[[2, 1, 4, 1]]" in got
    et.run("hwp_table_edit", {"table": no, "op": "split", "cells": [2, 1]})
    et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 4, 1]]})
    assert "합쳤다" in et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[5, 1, 5, 2]]})


def test_shift_note_flags_values_shifted_one_column():
    """머리 「학과명」 2칸인데 본문을 3단계로 넣어 학제·인원·비율 열에 이름·비율·인원이 들어간 표는 알린다(12-22 v4 쪽 그림 비교, 표33).
    단위 붙은 값(138명)·번호 머리(①)·단위 줄(명)은 맞는 값으로 본다."""
    def tbl(rows):
        cells = "".join(f'<hp:tr>' + "".join(
            f'<hp:tc><hp:subList><hp:p><hp:run><hp:t>{v}</hp:t></hp:run></hp:p></hp:subList>'
            f'<hp:cellAddr colAddr="{c}" rowAddr="{r}"/><hp:cellSpan colSpan="1" rowSpan="1"/><hp:cellSz width="1000" height="100"/></hp:tc>'
            for c, v in enumerate(row)) + '</hp:tr>' for r, row in enumerate(rows))
        return f'<hp:tbl rowCnt="{len(rows)}" colCnt="{len(rows[0])}">{cells}</hp:tbl>'
    good = [["학과명", "학제", "인원", "비율"], ["", "", "명", "%"], ["기계과", "2", "138명", "6.4"], ["전자과", "3", "80", "3.7"], ["소재과", "2", "70", "3.2"]]
    bad = [["학과명", "학제", "인원", "비율"], ["대학", "기계과", "2", "138"], ["대학", "전자과", "2", "140"], ["대학", "소재과", "3", "104"]]
    for rows, want in ((good, False), (bad, True)):
        doc = type("D", (), {})()
        orig = eo._table_xml
        try:
            eo._table_xml = lambda d, t, _x=tbl(rows): _x
            got = eo.shift_note(doc, {"no": 9})
        finally:
            eo._table_xml = orig
        assert bool(got) is want, got
        if want:
            assert "「학제」(2열)" in got and "「비율」(4열)" in got
    # 아래 머리(교양·전공)에 뜻이 없으면 위 머리(졸업이수 학점)로 본다(12-26 v4 1226 요청 5)
    good2 = [["학과명", "학과 정원", "졸업이수 학점", "졸업이수 학점"], ["", "", "교양", "전공"],
             ["기계과", "138명", "6", "66(30)"], ["전자과", "80명", "6", "66(30)"], ["소재과", "70명", "8", "102(45)"]]
    bad2 = [["학과명", "학과 정원", "졸업이수 학점", "졸업이수 학점"], ["", "", "교양", "전공"],
            ["기계과", "기계과", "138명", "6"], ["전자과", "전자과", "80명", "6"], ["소재과", "소재과", "70명", "8"]]
    for rows, want in ((good2, False), (bad2, True)):
        doc = type("D", (), {})()
        orig = eo._table_xml
        try:
            eo._table_xml = lambda d, t, _x=tbl(rows): _x
            got = eo.shift_note(doc, {"no": 9})
        finally:
            eo._table_xml = orig
        assert bool(got) is want, got
        if want:
            assert "졸업이수 학점 › 교양" in got


def test_vertical_merge_refuses_two_names_and_accepts_wrapped_cells(tmp_path, monkeypatch):
    """한 열 세로 합치기에 다른 이름이 둘 들면 막고 같은 묶음 범위를 알린다(12-22 v4 요청 42: 「③ … 소계」·「④ …」 가 한 칸에 섞임).
    split cells 를 [[행, 열]] 로 한 겹 더 싸도 받는다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "세로 합치기 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 5, "cols": 2,
                                      "values": [["영역", "값"], ["③ 진로", "1"], ["", "2"], ["④ 운영", "3"], ["", "4"]]})
    no = re.search(r"표(\d+)", out).group(1)
    got = et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 5, 1]]})
    assert "다른 이름이 둘" in got and "[2, 1, 3, 1]" in got
    assert "합쳤다" in et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 3, 1]]})
    assert "2행 1열을 나눴다" in et.run("hwp_table_edit", {"table": no, "op": "split", "cells": [[2, 1]]})


def test_merge_keeps_same_text_once(tmp_path, monkeypatch):
    """가로로 합친 「합계 | 합계 | 합계」 는 「합계」 하나로, 위와 같음 표시(〃)는 잇지 않는다(12-22 v4 표166 「합계합계합계」)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "같은 글 합치기 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 3, "cols": 4,
                                      "values": [["영역", "과제", "프로그램", "금액"], ["① 정원", "〃", "가", "1"], ["합계", "합계", "합계", "1"]]})
    no = re.search(r"표(\d+)", out).group(1)
    et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[3, 1, 3, 3]], "overwrite": True})
    view = et.run("hwp_table_view", {"table": no})
    assert "합계합계" not in view and "합계" in view


def test_table_view_sums_checks_subtotals_and_total(tmp_path, monkeypatch):
    """hwp_table_view sums — 소계는 바로 위 묶음 합, 합계는 소계 합으로 코드가 셈한다. 이름 없는 소계도 위 묶음 합과 맞으면 소계로 본다.
    모델 손셈이 다른 묶음 소계까지 더해 없는 불일치를 지어 냈다(12-22 v4 요청 43)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "합계 셈 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 8, "cols": 2,
                                      "values": [["프로그램", "예산"], ["가", "10"], ["나", "20"], ["①", "30"],
                                                 ["다", "5"], ["라", "7"], ["② 소계", "13"], ["합계", "43"]]})
    no = re.search(r"표(\d+)", out).group(1)
    got = et.run("hwp_table_view", {"table": no, "sums": True})
    assert "코드가 더한 값" in got and "맞음 2곳" in got
    assert "7행 소계 13 ≠ 위 2행(5~6행) 합 12" in got and "8행 합계 43 = " not in got


def test_form_table_with_prefilled_year_still_counts_as_empty(tmp_path, monkeypatch):
    """서식에 기준년도 「2025」 만 미리 적힌 4칸 표는 빈 서식 표다 — 값 칸만으로 채움을 세야 새 표가 붙지 않는다(12-23 v4 재회차 요청 6)."""
    from zzaimy.app import webhwp, webhwp_write as ww
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "미리 적힌 서식 표 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["기준년도", "총교육비(A)", "재학생 수(B)", "1인당 교육비"], ["2025", "", "", ""]]})
    no = int(re.search(r"표(\d+)", out).group(1))
    data = Path(webhwp.get(db, hw.fid())["path"]).read_bytes()
    d = eo._Doc(data)
    t = next(x for x in eo.list_tables(d) if x["no"] == no)
    sec = ww.section_before(data, t["sec"], t["s"])
    hit = eo.form_table_for(data, sec, [["기준년도", "총교육비(A)", "재학생 수(B)", "1인당 교육비"], ["2025", "72,786", "5,864", "12,412"]])
    assert hit and hit["no"] == no


def test_same_filled_table_again_is_a_repeat_not_an_empty_form(tmp_path, monkeypatch):
    """이미 채운 표와 값까지 같은 표를 같은 절에 다시 쓰면 빈 서식 표가 아니라 되풀이다(12-24 v4 회차 요청 11)."""
    from zzaimy.app import webhwp, webhwp_write as ww
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "되풀이 표 시험"})
    rows = [["구분", "2025년", "2026년", "연계 방향"], ["혁신지원사업", "13,394원", "7,247원", "-"],
            ["앵커 사업", "4,126원", "5,306원", "현장직무교육 확장"], ["합계", "17,520원", "12,553원", "-"]]
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True, "values": rows})
    no = int(re.search(r"표(\d+)", out).group(1))
    data = Path(webhwp.get(db, hw.fid())["path"]).read_bytes()
    t = next(x for x in eo.list_tables(eo._Doc(data)) if x["no"] == no)
    sec = ww.section_before(data, t["sec"], t["s"])
    hit = eo.form_table_for(data, sec, rows)
    assert hit and hit["no"] == no and hit.get("same")
    other = eo.form_table_for(data, sec, [rows[0], ["혁신지원사업", "1", "2", "x"], ["앵커 사업", "3", "4", "y"]])
    assert not (other or {}).get("same")


def test_replace_refuses_same_text_and_unclosed_bracket():
    """같은 글로 바꾸기·닫는 괄호 없는 바꿀 글은 거절, 짝을 맞추는 고침은 통과(12-23 v4 재회차 요청 10)."""
    d, _ = eo.table_insert(_doc(), {"values": [["취업률", "72.7%"]], "at": {"after_text": "변경 사유"}})
    with pytest.raises(eo.EditError, match="같다"):
        eo.replace_text(d, {"find": "72.7%", "replace": "72.7%"})
    with pytest.raises(eo.EditError, match="괄호 짝"):
        eo.replace_text(d, {"find": "72.7%", "replace": "72.7%(전국평균 72.4% 대비 상회"})
    d2, _ = eo.replace_text(d, {"find": "72.7%", "replace": "72.7%(전국평균 72.4% 대비 상회)"})
    assert "상회)" in eo._text(" ".join(eo._Doc(d2).secs.values()))


def test_field_name_without_year_mark_and_straight_quotes_matches():
    """「(2) 1단계('26~'27) 세부 추진계획#9」 ← 실제 「(2) 1단계(’26~’27년) …#9」 — 못 찾아 표 지도가 「표가 없다」 로 답하고
    있는 표를 한 번 더 넣었다(12-23 v4 재회차 요청 25). 짚은 절이 없으면 표 지도는 「표가 없다」 대신 찾지 못했다고 답한다."""
    from zzaimy.app import webhwp_edit_ops as eo
    names = ["(2) 1단계(’26~’27년) 세부 추진계획#9", "(2) 1단계(’26~’27년) 세부 추진계획#15"]
    assert eo.match_field(names, "(2) 1단계('26~'27) 세부 추진계획#9")[0] == names[0]
    out = eo.form_map(_doc(), {"under": "없는 절 이름 가나다"})
    assert "표가 없다." != out.strip()


def test_name_cell_beside_unit_column_is_rewritten_not_shifted():
    """머리줄 있는 지표 표에서 이름 칸을 고치면 이름 칸에 들어간다 — 옆 단위 열로 밀지 않는다(12-23 v4 재회차 요청 35)."""
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"},
                                      "values": [["번호", "지표명", "단위", "기준값"], ["①", "성과율", "%", "15"],
                                                 ["②", "교육운영 지수", "점", "40"], ["③", "인증 지수", "점", "20"]]})
    tb = int(re.search(r"표(\d+)", msg).group(1))
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "cells": [[3, 2, "마이크로디그리 지수"]], "overwrite": True})
    view = eo.table_view(_ok(d), {"table": tb})
    assert "마이크로디그리 지수 | 점 | 40" in view.replace("  ", " "), view
    assert "라벨이라" not in msg


def test_numval_ignores_trailing_note_in_parentheses():
    """값 뒤 괄호 덧말 「20,000(컨설턴트 인건비 타예산)」 은 20000 으로 센다(12-23 v4 재회차 표138)."""
    assert eo._numval("20,000(컨설턴트 인건비 타예산)") == 20000.0
    assert eo._numval("15명 (예정)") == 15.0
    assert eo._numval("(가)") is None and eo._numval("2026(예정)년") is None


def test_find_spots_names_section_and_table():
    """세기만 하면 자리를 몰라 자료 찾기를 되풀이한다(12-23 v4 재회차 요청 44) — 표 안 글은 표 번호, 앞뒤 글과 함께."""
    d = _doc()
    spots = eo.find_spots(d, "당초(천원)")
    assert len(spots) == eo.count_text(d, "당초(천원)") >= 1
    assert re.search(r"표\d+ — ….*당초\(천원\)", spots[0])
    assert eo.find_spots(d, "없는 글자열") == [] and eo.find_spots(d, "") == []
    assert len(eo.find_spots(d, "【작성방법】", limit=2)) == 2


def test_total_named_metric_row_is_not_a_totals_row_and_same_value_is_reported():
    """「감축 인원 합계」 아래 보통 행이 이어지면 합계 행이 아니다 · 이미 같은 값을 넣으면 바뀐 칸 없음과 그 열 머리를 알린다(12-24 v4 회차 요청 16)."""
    rows = [["구분", "2027학년도", "2028학년도"], ["입학정원", "2,140명", "2,070명"], ["전년 대비 감축 인원", "21명", "0명"],
            ["감축 인원 합계", "70명", "70명"], ["감축 인정 인원", "70명", "70명"], ["필수 감축 인원", "65명", "65명"]]
    d, out = eo.table_insert(_doc(), {"values": rows, "at": {"after_text": "변경 사유"}})
    no = re.search(r"표(\d+)", out).group(1)
    assert "틀림" not in eo.table_view(d, {"table": no, "sums": True})
    _, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "cells": [[2, 3, "2,070명"]]})
    assert "바뀐 칸 없음" in msg and "「2028학년도」 열" in msg
    rows2 = [["비목", "금액"], ["인건비", "10"], ["운영비", "20"], ["재료비", "5"], ["합계", "36"]]
    d2, out2 = eo.table_insert(_doc(), {"values": rows2, "at": {"after_text": "변경 사유"}})
    no2 = re.search(r"표(\d+)", out2).group(1)
    assert "합계 36 ≠" in eo.table_view(d2, {"table": no2, "sums": True})       # 끝의 진짜 합계는 그대로 셈한다


def test_table_edit_in_requested_section_drops_revert_hint(tmp_path, monkeypatch):
    """요청이 짚은 절 안 표를 고치면 「요청한 절이 아니면 되돌리고」 를 붙이지 않는다(12-24 v4 회차 요청 32)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 56, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "범위 안내 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "values": [["가", "나"], ["1", "2"]]})
    no = int(re.search(r"표(\d+)", out).group(1))
    hw.request = "1. 변경 사유 써 줘"
    out = et.run("hwp_table_edit", {"table": no, "op": "set_cells", "start": [2, 1], "values": [["3"]], "overwrite": True})
    assert "되돌리고" not in out, out
    hw.request = "2. 다른 곳 고쳐 줘"
    out = et.run("hwp_table_edit", {"table": no, "op": "set_cells", "start": [2, 2], "values": [["4"]], "overwrite": True})
    assert out.startswith("넣지 않았다") or "되돌리고" in out, out          # 요청 밖 절이면 막거나 되돌리라는 안내 그대로


def test_form_table_grid_is_not_split_without_request(tmp_path, monkeypatch):
    """양식 서식 표의 합친 칸·열은 담당자가 나누라고 할 때만 바꾼다(12-25 v4 1224b 요청 16: 누계 합친 칸을 해마다 나누고 열을 지워 머리까지 잃음).
    AURA 가 새로 만든 표는 그대로 나눌 수 있다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 56, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "짜임 시험"})
    hw.request = "총괄표 채워 줘"
    form_no = re.search(r"표(\d+)", hw.tables({})).group(1)          # 양식에 처음부터 있던 표
    out = et.run("hwp_table_edit", {"table": form_no, "op": "delete_cols", "col": 1, "count": 1})
    assert out.startswith("바꾸지 않았다 — 양식에 처음부터 있던 서식 표")
    hw.request = "표 1열을 지워 줘"
    assert not et.run("hwp_table_edit", {"table": form_no, "op": "delete_cols", "col": 1, "count": 1}).startswith("바꾸지 않았다 — 양식")
    hw.request = "총괄표 채워 줘"
    new_ = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 3, "cols": 2})
    no = re.search(r"표(\d+)", new_).group(1)
    et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [1, 1, 1, 2]})
    assert "나눴다" in et.run("hwp_table_edit", {"table": no, "op": "split", "cells": [1, 1]})


def test_example_text_cell_is_replaced_not_treated_as_label():
    """「(예시)신입생 충원율」 칸은 양식 예시 글 — 라벨로 보아 지표 이름을 옆 단위 칸 「%」 에 넣었다(12-25 v4 1224b 요청 33)."""
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"},
                                      "values": [["지표명", "단위", "기준값"], ["(예시)특성화 분야 신입생 충원율", "%", "15"]]})
    tb = int(re.search(r"표(\d+)", msg).group(1))
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "cells": [[2, 1, "코어·파트너기업 성과율"]]})
    view = eo.table_view(_ok(d), {"table": tb})
    assert "코어·파트너기업 성과율 | % | 15" in view.replace("  ", " "), (msg, view)
    assert "라벨이라" not in msg
    assert eo._sample_text("•(예시)󰊲-1-①(OOOOO)프로그램") and eo._sample_text("예) 수도권") and not eo._sample_text("예산 집행")


def test_rebuild_blank_continuation_merges_and_subtotal_row_closes_group(tmp_path, monkeypatch):
    """묶음 이름을 첫 행에만 쓰고 아래는 비우면 위 칸에 이어 세로로 합친다 · 이름을 되풀이한 소계 행(다음 열 빈 칸)은 묶음을 끊는다
    (12-25 v4 1224b 요청 40: 「세로 합침 0곳」 — 영역·과제 열이 빈 칸으로 흩어짐)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 57, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "빈 칸 묶음 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["영역", "과제", "프로그램", "금액"], ["", "", "", ""]]})
    no = re.search(r"표(\d+)", out).group(1)
    vals = [["영역가", "과제1", "프로그램ㄱ", "10"], ["", "", "프로그램ㄴ", "20"], ["", "과제2", "프로그램ㄷ", "5"],
            ["영역가", "", "", "35"], ["영역나", "과제3", "프로그램ㄹ", "7"]]
    got = et.run("hwp_table_edit", {"table": no, "op": "rebuild", "head_rows": 1, "values": vals, "merge_cols": [1, 2]})
    view = et.run("hwp_table_view", {"table": no})
    assert "영역가[합침 3×1]" in view and "과제1[합침 2×1]" in view, (got, view)
    assert "과제2[합침" not in view and "영역나[합침" not in view


def test_hwp_tables_lists_all_tables_in_edit_numbering_with_sections(tmp_path, monkeypatch):
    """hwp_tables 의 표 번호는 편집 도구와 같은 셈, 표는 전부·든 절 머리 아래 — 앞 80개만 보이고 번호가 갈라져(목록 147 = 편집 145)
    Ⅳ장 사업비 표를 못 찾고 요약본 표만 대조했다(12-25 v4 1224b 요청 43)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 59, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "표 목록 시험"})
    for k in range(85):
        et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "values": [[f"머리{k}", "값"], ["가", "1"]]})
    lst = hw.tables({})
    assert "머리84" in lst and "[1. 변경 사유]" in lst
    no = re.search(r"표(\d+) — [^\n]*머리84", lst).group(1)
    assert "머리84" in et.run("hwp_table_view", {"table": int(no)})           # 목록 번호 그대로 편집 도구가 같은 표를 짚는다


def test_caption_name_typo_from_image_text_is_flagged():
    """그림 판독 글의 오자(「VNC」·「연암공업대학교」)를 설명에 옮기면 알린다 — 본문에 없는 기관 이름, 본문 머리글자와 한 글자 다른 머리글자(12-25 v4 1225 요청 2)."""
    from zzaimy.app import webhwp_edit_ops as eo
    src = _doc()
    zin = zipfile.ZipFile(io.BytesIO(src))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zout:
        for it in zin.infolist():
            b = zin.read(it.filename)
            if it.filename == "Contents/section0.xml":
                b = re.sub(r"<hp:t>[^<]*</hp:t>", "<hp:t>영남이공대학교 YNC 는 AI 와 AX 로 대학을 바꾼다.</hp:t>", b.decode("utf-8"), count=1).encode("utf-8")
            zout.writestr(it, b)
    data = buf.getvalue()
    assert "VNC" in eo.caption_name_note(["VNC 대학혁신 비전 선포식"], data)
    assert "연암공업대학교" in eo.caption_name_note(["연암공업대학교 AI-Native 비전"], data)
    assert eo.caption_name_note(["영남이공대학교 AX 대학혁신 비전 선포식"], data) == ""
    assert eo.caption_name_note(["새 ESG 실천 선언"], data) == ""            # 처음 나온 머리글자는 오자로 보지 않는다


def test_widths_that_fold_more_cells_are_refused():
    """열 폭을 바꿔 세로로 접히는 칸이 늘면 바꾸지 않는다 — 19열 서식 표를 고르게 나눠 접힘 1→8칸(12-25 v4 1225 요청 3)."""
    vals = [["구분", "특성화 분야 집중 육성 계획", "비고", "값"], ["가", "핵심성과지표 달성 방안 정리", "나", "1"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": vals, "widths": [1, 6, 1, 1]})
    no = next(x["no"] for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("구분 | 특성화"))
    with pytest.raises(eo.EditError, match="접히는 칸"):
        eo.table_edit(d, {"table": no, "op": "widths", "widths": [6, 0.3, 1, 1]})
    d2, msg = eo.table_edit(d, {"table": no, "op": "widths", "widths": [1, 7, 1, 1]})
    assert "열 폭" in msg


def test_number_into_mid_table_unit_column_is_refused_and_number_cell_is_not_a_label():
    """가운데 머리줄의 「단위」 열에 숫자를 넣지 않는다(「-」→「- 23.7」), 숫자만 든 칸(「104」)은 라벨이 아니라 옛 값이다(12-25 v4 1225 요청 4)."""
    vals = [["사업 요약", "내용", "", ""], ["지표", "단위", "기준값", "목표값"], ["집중도", "-", "", ""], ["합계", "", "104", ""]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": vals})
    no = next(x["no"] for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("사업 요약"))
    with pytest.raises(eo.EditError, match="단위"):
        eo.table_edit(d, {"table": no, "op": "set_cells", "cells": [[3, 2, "23.7"]]})
    d2, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "cells": [[3, 3, "23.7"]]})
    assert "23.7" in eo.table_view(d2, {"table": no})
    d3, msg = eo.table_edit(d, {"table": no, "op": "set_cells", "cells": [[4, 3, "25"]]})
    assert "「104」→「25」" in msg


def test_rebuild_refuses_rows_longer_than_table():
    """열 수보다 긴 값 행은 끝을 잘라 한 칸씩 밀지 않고 돌려보낸다(12-25 v4 1225 요청 5: 자료 표가 학과명을 두 열로 나눠 10값 → 9열 서식)."""
    vals = [["계열명", "참여학과명", "정원"], ["공학", "기계과", "10명"], ["공학", "전기과", "20명"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": vals})
    no = next(x["no"] for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("계열명"))
    with pytest.raises(eo.EditError, match="3열인데"):
        eo.table_edit(d, {"table": no, "op": "rebuild", "head_rows": 1, "values": [["공학", "기계대학", "기계과", "10명"]]})
    d2, _ = eo.table_edit(d, {"table": no, "op": "rebuild", "head_rows": 1, "values": [["공학", "기계과", "10명", ""]]})
    assert "10명" in eo.table_view(d2, {"table": no})


def test_same_picture_inserted_twice_is_noted_with_first_place():
    """바이트가 같은 그림을 다시 넣으면 앞 그림 자리(그림 차례·절)를 알린다 — 선포식 사진을 두 절에 두 번 넣음(12-25 v4 1225 요청 7)."""
    from PIL import Image
    a, b = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (200, 100), (10, 20, 30)).save(a, "PNG")
    Image.new("RGB", (200, 100), (200, 20, 30)).save(b, "PNG")
    d1, _ = eo.picture(_doc(), a.getvalue(), {"width_mm": 60, "at": {"after_text": "변경 사유"}})
    d2, _ = eo.picture(d1, a.getvalue(), {"width_mm": 60, "at": {"after_text": "변경 사유"}})
    note = eo.dup_picture_note(d1, d2)
    assert "같은 그림" in note and re.search(r"그림 [12]\(", note) and note.count("그림 ") >= 1     # 같은 글 뒤에 넣어 새 그림이 앞에 선다
    d3, _ = eo.picture(d1, b.getvalue(), {"width_mm": 60, "at": {"after_text": "변경 사유"}})
    assert eo.dup_picture_note(d1, d3) == ""


def test_rewrite_restores_lost_picture_after_same_paragraph():
    """절을 다시 써 빠진 그림 문단을 옛 앞 문단 글 뒤에 되살린다 — 2.4 를 덧붙이며 2.2 의 도식 그림이 사라짐(12-25 v4 1225 요청 14)."""
    from PIL import Image
    from zzaimy.app import webhwp_write as ww
    png = io.BytesIO()
    Image.new("RGB", (200, 100), (10, 20, 30)).save(png, "PNG")
    field = "절:1. 변경 사유"
    d0, _ = ww.write_section(_doc(), field, ww.parse_body("이 절은 전환 구조를 설명하는 본문 문단이다.\n\n아래 도식은 전환 구조를 보여줌"), {})
    d1, _ = eo.picture(d0, png.getvalue(), {"width_mm": 60, "at": {"field": "1. 변경 사유", "where": "end"}})
    n1 = wa.pics_in_section(d1, field)
    assert n1 >= 1
    _, secs = ww._open(d1)
    sn = next(n for n, x in secs.items() if "<hp:pic" in x)
    x = secs[sn]
    top = [p for p in eo._paras(x) if p[2] == 0 and "<hp:pic" in x[p[0]:p[1]]]
    secs[sn] = x[:top[0][0]] + x[top[0][1]:]
    zin, _ = ww._open(d1)
    d2 = ww._pack(zin, secs)
    assert wa.pics_in_section(d2, field) == n1 - 1
    d3, k = wa.restore_lost_pics(d1, d2, field)
    assert k == 1 and wa.pics_in_section(d3, field) == n1
    assert eo.check_bytes(d3) == []


def test_sums_skip_non_additive_columns_and_long_names_ending_in_gye():
    """「학제」 열은 더하지 않고, 24자에서 잘린 이름이 「…계」 로 끝나도 소계로 보지 않는다(12-25 v4 1225 요청 16)."""
    vals = [["연도", "학과명", "학제", "인원"],
            ["1차년도", "스마트융합기계계열", "2", "138"],
            ["1차년도", "전기자동화과", "3", "140"],
            ["1차년도", "소계", "2", "278"],
            ["2차년도 특성화 분야 대상 학과", "기계자동차계열", "2", "218"],
            ["2차년도", "AI물류자동화과", "2", "50"],
            ["2차년도", "소계", "2", "268"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": vals})
    no = next(x["no"] for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("연도"))
    v = eo.table_view(d, {"table": no, "sums": True})
    assert "학제" not in v and "틀림" not in v and "맞음 2곳" in v


def test_diagram_arrow_continuation_lines_become_one_flow():
    """「A / → B / → C」 로 쓴 그림 도식은 첫 상자가 제목 띠가 아니라 한 흐름이다(12-25 v4 1225 요청 17)."""
    from zzaimy.app import diagram as dg
    sp = dg.chain_spec("```도식\n정원조정위원회\n→ 법인 이사회\n→ 전형시행계획\n→ 학칙 개정\n```")
    assert sp and dg.parse(sp)["title"] is None
    assert dg.parse(sp)["sections"][0]["rows"][0] == ["정원조정위원회", "법인 이사회", "전형시행계획", "학칙 개정"]
    sp2 = dg.chain_spec("정원 조정 절차\n정원조정위원회\n→ 법인 이사회")
    assert dg.parse(sp2)["title"]["head"] == "정원 조정 절차"
    assert dg.chain_spec("제목: 비전\n위계:\nA\n├ B") is None
    d, msg = eo.diagram_op(_doc(), {"spec": "정원조정위원회\n→ 법인 이사회\n→ 학칙 개정", "at": {"field": "1. 변경 사유"}})
    assert "흐름" in msg and "제목 띠" not in msg



def test_long_text_in_mark_column_is_flagged_as_shift():
    """●·○ 만 오는 일정 열에 문장이 들면 빈 칸이 빠져 밀린 것으로 알린다(12-25 v4 1225 요청 20). 바른 표는 알리지 않는다."""
    from zzaimy.app import webhwp_lint as wl
    head = ["세부프로그램명", "2026 하반기", "2027 1Q", "2027 2Q", "2027 3Q", "학과구조 개편 연계"]
    good = [head, ["MD 교육과정 개발", "●", "●", "", "", "12개 직무모듈형 MD 편성 및 공동개설"],
            ["수강지원 및 학습관리", "", "●", "●", "●", "학생 융합수강 확대 및 수강지원체계"]]
    bad = [head, ["MD 교육과정 개발", "●", "●", "12개 직무모듈형 MD 편성 및 공동개설", "", ""],
           ["수강지원 및 학습관리", "", "●", "●", "●", "학생 융합수강 확대 및 수강지원체계"]]
    for vals, want in ((good, False), (bad, True)):
        d, _ = eo.table_insert(_doc(), {"values": vals})
        sec = _sec(d)
        tbl = [t for t in re.findall(r"<hp:tbl\b.*?</hp:tbl>", sec, re.S) if "세부프로그램명" in t][0]
        got = [p for p in wl.table_problems(tbl, sec) if "기호만" in p]
        assert bool(got) is want, (want, got)


def test_scoped_replace_does_not_point_to_table_outside_scope():
    """범위를 준 바꾸기는 범위 밖 표 칸을 가리키지 않는다 — 앞 요약표 칸을 짚어 그 칸 고치기가 요청 범위 밖으로 막혔다(12-26 v4 1225 요청 31)."""
    rows = [["구분", "내용"], ["조직", "특성화사업추진위원회 운영"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    with pytest.raises(eo.EditError) as ei:
        eo.replace_text(d, {"find": "특성화사업추진위원회", "replace": "특성화 사업추진위원회", "scope": {"field": "2. 변경 내역"}})
    assert "칸 글에 있다" not in str(ei.value)
    d2, _ = eo.replace_text(d, {"find": "특성화사업추진위원회", "replace": "특성화 사업추진위원회", "scope": {"field": "1. 변경 사유"}})
    assert "특성화 사업추진위원회" in _sec(d2)


def test_rebuild_fits_rows_to_wide_head_columns_and_form_label_rows():
    """머리 칸이 여러 열을 합친 표는 머리 열 수대로 준 행을 머리 폭대로 펴고, 서식의 이름·내용 행은 서식 칸 모양대로 넣는다.
    길이가 어느 쪽에도 맞지 않으면 돌려보낸다(12-26 v4 1225 요청 32 핵심성과지표 표)."""
    rows = [["지표명", "", "", "단위", "값"], ["가", "", "", "명", "1"], ["설정 근거", "내용", "", "", ""]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    d, _ = eo.table_edit(d, {"table": {"head": "지표명"}, "op": "merge", "cells": [[1, 1, 1, 3], [3, 2, 3, 5]]})
    with pytest.raises(eo.EditError, match="머리 맨 아래 열은 3개"):
        eo.table_edit(d, {"table": {"head": "지표명"}, "op": "rebuild", "head_rows": 1, "values": [["나", "개", "2", "?"]]})
    d2, _ = eo.table_edit(d, {"table": {"head": "지표명"}, "op": "rebuild", "head_rows": 1,
                              "values": [["나", "개", "2"], ["설정 근거", "새 내용"]]})
    doc = eo._Doc(d2)
    t = [t for t in eo.list_tables(doc) if "지표명" in eo._shown(eo._table_xml(doc, t))][0]
    tb = eo._Table(eo._table_xml(doc, t))
    got = {r: [(c["c"], c["cs"], eo._shown(c["xml"]).strip()) for c in sorted(tb.cells, key=lambda x: x["c"]) if c["r"] == r] for r in (1, 2)}
    assert got[1] == [(0, 3, "나"), (3, 1, "개"), (4, 1, "2")]
    assert got[2] == [(0, 1, "설정 근거"), (1, 4, "새 내용")]
    _ok(d2)


def test_table_view_numbers_columns_when_cells_are_merged_across():
    """가로로 합친 칸이 있는 표 보기는 칸마다 열 번호를 붙인다(12-26 v4 1225 요청 33: 단위를 2열로 세어 값이 밀림)."""
    rows = [["지표명", "", "단위", "값"], ["가", "", "명", "1"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    d, _ = eo.table_edit(d, {"table": {"head": "지표명"}, "op": "merge", "cells": [[1, 1, 1, 2], [2, 1, 2, 2]]})
    doc = eo._Doc(d)
    no = [t for t in eo.list_tables(doc) if "지표명" in eo._shown(eo._table_xml(doc, t))][0]["no"]
    v = eo.table_view(d, {"table": no})
    assert "3열 단위" in v and "1열 가[합침 1×2]" in v


def test_verified_totals_accepts_group_subtotals_with_label_in_second_cell():
    """「② 영역 소계」 처럼 둘째 칸의 소계는 그 묶음 행 합과 맞으면 셈이 확인된 값이다(12-26 v4 1225 요청 41: 410 이 막힘)."""
    grid = {(0, 0): "영역", (0, 1): "과제", (0, 2): "예산"}
    vals = [["①", "가", "10"], ["", "나", "4"], ["", "① 영역 소계", "14"],
            ["②", "다", "300"], ["", "라", "110"], ["", "② 영역 소계", "410"], ["합계", "", "424"]]
    got = eo._verified_totals(grid, {"op": "rebuild"}, 2, 1, vals)
    assert {"14", "410", "424"} <= got
    vals[5][2] = "411"
    assert "411" not in eo._verified_totals(grid, {"op": "rebuild"}, 2, 1, vals)


def test_sums_report_handles_missing_subtotal_and_words_ending_in_gye():
    """값 없는 소계 행도 묶음 끝, 「설계」 처럼 낱말 끝 「계」 는 소계 아님(12-26 v4 1225 요청 43)."""
    rows = [["구분", "예산"], ["가", "10"], ["나", "4"], ["① 소계", "14"], ["다", "300"], ["② 소계", "확인 필요"],
            ["진로경로 설계", "56"], ["라", "30"], ["③ 소계", "86"], ["합계", "400"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    doc = eo._Doc(d)
    no = [t for t in eo.list_tables(doc) if "진로경로" in eo._shown(eo._table_xml(doc, t))][0]["no"]
    v = eo.table_view(d, {"table": no, "sums": True})
    assert "모두 맞음" in v and "맞음 3곳" in v, v


def test_same_numbered_item_rename_stays_in_its_cell():
    """요약표처럼 머리줄 없는 표에서 「② 이름」 을 「② 다른 이름」 으로 고치면 그 칸에 — 옆 단위 칸 「%」 으로 옮기지 않는다
    (12-26 v4 1226 요청 35)."""
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"},
                                      "values": [["성과관리계획", "① 특성화분야 집중도", "%", "23.7"],
                                                 ["성과관리계획", "② 마이크로디그리 교육운영 지수", "%", "8.1"]]})
    tb = int(re.search(r"표(\d+)", msg).group(1))
    d, msg = eo.table_edit(_ok(d), {"table": tb, "op": "set_cells", "cells": [[2, 2, "② 특성화학과 중도탈락률"]], "overwrite": True})
    view = eo.table_view(_ok(d), {"table": tb})
    assert "② 특성화학과 중도탈락률 | % | 8.1" in view.replace("  ", " "), view
    assert "라벨이라" not in msg


def test_form_map_named_chapter_does_not_fall_back_to_table_text(monkeypatch):
    """「Ⅳ. 재정집행 계획」 을 짚었는데 「Ⅳ」 글이 든 다른 장 표를 그 자리 표로 보였다 — 장·절 이름에 맞으면 표 안 글로 찾지 않고,
    그 아래 표가 없으면 없다고 답한다(12-27 v4 1226 요청 38)."""
    from zzaimy.app import webhwp_blocks as wb
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"},
                                      "values": [["장", "내용"], ["Ⅳ. 재정집행 계획", "다른 장 표 안 글"]]})
    tb = re.search(r"표(\d+)", msg).group(1)
    monkeypatch.setattr(wb, "field_paths", lambda data: {"절:1. 변경 사유": ["Ⅰ. 개요"], "절:9. 빈 절": ["Ⅳ. 재정집행 계획"]})
    out = eo.form_map(_ok(d), {"under": "Ⅳ. 재정집행 계획"})
    assert f"표{tb}" not in out and "표가 없다" in out, out
    assert f"표{tb}" in eo.form_map(_ok(d), {"under": "Ⅰ. 개요"})


def test_rebuild_full_width_total_row_keeps_values_in_their_columns():
    """서식 합계 행(「합 계」 가 3열을 합침)에 열 수대로 「합 계 | 합 계 | 합 계 | 1 | 1 | 2 | 」 를 주면 값이 제 열에 —
    빈 칸을 뺀 값을 칸 차례로 넣어 되풀이 이름이 뒤 칸을 차지하고 값이 두 칸씩 밀렸다(12-27 v4 1226 요청 40 표183)."""
    rows = [["영역", "과제", "프로그램", "1년", "2년", "합계", "비고"], ["가", "나", "다", "1", "1", "2", ""],
            ["합 계", "", "", "1", "1", "2", ""]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    d, _ = eo.table_edit(d, {"table": {"head": "프로그램"}, "op": "merge", "cells": [[3, 1, 3, 3]]})
    d2, _ = eo.table_edit(d, {"table": {"head": "프로그램"}, "op": "rebuild", "head_rows": 1, "merge_cols": [],
                              "values": [["가", "나", "다", "3", "4", "7", ""], ["합 계", "합 계", "합 계", "3", "4", "7", ""]]})
    doc = eo._Doc(d2)
    t = [t for t in eo.list_tables(doc) if "프로그램" in eo._shown(eo._table_xml(doc, t))][0]
    tb = eo._Table(eo._table_xml(doc, t))
    last = [(c["c"], c["cs"], eo._shown(c["xml"]).strip()) for c in sorted(tb.cells, key=lambda x: x["c"]) if c["r"] == 2]
    assert last == [(0, 3, "합 계"), (3, 1, "3"), (4, 1, "4"), (5, 1, "7"), (6, 1, "")], last
    _ok(d2)


def test_sums_total_includes_group_without_subtotal_after_last_subtotal():
    """마지막 소계 뒤 소계 없는 묶음(「④ 사업관리」)도 합계에 든다 — 소계 합만 견줘 맞는 표를 「틀림」 으로 알렸다(12-27 v4 1226 요청 41)."""
    rows = [["영역", "비목", "예산"], ["①", "가", "10"], ["①", "나", "4"], ["① 소계", "", "14"],
            ["②", "다", "20"], ["②", "라", "6"], ["② 소계", "", "26"], ["④", "인건비", "30"], ["④", "간접비", "10"], ["합계", "", "80"]]
    d, msg = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    doc = eo._Doc(d)
    t = [t for t in eo.list_tables(doc) if "비목" in eo._shown(eo._table_xml(doc, t))][0]
    rep = eo.sums_report(eo._Table(eo._table_xml(doc, t)), t["no"])
    assert "모두 맞음" in rep, rep


def test_merge_many_skips_ranges_already_one_cell():
    """여러 범위 합치기에 이미 한 칸인 범위가 섞여도 나머지는 합친다(12-27 v4 1226 요청 42)."""
    rows = [["영역", "가", "나", "값"], ["소계", "", "", "1"], ["합계", "", "", "1"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    d, _ = eo.table_edit(d, {"table": {"head": "영역"}, "op": "merge", "cells": [[3, 1, 3, 3]]})
    d2, msg = eo.table_edit(d, {"table": {"head": "영역"}, "op": "merge", "cells": [[2, 1, 2, 3], [3, 1, 3, 3]]})
    assert "범위 1곳을 합쳤다" in msg and "이미 한 칸" in msg
    with pytest.raises(eo.EditError, match="모두 이미 한 칸"):
        eo.table_edit(d2, {"table": {"head": "영역"}, "op": "merge", "cells": [[3, 1, 3, 3]]})


def test_rebuild_merges_next_name_column_under_form_group(tmp_path, monkeypatch):
    """양식 묶음 열(구분) 바로 오른쪽의 이름 열(개설학과명)에 같은 글이 이어지면 그 열도 묶음 안에서 세로로 합친다(12-27 v4 요청 6).
    값이 줄마다 다른 열(교과목)·숫자 열(학점)은 합치지 않는다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 61, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "학과 묶음 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["구분", "학과", "교과목", "학점"], ["", "", "", ""], ["", "", "", ""], ["", "", "", ""]]})
    no = re.search(r"표(\d+)", out).group(1)
    et.run("hwp_table_edit", {"table": no, "op": "merge", "cells": [[2, 1, 4, 1]]})
    vals = [["기초 공통", "기계과", "CAD", "3"], ["기초 공통", "기계과", "공작법", "3"], ["기초 공통", "기계과", "도면", "3"],
            ["기초 공통", "전기과", "회로", "3"], ["기초 공통", "전기과", "전기기기", "3"], ["기초 공통", "전기과", "제어", "3"]]
    et.run("hwp_table_edit", {"table": no, "op": "rebuild", "head_rows": 1, "values": vals})
    view = et.run("hwp_table_view", {"table": no})
    assert "기계과[합침 3×1]" in view and "전기과[합침 3×1]" in view, view
    assert "3[합침" not in view and "CAD[합침" not in view


def test_same_picture_in_same_section_is_detected_and_cover_picture_kept():
    """같은 그림을 같은 절에 다시 넣으면 same_section_dups 가 앞 그림을 짚고(넣기를 막는 근거), 작업본을 만들 때부터 있던 그림(표지)은 차례만으로 빼지 않는다
    (12-27 v4 1227 요청 7: 4-4 사진을 다시 넣고 겹친 것을 빼다 「그림 1」 로 표지 그림을 뺐다). 설명 글로 주면 뺀다."""
    from PIL import Image
    a, b = io.BytesIO(), io.BytesIO()
    Image.new("RGB", (200, 100), (10, 20, 30)).save(a, "PNG")
    Image.new("RGB", (200, 100), (200, 20, 30)).save(b, "PNG")
    d0, _ = eo.picture(_doc(), b.getvalue(), {"width_mm": 40, "at": {"after_text": "신청 일자"}, "captions": ["대학 상징"]})
    d1, _ = eo.picture(d0, a.getvalue(), {"width_mm": 60, "at": {"field": "1. 변경 사유", "where": "end"}})
    d2, _ = eo.picture(d1, a.getvalue(), {"width_mm": 60, "at": {"field": "1. 변경 사유", "where": "end"}})
    assert eo.same_section_dups(d1, d2) and "변경 사유" in eo.same_section_dups(d1, d2)[0]
    assert eo.same_section_dups(d0, d1) == []                      # 처음 넣는 그림
    keep = eo.pic_hashes(d0)                                         # 작업본을 만들 때의 그림(표지 그림)
    with pytest.raises(eo.EditError, match="만들 때부터 있던"):
        eo.picture_remove(d1, {"which": "그림 1", "_keep_pics": keep})
    d3, _ = eo.picture_remove(d1, {"which": "그림 2", "_keep_pics": keep})   # 나중에 넣은 그림은 차례로 뺀다
    assert _sec(d3).count("<hp:pic ") == 1
    d4, _ = eo.picture_remove(d1, {"which": "대학 상징", "_keep_pics": keep})  # 설명 글로 짚으면 뺀다
    assert _sec(d4).count("<hp:pic ") == 1


def test_picture_remove_takes_its_caption_line_with_it():
    """표 밖 그림을 빼면 그림만 든 문단과 바로 아래 설명 줄도 함께 뺀다 — 설명이 홀로 남았다(12-27 v4 1227 요청 7). 설명 글로도 짚는다."""
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (200, 100), (10, 20, 30)).save(b, "PNG")
    d1, _ = eo.picture(_doc(), b.getvalue(), {"width_mm": 60, "at": {"field": "1. 변경 사유", "where": "end"}, "captions": ["혁신 선포식 행사"]})
    assert "혁신 선포식 행사" in _sec(d1)
    d2, msg = eo.picture_remove(d1, {"which": "혁신 선포식"})
    _ok(d2)
    assert "<hp:pic " not in _sec(d2) and "혁신 선포식 행사" not in _sec(d2) and "설명 줄" in msg


def test_replace_refuses_appending_gloss_in_many_places():
    # 「재정사업」→「재정사업(23개 230억 원 확보, …)」 가 7곳에 들어가 소제목·문장마다 같은 덧말이 되풀이됐다(12-27 v4 1227 요청 10)
    d, _ = eo.table_insert(_doc(), {"values": [["구분", "내용"], ["가", "주요 재정사업 확보"], ["나", "기존 재정사업 현황은 아래와 같음"]], "at": {"after_text": "변경 사유"}})
    with pytest.raises(eo.EditError, match="덧붙이는"):
        eo.replace_text(d, {"find": "재정사업", "replace": "재정사업(23개 확보)"})
    d2, msg = eo.replace_text(d, {"find": "재정사업 현황", "replace": "재정사업(23개 확보) 현황"})
    assert "1곳" in msg


def test_rebuild_merges_total_rows_across_blank_cells(tmp_path, monkeypatch):
    """rebuild 에서 첫 칸 「… 소계」「합계」 + 뒤 빈 칸은 첫 값 칸 앞까지 가로로 합친다 — 모델이 다시 짠 뒤 행 번호를 어긋나게 짚어
    소계 행이 칸마다 흩어진 채 남았다(12-28 v4 1229 요청 40·41). 세로 묶음 안의 행은 건드리지 않는다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 59, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "소계 합치기 시험"})
    out = et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "head": True,
                                      "values": [["영역", "과제", "예산"], ["", "", ""]]})
    no = re.search(r"표(\d+)", out).group(1)
    vals = [["① 구조개편", "1. 체계", "14"], ["① 구조개편", "2. 지원", "8"], ["① 영역 소계", "", "22"], ["합계", "", "22"]]
    et.run("hwp_table_edit", {"table": no, "op": "rebuild", "head_rows": 1, "values": vals, "merge_cols": [1]})
    view = et.run("hwp_table_view", {"table": no})
    assert "① 구조개편[합침 2×1]" in view, view
    assert "① 영역 소계[합침 1×2]" in view and "합계[합침 1×2]" in view, view


def test_sums_report_skips_rate_columns_and_accepts_mean_total():
    """진학·취업률 열의 합계 칸은 「평균 61.62%」 — 본문 합 369.71 과 대 틀림으로 알리지 않는다(12-30 v4 1232 요청 6)."""
    rows = [["참여학과명", "졸업자 수(A)", "진학·취업률(%)", "점수"], ["가", "229", "59.83", "10"], ["나", "91", "71.43", "20"],
            ["다", "83", "40.96", "40"], ["합계", "403", "57.41", "23.33"]]
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    doc = eo._Doc(d)
    t = [t for t in eo.list_tables(doc) if "진학" in eo._shown(eo._table_xml(doc, t))][0]
    rep = eo.sums_report(eo._Table(eo._table_xml(doc, t)), t["no"])
    assert "진학" not in rep and "틀린" not in rep, rep
    rows[-1][1] = "500"
    d, _ = eo.table_insert(_doc(), {"at": {"field": "1. 변경 사유"}, "values": rows})
    doc = eo._Doc(d)
    t = [t for t in eo.list_tables(doc) if "진학" in eo._shown(eo._table_xml(doc, t))][0]
    assert "틀린 곳" in eo.sums_report(eo._Table(eo._table_xml(doc, t)), t["no"])


def test_scattered_cells_over_limit_puts_first_part(tmp_path, monkeypatch):
    """한도 넘는 cells 를 통째로 물리지 않는다 — 앞 몫은 넣고 남은 칸의 시작 자리를 알린다(12-30 v4 1232 요청 6)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 55, "kim", "기획처", {"id": 1, "name": "시험 사업"}, lambda: [])
    et = eo.EditTools(hw)
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "한도 시험"})
    no = re.search(r"표(\d+)", et.run("hwp_table_insert", {"at": {"field": "1. 변경 사유", "where": "end"}, "rows": 4, "cols": 2})).group(1)
    monkeypatch.setattr(eo, "SCATTER_MAX", 3)
    out = et.run("hwp_table_edit", {"table": no, "op": "set_cells",
                                    "cells": [[1, 1, "가"], [1, 2, "나"], [2, 1, "다"], [3, 1, "라"], [4, 1, "마"]]})
    assert "3개를 넣었다" in out and "뒤 2칸(3행 1열부터)" in out, out
    view = et.run("hwp_table_view", {"table": no})
    assert "다" in view and "라" not in view


def test_replace_trims_seam_overlap_with_following_text():
    """find 「…압도」·replace 「…압도적」 인데 문서 뒤 글이 「적임」 이면 「압도적적임」 이 되지 않게 겹친 끝을 뺀다(12-30 v4 1232 요청 8)."""
    d, _ = eo.replace_text(_doc(), {"find": "변경", "replace": "수요가 압도적임"})
    d, msg = eo.replace_text(d, {"find": "수요가 압도", "replace": "수요(+46,600명)가 압도적"})
    _ok(d)
    assert "압도적임" in _sec(d) and "압도적적임" not in _sec(d) and "겹쳐 빼고" in msg, msg


def test_tidy_drops_calc_paren_with_tbd_result():
    from zzaimy.app import webhwp_agent as wa
    assert wa.tidy_lines("약 73%(127,000÷173,600×100≈[확인 필요])를 차지") == "약 73%를 차지"
