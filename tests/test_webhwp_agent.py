"""채팅 에이전트의 한글 기안기 도구 — 양식 찾기·작업본 시작(대화에 잇기)·칸 채우기·절 쓰기·사람이 편집 중이면 쓰지 않기·편집 화면 상태."""
from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.test_webhwp import _login, _setup
from zzaimy.app import webhwp, webhwp_agent as wa
from zzaimy.app import webhwp_templates as wt
from zzaimy.app import webhwp_write as ww


def test_agent_tools_start_fill_write(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 77, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    assert "hwp_forms" in hw.state_lines()[0]
    out = hw.forms({"query": "예산 변경"})
    tid = next(line.split()[0] for line in out.splitlines() if "예산 변경" in line)
    assert tid.startswith("tpl:")
    msg = hw.start({"form": tid, "title": "2차년도 예산 변경 신청서"})
    fid = wa.bound(db, 77)
    assert fid and "만들고 이 대화에 이었다" in msg
    f = webhwp.get(db, fid)
    assert Path(f["path"]).parts[-3:-1] == ("작업", "AI 사업") and Path(f["path"]).parent.parent.parent.name == "기획처"
    assert "칸:사업명 — (비어 있음)" in hw.fields({})
    assert "채웠다: 칸:사업명" in hw.fill({"values": {"칸:사업명": "AI 융합 인재 양성"}})
    assert "썼다" in hw.write({"field": "1. 변경 사유", "text": "1) 단가 상승\n| 비목 | 금액 |\n|---|---|\n| 기자재 | 120 |"})
    vals = {x["name"]: x["text"] for x in ww.fields(Path(webhwp.get(db, fid)["path"]).read_bytes())}
    assert vals["칸:사업명"] == "AI 융합 인재 양성" and vals["절:1. 변경 사유"] == "1) 단가 상승"
    assert webhwp.meta(db, fid)["saved_by"] == "AURA" and wa.activity(db, fid)["field"] == "절:1. 변경 사유"
    # 다시 쓰면 앞 내용을 바꾼다
    hw.write({"field": "절:1. 변경 사유", "text": "1) 일정 조정"})
    x = ww.fields(Path(webhwp.get(db, fid)["path"]).read_bytes())
    assert {f_["name"]: f_["text"] for f_ in x}["절:1. 변경 사유"] == "1) 일정 조정"
    # 사람이 편집 중이어도 쓰고, 칸 글은 실시간 공유로 그 화면에 넘긴다
    webhwp.take_lock(db, fid, "lee")
    assert "채웠다: 칸:담당자" in hw.fill({"values": {"칸:담당자": "홍길동"}})
    v, ch = webhwp.live_since(db, fid, 0, "lee")
    assert any(c["field"] == "칸:담당자" and c["by"] == "AURA" for c in ch)
    assert any("lee 님도" in line for line in hw.state_lines())
    # 접두사를 빠뜨린 필드 이름도 하나로 맞으면 그 필드에(에이전트가 「칸:」 없이 쓰는 일이 잦다)
    assert "채웠다: 칸:사업명" in hw.fill({"values": {"사업명": "AI 인재"}})
    assert hw.resolve("1. 변경사유") == "절:1. 변경 사유"
    assert 20 <= hw.step_budget() <= 48


def test_editor_state_and_presence(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch)
    from tests.test_webhwp import _hwpx, _up
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    fid = _up(kim, app, "기획처", "같이.hwpx", _hwpx())
    assert kim.post(f"/hwp/{fid}/presence", json={"field": "칸:사업명"}).json()["ok"]
    st = kim.get(f"/hwp/{fid}/state").json()
    assert st["people"] == [] and st["aura"] == {}                     # 나는 이름표에 안 나온다
    webhwp.take_lock(app.state.db, fid, "kim")
    import json, time
    from zzaimy.app import webhwp_coedit as ce
    ce.presence(app.state.db, fid, "lee", "lee-tab1", "절:1. 개요")
    app.state.db.set_setting(f"webhwp_activity:{fid}", json.dumps({"by": "AURA", "field": "절:2. 현황", "at": time.time()}))
    st = kim.get(f"/hwp/{fid}/state").json()
    assert st["people"][0]["user"] == "lee" and st["people"][0]["field"] == "절:1. 개요"
    assert st["aura"]["field"] == "절:2. 현황" and st["lock"]["user"] == "kim"


def test_chat_bind_from_department_folder_and_template(tmp_path, monkeypatch):
    """문서 패널 — 부서 폴더 파일을 이 대화 작업 문서로 잇기, 잠긴 양식은 복사해 잇기, 남의 부서 파일은 못 잇기."""
    app = _setup(tmp_path, monkeypatch)
    from tests.test_webhwp import _hwpx, _up
    kim, lee = TestClient(app), TestClient(app)
    assert _login(kim, "kim", "pass-12345678") and _login(lee, "lee", "pass-12345678")
    db = app.state.db
    sid = db.create_chat_session("시험", owner="kim")
    fid = _up(kim, app, "기획처", "계획.hwpx", _hwpx())
    j = kim.get("/api/hwp/browse?dept=기획처").json()
    assert j["here"]["dept"] == "기획처" and any(f["id"] == fid for f in j["here"]["files"])
    r = kim.post(f"/api/chat/{sid}/hwp/bind", json={"id": fid}).json()
    assert r["file"]["id"] == fid and wa.bound(db, sid) == fid
    assert kim.get(f"/api/chat/{sid}/hwp").json()["file"]["id"] == fid
    tid = next(x["id"] for g in kim.get("/api/hwp/templates").json()["groups"] for x in g["items"] if "기안문" in x["name"])
    r = kim.post(f"/api/chat/{sid}/hwp/bind", json={"id": tid}).json()
    assert r["file"]["id"] != tid and not webhwp.locked(db, r["file"]["id"])        # 양식은 복사본으로
    sid2 = db.create_chat_session("시험2", owner="lee")
    assert lee.post(f"/api/chat/{sid2}/hwp/bind", json={"id": fid}).status_code == 404   # 남의 부서 파일
    assert kim.post(f"/api/chat/{sid2}/hwp/bind", json={"id": fid}).status_code == 404   # 남의 대화


def test_fill_rejects_long_text_and_placeholders():
    from zzaimy.app import webhwp_agent as wa
    assert wa._too_long("| 구분 | 내용 |\n|---|---|\n| 가 | 나 |")
    assert wa._too_long("1) 첫째\n2) 둘째\n3) 셋째")
    assert not wa._too_long("2026. 3. 1. ~ 2027. 2. 28.")
    assert wa._placeholder("○○대학교 총장") and wa._placeholder("000명")
    assert not wa._placeholder("120,000천원") and not wa._placeholder("홍길동")


def test_chat_work_files_list_switch_and_detach(tmp_path, monkeypatch):
    """문서 패널 작업 문서 — 가져온 한글 파일이 쌓이고, 고르면 지금 작업본이 바뀌고, 빼면 목록에서만 빠진다."""
    app = _setup(tmp_path, monkeypatch)
    from tests.test_webhwp import _hwpx, _up
    kim = TestClient(app)
    assert _login(kim, "kim", "pass-12345678")
    db = app.state.db
    sid = db.create_chat_session("시험", owner="kim")
    a = _up(kim, app, "기획처", "가.hwpx", _hwpx())
    b = _up(kim, app, "기획처", "나.hwpx", _hwpx())
    kim.post(f"/api/chat/{sid}/hwp/bind", json={"id": a})
    kim.post(f"/api/chat/{sid}/hwp/bind", json={"id": b})
    st = kim.get(f"/api/chat/{sid}/hwp").json()
    assert [f["id"] for f in st["files"]] == [b, a] and st["files"][0]["current"] and st["files"][0]["where"]
    assert kim.post(f"/api/chat/{sid}/hwp/current", json={"id": a}).json()["file"]["id"] == a and wa.bound(db, sid) == a
    other = _up(kim, app, "기획처", "다.hwpx", _hwpx())
    assert kim.post(f"/api/chat/{sid}/hwp/current", json={"id": other}).status_code == 404     # 가져오지 않은 파일은 못 고른다
    kim.delete(f"/api/chat/{sid}/hwp/files/{a}")
    st = kim.get(f"/api/chat/{sid}/hwp").json()
    assert [f["id"] for f in st["files"]] == [b] and wa.bound(db, sid) == b and webhwp.get(db, a)


def test_drive_browse_lists_folders_and_hwp_files(monkeypatch):
    from zzaimy.app import webhwp_drive as wd
    from zzaimy.ingest import gdrive_files
    monkeypatch.setattr(gdrive_files, "_headers", lambda email, http: {})
    seen = {}

    class R:
        status_code = 200

        def __init__(self, body):
            self._b = body

        def json(self):
            return self._b

    class H:
        def get(self, url, headers=None, params=None):
            seen.update(params or {})
            return R({"files": [{"id": "f" * 12, "name": "사업", "mimeType": wd.FOLDER_MIME},
                                {"id": "a" * 12, "name": "계획서.hwpx", "mimeType": "application/hwp+zip"},
                                {"id": "b" * 12, "name": "사진.png", "mimeType": "image/png"}]})
    out = wd.browse("x@ync.ac.kr", folder="f" * 12, http=H())
    assert [f["name"] for f in out["folders"]] == ["사업"] and [f["name"] for f in out["files"]] == ["계획서.hwpx"]
    assert seen["q"].startswith("'" + "f" * 12 + "' in parents")
    import pytest
    with pytest.raises(ValueError):
        wd.browse("x@ync.ac.kr", folder="x' or name contains '", http=H())


def test_person_fields_only_from_user(tmp_path, monkeypatch):
    """사람 칸(「입력:」 — 날짜·서명·결재·달성률)은 담당자에게 물어 받은 값만 넣는다(from_user). 문서에서 찾은 값으로는 넣지 않는다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 78, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "예산 변경 신청서"})
    assert any("사람 칸" in line for line in hw.state_lines())
    out = hw.fill({"values": {"칸:사업명": "AI 사업", "입력:신청 일자": "2026. 10. 25."}})
    assert "채웠다: 칸:사업명" in out and "사람 칸이라 넣지 않았다" in out and "입력:신청 일자" in out
    assert "사람 칸" in hw.write({"field": "입력:신청 일자", "text": "2026. 10. 25."})
    assert "채웠다: 입력:신청 일자" in hw.fill({"values": {"신청 일자": "2026. 10. 25."}, "from_user": True})
    vals = {x["name"]: x["text"] for x in ww.fields(Path(webhwp.get(db, wa.bound(db, 78))["path"]).read_bytes())}
    assert vals["입력:신청 일자"] == "2026. 10. 25." and vals["칸:담당자"] == ""      # 기존 이름(칸:담당자)은 그대로


def test_agent_write_keeps_text_in_fields_and_coedit_state_in_step(tmp_path, monkeypatch):
    """10-26: 표가 낀 절 — 글은 절 필드·이어 쓰기 필드 안, 칸 글 표(field_state)는 파일 값과 같고, 다시 쓰면 없어진 이어 쓰기 줄도 지운다.
    에이전트의 빈 절 세기·필드 목록에는 이어 쓰기 필드가 따로 나오지 않는다."""
    from zzaimy.app import webhwp_coedit as ce
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 79, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "예산 변경 신청서"})
    fid = wa.bound(db, 79)
    name = "절:1. 변경 사유"
    cont = ww.cont_name(name, 2)
    empty = lambda: sorted(x["name"] for x in hw._fields() if x["kind"] == "절" and not x["text"])
    empty0 = empty()
    assert "썼다" in hw.write({"field": name, "text": "1) 단가 상승\n가) 장비 단가\n| 비목 | 금액 |\n|---|---|\n| 기자재 | 120 |\n2) 효과\n가) 실습 확대"})
    data = Path(webhwp.get(db, fid)["path"]).read_bytes()
    vals = ww.field_values(data)
    assert vals[name] == "1) 단가 상승\n가) 장비 단가" and vals[cont] == "2) 효과\n가) 실습 확대"
    st = ce.state(db, fid)
    assert st[name]["text"] == vals[name] and st[cont]["text"] == vals[cont]
    assert not ce.overlay(db, fid, data)[1]                       # 써 넣기가 파일을 고칠 것이 없다(표와 파일이 같다)
    assert ww.CONT not in hw.fields({}) and not any(ww.CONT in line for line in hw.state_lines())
    assert empty() == [n for n in empty0 if n != name]             # 빈 절은 쓴 절만 빠지고, 이어 쓰기 필드는 빈 절로 세지 않는다
    assert all(x["kind"] != "이어" for x in hw._fields())
    assert "실습 확대" in hw.current_body(name) or "실습" in webhwp.meta(db, fid)["body"][name]
    # 다시 쓰기 — 표가 없는 본문이면 이어 쓰기 필드와 그 칸 글 줄이 없어진다
    assert "썼다" in hw.write({"field": name, "text": "1) 일정 조정"})
    data2 = Path(webhwp.get(db, fid)["path"]).read_bytes()
    v2 = ww.field_values(data2)
    assert v2[name] == "1) 일정 조정" and cont not in v2 and "기자재" not in data2.decode("latin-1", "ignore")
    st2 = ce.state(db, fid)
    assert st2[name]["text"] == "1) 일정 조정" and cont not in st2


def test_switch_to_existing_work_doc_instead_of_new_copy(tmp_path, monkeypatch):
    """이미 만든 작업본(계획서)을 고치자는 요청 — 지금 이어진 것이 다른 문서(기안문)여도 새 「(2)」 사본을 만들지 않고 그 문서로 바꾼다(11-09)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 78, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    out = hw.forms({"query": "예산 변경"})
    tid = next(line.split()[0] for line in out.splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "AI 사업 계획서"})
    plan = wa.bound(db, 78)
    hw.EMPTY_CHARS = 0                       # 빈 문서에 양식을 불러오는 장면이 아니라 문서마다 새 작업본(두 번째 시작이 첫 문서에 덮이지 않게)
    hw.start({"form": tid, "title": "AI 사업 보고 기안문"})
    memo = wa.bound(db, 78)
    assert plan != memo
    # 상태에 다른 작업본이 보이고 바꾸는 길을 알린다
    assert any("다른 작업본" in ln and "AI 사업 계획서" in ln and "hwp_switch" in ln for ln in hw.state_lines())
    # 같은 이름으로 새로 만들려 하면 막고 hwp_switch 를 알린다(파일이 늘지 않는다)
    before = len(hw.work_docs())
    msg = hw.start({"form": tid, "title": "AI 사업 계획서"})
    assert "이미 있다" in msg and "hwp_switch" in msg and wa.bound(db, 78) == memo and len(hw.work_docs()) == before
    # 이름 일부나 번호로 바꾼다
    assert "바꿨다" in hw.switch({"doc": "계획서"}) and wa.bound(db, 78) == plan
    assert "이미 지금 작업본" in hw.switch({"doc": f"#{plan}"})
    assert "그런 작업본이 없다" in hw.switch({"doc": "회의록"})
    # 담당자가 정말 새 문서를 원하면 new: true
    assert "만들고 이 대화에 이었다" in hw.start({"form": tid, "title": "AI 사업 계획서", "new": True})
    # 담당자 요청 글이 「기존 작업본 말고 새 작업본을 만들어」처럼 새 문서를 분명히 청하면 new 없이도 새로 만든다(11-10 대화 172)
    hw.request = "기존 작업본 말고, 올린 작년 보고서 파일을 양식으로 새 작업본을 만들어 줘"
    n0 = len(hw.work_docs())
    # 짚은 「작년 보고서 파일」 이 이 대화 문서에 없다 — 다른 양식으로 대충 시작하지 않고 한 번 묻게 한다(11-10 요구사항대로)
    assert "찾지 못했다" in hw.start({"form": tid, "title": "AI 사업 계획서"}) and len(hw.work_docs()) == n0
    assert "만들고 이 대화에 이었다" in hw.start({"form": tid, "title": "AI 사업 계획서"}) and len(hw.work_docs()) == n0 + 1
    hw.request = "사업계획서의 기대 성과 절을 고쳐 써 줘"
    assert "이미 있다" in hw.start({"form": tid, "title": "AI 사업 계획서"})


