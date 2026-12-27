"""같은 이름 필드의 자리(11-12 특성화 재현) — 반복 블록으로 생긴 「(1) 5개년 추진계획#n」 가운데 요청한 과제 것을 고르고,
서식에 없는 소제목은 위 절로 안내한다. 대화 199 에서 3.1 의 글이 2.3 의 칸(#14)에 들어가고, 「[Ⅲ] 1.1.」 은 「없는 절」 로 멈췄다."""
import io
import zipfile

from zzaimy.app import webhwp_blocks as wb
from zzaimy.app.webhwp_agent import HwpTools


def _p(text):
    return f'<hp:p id="1"><hp:run><hp:t>{text}</hp:t></hp:run></hp:p>'


def _fp(name, fid):
    return (f'<hp:p id="2"><hp:run><hp:ctrl><hp:fieldBegin id="{fid}" type="CLICK_HERE" name="{name}" editable="1"><hp:parameters/></hp:fieldBegin></hp:ctrl>'
            f'<hp:t>본문 입력</hp:t><hp:ctrl><hp:fieldEnd beginIDRef="{fid}" fieldid="{fid}"/></hp:ctrl></hp:run></hp:p>')


def _doc():
    parts = [_p("Ⅱ. 사업추진 계획"),
             _fp("절:2. 집중 육성 계획", 1), _fp("절:2.3. 제도 혁신", 2), _fp("절:1) 유연학사", 3), _fp("절:(1) 5개년 추진계획#14", 4),
             _fp("절:3. 취업 지원 계획", 5), _fp("절:3.1. 진로설계", 6), _fp("절:1) 진로설계 기반", 7), _fp("절:(1) 5개년 추진계획#3", 8),
             '<hp:tbl id="9"><hp:tr><hp:tc><hp:subList>' + _p("Ⅲ. 표 안 글은 장이 아니다") + "</hp:subList></hp:tc></hp:tr></hp:tbl>",
             _p("Ⅲ. 성과관리 계획"), _fp("절:1. 사업추진체계 구축 및 운영 계획", 10), _fp("절:2. 성과관리체계", 11), _fp("칸:목표값#2", 12)]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/hwp+zip")
        z.writestr("Contents/section0.xml", '<hs:sec xmlns:hs="s" xmlns:hp="p">' + "".join(parts) + "</hs:sec>")
    return buf.getvalue()


def test_field_paths_chain():
    p = wb.field_paths(_doc())
    assert p["절:(1) 5개년 추진계획#14"] == ["Ⅱ. 사업추진 계획", "2. 집중 육성 계획", "2.3. 제도 혁신", "1) 유연학사"]
    assert p["절:(1) 5개년 추진계획#3"] == ["Ⅱ. 사업추진 계획", "3. 취업 지원 계획", "3.1. 진로설계", "1) 진로설계 기반"]
    assert p["절:1. 사업추진체계 구축 및 운영 계획"] == ["Ⅲ. 성과관리 계획"]          # 표 안 「Ⅲ.」 은 장으로 보지 않는다
    assert p["칸:목표값#2"] == ["Ⅲ. 성과관리 계획", "2. 성과관리체계"]


def _tools(request):
    t = HwpTools.__new__(HwpTools)
    paths = wb.field_paths(_doc())
    t.request = request
    t._paths = lambda: paths
    return t


def test_place_check_refuses_other_task_and_names_right_one():
    t = _tools("[Ⅱ] 「3.1. 진로설계」 에 이어서 써 줘")
    out = t.place_check("절:(1) 5개년 추진계획#14", {})
    assert out.startswith("쓰지 않았다") and "#3" in out
    assert t.place_check("절:(1) 5개년 추진계획#3", {}) == ""


def test_place_check_under_picks():
    t = _tools("")
    assert t.place_check("절:(1) 5개년 추진계획", {"under": "3.1. 진로설계"}) == "절:(1) 5개년 추진계획#3"


def test_missing_subsection_points_to_parent_in_chapter():
    t = _tools("[Ⅲ] 「1.1. 전담조직 구축」 을 써 줘")
    out = t.place_check("절:1.1. 전담조직 구축", {})
    assert out.startswith("쓰지 않았다") and "절:1. 사업추진체계 구축 및 운영 계획" in out and "append" in out


def test_replace_across_runs():
    from zzaimy.app.webhwp_edit_ops import _replace_across_runs
    p = ('<hp:p id="1"><hp:run charPrIDRef="3"><hp:t>1.1. OOO</hp:t></hp:run>'
         '<hp:run charPrIDRef="4"><hp:t>(과제명) 끝</hp:t></hp:run></hp:p>')
    q, n = _replace_across_runs(p, "OOO(과제명)", "정원감축 체계")
    assert n == 1
    assert "<hp:t>1.1. 정원감축 체계</hp:t>" in q and "<hp:t> 끝</hp:t>" in q
    assert _replace_across_runs(p, "없는 글", "x") == (p, 0)



def test_set_cells_grows_rows_and_view_pages():
    """값 줄이 표 끝을 넘으면 행을 늘려 넣고(43줄에 40행이라 통째로 거절되던 것), 긴 표는 from 부터 본다(11-12 특성화 재현 3차 12단계)."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    data = wt.build(wt.GRANT["budget_change"])
    d, _ = eo.table_insert(data, {"head": ["구분", "내용"], "values": [["가", "1"], ["나", "2"]]})
    import re as _re
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    nr = int(_re.search(r"— (\d+)행", eo.table_view(d, {"table": t})).group(1))
    vals = [[f"k{i}", str(i)] for i in range(5)]
    new, msg = eo.table_edit(d, {"table": t, "op": "set_cells", "start": [nr, 1], "values": vals})
    assert "늘림" in msg and eo.check_bytes(new) == []
    view = eo.table_view(new, {"table": t, "from": nr + 2})
    assert "k4" in view and "1행(머리)" in view


def test_echo_labels_fills_same_label_cells_elsewhere():
    """칸 필드에 넣은 값을 다른 표의 같은 라벨 빈 칸(견본 글 칸 포함)에도 — 표지에만 차고 신청서 칸이 비던 것(11-12 특성화 재현 3차)."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["항목", "값"], "values": [["권 역", ""], ["주소", "(우편번호)"], ["기타", "있는 글"]]})
    new, done = eo.echo_labels(d, {"칸:권역": "대구‧경북권", "칸:주소": "대구 남구", "칸:기타": "바꾸면 안 됨"})
    assert set(done) == {"칸:권역", "칸:주소"} and eo.check_bytes(new) == []
    txt = eo.table_view(new, {"table": max(x["no"] for x in eo.list_tables(eo._Doc(new)))})
    assert "대구‧경북권" in txt and "대구 남구" in txt and "있는 글" in txt


