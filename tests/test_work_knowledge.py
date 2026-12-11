"""작업 방법 지식(12-12) — 확정만 꺼내 쓰고, 다시 보기의 작업 방법은 후보로 쌓여 거듭 나오면 확정, 화면은 개발자만."""
from zzaimy.app import work_knowledge as wk


def test_seed_lookup_and_matching(tmp_path):
    assert wk.seed(tmp_path) == len(wk.SEED) and wk.seed(tmp_path) == 0          # 한 번만
    got = wk.lines(tmp_path, "2.1 비전이랑 목표 써 줘")
    assert "번호만 준 요청" in got and "소제목" in got
    assert "서식 표가 있으면" not in got                                           # 「목표」 의 「표」 로 표 규칙이 딸려 오지 않는다
    assert "rebuild" in wk.lines(tmp_path, "4.1 1차년도 세부 산출내역 채워 줘")
    assert "점검 요청은 문서를 바꾸지 않고" in wk.lines(tmp_path, "목표값이 맞는지 확인해 줘")


def test_review_methods_become_candidates_then_confirmed(tmp_path):
    rec = lambda i: {"session": i, "at": f"t{i}", "request": "과제 써 줘", "methods": ["프로그램별 추진계획은 연차별 표를 먼저 두고 아래에 단계별 글을 쓴다"]}
    wk.ingest_reviews(tmp_path, [rec(1)])
    assert wk.lines(tmp_path, "과제 써 줘") == ""                                  # 후보는 꺼내 쓰지 않는다
    wk.ingest_reviews(tmp_path, [rec(1)])                                          # 같은 요청은 한 번만 센다
    assert wk.load(tmp_path)["nodes"][0]["seen"] == 1
    wk.ingest_reviews(tmp_path, [rec(2), rec(3)])
    n = wk.load(tmp_path)["nodes"][0]
    assert n["seen"] == 3 and n["status"] == "확정" and "연차별 표" in wk.lines(tmp_path, "과제 써 줘")
    assert wk.set_status(tmp_path, n["id"], "보류") and wk.lines(tmp_path, "과제 써 줘") == ""


def test_page_is_dev_only(tmp_path):
    from fastapi.testclient import TestClient
    from tests.test_accounts import _app, _login
    app = _app(tmp_path)
    app.state.accounts["kim"] = app.state.new_account("kim", "pass-12345678", "staff")
    app.state.accounts["dv"] = app.state.new_account("dv", "pass-12345678", "dev")
    c = TestClient(app)
    _login(c, "kim", "pass-12345678")
    assert c.get("/dev/work-knowledge", follow_redirects=False).status_code in (303, 403, 404)
    d = TestClient(app)
    _login(d, "dv", "pass-12345678")
    page = d.get("/dev/work-knowledge")
    assert page.status_code == 200 and "작업 방법 지식" in page.text and "번호만 준 요청" in page.text   # 앱 시작 때 넣은 확정 지식
    nid = wk.load(app.state.data_dir)["nodes"][0]["id"]
    c.post(f"/dev/work-knowledge/{nid}", data={"status": "보류"}, follow_redirects=False)
    assert wk.load(app.state.data_dir)["nodes"][0]["status"] == "확정"            # 일반 계정은 바꾸지 못한다
    d.post(f"/dev/work-knowledge/{nid}", data={"status": "보류"}, follow_redirects=False)
    assert wk.load(app.state.data_dir)["nodes"][0]["status"] == "보류"