def test_project_work_docs_from_other_chats_are_switchable(tmp_path, monkeypatch):
    """같은 프로젝트의 다른 대화에서 만든 작업본도 고를 수 있다(새 대화에서 「그 계획서를 고쳐 줘」) — 대화 주인이 그 프로젝트를 고칠 수 있을 때만."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    proj = {"id": 5, "name": "AI 사업"}
    a = wa.HwpTools(db, base, 81, "kim", "기획처", proj, lambda: [])
    tid = next(line.split()[0] for line in a.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    a.start({"form": tid, "title": "AI 사업 계획서"})
    b = wa.HwpTools(db, base, 82, "kim", "기획처", proj, lambda: [])
    b.project_edit = True
    assert any("AI 사업 계획서" in ln and "hwp_switch" in ln for ln in b.state_lines())
    assert "바꿨다" in b.switch({"doc": "AI 사업 계획서"}) and wa.bound(db, 82) == wa.bound(db, 81)


def test_switch_never_reaches_docs_outside_allowed_list(tmp_path, monkeypatch):
    """우회 막기(11-09 보안 검토): 프로젝트를 고칠 권한이 없으면(읽기만 공유 등) 다른 대화 작업본은 목록에도 없고 바꿀 수 없다.
    다른 프로젝트의 같은 이름 작업본은 권한이 있어도 고르지 못한다. 잠긴 공통 양식도 고르지 못한다."""
    from zzaimy.app import project_access as pa
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    own = wa.HwpTools(db, base, 91, "lee", "기획처", {"id": 7, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in own.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    own.start({"form": tid, "title": "AI 사업 계획서"})
    theirs = wa.bound(db, 91)
    # 읽기만 공유 — 대화 주인이 프로젝트를 고칠 수 없다(project_edit 거짓)
    ro = wa.HwpTools(db, base, 92, "kim", "기획처", {"id": 7, "name": "AI 사업"}, lambda: [])
    assert not pa.can_write(pa.access({"id": 7, "owner": "lee"}, user="kim", role="staff", dept="기획처",
                                      share={"mode": "shared", "items": [{"to": "user:kim", "level": "view"}]}))
    assert ro.work_docs() == [] and "고를 작업본이 없다" in ro.switch({"doc": "AI 사업 계획서"})
    assert "고를 작업본이 없다" in ro.switch({"doc": str(theirs)}) and wa.bound(db, 92) is None
    # 다른 프로젝트의 같은 이름 작업본 — 권한이 있어도(내 프로젝트 8) 그 파일은 목록 밖
    other = wa.HwpTools(db, base, 93, "kim", "기획처", {"id": 8, "name": "AI 사업"}, lambda: [])
    other.project_edit = True
    assert all(d["id"] != theirs for d in other.work_docs())
    assert wa.bound(db, 93) != theirs and "바꿨다" not in other.switch({"doc": f"#{theirs}"})
    # 잠긴 공통 양식은 목록에 없다
    assert all(not wa.webhwp.locked(db, d["id"]) for d in other.work_docs())


def test_current_body_sees_human_edits_after_the_first_line(tmp_path, monkeypatch):
    """사람이 절 뒤쪽(항목 끝)에 덧붙인 글을 고쳐 쓰기·덧붙이기가 본다 — 첫 줄만 같다고 옛 기록을 쓰지 않는다(11-28 시연 ③)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 81, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "예산 변경 신청서"})
    fid = wa.bound(db, 81)
    name = "절:1. 변경 사유"
    assert "썼다" in hw.write({"field": name, "text": "가) 단가 상승에 따라 변경함.\n나) 연수를 연 2회 실시함."})
    assert "연수를 연 2회" in hw.current_body(name)
    # 사람이 기안기에서 「나)」 끝에 문장을 덧붙여 저장했다(기록은 그대로)
    f = webhwp.get(db, fid)
    data = Path(f["path"]).read_bytes()
    edited, _ = ww.set_fields(data, {name: "가) 단가 상승에 따라 변경함.\n나) 연수를 연 2회 실시함. 연수 뒤에는 개선 계획을 받음."})
    Path(f["path"]).write_bytes(edited)
    assert "연수 뒤에는 개선 계획을 받음" in hw.current_body(name)
    # 덧붙이기도 사람 문장을 지우지 않는다
    assert "썼다" in hw.write({"field": name, "text": "다) 분기마다 알림.", "append": True})
    vals = ww.field_values(Path(webhwp.get(db, fid)["path"]).read_bytes())
    assert "연수 뒤에는 개선 계획을 받음" in vals[name] and "다) 분기마다 알림." in vals[name]