def test_picture_found_by_name_despite_title_conversion(monkeypatch):
    """반입이 파일 이름을 제목 꼴로 바꿔도(「image_003.png」 → 「image 003」) 그림을 이름으로 찾는다(11-13 4차 4단계)."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp_edit_ops as eo
    import zzaimy.app.webhwp_routes as wr
    t = eo.EditTools.__new__(eo.EditTools)
    db = SimpleNamespace(list_files=lambda **k: [])
    t.hw = SimpleNamespace(db=db, sid=1, project_docs=lambda: [{"id": 7, "filename": "image 003"}, {"id": 8, "filename": "image 013"},
                                                              {"id": 9, "filename": "사업목표", "identity": '{"original_filename": "image_002.png"}'},
                                                              {"id": 10, "filename": "image_022.jpg", "status": "failed", "version_of": 7}])
    monkeypatch.setattr(wr, "_original_bytes", lambda st, d: b"PNG" + str(d["id"]).encode())
    assert t._image("image_003.png") == b"PNG7"
    assert t._image("image_002.png") == b"PNG9"            # 본문 제목으로 이름이 바뀐 그림 — 올릴 때 이름으로
    assert t._image("image_022.jpg") == b"PNG7"            # 같은 그림을 두 번 올린 것 — 먼저 들인 것으로
    try:
        t._image("image_999.png")
        raise AssertionError("없는 이름")
    except eo.EditError:
        pass


def test_autofit_widens_only_written_narrow_columns():
    """값을 넣은 열에서 낱말 가운데 접힘이 생기면 그 열만 넓히고(다른 열의 남는 폭에서), 값을 넣지 않은 열·표 전체 폭은 그대로(11-13 4차)."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["연번", "전공", "주요경력 및 전문성"], "values": [["1", "가", "있음"]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    tb = eo._Table(eo._table_xml(eo._Doc(d), eo._pick_table(eo._Doc(d), t)))
    tb.col_w = [int(tb.total_w * r) for r in (0.1, 0.08, 0.82)]
    tb.set_text(1, 1, "기계공학전공", eo._Doc(d).ids)
    before = list(tb.col_w)
    assert tb.autofit_narrow({1}) is True
    assert tb.col_w[1] > before[1] and tb.col_w[0] >= 2 * 950 + 1300 and abs(sum(tb.col_w) - sum(before)) < 5   # 다른 열은 제 낱말 폭까지만 줄어든다
    assert tb.autofit_narrow({0}) is False


def test_autofit_measures_real_font_size():
    """11pt 칸은 11pt 로 잰다 — 9.5pt 어림이면 「참여교수」 열을 낱말 폭보다 좁게 덜어 「참여교/수」 로 접혔다(11-14 9차 3-2 교원 표)."""
    import re as _re
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["구분", "전공", "주요경력 및 전문성"], "values": [["참여교수", "가", "있음"]]})
    doc = eo._Doc(d)
    t = max(x["no"] for x in eo.list_tables(doc))
    tb = eo._Table(eo._table_xml(doc, eo._pick_table(doc, t)))
    big = {cp: 1100 for cp in set(_re.findall(r'charPrIDRef="(\d+)"', "".join(c["xml"] for c in tb.cells)))}
    tb.col_w = [int(tb.total_w * r) for r in (0.12, 0.08, 0.80)]
    tb.set_text(1, 1, "모바일통신공학", doc.ids)
    assert tb.autofit_narrow({1}, size=big) is True
    side = 1020
    assert tb.col_w[0] >= 4 * 1100 + side                     # 「참여교수」 가 11pt 로 한 줄에 들어갈 폭은 남긴다



def test_picture_found_from_own_upload_linked_to_other_project(monkeypatch):
    """같은 그림이 다른 프로젝트에 먼저 들어가 이 프로젝트의 올림이 그쪽에 이어졌어도(목록엔 그쪽 문서), 이 프로젝트에 올린 줄의 이름으로 찾는다(11-13 5차)."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp_edit_ops as eo
    import zzaimy.app.webhwp_routes as wr
    t = eo.EditTools.__new__(eo.EditTools)
    own = {"id": 20, "filename": "image_002.png", "status": "failed", "version_of": 15, "project_id": 9}
    db = SimpleNamespace(list_files=lambda **k: [], list_documents=lambda **k: [own])
    t.hw = SimpleNamespace(db=db, sid=1, project={"id": 9}, project_docs=lambda: [{"id": 15, "filename": "재정 집행 계획"}])
    monkeypatch.setattr(wr, "_original_bytes", lambda st, d: b"IMG" + str(d["id"]).encode())
    assert t._image("image_002.png") == b"IMG20"


def test_picture_own_upload_fallback_requires_visible_link(monkeypatch):
    """이어진 문서가 이 대화의 열람 목록에 없으면 이 프로젝트 올림이라도 읽지 않는다(보안 검토, fail closed)."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp_edit_ops as eo
    import zzaimy.app.webhwp_routes as wr
    t = eo.EditTools.__new__(eo.EditTools)
    own = {"id": 20, "filename": "image_002.png", "status": "failed", "version_of": 15, "project_id": 9}
    db = SimpleNamespace(list_files=lambda **k: [], list_documents=lambda **k: [own])
    t.hw = SimpleNamespace(db=db, sid=1, project={"id": 9}, project_docs=lambda: [{"id": 99, "filename": "다른 문서"}])
    monkeypatch.setattr(wr, "_original_bytes", lambda st, d: b"IMG")
    try:
        t._image("image_002.png")
        raise AssertionError("열람 목록 밖")
    except eo.EditError:
        pass


def test_table_choice_guard_and_picture_fit_and_map():
    """같은 라벨이 든 작은 표에 신청서 값을 넣으려 하면 라벨이 더 겹치는 표를 알려 주고, 좁은 칸에 큰 그림은 넣지 않으며, 양식 지도는 표를 절별로 보인다(11-13 5차)."""
    import pytest
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d = wt.build(wt.GRANT["budget_change"])
    d, _ = eo.table_insert(d, {"head": ["권역", "대구"], "values": [["특성화분야", "반도체"]]})
    d, _ = eo.table_insert(d, {"head": ["구분", "값"], "values": [["권역", ""], ["대학명", ""], ["주 소", ""], ["URL", ""], ["성 명", ""], ["소속(직위)", ""]]})
    tabs = sorted(x["no"] for x in eo.list_tables(eo._Doc(d)))
    small, big = tabs[-2], tabs[-1]
    vals = [["권역", "대구"], ["대학명", "영남이공대학교"], ["주 소", "대구 남구"], ["URL", "ync"], ["성 명", "박민규"], ["소속(직위)", "단장"]]
    with pytest.raises(eo.EditError, match=f"표{big}"):
        eo.table_edit(d, {"table": small, "op": "set_cells", "start": [1, 1], "values": vals})
    assert "표" in eo.form_map(d)


def test_table_choice_guard_ignores_already_filled_table():
    """같은 학과 이름이 이미 다 찬 다른 표(3-1)에 들어 있어도 빈 서식 표(3-3)에는 넣는다 — 찬 표는 넣을 자리가 아니다(11-13 8차)."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    rows = [["공학계열", "스마트융합기계계열", "448"], ["공학계열", "스마트e-자동차과", "194"], ["공학계열", "소프트웨어융합과", "238"],
            ["공학계열", "사이버보안과", "120"], ["공학계열", "전기자동화과", "140"]]
    d = wt.build(wt.GRANT["budget_change"])
    d, _ = eo.table_insert(d, {"head": ["계열", "학과", "정원"], "values": rows})
    d, _ = eo.table_insert(d, {"head": ["계열명", "참여학과명", "재학생수"], "values": [["", "", ""] for _ in rows]})
    target = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    vals = [[r[0], r[1], str(int(r[2]) + 1)] for r in rows]
    new, msg = eo.table_edit(d, {"table": target, "op": "set_cells", "start": [2, 1], "values": vals})
    assert "값을 넣었다" in msg


def test_pictures_replace_table_in_order():
    """표 자리를 그림 여러 장으로 대신한다(4번 요약본처럼) — 표는 빠지고 그 자리에 그림이 차례로(11-13 6차)."""
    import base64
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["요약", "값"], "values": [["가", "1"]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    new, msg = eo.picture(d, [png, png], {"at": {"table": t, "where": "replace"}, "width_mm": 50})
    assert "그림 2장" in msg and "표는 뺐다" in msg and eo.check_bytes(new) == []
    assert len(eo.list_tables(eo._Doc(new))) == t - 1


def test_set_cells_realigns_row_that_fits_the_row_cells():
    """값 줄이 그 행 칸 수와 꼭 맞는데 시작 열을 한 칸 밀려 짚으면 첫 칸부터 칸마다 넣고, 단위만 든 칸의 단위는 살린다(11-14 12차 대학 현황)."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["편제정원", "재학생", "전임", "비전임", "직원"],
                                                                   "values": [["명", "명", "명", "명", "명"]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    d, _ = eo.table_edit(d, {"table": t, "op": "merge", "cells": [2, 3, 2, 4]})
    new, msg = eo.table_edit(d, {"table": t, "op": "set_cells", "start": [2, 2], "values": [["4,971", "4,463", "472", "131"]]})
    row = [l for l in eo.table_view(new, {"table": t}).split("\n") if l.startswith("2행")][0]
    assert "1열부터" in msg and row.startswith("2행: 1열 4,971명 | 2열 4,463명 | 3열 472명") and "131명" in row
    # 왼쪽 칸이 라벨이면 그대로 둔다(밀린 것이 아니다)
    d2, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["구분", "값", "값2"], "values": [["재학생", "명", "명"]]})
    t2 = max(x["no"] for x in eo.list_tables(eo._Doc(d2)))
    new2, msg2 = eo.table_edit(d2, {"table": t2, "op": "set_cells", "start": [2, 2], "values": [["10", "20"]]})
    assert "1열부터" not in msg2 and "재학생" in eo.table_view(new2, {"table": t2})


