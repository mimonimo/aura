"""작은 일마다 문서 전체를 다시 훑지 않는지 — 12-10: 칸 하나 저장 60초(split_tables), hwp_map 33초(표마다 _open),
수치 관문 금액 셈(숫자마다 줄 전체)이 모두 같은 꼴이었다. 실물 문서는 저장소에 둘 수 없어 부른 횟수로 지킨다."""
from zzaimy.app import webhwp_edit_ops as eo
from zzaimy.app import webhwp_flow as fl
from zzaimy.app import webhwp_write as ww
from tests.test_webhwp_edit_ops import _doc


def _many_tables(n=6):
    d = _doc()
    for i in range(n):
        d, _ = eo.table_insert(d, {"values": [["구분", "금액(천원)"], [f"항목{i}", f"{i * 1000:,}"]], "at": {"after_text": "변경 사유"}})
    return d


def test_form_map_opens_document_once(monkeypatch):
    d = _many_tables()
    calls = []
    real = fl.unflow_xml
    monkeypatch.setattr(fl, "unflow_xml", lambda x, h: (calls.append(1), real(x, h))[1])
    ww._OPENED.clear()
    eo.form_map(d, {})
    secs = sum(1 for n in __import__("zipfile").ZipFile(__import__("io").BytesIO(d)).namelist() if ww._SEC.search(n))
    assert len(calls) <= 2 * secs                 # 표 수만큼(표마다 문서 전체) 풀지 않는다


def test_split_tables_second_pass_skips_unchanged_sections(monkeypatch):
    d, _ = ww.split_tables(_many_tables())
    ww._NOOP_SECS.clear()
    ww.split_tables(d)
    calls = []
    real = ww._split_tables_xml
    monkeypatch.setattr(ww, "_split_tables_xml", lambda x, a: (calls.append(1), real(x, a))[1])
    ww.split_tables(d)
    assert calls == []


def test_scaled_values_linear_on_one_long_line():
    import time
    from zzaimy.verify.numbers import scaled_values
    line = " ".join(f"| 항목 | {i * 1000:,} |" for i in range(4000))      # 줄바꿈 없는 긴 글(작업본 평문 꼴)
    t = time.monotonic()
    scaled_values(line)
    assert time.monotonic() - t < 5               # 숫자마다 줄 전체를 다시 세면 수십 초


def test_context_check_linear_on_one_long_line():
    """12-10 v4 10회차 요청 16: 수치 맥락 대조가 숫자마다 줄바꿈 없는 근거 글 전체를 앞뒤로 훑어 관문 352초."""
    import time
    from zzaimy.verify import numbers as n
    n._occ_one.cache_clear()
    ev = [" ".join(f"항목{i} 참여 {i % 50}명 {i}회 운영" for i in range(4000))]
    t = time.monotonic()
    n.mask_unsupported("참여 학생 4명이 12회 운영함", ev, context=True)
    assert time.monotonic() - t < 5


def test_hwp_depts_built_once_per_request(monkeypatch):
    """12-10 문서함 24~41초: 파일마다 권한을 볼 때 부서 목록(관리자는 설정 표 전체 훑기)을 새로 만들었다 — 한 요청에서 한 번."""
    from types import SimpleNamespace
    from zzaimy.app import user_admin, webhwp_routes as wr
    calls = []
    monkeypatch.setattr(user_admin, "known_depts", lambda *a, **k: calls.append(1) or ["기획처"])
    monkeypatch.setattr(wr, "_mine", lambda r: "")
    monkeypatch.setattr(wr, "_base", lambda r: __import__("pathlib").Path("/nonexistent"))
    req = SimpleNamespace(state=SimpleNamespace(role="dev", user="zzdev", dept=""),
                          app=SimpleNamespace(state=SimpleNamespace(db=None, data_dir=None, accounts={})))
    a = wr._depts(req)
    for _ in range(50):
        assert wr._depts(req) == a
    assert len(calls) == 1


def test_settings_prefixed_reads_only_matching(tmp_path):
    from zzaimy.app.db import Database
    db = Database(tmp_path / "t.db")
    db.set_setting("google_root:기획처", "x")
    db.set_setting("google_account_dept:산학", "y")
    db.set_setting("googlexroot:가짜", "z")                   # 「_」 는 아무 글자가 아니라 밑줄 그대로
    db.set_setting("webhwp_meta:1", "{}")
    assert db.settings_prefixed("google_root:", "google_account_dept:") == {"google_root:기획처": "x", "google_account_dept:산학": "y"}
    assert db.settings_prefixed() == {}