def test_fill_scale_slip_offers_corrected_call(tmp_path, monkeypatch):
    """40차 B 한번에: 1억 2천만 원을 12,000,000원으로 세 번 넣으려다 막혀 「확인 필요」 로 둠 — 근거대로 고친 값으로 바로 부를 인자를 보인다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 79, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "예산 변경 신청서"})
    monkeypatch.setattr(hw, "numbers_gate", lambda md: ("근거에 없는 수치: 12,000,000 [단위 셈 확인: 12,000,000 → 근거 금액 120,000,000원과 "
                                                         "자릿수만 다르다, 근거대로면 「120,000,000원」] — 모르는 값은 확인 필요") if "12,000,000" in md else None)
    out = hw.fill({"values": {"칸:사업명": "12,000,000원"}})
    assert "근거에 없는 수치라 넣지 않았다" in out and 'hwp_fill {"values": {"사업명": "120,000,000원"}}' in out


def test_missing_numbers_from_request():
    """11-26 대화 418: 작업본 절이 「가. 나. 다.」 인데 요청의 「1.1~1.3절」 로 검색만 되풀이 — 없는 번호를 알아챈다."""
    names = ["절:가. 대내외 여건 분석 및 특성화 분야 선정", "절:나. 특성화 계획 및 추진 전략", "칸:대학명"]
    assert wa.missing_numbers("Ⅰ장 1.1~1.3절을 써 줘", names) == ["1.1", "1.3", "Ⅰ"]
    assert wa.missing_numbers("집행률 43.5% 로 써 줘", names) == []
    assert wa.missing_numbers("1.1절 써 줘", ["절:1.1. 사업 개요"]) == []


def test_state_lines_show_section_order_when_numbers_differ(tmp_path, monkeypatch):
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 80, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "예산 변경 신청서"})
    db.add_chat(80, "user", "Ⅸ장 9.7~9.8절을 써 줘")
    line = next((x for x in hw.state_lines() if x.startswith("요청이 짚은 번호")), "")
    assert "「9.7」" in line and "「Ⅸ」" in line and "절 차례:" in line
    assert "절 차례:" in hw.fields({"under": "9.7"})


def test_amount_lines_convert_korean_units():
    """40차 B 한번에: 「1억 2천만 원」 을 12,000,000원으로 읽음 — 코드가 셈한 원·천원 값을 상태에 보인다."""
    out = wa.amount_lines("총 사업비는 1억 2천만 원이야. 예산은 3억 원, 홍보비 5천만 원, 인원 300명")
    assert out[0] == "「1억 2천만 원」 = 120,000,000원 = 120,000천원 = 120백만원"
    assert any(x.startswith("「3억 원」 = 300,000,000원") for x in out) and any("「5천만 원」 = 50,000,000원" in x for x in out)
    assert wa.amount_lines("집행률 43.0%, 12명") == []


def test_write_with_cell_address_goes_to_set_cells_with_gates(tmp_path, monkeypatch):
    # hwp_write 에 「표2:4,1」 을 field 로 준 것이 54요청(12-06 운영 300요청) — 거절 대신 그 칸 쓰기로 넘기고 수치 관문은 그대로 돈다
    from zzaimy.app import webhwp_edit_ops as eo
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 78, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "참가 보고서"})
    fid = wa.bound(db, 78)
    f = webhwp.get(db, fid)
    d, _ = eo.table_insert(Path(f["path"]).read_bytes(), {"values": [["본문"], ["사진을 첨부하여 자유롭게 작성"]], "at": {"after_text": "변경 사유"}})
    Path(f["path"]).write_bytes(d)
    no = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("본문")][0]["no"]
    eo.doc_tools(hw, lambda *a, **k: None)
    body = "대회에 팀 새벽코더로 참가하였다.\n\n첫날에는 오리엔테이션 뒤 역할을 나누어 개발을 시작하였다."
    out = hw.write({"field": f"표{no}:2,1", "text": body})
    assert "set_cells 로 넣었다" in out and "칸 1개에 값을 넣었다" in out
    assert "새벽코더" in eo.table_view(Path(f["path"]).read_bytes(), {"table": no, "cell": [2, 1]})
    # 수치 관문 — 근거에 없는 수는 넣지 않는다(칸 쓰기 길 그대로)
    hw.evidence = lambda: ["대회에 팀 새벽코더로 참가"]
    out2 = hw.write({"field": f"표{no}:2,1", "text": "참가자는 모두 37명이었다. 첫날 일정을 마쳤다."})
    assert out2.startswith("넣지 않았다") and "37" in out2
    # 마크다운 표가 섞이면 지금처럼 안내만
    hw.evidence = None
    out3 = hw.write({"field": f"표{no}:2,1", "text": "개요\n| 날짜 | 활동 |\n|---|---|\n| 9월 | 교실 |"})
    assert out3.startswith("쓰지 않았다") and "hwp_table_insert" in out3
    # 칸 하나씩 넣는 set_cells 가 잇달면 셋째에 한 번 「한 번에 넣기」 꼴을 알린다(12-06 운영 819·889·875)
    d, _ = eo.table_insert(Path(f["path"]).read_bytes(), {"values": [["구분", "인원"], ["가", ""], ["나", ""], ["다", ""], ["라", ""]],
                                                          "at": {"after_text": "변경 사유"}})
    Path(f["path"]).write_bytes(d)
    no2 = [x for x in eo.list_tables(eo._Doc(d)) if x["head"].startswith("구분")][0]["no"]
    hw.edit_tools._streak, hw.edit_tools._streak_told = ("", 0), set()
    outs = [hw.edit_tools.run("hwp_table_edit", {"table": no2, "op": "set_cells", "start": [r, 2], "values": [["확인 필요"]]}) for r in (2, 3, 4, 5)]
    assert "[한 번에 넣기]" not in outs[1] and "[한 번에 넣기]" in outs[2] and "[한 번에 넣기]" not in outs[3]


def _count_doc_saved(monkeypatch):
    from zzaimy.app import webhwp_coedit as ce
    seen = []
    real = ce.emit

    def spy(db, fid, kind, data, conn=None):
        if kind == "doc-saved":
            seen.append(data)
        return real(db, fid, kind, data, conn=conn)
    monkeypatch.setattr(ce, "emit", spy)
    return seen


def _fake_box_drop(monkeypatch):
    """빈 작성 상자를 뗀 것처럼: 바이트만 달라진(zip 설명 줄) 같은 문서를 돌려준다."""
    import io
    import zipfile

    def drop(data, name):
        buf = io.BytesIO(data)
        with zipfile.ZipFile(buf, "a") as z:
            z.comment = b"box-dropped"
        return buf.getvalue(), True
    monkeypatch.setattr(ww, "drop_empty_box", drop)


def test_first_write_with_box_drop_announces_new_version_once(tmp_path, monkeypatch):
    """절을 처음 쓸 때 빈 상자 떼기 저장과 표째 저장이 잇따라도 열린 화면에 「새 판」 알림은 한 번: 알림마다 편집기가
    문서를 통째로 다시 열어 쪽 사이가 하얗게 깜빡이던 것(12-07). 글만 든 절(칸 길)도 상자를 뗀 판을 한 번 알린다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 78, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "2차년도 예산 변경 신청서"})
    _fake_box_drop(monkeypatch)
    seen = _count_doc_saved(monkeypatch)
    assert "썼다" in hw.write({"field": "1. 변경 사유", "text": "1) 단가 상승\n| 비목 | 금액 |\n|---|---|\n| 기자재 | 120 |"})
    assert len(seen) == 1 and seen[0]["by"] == "AURA"
    del seen[:]
    names = [x["name"] for x in hw._fields() if x["kind"] == "절" and x["name"] != "절:1. 변경 사유"]
    if names:
        monkeypatch.setattr(hw, "_stream_plain", lambda fid, field, text: True)
        hw.write({"field": names[0], "text": "단가가 올라 일정을 바꾼다."})
        assert len(seen) == 1