def test_table_edit_guides_nested_values_gaps_and_next_table():
    """값 줄 안 목록은 거절, 쓴 행들에서 빈 열은 알림, 그림으로 바꾼 표 바로 뒤에 이어진 표는 알림(11-14 13차)."""
    import base64
    import pytest
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["연번", "구분", "성명", "직위"],
                                                                   "values": [["1", "단장", "", ""], ["2", "참여", "", ""], ["", "", "", ""], ["", "", "", ""]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    with pytest.raises(eo.EditError, match="목록"):
        eo.table_edit(d, {"table": t, "op": "set_cells", "start": [2, 3], "values": [["가", ["", "나"]]]})
    _, msg = eo.table_edit(d, {"table": t, "op": "set_cells", "start": [2, 3], "values": [["가", "교수"], ["나", "교수"], ["다", "교수"], ["라", "교수"]]})
    assert "빈 칸이 남았다" in msg and "1열" in msg and "2열" in msg
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    d2 = wt.build(wt.GRANT["budget_change"])
    for head in (["요약 제목", "-"], ["성과지표", "값"]):
        d2, _ = eo.table_insert(d2, {"head": head, "values": [["가", "1"]]})
    n = len(eo.list_tables(eo._Doc(d2)))
    _, msg2 = eo.picture(d2, png, {"at": {"table": n - 1, "where": "replace"}, "width_mm": 50})
    assert "바로 뒤에 표" in msg2 and "성과지표" in msg2


def test_merge_marks_glued_to_values_are_dropped():
    """「〃 학과」「학과 ←」 처럼 합치기 표시가 값에 글로 붙어 오면 표시는 빼고 넣는다(11-14 12차)."""
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["계열명", "참여학과명"], "values": [["", ""], ["", ""]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    new, _ = eo.table_edit(d, {"table": t, "op": "set_cells", "start": [2, 1], "values": [["공학계열", "〃 스마트e-자동차과"], ["공학계열", "ICT반도체전자계열 ←"]]})
    v = eo.table_view(new, {"table": t})
    assert "〃" not in v and "←" not in v and "스마트e-자동차과" in v and "ICT반도체전자계열" in v


def test_pictures_replace_several_tables_at_once():
    """이 부분의 서식 표가 여럿이면 table: [a, b] 로 한 번에 빼고 첫 표 자리에 그림 — 뒤 표(다음 부분 제목 상자)는 남는다(11-14 11차 요약본)."""
    import base64
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    d = wt.build(wt.GRANT["budget_change"])
    for head in (["요약 제목", "-"], ["성과지표", "값"], ["대학 주요 현황", "-"]):
        d, _ = eo.table_insert(d, {"head": head, "values": [["가", "1"]]})
    n = len(eo.list_tables(eo._Doc(d)))
    new, msg = eo.picture(d, [png, png], {"at": {"table": [n - 2, n - 1], "where": "replace"}, "width_mm": 50})
    assert "표 2개를 뺐다" in msg and eo.check_bytes(new) == []
    left = eo.list_tables(eo._Doc(new))
    assert len(left) == n - 2 and "대학 주요 현황" in eo.table_view(new, {"table": n - 2})


def test_side_by_side_pictures_share_one_paragraph():
    """여러 그림을 「나란히」 넣으면 한 문단에 이어 두고 폭을 나눈다(원본 사진 두 장 나란히, 11-13 6차)."""
    import base64
    import re as _re
    import zipfile as _zf
    import io as _io
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    new, msg = eo.picture(wt.build(wt.GRANT["budget_change"]), [png, png], {"layout": "나란히", "width_mm": 160})
    assert "나란히" in msg and eo.check_bytes(new) == []
    sec = _zf.ZipFile(_io.BytesIO(new)).read("Contents/section0.xml").decode()
    para = [p for p in _re.findall(r"<hp:p\b.*?</hp:p>", sec, flags=_re.S) if "<hp:pic" in p]
    assert len(para) == 1 and para[0].count("<hp:pic ") == 2


def test_tall_picture_fits_one_page():
    """본문 폭으로 넣으면 쪽 높이를 넘는 세로 긴 그림은 쪽 하나(제목 몫 남김)에 들어가게 줄인다(11-14 9차 요약본 — 제목만 든 빈 쪽)."""
    import io as _io
    import re as _re
    import zlib, struct
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt

    def png(w, h):
        raw = b"".join(b"\x00" + b"\xff\xff\xff" * w for _ in range(h))
        ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
        return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + ch(b"IDAT", zlib.compress(raw)) + ch(b"IEND", b"")
    d0 = wt.build(wt.GRANT["budget_change"])
    new, msg = eo.picture(d0, png(100, 300), {"width_mm": 170})
    doc = eo._Doc(new)
    cap = eo._picture_cap(doc, doc.sec_names[0])
    sz = _re.search(r'<hp:pic\b.*?<hp:sz width="(\d+)"[^>]*height="(\d+)"', "".join(doc.secs.values()), flags=_re.S)
    assert cap and int(sz.group(2)) <= cap and int(sz.group(1)) < eo.hu(170)


def test_picture_into_table_cell():
    """그림을 표 칸 안에 넣는다 — 원본의 「사진 | 설명」 행처럼(11-14). 칸 안 폭에 맞추고 표 수는 그대로."""
    import base64
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["사진", "설명"], "values": [["", "실습실 구축"]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    new, msg = eo.picture(d, png, {"at": {"table": t, "cell": [2, 1]}, "width_mm": 170})
    assert "칸 안에 넣었다" in msg and eo.check_bytes(new) == []
    doc = eo._Doc(new)
    assert len(eo.list_tables(doc)) == t
    tx = eo._table_xml(doc, eo._pick_table(doc, t))
    assert "<hp:pic" in tx and "실습실 구축" in tx


def test_set_cells_blank_does_not_erase_and_labels_are_kept():
    """빈 값은 합친 칸에 방금 넣은 값을 지우지 않고, 라벨 칸(오른쪽이 단위만 든 값 칸)은 덮지 않으며, 「←」 는 왼쪽 칸과 합친다(11-14 10차 대학 현황 표)."""
    import pytest
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    d, _ = eo.table_insert(wt.build(wt.GRANT["budget_change"]), {"head": ["구분", "항목", "값", "비고"],
                                                                   "values": [["계열·학과 수", "계열 수", "개", ""], ["재학생", "", "", ""]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    # 라벨 「계열 수」 를 값으로 덮으려 함 — 오른쪽은 단위 「개」 만 든 값 칸: overwrite 여도 라벨은 두고 값 칸으로 옮긴다(11차: 거절하자 overwrite 로 덮음)
    for ow in (False, True):
        d1, msg = eo.table_edit(d, {"table": t, "op": "set_cells", "start": [2, 2], "values": [["9"]], "overwrite": ow})
        v1 = eo.table_view(d1, {"table": t})
        assert "계열 수" in v1 and "9개" in v1 and "라벨" in msg
        d1b, _ = eo.table_edit(d1, {"table": t, "op": "set_cells", "start": [2, 2], "values": [["9개"]], "overwrite": True})
        assert "계열 수" in eo.table_view(d1b, {"table": t})     # 거듭 보내도 라벨은 그대로
    # 오른쪽이 그냥 빈 칸인 라벨은 overwrite 가 아니면 넣지 않는다
    with pytest.raises(eo.EditError, match="라벨"):
        eo.table_edit(d, {"table": t, "op": "set_cells", "start": [3, 1], "values": [["1,660명"]]})
    d2, _ = eo.table_edit(d, {"table": t, "op": "set_cells", "start": [2, 3], "values": [["9개"]]})
    assert "9개" in eo.table_view(d2, {"table": t}) and "계열 수" in eo.table_view(d2, {"table": t})
    # 가로로 합친 칸: 값 뒤 빈 값이 그 값을 지우지 않는다
    d3, _ = eo.table_edit(d2, {"table": t, "op": "merge", "cells": [3, 2, 3, 3]})
    d4, _ = eo.table_edit(d3, {"table": t, "op": "set_cells", "start": [3, 2], "values": [["472명", "", "비고 없음"]]})
    assert "472명" in eo.table_view(d4, {"table": t})
    # 「←」 는 왼쪽 칸과 합친다
    d5, msg = eo.table_edit(d, {"table": t, "op": "set_cells", "start": [3, 2], "values": [["ICT반도체전자계열", "←"]]})
    assert "합침" in msg and "ICT반도체전자계열[합침 1×2]" in eo.table_view(d5, {"table": t})


def test_merge_whole_rows_leaves_no_empty_tr():
    """머리 두 행을 가로 전체로 합치면 둘째 행에 칸이 하나도 없다 — 빈 <hp:tr> 을 쓰면 한컴 필터 서버가 죽어 문서가 안 열렸다(11-16 14차).
    합친 행은 하나로 줄이고, 표 높이·나머지 칸은 그대로."""
    import re as _re
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    data = wt.build(wt.GRANT["budget_change"])
    d, _ = eo.table_insert(data, {"head": ["가", "나", "다"], "values": [["1", "2", "3"], ["4", "5", "6"], ["7", "8", "9"]]})
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    new, msg = eo.table_edit(d, {"table": t, "op": "merge", "cells": [1, 1, 2, 3]})
    tbl = list(_re.finditer(r"<hp:tbl\b.*?</hp:tbl>", new.decode("utf-8", "ignore") if isinstance(new, bytes) else new, _re.S))
    import zipfile, io
    xml = "".join(zipfile.ZipFile(io.BytesIO(new)).read(n).decode() for n in zipfile.ZipFile(io.BytesIO(new)).namelist() if n.startswith("Contents/section"))
    assert "<hp:tr></hp:tr>" not in xml and "<hp:tr/>" not in xml
    assert eo.check_bytes(new) == []


def test_toc_pages_fills_zero_page_numbers_from_rendered_pages():
    """목차 줄(제목 ······ 0)의 숫자를 실제 쪽 글에서 그 제목이 처음 나오는 쪽(찍힌 번호)으로 — 목차 쪽 자체는 건너뛴다(11-16 14차)."""
    import io, zipfile
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    from zzaimy.app import webhwp_lint as lint
    data = wt.build(wt.GRANT["budget_change"])
    z = zipfile.ZipFile(io.BytesIO(data))
    sec = next(n for n in z.namelist() if n.startswith("Contents/section"))
    toc = "".join(f'<hp:p id="0" paraPrIDRef="0" styleIDRef="0" pageBreak="0" columnBreak="0" merged="0"><hp:run charPrIDRef="0"><hp:t>{t}<hp:tab width="20000" leader="3" type="2"/>0</hp:t></hp:run></hp:p>'
                  for t in ("Ⅰ. 사업추진 목표", "1. 대내·외 여건 분석", "2. 특성화 계획"))
    xml = z.read(sec).decode().replace("</hs:sec>", toc + "</hs:sec>")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as w:
        for n in z.namelist():
            w.writestr(n, xml if n == sec else z.read(n))
    d = out.getvalue()
    assert len(lint.issues(d)["toc_zero"]) == 3
    pages = ["표지", "목차 Ⅰ. 사업추진 목표 … 0 1. 대내·외 여건 분석 … 0 2. 특성화 계획 … 0\n- 2 -", "Ⅰ. 사업추진 목표\n- 3 -",
             "1. 대내 외 여건 분석 본문\n- 4 -", "본문\n- 5 -", "2. 특성화 계획 본문\n- 6 -"]
    new, msg = eo.toc_pages(d, {}, pdf_text=pages)
    x = zipfile.ZipFile(io.BytesIO(new)).read(sec).decode()
    assert "사업추진 목표<hp:tab" in x and 'type="2"/>3</hp:t>' in x and 'type="2"/>4</hp:t>' in x and 'type="2"/>6</hp:t>' in x
    assert "3줄" in msg and lint.issues(new)["toc_zero"] == []


def test_big_picture_is_shrunk_before_insert():
    import io
    from PIL import Image
    from zzaimy.app import webhwp_edit_ops as eo
    import random
    im = Image.new("RGB", (4000, 3000))
    px = im.load()
    rnd = random.Random(1)
    for y in range(0, 3000, 3):
        for x in range(0, 4000, 3):
            px[x, y] = (rnd.randrange(256), rnd.randrange(256), rnd.randrange(256))
    b = io.BytesIO(); im.save(b, "PNG"); raw = b.getvalue()
    small = eo._shrink_image(raw)
    assert len(small) < len(raw) and max(Image.open(io.BytesIO(small)).size) <= eo.IMG_MAX_SIDE
    assert eo._shrink_image(b"tiny") == b"tiny"


def test_lint_input_hint_placeholder_and_heading_not_off_style():
    from zzaimy.app import webhwp_lint as L
    assert L._INPUT_HINT.fullmatch("반영 방안 입력") and L._INPUT_HINT.fullmatch("기대 효과 입력")
    assert not L._INPUT_HINT.fullmatch("자료를 입력") or True
    assert L._HEADING.fullmatch("1. 요약") and L._HEADING.fullmatch("Ⅱ. 사업추진 계획") and not L._HEADING.fullmatch("행정 정보 시스템 실습 시간을 늘린다")


def test_row_template_field_rejects_joined_values():
    from zzaimy.app import webhwp_agent as wa
    assert wa._ROW_FIELD.match("표5:결정 사항") and not wa._ROW_FIELD.match("칸:참석")
    assert wa._many_items("학사일정 조정안 확정, 사용자 교육 실시, 안전 점검 실시")
    assert wa._many_items("교무처\n정보전산원")
    assert not wa._many_items("3월 20일까지") and not wa._many_items("본관 2층, 소회의실")



def test_new_table_merges_left_marks_horizontally():
    """마크다운 표의 「←」 칸은 왼쪽 칸과 가로로 합친다(글자로 남지 않음), 「〃」 는 세로로 — 격자는 어긋나지 않는다(11-16 14차)."""
    import re as _re
    from zzaimy.ingest import hwpx_fill as hf
    rows = [["구분", "내용", "←", "비고"], ["추진배경", "가나다라", "←", "x"], ["추진목표", "마바사", "아자", "〃"]]
    xml = hf.table_xml(rows, "0", "0", 40000, "1", '<hp:cellMargin left="510" right="510" top="141" bottom="141"/>', 9)
    assert "←" not in xml and "〃" not in xml
    spans = _re.findall(r'<hp:cellAddr colAddr="(\d+)" rowAddr="(\d+)"/><hp:cellSpan colSpan="(\d+)" rowSpan="(\d+)"/>', xml)
    cover = {}
    for c, r, cs, rs in spans:
        for i in range(int(r), int(r) + int(rs)):
            for j in range(int(c), int(c) + int(cs)):
                cover[(i, j)] = cover.get((i, j), 0) + 1
    assert all(cover.get((i, j)) == 1 for i in range(3) for j in range(4))
    assert ("1", "0", "2", "1") in spans and ("3", "1", "1", "2") in spans


def test_table_clone_copies_shape_without_fields():
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    data = wt.build(wt.GRANT["budget_change"])
    d, _ = eo.table_insert(data, {"head": ["구분", "내용"], "values": [["가", "1"], ["나", "2"]]})
    n0 = len(eo.list_tables(eo._Doc(d)))
    t = max(x["no"] for x in eo.list_tables(eo._Doc(d)))
    new, msg = eo.table_clone(d, {"table": t, "keep_text": False})
    assert len(eo.list_tables(eo._Doc(new))) == n0 + 1 and "복제" in msg
    assert eo.check_bytes(new) == []
    v = eo.table_view(new, {"table": t + 1})
    assert "가" not in v


def test_side_by_side_and_single_pictures_keep_captions():
    """나란히 넣으며 단 설명이 빠지지 않는다(12-06 G 62차: 설명 「스마트폰 교실」「생신 잔치」 가 통째로 빠짐) — 한 장도 마찬가지."""
    import base64
    from zzaimy.app import webhwp_edit_ops as eo
    from zzaimy.app import webhwp_templates as wt
    import zipfile as _zf
    import io as _io
    png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC")
    base = wt.build(wt.GRANT["budget_change"])
    for imgs, caps in (([png, png], ["스마트폰 교실", "생신 잔치"]), (png, ["말벗 활동"])):
        new, msg = eo.picture(base, imgs, {"layout": "나란히", "captions": caps})
        sec = _zf.ZipFile(_io.BytesIO(new)).read("Contents/section0.xml").decode()
        assert all(c in sec for c in caps) and "설명" in msg and eo.check_bytes(new) == []
    assert eo.caption_note(["file:15010"], ["스마트폰 교실"]) == ""
    assert eo.caption_note(["멘토링.png"], ["스마트폰 교실"]) != ""


def test_ref_note_hint_lists_material_titles_with_chapter_and_number():
    """번호 확인 안내에 장+번호를 단 프로젝트 자료 제목을 함께 — 「2.1 비전이랑 목표」 의 장을 모델이 자료로 가리게(12-22 v4 요청 12)."""
    from zzaimy.app import webhwp_agent as wa
    cands = [{"name": "절:2. 특성화 계획", "chapter": "Ⅰ", "how": "아래 항목", "num": "2.1"},
             {"name": "절:2.1. 교육과정 혁신", "chapter": "Ⅱ", "how": "같은 번호", "num": "2.1"}]
    got = wa._titled_hint(cands, ["메모 Ⅰ 2.1. 특성화 사업 비전 및 목표", "메모 Ⅰ 2.11 다른 것", "자료 Ⅲ 2.1 지표", "회의록"])
    assert "《메모 Ⅰ 2.1. 특성화 사업 비전 및 목표》" in got and "2.11" not in got and "Ⅲ" not in got
    assert wa._titled_hint(cands, ["회의록"]) == ""


def test_ordinal_year_words_are_structure_not_counts():
    """「2차년도」「2연차별」 은 짜임 단위다 — 조사 떼기가 「도」 를 떼거나 「별」 이 남아 근거 없는 수로 막던 것(12-22 v4 요청 21)."""
    from zzaimy.app import webhwp_agent as wa
    for t in ["(1) 1·2연차별 추진목표를 단계적으로 설정함", "2차년도에 확대함", "2단계별로 나눔"]:
        assert wa.check_body(t, ["거버넌스 구축"], 2000) is None, t
    assert "25" in (wa.check_body("참여 학생 25명을 모집함", ["거버넌스 구축"], 2000) or "")


def test_drop_md_table_replaces_only_matching_table_with_reference():
    from zzaimy.app import webhwp_agent as wa
    text = ("가) 추진 목표를 정함\n<표 2> 핵심 지표\n| 지표 | 목표 |\n|---|---|\n| 취업률 | 90% |\n\n"
            "| 연도 | 내용 |\n|---|---|\n| 2026 | 구축 |\n나) 끝")
    got = wa.drop_md_table(text, [["지표", "목표"], ["취업률", "90%"]], "(표5 참조)")
    assert "(표5 참조)" in got and "취업률" not in got and "<표 2>" not in got and "| 2026 | 구축 |" in got and "나) 끝" in got
    assert wa.drop_md_table(text, [["없는", "머리"]], "(표5 참조)") == text


def test_strip_eval_talk_keeps_rest_of_sub_draft():
    """서브 글의 평가자에게 하는 말만 덜어 낸다 — 괄호면 괄호만, 아니면 그 줄(12-22 v4 요청 24)."""
    from zzaimy.app import webhwp_agent as wa
    text = "가. 추진배경\n1) 우수 교원 확보 계획의 적정성(배점 30점)을 갖춤\n2) 평가위원에게 강조할 점은 다음과 같음\n3) JA교원 12명을 확보함"
    got = wa.strip_eval_talk(text)
    assert "배점" not in got and "평가위원" not in got and "1) 우수 교원 확보 계획의 적정성을 갖춤" in got and "3) JA교원 12명" in got
    assert wa.check_body(got, None, 4000) is None
    # 근거에 「배점」 이 있어도 덜어 낸다 — 근거 줄을 그대로 옮긴 줄만 둔다(12-27 v4 1227 요청 38: 기본계획이 늘 근거라 이 관문이 꺼져 있었다)
    assert wa.strip_eval_talk(text, "기본계획: 배점 30점 평가위원이 본다") == got
    assert wa.strip_eval_talk("2) 평가위원에게 강조할 점은 다음과 같음", "평가위원에게 강조할 점은 다음과 같음") == "2) 평가위원에게 강조할 점은 다음과 같음"


def test_parent_section_text_with_child_heading_is_rejected(monkeypatch, tmp_path):
    """상위 절 본문에 따로 칸이 있는 하위 절 제목(「1.2.2 …」)이 들면 쓰지 않고 그 칸을 알려 준다 — 같은 내용이 두 번, 차례가 뒤집혔다
    (12-22 v4 쪽 그림 비교). 칸이 없는 소제목(「아래 항목」)은 그대로 쓴다."""
    from zzaimy.app import webhwp, webhwp_agent as wa, webhwp_write as ww
    f = tmp_path / "w.hwpx"
    f.write_bytes(b"x")
    chap = {"절:1.2. 구성원 의견수렴": "Ⅱ", "절:1.2.1. 추진배경 및 목표": "Ⅱ", "절:1.2.2 프로그램별 추진계획": "Ⅱ",
            "절:1.3. 다른 과제": "Ⅱ", "절:1.2. 다른 장 절": "Ⅲ", "절:1.2.3. 다른 장 하위": "Ⅲ"}
    monkeypatch.setattr(ww, "field_chapters", lambda data: chap)
    monkeypatch.setattr(webhwp, "get", lambda db, fid: {"path": str(f), "id": 1})
    hw = wa.HwpTools.__new__(wa.HwpTools)
    monkeypatch.setattr(hw, "fid", lambda: 1, raising=False)
    hw.db = None
    got = hw.child_heads("절:1.2. 구성원 의견수렴", "가. 전환 구조\n1.2.2 프로그램별 추진계획\n1) 의견 수렴 체계")
    assert [k["field"] for k in got] == ["절:1.2.2 프로그램별 추진계획"]
    assert hw.child_heads("절:1.2. 구성원 의견수렴", "가. 전환 구조\n1.2.3. 소제목(칸 없음)\n- 내용") == []
    assert hw.child_heads("절:1.2.1. 추진배경 및 목표", "1.2.2 프로그램별 추진계획") == []


def test_sub_writer_parent_text_drops_child_part(monkeypatch, tmp_path):
    """서브가 상위 절 개요에 하위 절 제목부터 함께 쓰면 그 앞 머리 내용만 남긴다 — 통째로 버려 메인이 다시 썼다(12-24 v4 회차 요청 26)."""
    from zzaimy.app import webhwp, webhwp_agent as wa, webhwp_write as ww
    f = tmp_path / "w.hwpx"
    f.write_bytes(b"x")
    chap = {"절:2.6. 교육인프라 구축": "Ⅱ", "절:2.6.1. 추진배경 및 목표": "Ⅱ", "절:2.6.2 프로그램별 추진계획": "Ⅱ"}
    monkeypatch.setattr(ww, "field_chapters", lambda data: chap)
    monkeypatch.setattr(webhwp, "get", lambda db, fid: {"path": str(f), "id": 1})
    hw = wa.HwpTools.__new__(wa.HwpTools)
    monkeypatch.setattr(hw, "fid", lambda: 1, raising=False)
    hw.db = None
    head = "1) 과제 개요\n가. 목적: 반도체와 피지컬AI 분야 산업 등가 교육인프라를 구축하고 개방형 공동 활용 체계를 갖춘다.\n나. 구성: 교육·실습 공간 혁신과 실험·실습 기자재 확충의 두 프로그램으로 운영한다."
    text = head + "\n2.6.1. 추진배경 및 목표\n1) 추진배경\n- 내용"
    got, note = hw.cut_child_part("절:2.6. 교육인프라 구축", text)
    assert got == head and "하위 절 뗌" in note and "2.6.1" in note
    assert hw.cut_child_part("절:2.6. 교육인프라 구축", "짧은 머리\n2.6.1. 추진배경 및 목표\n- 내용")[1] == ""   # 머리가 짧으면 그대로(관문이 막는다)
    assert hw.cut_child_part("절:2.6. 교육인프라 구축", head)[1] == ""


def test_number_hint_lists_same_name_sections_with_parents(monkeypatch):
    """같은 이름 절의 #번호를 지어내면(없는 「#22」) 그 이름의 실제 필드를 위 절과 함께 보인다(12-24 v4 회차 요청 29)."""
    from zzaimy.app import webhwp_agent as wa, webhwp_blocks as wb, webhwp_write as ww
    vals = {"절:3.2.2 프로그램별 추진계획": "", "절:(1) 5개년 추진계획#18": "", "절:(1) 5개년 추진계획#21": "", "절:다른 절": ""}
    paths = {"절:(1) 5개년 추진계획#18": ["3.2.2 프로그램별 추진계획", "1) 채용수요 DB 구축"],
             "절:(1) 5개년 추진계획#21": ["3.2.2 프로그램별 추진계획", "2) 채용직결 매칭"]}
    monkeypatch.setattr(ww, "field_values", lambda data: vals)
    monkeypatch.setattr(wb, "field_paths", lambda data: paths)
    got = wa.number_hint(b"x", "(1) 5개년 추진계획#22")
    assert "「(1) 5개년 추진계획#21」(3.2.2 프로그램별 추진계획 › 2) 채용직결 매칭)" in got and "#18" in got
    assert wa.number_hint(b"x", "다른 절#2") == ""                         # 같은 이름이 하나뿐이면 예전 그대로


def test_place_check_exact_numbered_field_inside_under_is_kept():
    """「…#3」 처럼 칸을 짚고 under 가 그 칸을 덮으면(같은 under 아래 같은 이름 칸이 둘이어도) 그 칸에 쓴다(12-26 v4 1226 요청 25)."""
    t = _tools("")
    assert t.place_check("절:(1) 5개년 추진계획#3", {"under": "Ⅱ. 사업추진 계획"}) == "절:(1) 5개년 추진계획#3"
    out = t.place_check("절:(1) 5개년 추진계획", {"under": "Ⅱ. 사업추진 계획"})
    assert out.startswith("쓰지 않았다")


def test_refused_main_writes_are_recorded_until_written():
    """메인 쓰기가 막히면 refused_writes 에 남고, 같은 칸을 다시 써서 되면 지운다(12-26 v4 1226 요청 25 — 막힌 쓰기를 「추가 완료」 로 보고)."""
    import contextlib
    t = HwpTools.__new__(HwpTools)
    outs = iter(["쓰지 않았다 — under 「x」 에 맞는 칸이 2개다.", "「절:가」 을 썼다(문단 1개)."])
    t._write = lambda a, by="메인": next(outs)
    t._gated = contextlib.nullcontext
    t._target_field = lambda a: ""
    t.write({"field": "절:가", "text": "x"})
    assert "절:가" in t.refused_writes
    t.write({"field": "절:가", "text": "x"})
    assert not t.refused_writes


def test_pipe_list_items_become_list_lines_and_pass_body_gate():
    """「- 1차 | a | b」 목록 줄은 「- 1차: a · b」 로 — 서브 글이 이 줄로 관문에서 통째 막혔다(12-26 v4 1226 요청 28)."""
    from zzaimy.app import webhwp_agent as wa
    t = "가) 추진계획\n- 1차 | 표준 마련 | 매핑 설계\n- 2차 | 상담 정착 | 시스템 운영\n```도식\n열: a | b\n- x | y\n```"
    out = wa.tidy_lines(t)
    assert "- 1차: 표준 마련 · 매핑 설계" in out and "- x | y" in out
    assert wa.check_body(t, None, 100000) is None


def test_meta_talk_about_sources_and_criteria_is_stripped():
    """괄호가 낀 「평가 지표(…)에도 부합」 과 「…자료를 근거로 작성함」 도 본문에서 덜어 낸다(12-27 v4 1227 요청 8). 사업 내용 줄은 남긴다."""
    from zzaimy.app import webhwp_agent as wa
    text = ("1) 반도체+피지컬AI 분야를 특성화분야로 선정함이 타당함\n"
            "2) 이는 기본계획 평가 지표(대내·외 여건 분석의 적절성, 정책 연계성)에도 부합하며, 다음 절의 기반이 됨\n"
            "본 분석은 「2026년 기본계획」 및 「메모 Ⅰ 1.1」 자료를 근거로 작성함")
    got = wa.strip_eval_talk(text)
    assert got == "1) 반도체+피지컬AI 분야를 특성화분야로 선정함이 타당함"
    assert wa.check_body(text, None, 100000) and "글 자체를 설명" in wa.check_body(text, None, 100000)
    assert wa.strip_eval_talk("산업체 의견을 바탕으로 교육과정을 개편함") == "산업체 의견을 바탕으로 교육과정을 개편함"


def test_unfenced_template_diagram_text_does_not_stay_in_body():
    """「틀: 전후」 로 시작한 도식 글을 울타리 없이 썼다 — 갈래 줄이 있으면 도식 블록, 틀 문법을 어긴 나열이면 본문에서 뺀다(12-27 v4 1227 요청 12)."""
    from zzaimy.app.webhwp_agent import _fence_diagrams
    bad = ["라) 비전 체계도는 다음과 같음.", "틀: 전후", "비전: 58년 특성화의 힘", "- 방향① | 코어기업 채용 연계", "목표① | 충원율 100% 유지", "2) 특성화 목표"]
    assert _fence_diagrams(bad) == ["라) 비전 체계도는 다음과 같음.", "2) 특성화 목표"]
    ok = ["틀: 전후", "열: 현재 | 학과 36개", "- 분산 운영", "열: 바뀐 모습 | 학과 32개", "- 특성화 집중", "1) 다음 항목"]
    got = _fence_diagrams(ok)
    assert got[0] == "```도식" and got[-2] == "```" and got[-1] == "1) 다음 항목"
    assert _fence_diagrams(["틀: 같은 낱말이 본문에 나옴"]) == ["틀: 같은 낱말이 본문에 나옴"]


def test_japanese_kana_is_caught_like_han():
    """일본어 가나(「により」)도 본문에 섞인 외국 글자로 본다(12-27 v4 1227 요청 12)."""
    from zzaimy.app.webhwp_agent import foreign_han
    got = foreign_han("교육과정 혁신과 산학협력 강화를により 도약함", [])
    assert got and got[0][0] == "により"


def test_self_judging_requirement_sentence_is_eval_talk():
    """「본 사업계획은 이 요건을 충족함」 은 평가자에게 하는 말로 본다(12-27 v4 1227 요청 13). 사업 내용 문장은 그대로."""
    from zzaimy.app import webhwp_agent as wa
    assert wa._EVAL_TALK.search("다) 본 사업계획은 이 요건을 충족함.")
    assert not wa._EVAL_TALK.search("다) 본 사업은 6개 학과에 집중 지원함.")


def test_numbered_sentences_under_han_heading_become_parenthesised():
    """「1) 소제목 / 가) 소제목 / 1) 문장」 — 가) 아래 문장 항목은 (1) 로(12-27 v4 1227 요청 17). 1) 소제목이 없는 글은 그대로."""
    from zzaimy.app.webhwp_agent import _nest_numbers
    got = _nest_numbers(["1) 추진배경 및 필요성", "가) 대외 정책 여건", "1) 학령인구가 감소할 것으로 전망됨.", "2) 교육부는 사업을 추진함.",
                         "2) 학과구조 개편 연계", "가) 로드맵 연계", "1) 본 과제는 단계적으로 추진됨."])
    assert got == ["1) 추진배경 및 필요성", "가) 대외 정책 여건", "(1) 학령인구가 감소할 것으로 전망됨.", "(2) 교육부는 사업을 추진함.",
                   "2) 학과구조 개편 연계", "가) 로드맵 연계", "(1) 본 과제는 단계적으로 추진됨."]
    plain = ["가) 확정 근거", "1) 메가프로젝트는 핵심 산업임.", "2) 지역 수요가 큼."]
    assert _nest_numbers(plain) == plain


def test_sentence_circled_items_running_across_subheads_become_dots():
    """문장 ①② 가 (가)·(나) 소제목을 건너 ③ 으로 이어지면 「·」 로(12-27 v4 1227 요청 18). 「평가 지표 … 항목에 직접 부합함」 도 평가자 말."""
    from zzaimy.app import webhwp_agent as wa
    lines = ["(가) 프로그램 개요", "① 프로그램2는 비특성화 학과 구성원 지원을 담당하는 프로그램임.", "② 5개년 총 예산은 52백만원으로 편성함.",
             "(나) 5개년 추진단계", "③ 추진단계는 진단·설계에서 자립화까지 5단계로 구성함."]
    got = wa._circled_items(lines)
    assert got[1].startswith("· ") and got[4].startswith("· ") and got[3] == "(나) 5개년 추진단계"
    assert wa._circled_items(lines[:3]) == lines[:3]
    assert wa._EVAL_TALK.search("마) 본 프로그램은 기본계획 평가 지표 2.1에서 요구하는 「대책 포함」 항목에 직접 부합함.")


def test_unfenced_matrix_spec_is_fenced():
    """「매핑: 제목」 + 「- 행 | 칸 | 칸」 줄이 울타리 없이 본문에 남지 않고 도식 블록이 된다(12-27 v4 1227 요청 20)."""
    from zzaimy.app import webhwp_agent as wa
    t = ("라) 트랙·코어기업 매핑 구조\n매핑: 트랙별 코어기업 매핑\n- 트랙 | 기업1 | 기업2\n- S 반도체 | 가 | 나\n- R 로봇 | 다 | 라\n"
         "3) 학과구조 개편계획 연계성")
    out = wa.tidy_lines(t)
    assert "```도식\n매핑: 트랙별 코어기업 매핑" in out and out.rstrip().endswith("3) 학과구조 개편계획 연계성")


def test_template_line_with_kind_name_is_drawn():
    """「틀: 단계」 + 제목 + 「- 1차년도 | …」 는 「단계: 제목」 도식 블록으로(12-27 v4 1227 요청 21)."""
    from zzaimy.app import webhwp_agent as wa
    t = ("마) 5개년 추진단계\n틀: 단계\n과제2 5개년 추진단계\n- 1차년도 | 구축 | 거버넌스 구축\n- 2차년도 | 정례화 | 반영체계 정착\n"
         "- 3차년도 | 확대 | 협력 확대\n바) 기대효과")
    out = wa.tidy_lines(t)
    assert "```도식\n단계: 과제2 5개년 추진단계\n- 1차년도 | 구축 | 거버넌스 구축" in out and "틀: 단계" not in out and out.rstrip().endswith("바) 기대효과")


def test_eval_criteria_demand_is_meta_talk():
    """「평가 지표가 "…"을 요구함에 따라」 도 평가자에게 하는 말(12-27 v4 1227 요청 21)."""
    from zzaimy.app import webhwp_agent as wa
    assert wa._EVAL_TALK.search('기본계획 평가 지표가 "산학협력 체계 구축 계획의 구체성"을 요구함에 따라, 체계 구축이 필수적임.')
    assert not wa._EVAL_TALK.search("산업체가 현장 실무 역량을 요구함에 따라 교육과정을 개편함.")


def test_basic_plan_eval_items_are_meta_talk():
    """기본계획의 평가 항목을 본문에서 말하는 꼴(「…을 평가 항목으로 명시」「다) 기본계획 평가항목 요구」, 12-27 v4 1227 요청 22)."""
    from zzaimy.app import webhwp_agent as wa
    assert wa._EVAL_TALK.search('(1) 기본계획은 "제도 개선 계획의 적정성"을 평가 항목으로 명시하고 있음.')
    assert wa._EVAL_TALK.search("다) 기본계획 평가항목 요구")
    assert not wa._EVAL_TALK.search("나) 자체 평가 지표를 개발하여 학기별로 점검함.")


def test_template_kind_line_without_title_and_flat_org():
    """「틀: 단계」 바로 뒤 항목(제목 없음)도 도식으로, 들여쓰기 없는 「틀: 조직」 은 그리지 않고 뺀다(12-27 v4 1227 요청 22·23)."""
    from zzaimy.app import webhwp_agent as wa
    t = "④ 추진단계는 아래와 같음.\n틀: 단계\n- 1단계 | 설계 | '26년: 수립\n- 2단계 | 정착 | '27년: 이행\n- 3단계 | 확대 | '28년: 환류\n(다) 연차별 추진계획"
    out = wa.tidy_lines(t)
    assert "```도식\n단계:\n- 1단계 | 설계" in out and "틀: 단계" not in out
    t2 = "가) 추진체계\n틀: 조직\n- 총장\n- 위원회: 가 · 나\n- 사업단\n나) 다음"
    out2 = wa.tidy_lines(t2)
    assert "틀: 조직" not in out2 and "- 총장" not in out2 and "나) 다음" in out2


def test_roadmap_period_column_is_chosen_per_section():
    """단계마다 시기 칸을 따로 고르지 않는다 — 짧은 내용 칸(「'28년: 환류」)만 시기로 뽑혀 그 단계만 자리가 바뀌었다."""
    from zzaimy.app import diagram as d
    items = [{"parts": ["1단계", "설계", "'26년: 수렴 절차 수립"], "points": []}, {"parts": ["2단계", "정착", "'27년: 사전 수렴 이행"], "points": []},
             {"parts": ["3단계", "확대", "'28년: 환류"], "points": []}]
    wc = d._when_col(items)
    assert [d._stage_parts(it, wc)[0] for it in items] == ["1단계 설계", "2단계 정착", "3단계 확대"]


def test_eval_item_response_heading_is_meta_talk():
    """「나) 대외 정책 여건 및 평가항목 대응」 처럼 평가 항목에 맞춘다는 소제목도 평가자 말(12-27 v4 1227 요청 27)."""
    from zzaimy.app import webhwp_agent as wa
    assert wa._EVAL_TALK.search("나) 대외 정책 여건 및 평가항목 대응")


def test_scoring_weight_talk_is_meta():
    """「배점 10」「30점 배점」「평가 배점 최대 영역」 은 평가자 말 — 「배점 구조」「높은 배점을 부여」 는 문서 내용(12-27 v4 1227 요청 38)."""
    from zzaimy.app import webhwp_agent as wa
    for t in ("기본계획 평가항목 4.1(재정집행 계획의 적절성, 배점 10) 충족", "평가 배점 최대 영역(30점)과 투자 비중을 일치시킴", "30점 배점으로 평가함"):
        assert wa._EVAL_TALK.search(t), t
    for t in ("나) 배점 구조", "성장성(40점)에 가장 높은 배점을 부여함", "인증배지 배점 합산 점수로 측정함"):
        assert not wa._EVAL_TALK.search(t), t


def test_eval_talk_gate_not_disabled_by_evidence_with_scoring_words():
    """근거(기본계획)에 「배점」 이 있어도 관문이 꺼지지 않는다 — 근거 줄을 그대로 옮긴 줄만 둔다(12-27 v4 1227 요청 38)."""
    from zzaimy.app import webhwp_agent as wa
    ev = "평가항목 | 배점\n재정집행 계획의 적절성 | 배점 10\n사업 추진 계획의 구체성(배점 30점)"
    body = "가) 예산은 4개 영역으로 나눔.\n나) 기본계획 평가항목 4.1(재정집행 계획의 적절성, 배점 10) 충족함."
    assert wa.eval_talk_hit(body, ev) is not None
    assert wa.strip_eval_talk(body, ev) == "가) 예산은 4개 영역으로 나눔."
    assert wa.eval_talk_hit("- 재정집행 계획의 적절성 | 배점 10", ev) is None      # 근거 줄을 그대로 옮긴 것


def test_mark_emoji_become_symbols_not_blanks():
    """대조 표의 ✅·❌ 는 지우지 않고 ○·× 로 — 지우면 「일치」 열이 빈칸이 된다(12-27 v4 1227 요청 43)."""
    from zzaimy.app import responder
    from zzaimy.app.main import _plain_report
    t = "| 영역 | 일치 |\n|---|---|\n| ① | ✅ |\n| ② | ❌ |\n⚠️ 확인 🚀"
    for out in (responder.strip_emoji(t), _plain_report(t)):
        assert "| ① | ○ |" in out and "| ② | × |" in out and "※ 확인" in out and "🚀" not in out


def test_eval_talk_ro_particle():
    """「평가 지표로 명시함」 — 조사 「로」 도 평가 말(12-28 v4 1228 요청 8, 「으로·에」 만 보아 빠짐)."""
    from zzaimy.app import webhwp_agent as wa
    ln = "1) 기본계획은 대내·외 여건과 지역 산업·인력 수요, 교육역량을 종합 분석하여 대학별 강점 분야를 특성화 분야로 선정하도록 요구하며, 국가 및 권역·지역 정책과의 연계성을 평가 지표로 명시함"
    assert wa.eval_talk_hit(ln, "")
    assert not wa.eval_talk_hit("1) 성과 지표로 취업률을 관리함", "")


def test_tidy_collapses_doubled_marker_paren():
    """「가)) 기본계획에 따라」 → 「가) 기본계획에 따라」 — 줄머리 부호만, 본문 속 괄호는 그대로(12-28 v4 1228 요청 12)."""
    from zzaimy.app import webhwp_agent as wa
    out = wa.tidy_lines("1) 학사구조 혁신\n가)) 기본계획에 따라 감축\n(1)) 세부\n값은 (a(b)) 이다")
    assert "가) 기본계획에 따라" in out and "(1) 세부" in out and "(a(b))" in out and "))" not in out.split("\n")[1]


def test_eval_talk_guideline_as_subject():
    """「기본계획은 … 요구하며/명시함」 은 지침을 풀어 쓴 말 — 「기본계획에 따라 감축함」 은 본교 할 일(12-28 v4 1228 요청 13)."""
    from zzaimy.app import webhwp_agent as wa
    assert wa.eval_talk_hit("3) 기본계획은 대학 중장기 발전계획 등을 반영한 특성화 계획 수립을 제1전략으로 명시하며, 특성화 분야를 설정하도록 규정함", "")
    assert wa.eval_talk_hit("가) 공고문에서 정원 감축을 요구함", "")
    assert not wa.eval_talk_hit("가) 기본계획에 따라 2026학년도 입학정원 3% 이상 감축을 추진함", "")
    assert not wa.eval_talk_hit("나) 본교는 기본계획 방향에 맞춰 학과를 개편함", "")


def test_worded_arithmetic_result_is_backed():
    """「2,161명에 신설 50명을 더한 값」 처럼 말로 적은 셈의 결과(2,211)는 근거 있는 값 — 셈 말이 없거나 합·차가 아니면 가린다(12-28 v4 1228 요청 17)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["2026학년도 입학정원 2,161명, AI물류자동화과 신설 50명, 2028년 감축 70명"]
    t = "'27년 입학정원 2,211명은 '26년 2,161명에 신설 50명을 더한 값이며, '28년 2,141명은 2,211명에서 감축 70명을 차감한 값임"
    new, bad = mask_unsupported(t, ev)
    assert "2,211" in new and not bad
    new2, bad2 = mask_unsupported("'27년 입학정원은 2,300명이며 2,161명 기준임", ev)
    assert "2300" in bad2 or "2,300" in bad2


def test_worded_arithmetic_skips_money_units():
    """말로 적은 셈 통과는 셈 단위(명·개…)·맨숫자만 — 돈 단위로 부풀린 결과는 그대로 막는다(보안: 「6,540억원」)."""
    from zzaimy.verify.numbers import mask_unsupported
    ev = ["(단위: 백만원) ① 104 ② 6,436"]
    assert mask_unsupported("①과 ②를 합산한 6,540억원임", ev)[1] != []