def test_write_makes_missing_section_field_under_form_heading(tmp_path, monkeypatch):
    # 12-07 결과보고서: 양식에 제목 문단은 있는데 절 필드가 빠진 작업본 — 「그런 절 필드가 없다」 로 막지 않고 제목 뒤에 만들어 쓴다
    import io
    import re
    import zipfile
    from zzaimy.app import webhwp_fields as wf
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 79, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "2차년도 예산 변경 신청서"})
    f = webhwp.get(db, wa.bound(db, 79))
    raw = Path(f["path"]).read_bytes()
    name = next(x["name"] for x in ww.fields(raw) if x["kind"] == "절")
    zin = zipfile.ZipFile(io.BytesIO(raw))
    sec = next(n for n in zin.namelist() if re.match(r"Contents/section\d+\.xml$", n) and f'name="{name}"' in zin.read(n).decode())
    x = zin.read(sec).decode()
    y = re.sub(r'<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?name="%s"(?:(?!<hp:p\b).)*?</hp:p>' % re.escape(name), "", x, count=1, flags=re.S)
    Path(f["path"]).write_bytes(wf._rezip(zin, {sec: y}))
    assert name not in {x_["name"] for x_ in ww.fields(Path(f["path"]).read_bytes())}
    out = hw.write({"field": name, "text": "단가가 올라 비목을 조정한다."})
    assert "[절 자리 만듦]" in out and "썼다" in out
    vals = {x_["name"]: x_["text"] for x_ in ww.fields(Path(webhwp.get(db, f["id"])["path"]).read_bytes())}
    assert vals[name] == "단가가 올라 비목을 조정한다."
    # 제목 문단이 없는 절은 예전처럼 「그런 절 필드가 없다」
    assert "그런 절 필드가 없다" in hw.write({"field": "절:9. 없는 절", "text": "아무 글."})


def test_tidy_lines_unit_after_tbd_and_dash_spacing():
    """12-10 v4 10회차 1.1 절: 「AI데이터센터 확인 필요명으로」, 줄머리 「-정부는」·「- NCSI」 섞임."""
    from zzaimy.app.webhwp_agent import tidy_lines
    assert tidy_lines("센터 확인 필요명으로 늘고") == "센터 확인 필요로 늘고"
    assert tidy_lines("확인 필요원을 편성") == "확인 필요를 편성"
    assert tidy_lines("확인 필요개선 과제") == "확인 필요개선 과제"          # 단위로 시작하는 낱말은 그대로
    assert tidy_lines("-정부는 추진\n- NCSI 1위\n-30% 감소\n|---|---|") == "- 정부는 추진\n- NCSI 1위\n-30% 감소\n|---|---|"


def test_tidy_lines_headings_marks_and_unfenced_diagram():
    """12-10 v4 10회차 2.3·2.4 절: 「### 2.3.」 제목 겹침, 「가)영남」, 「<2.4. …>」, 울타리 없는 도식 글."""
    from zzaimy.app.webhwp_agent import tidy_lines
    t = tidy_lines("2.3. 로드맵\n### 2.3. 로드맵\n가)영남이공대학교는\n<2.4. 사업수행 의지>\n<표 7> 지원 체계")
    assert t == "2.3. 로드맵\n가) 영남이공대학교는\n2.4. 사업수행 의지\n<표 7> 지원 체계"
    d = tidy_lines("로드맵: 3단계\n열: 1단계 | 2단계\n위계: 축별\n- 학사 | 정비\n- 교육 | 설계\n끝 문단")
    assert d.startswith("```도식\n제목: 로드맵 | 3단계\n열:") and d.endswith("```\n끝 문단")
    assert "```" not in tidy_lines("단계: 이 문장은 글이다\n- 하나\n- 둘")      # 갈래 줄 하나·「|」 없는 항목은 글 그대로


def test_same_blocked_number_again_is_written_as_tbd(tmp_path, monkeypatch):
    """같은 자리에서 같은 수치가 관문에 다시 막히면 그 수치만 「확인 필요」 로 바꿔 넣는다 — 숫자 하나로 절 전체를 잃지 않게
    (12-11 v4 10회차 요청 31: 「총 9명」 에서 셈한 「위원 8명」 으로 8천 자 절을 끝내 못 씀). 근거 없는 수치는 들어가지 않는다."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 81, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "위원회 구성 시험"})
    f = webhwp.get(db, wa.bound(db, 81))
    name = next(x["name"] for x in ww.fields(Path(f["path"]).read_bytes()) if x["kind"] == "절")
    hw.evidence = lambda: ["특성화사업추진위원회는 총 19명으로 구성한다."]
    first = hw.write({"field": name, "text": "추진위원회는 총 19명이며 위원은 18명이다."})
    assert first.startswith("쓰지 않았다") and "18명" in first
    second = hw.write({"field": name, "text": "추진위원회는 총 19명으로 꾸리고 위원 18명을 둔다."})
    assert "「확인 필요」 로 바꿔 넣었다" in second and "18" in second
    body = {x["name"]: x["text"] for x in ww.fields(Path(webhwp.get(db, f["id"])["path"]).read_bytes())}[name]
    assert "확인 필요" in body and "18명" not in body and "19명" in body


def test_sub_writer_blocked_number_is_written_as_tbd_at_once(tmp_path, monkeypatch):
    """서브가 쓴 글(절 맡기기)은 메인이 직접 고칠 수 없어 수치 관문에 처음 막혀도 그 수치만 「확인 필요」 로 넣는다(12-11 v4 11회차 요청 10)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 82, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "서브 쓰기 시험"})
    f = webhwp.get(db, wa.bound(db, 82))
    name = next(x["name"] for x in ww.fields(Path(f["path"]).read_bytes()) if x["kind"] == "절")
    hw.evidence = lambda: ["참여교수는 공학계열 소속이며 총 19명이 위원회를 꾸린다."]
    out = hw.write({"field": name, "text": "위원회는 총 19명이고 참여교수 37명이 함께한다."}, by="서브")
    assert out.startswith("「") and "「확인 필요」 로 바꿔 넣었다" in out
    body = {x["name"]: x["text"] for x in ww.fields(Path(webhwp.get(db, f["id"])["path"]).read_bytes())}[name]
    assert "37명" not in body and "19명" in body


def test_mask_numbers_never_glues_tbd_to_a_word():
    """막힌 수를 「확인 필요」 로 바꿀 때 낱말에 붙은 번호면 바꾸지 않는다 — 「과제확인 필요」 같은 글이 들어가지 않게(12-12)."""
    from zzaimy.app.webhwp_agent import mask_numbers
    ev = ["위원회는 총 19명으로 구성한다."]
    assert mask_numbers("위원 18명, 총 19명", ev) == ("위원 [확인 필요], 총 19명", ["18"])
    out, bad = mask_numbers("총 19명 가운데 과제18건", ev)
    assert "과제확인 필요" not in out


def test_han_words_new_in_request():
    import io, zipfile
    from zzaimy.app import webhwp_agent as wa
    def doc(t):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("Contents/section0.xml", f"<hs:sec><hp:p><hp:run><hp:t>{t}</hp:t></hp:run></hp:p></hs:sec>")
        return b.getvalue()
    assert wa._han_words(doc("1) 规定 및 전담조직 (印)")) == {"规定"}
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw.start_bytes = (5, doc("서식 大學"))
    hw.fid = lambda: 5
    hw._doc_bytes = lambda: doc("서식 大學 1) 规定 및 정비")
    out = hw.finish_notes()
    assert out and "「规定」" in out[0] and "大學" not in out[0] and '"find": "规定"' in out[0]


def test_check_body_refuses_probe_strings():
    """칸이 써지는지 보려는 시험 글(「PLACEHOLDER_CHECK」)은 문서에 쓰지 않는다(12-13 회차 12 요청 30)."""
    from zzaimy.app import webhwp_agent as wa
    assert "시험용 글" in (wa.check_body("PLACEHOLDER_CHECK", None, 20000) or "")
    assert "시험용 글" in (wa.check_body("1) 개요\nTEST_WRITE 확인", None, 20000) or "")
    assert "시험용" not in (wa.check_body("1) NCSI 13년 연속 1위, AI_X 추진단 운영함", None, 20000) or "")   # 보통 영문 약어는 그대로
    assert wa.check_body("1) 본교는 MD 과정을 운영함", None, 20000) is None


def test_check_body_refuses_english_eval_talk_and_pipe_lines():
    """12-13 회차 12 요청 37 검수: 「월간Units」·「jointly」, 「배점 10점 평가 항목에 부합」, 세로줄로 이은 평문 로드맵."""
    from zzaimy.app import webhwp_agent as wa
    assert "영어 낱말" in wa.check_body("나) 월간Units 발행으로 공유", [], 100000)
    assert "영어 낱말" in wa.check_body("다) 타 사업 책임자와 jointly 운영", [], 100000)
    assert "평가자에게" in wa.check_body("가) 배점 10점 평가 항목에 부합하도록 설계함", [], 100000)
    assert "세로줄" in wa.check_body("사) 로드맵\n1단계 구축 | 2026~2027 | 기반", [], 100000)
    assert wa.check_body("| 구분 | 내용 |\n|---|---|\n| 가 | 나 |", [], 100000) is None
    assert wa.check_body("```도식\n열: 영역 | 과제 | 프로그램\n```\nCQI 기반 PDCA, E-mail 문의", [], 100000) is None
    assert wa.check_body("월간 jointly 소식", ["자료: jointly 프로그램"], 100000) is None


def test_check_body_refuses_caption_without_table():
    """「<표 105> …」 제목만 있고 표가 없는 본문(12-13 회차 12 요청 31·38 검수)."""
    from zzaimy.app import webhwp_agent as wa
    assert "표 제목" in wa.check_body("가) 투자 근거\n<표 105> 영역별 예산 규모\n- 교육혁신 40%", [], 100000)
    assert wa.check_body("<표 105> 영역별 예산\n| 영역 | 비율 |\n|---|---|\n| 교육 | 40% |", ["40%", "표 105"], 100000) is None


def test_name_spacing_and_total_mismatch_notes():
    """끝맺음 알림 — 띄어쓰기만 다른 같은 위원회 이름, 총수와 내역 합이 다른 문장(12-13 회차 12 요청 39 검수)."""
    from zzaimy.app import webhwp_agent as wa
    allp = ["특성화자체평가위원회가 점검한다.", "특성화자체평가위원회 운영", "특성화 자체평가위원회에 보고한다."]
    assert wa.name_spacing_variants(allp, allp[2:]) == [("특성화자체평가위원회", "특성화 자체평가위원회")]
    assert wa.name_spacing_variants(allp, ["다른 글"]) == []
    assert wa.total_mismatches(["위원회는 총 7명(위원장 1명, 교내 6명, 간사 1명)으로 구성"])
    assert wa.total_mismatches(["위원회는 총 9명(위원장 총장, 교내 6명, 교외 2명)으로 구성"]) == []


def test_tidy_escapes_marker_gap_and_subheads():
    """「\\~」 탈출은 물결표로, 번호 뒤 탭·여러 칸은 한 칸, 소제목 번호 꼴은 문서 하나로(12-14 사용자)."""
    from zzaimy.app.webhwp_agent import tidy_lines, subhead_form, unify_subheads
    assert tidy_lines("1분기(2026.3\\~5)") == "1분기(2026.3~5)"
    assert tidy_lines("1)\t본 사업은\n2)   취업률") == "1) 본 사업은\n2) 취업률"
    assert subhead_form("2.1 추진과제별 실행 계획\n본문") == "N.M"
    assert unify_subheads("4.1. 예산 편성 원칙\n5-1. 정량적 기대효과", "N.M") == "4.1 예산 편성 원칙\n5.1 정량적 기대효과"
    assert unify_subheads("증가율은 2.5 이상으로 유지하여 매년 점검하고 그 결과를 보고서로 남긴다", "N-M.").startswith("증가율")


def test_example_values_request():
    """담당자가 수치를 예시·가상으로 정한 요청만 — 「예시 표처럼」 같은 말은 아니다."""
    from zzaimy.app.webhwp_agent import example_values
    assert example_values("총사업비 5억 원(예시), 대상은 120명(예시)")
    assert example_values("시연용 가상 사업 계획서")
    assert not example_values("양식의 예시 표처럼 채워 줘")
    assert not example_values("작년 사업비로 채워 줘")


def test_new_this_request_detects_document_made_now():
    """이번 요청에서 만든 작업본이면 범위 관문을 걸지 않는다(12-14 시연: 새 양식의 요약 표·절을 범위 밖이라 막음)."""
    from zzaimy.app.webhwp_agent import HwpTools
    hw = HwpTools.__new__(HwpTools)
    hw.fid = lambda: 17
    assert not hw.new_this_request()                       # 시작 기록이 없으면 모른다
    hw.start_bytes = None
    assert hw.new_this_request()                           # 시작 때 작업본이 없었다
    hw.start_bytes = (17, b"")
    assert not hw.new_this_request()
    hw.start_bytes = (9, b"")
    assert hw.new_this_request()                           # 이번 요청에서 다른(새) 작업본으로 옮겼다


def test_pipe_lines_checks_each_block():
    """표가 든 본문이어도 표 밖의 세로줄 줄은 잡는다(12-14 「- 멘토링 | ██ | ██」)."""
    from zzaimy.app.webhwp_agent import _pipe_lines
    t = "| 구분 | 값 |\n|---|---|\n| 가 | 1 |\n\n열: 3월 | 4월 | 5월\n- 멘토링 | ██ | ██"
    got = _pipe_lines(t)
    assert "- 멘토링 | ██ | ██" in got and not any("구분" in x for x in got)
    assert _pipe_lines("| a | b |\n|---|---|\n| 1 | 2 |") == []


def test_fence_diagram_with_bulleted_kind_lines():
    """「- 단계: …」 「- - 항목」 처럼 머리표를 붙인 도식 글도 울타리로(12-14 962 흐름도가 글로 남음)."""
    from zzaimy.app.webhwp_agent import tidy_lines
    t = ("교육과정 흐름도: AI 융합 커리큘럼\n- 단계: 3단계 교육 흐름\n- 1단계 | 공통기초 | 이수 확인\n- 2단계 | 응용 | 배지\n"
         "- 열: 비교과 축\n- - 생성형 AI 교육 | 실습 중심\n- - 특강 | 현장 경험")
    out = tidy_lines(t)
    assert "```도식" in out and "\n단계: 3단계 교육 흐름" in out and "- - " not in out


def test_circled_sentence_items_under_circled_heads_become_dots():
    """① 을 소제목과 문장 항목에 함께 써 번호가 겹친 것 — 문장 항목만 「·」(12-23 v4 재회차 과제5). 문장 항목만 있으면 그대로."""
    from zzaimy.app import webhwp_agent as wa
    t = ("② 1단계 추진일정 및 학과구조 개편 연계\n"
         "① 세부프로그램은 학연산 JA교원 확보, MD과정 전담교원 배치의 3개로 구성하며, 전 분기 운영함\n"
         "③ 내·외부 재원 활용계획\n① 본 프로그램의 1단계 예산은 교육혁신 영역 내 1,484백만원임")
    out = wa.tidy_lines(t).split("\n")
    assert out[0].startswith("② 1단계") and out[2].startswith("③ 내·외부")
    assert out[1].startswith("· 세부프로그램은") and out[3].startswith("· 본 프로그램의")
    only = "① 첫째 항목은 이렇게 운영함\n② 둘째 항목은 저렇게 운영함"
    assert wa.tidy_lines(only) == only


def test_drop_md_table_removes_caption_across_blank_line():
    """겹친 표를 뺄 때 빈 줄 너머 제목 줄도 뺀다 — 제목만 남아 서브 글 전체가 막혔다(12-23 v4 재회차 요청 29)."""
    from zzaimy.app import webhwp_agent as wa
    t = "가) 정량 목표\n〈표〉 채용직결 매칭 정량 목표\n\n| 지표 | 목표 |\n|---|---|\n| 취업률 | 90% |\n나) 다음"
    out = wa.drop_md_table(t, [["지표", "목표"]], "(표69 참조)")
    assert "정량 목표\n(표69 참조)\n나) 다음" in out and "〈표〉" not in out


def test_check_body_reference_caption_is_not_orphan_caption():
    """「<표> 핵심성과지표 총괄표(표144 참조)」 는 있는 표를 가리키는 줄 — 제목만 있다며 막지 않는다(12-23 v4 재회차 요청 32). 제목만 있는 줄은 그대로 막는다."""
    from zzaimy.app import webhwp_agent as wa
    ok = "1) 핵심성과지표 선정 배경\n<표> 핵심성과지표 총괄표(표144 참조)\n가) 지표 두 개를 정함"
    assert "만 있고 표가 없다" not in (wa.check_body(ok, [ok], 5000, numbers=False) or "")
    bad = "1) 선정 배경\n<표> 핵심성과지표 총괄표\n가) 지표 두 개를 정함"
    assert "만 있고 표가 없다" in (wa.check_body(bad, [bad], 5000, numbers=False) or "")


def test_bare_markdown_table_gets_separator_and_passes_gate():
    """구분 줄만 빠진 마크다운 표는 막지 않고 쓰기 손질이 구분 줄을 넣는다(12-23 v4 재회차 요청 37). 칸 수가 다른 세로줄 줄은 그대로 막는다."""
    from zzaimy.app import webhwp_agent as wa
    t = "1) 대상별 공유\n| 대상 그룹 | 주요 수단 |\n| 구성원 | 성과공유회 |\n| 산업체 | 포럼 |\n가) 끝"
    assert "평문이 된다" not in (wa.check_body(t, [t], 5000, numbers=False) or "")
    out = wa.tidy_lines(t).split("\n")
    assert out[1] == "| 대상 그룹 | 주요 수단 |" and out[2] == "|---|---|" and out[3] == "| 구성원 | 성과공유회 |"
    lst = "1) 단계\n- 1단계 | 구축 | 검증\n- 2단계 | 확산\n"        # 이어진 목록 세로줄 줄은 쓰기가 목록으로 고친다(12-26 v4 1226 요청 28)
    assert "평문이 된다" not in (wa.check_body(lst, [lst], 5000, numbers=False) or "")
    assert "- 1단계: 구축 · 검증" in wa.tidy_lines(lst)
    bad = "1) 단계\n단계 | 구축 | 검증\n"
    assert "평문이 된다" in (wa.check_body(bad, [bad], 5000, numbers=False) or "")
    fenced = "```도식\n열:\n| 가 | 나 |\n| 다 | 라 |\n```"
    assert wa.tidy_lines(fenced) == fenced


def test_append_gate_checks_only_the_new_text(tmp_path, monkeypatch):
    """덧붙이기는 새 글만 관문을 지난다 — 절에 이미 있는 「- STEP 1 | … | …」 줄로 덧붙이기가 다섯 번 막혔다(12-24 v4 회차 요청 14)."""
    app = _setup(tmp_path, monkeypatch)
    db, base = app.state.db, Path(app.state.data_dir)
    wt.ensure_all(db, base)
    hw = wa.HwpTools(db, base, 82, "kim", "기획처", {"id": 1, "name": "AI 사업"}, lambda: [])
    tid = next(line.split()[0] for line in hw.forms({"query": "예산 변경"}).splitlines() if "예산 변경" in line)
    hw.start({"form": tid, "title": "예산 변경 신청서"})
    fid = wa.bound(db, 82)
    name = "절:1. 변경 사유"
    f = webhwp.get(db, fid)
    edited, _ = ww.set_fields(Path(f["path"]).read_bytes(), {name: "가) 단가 상승.\n- STEP 1 | 여건 분석 | 수요 확인\n- STEP 2 | 의견수렴 | 설문"})
    Path(f["path"]).write_bytes(edited)
    assert "썼다" in hw.write({"field": name, "text": "나) 분기마다 알림.", "append": True})
    assert "평문이 된다" in hw.write({"field": name, "text": "다) 단계 | 내용 | 비고", "append": True})
    src = (Path(wa.__file__).parent / "main.py").read_text(encoding="utf-8")
    pick = src[src.index("        def pick_found(want: str)"):]
    pick = pick[:pick.index("\n        def ", 10)]
    assert "pd_n = [d for d in mats().past_docs(forms=True) if int(d[\"id\"]) == did_" in pick


def test_name_spacing_note_scopes_fix_to_changed_section(monkeypatch):
    """띄어쓰기 맞추기 제안은 이번에 바뀐 절로 — 「scope: all」 이 요청 범위 밖에 걸려 막혔다(12-24 v4 회차 요청 31)."""
    from zzaimy.app import webhwp_agent as wa, webhwp_write as ww
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw.fid = lambda: 1
    hw.start_bytes = (1, b"old")
    hw._doc_bytes = lambda: b"new"
    paras = {b"old": ["특성화 사업추진위원회 운영", "특성화 사업추진위원회 보고"],
             b"new": ["특성화 사업추진위원회 운영", "특성화 사업추진위원회 보고", "특성화사업추진위원회가 심의한다."]}
    monkeypatch.setattr(wa, "_doc_paras", lambda b: paras[b])
    monkeypatch.setattr(wa, "_han_words", lambda b: set())
    vals = {b"old": {"절:1. 추진체계": "", "절:2. 계획": "특성화 사업추진위원회 운영"},
            b"new": {"절:1. 추진체계": "특성화사업추진위원회가 심의한다.", "절:2. 계획": "특성화 사업추진위원회 운영"}}
    monkeypatch.setattr(ww, "field_values", lambda b: vals[b])
    got = " ".join(hw.finish_notes())
    assert '"scope": {"field": "1. 추진체계"}' in got and '"scope": "all"' not in got


def test_optional_diagram_wording_is_not_a_requirement():
    """「그림, 도표 등 활용 가능」「자율적으로 작성 가능」 은 도식 요구가 아니다 — 요청마다 「도식 없음」 이 되풀이됐다(12-24 v4 회차).
    「그림 또는 도표로 대학 기구표 제시」「추진체계를 도식화하여」 같은 지시는 그대로 요구다."""
    from zzaimy.app import webhwp_agent as wa
    assert "도식" not in wa.needs_of("1) 교과목 현황 기재 2) 교육내용 간략히 3) 그림, 도표 등 활용 가능")
    assert "도식" not in wa.needs_of("4) 연계 방안 기술 5) 그림 또는 도표 등을 활용하여 자율적으로 작성 가능")
    assert "도식" in wa.needs_of("1) 그림 또는 도표로 대학 기구표 제시")
    assert "도식" in wa.needs_of("1) 표 서식 수정 가능 2) 사업추진체계를 도식화하여 전체적인 파악이 용이하도록 작성 3) 그림 또는 도표 등을 활용하여 자율적으로 작성 가능")
    assert wa.needs_of("추진 체계도를 제시하고, 필요시 표 활용") == ["표", "도식"]


def test_name_spacing_prefers_source_document_form():
    """띄어쓰기만 다른 이름은 자료에 쓰인 꼴로 맞춘다 — 작업본 다수결로 요청마다 거꾸로 맞췄다(12-26 v4 1225 요청 31·36)."""
    from zzaimy.app import webhwp_agent as wa_
    paras = ["특성화 사업추진위원회 심의", "특성화 사업추진위원회 의결", "특성화사업추진위원회 운영"]
    assert wa_.name_spacing_variants(paras, paras[2:])[0] == ("특성화 사업추진위원회", "특성화사업추진위원회")
    assert wa_.name_spacing_variants(paras, paras[2:], "특성화사업추진위원회")[0] == ("특성화사업추진위원회", "특성화 사업추진위원회")


def test_internal_table_number_becomes_caption(monkeypatch):
    """본문의 「표101 참조」 는 편집기 안쪽 번호 — 그 표 앞 표 제목 번호 〈표 71〉 로, 제목이 없으면 그대로(12-27 v4 1227 요청 24)."""
    from types import SimpleNamespace
    from zzaimy.app import webhwp_agent as wa, webhwp_edit_ops as eo, webhwp
    sec = "글 &lt;표 71&gt; 과제5 전환 구조 <tbl/> 글 <tbl/>"
    s1 = sec.index("<tbl/>"); s2 = sec.rindex("<tbl/>")
    monkeypatch.setattr(eo, "_Doc", lambda data: SimpleNamespace(secs={"s0": sec}))
    monkeypatch.setattr(eo, "list_tables", lambda doc: [{"no": 101, "sec": "s0", "s": s1, "e": s1 + 6}, {"no": 102, "sec": "s0", "s": s2, "e": s2 + 6}])
    monkeypatch.setattr(webhwp, "get", lambda db, fid: {"path": __file__})
    tools = SimpleNamespace(db=None)
    out = wa.HwpTools._table_refs(tools, 1, "전환 구조는 표101 참조임. 목표는 (표102 참조). <표 3> 은 그대로.")
    assert out == "전환 구조는 〈표 71〉 참조임. 목표는 (표102 참조). <표 3> 은 그대로."


def test_tidy_drops_parenthesized_check_arithmetic():
    """괄호 속 검산식만 지운다 — 결과 수와 일반 괄호 글은 그대로(12-27 v4 1227 격차 분석)."""
    from zzaimy.app import webhwp_agent as wa
    assert wa.tidy_lines("91명(2,161−2,070=91) 순감함.") == "91명 순감함."
    assert wa.tidy_lines("104백만원 중 50%(52÷104×100=50)를 차지함.") == "104백만원 중 50%를 차지함."
    assert wa.tidy_lines("합계 96,000천원(84,000+12,000=96,000천원)임.") == "합계 96,000천원임."
    assert wa.tidy_lines("정원 627명(2028학년도 기준)임.") == "정원 627명(2028학년도 기준)임."
    assert wa.tidy_lines("중도탈락률 = 174/2,139×100 = 8.1%") == "중도탈락률 = 174/2,139×100 = 8.1%"


def test_finish_notes_flag_new_english_words_in_cells():
    """표 칸으로 넣은 글의 영어 낱말(「50개cumulative」)도 끝맺음 점검이 짚는다 — 절 관문을 지나지 않는 길(12-29 v4 1230 요청 33)."""
    import io, zipfile
    from zzaimy.app import webhwp_agent as wa
    def doc(*ps):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("Contents/section0.xml", "<hs:sec>" + "".join(f"<hp:p><hp:run><hp:t>{t}</hp:t></hp:run></hp:p>" for t in ps) + "</hs:sec>")
        return b.getvalue()
    hw = wa.HwpTools.__new__(wa.HwpTools)
    hw.start_bytes = (5, doc("서식 PDCA 체계"))
    hw.fid = lambda: 5
    hw._doc_bytes = lambda: doc("서식 PDCA 체계", "연차별 15→50개cumulative 확보로 채용 풀 확대")
    got = " ".join(hw.finish_notes())
    assert "「cumulative」" in got and "PDCA" not in got
