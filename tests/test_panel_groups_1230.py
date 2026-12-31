"""문서 패널 갈래 — 공고·규정은 기준 문서, 에이전트가 읽은 일반 문서는 참고 문서(12-30 점검)."""
from zzaimy.app import project_documents as pd


class FakeDB:
    def __init__(self, docs, files, sources):
        self.docs, self.files, self.sources = docs, files, sources

    def get_document(self, did):
        return self.docs.get(did)

    def list_documents(self, project_id=None):
        return []

    def list_files(self, kind=None, session_id=None, **_):
        return [f for f in self.files if f["kind"] == kind and f["session_id"] == session_id]

    def get_project_criteria_ids(self, pid):
        return []


def test_collect_routes_criteria_to_rules(monkeypatch):
    docs = {1: {"id": 1, "kind": "announcement"}, 2: {"id": 2, "doc_type": "regulation"},
            3: {"id": 3, "kind": "plan"}, 4: {"id": 4, "kind": "report"}, 5: {"id": 5, "kind": "guideline"}}
    db = FakeDB(docs, [{"kind": "attachment", "session_id": 9, "doc_id": 1}, {"kind": "attachment", "session_id": 9, "doc_id": 4}], [])
    monkeypatch.setattr(pd, "visible", lambda d, **k: True)
    monkeypatch.setattr(pd, "agent_doc_ids", lambda db_, sids: [(2, "에이전트가 읽음|답에 인용"), (3, ""), (5, "")])
    g = pd.collect(db, None, 9)
    assert [d["id"] for d in g["rules"]] == [1, 2]       # 답이 짚은 규정은 기준
    assert [d["id"] for d in g["attached"]] == [4]
    assert [d["id"] for d in g["reference"]] == [3, 5]   # 검색으로 만난 다른 사업 지침은 참고


def test_read_but_uncited_regulation_is_reference_and_copies_hidden(monkeypatch):
    docs = {10: {"id": 10, "doc_type": "regulation", "kind": "regulation", "filename": "영남이공대학교 교직원 명예퇴직수당 지급 규정 · 2019년 12월 12일"},
            11: {"id": 11, "doc_type": "grant", "kind": "regulation", "filename": "4-19 교직원 명예퇴직수당 지급 규정"},
            12: {"id": 12, "doc_type": "regulation", "kind": "regulation", "filename": "영남이공대학 명예교수 임용 규정 · 2010년 11월 25일"}}
    db = FakeDB(docs, [], [])
    monkeypatch.setattr(pd, "visible", lambda d, **k: True)
    monkeypatch.setattr(pd, "agent_doc_ids", lambda db_, sids: [(10, "답에 인용"), (11, "사업 문서"), (12, "에이전트가 읽음")])
    g = pd.collect(db, None, 9)
    assert [d["id"] for d in g["rules"]] == [10]
    assert [d["id"] for d in g["reference"]] == [12]     # 사본(4-19 …)은 숨기고, 읽기만 한 규정은 참고


def test_cited_matches_title_core():
    assert pd.cited("4-19 교직원 명예퇴직수당 지급 규정", "《영남이공대학교 교직원 명예퇴직수당 지급 규정》 제3조")
    assert not pd.cited("2019년도 사회맞춤형 인재양성 유공자 표창 계획", "명예퇴직수당은 3억 1,500만 원")


def test_library_search_hits_are_weak():
    from zzaimy.app.drafting import Materials as DraftMaterials
    m = DraftMaterials.__new__(DraftMaterials)
    m.sink = []
    m._sink([{"doc_id": 7, "title": "t", "text": "x"}], "문서함 검색")
    m._sink([{"doc_id": 8, "title": "t", "text": "x"}], "프로젝트 문서")
    assert [s["weak"] for s in m.sink] == [True, False]


def test_cited_accepts_shortened_names():
    assert pd.cited("영남이공대학교 교직원 명예퇴직수당 지급 규정 · 2019년 12월 12일", "같은 규정 별표에 따라 명예퇴직수당 규정 제3조를 보면")
    assert not pd.cited("영남이공대학교 직원인사 규정 · 2022년 03월 24일", "영남이공대학교 교원인사 규정 제5조")
    assert not pd.cited("영남이공대학 명예교수 임용 규정", "명예퇴직수당 규정")


def test_cited_titles_prefers_closest_name():
    ts = ["영남이공대학교 교원인사 규정 · 2023년05월25일", "영남이공대학교 외국인교원 인사 규정 · 2015년 09월 24일",
          "영남이공대학교 교직원 명예퇴직수당 지급 규정 · 2019년 12월 12일"]
    got = pd.cited_titles(ts, "교원인사 규정 제5조와 명예퇴직수당 규정 별표에 따라")
    assert got == {ts[0], ts[2]}
    import time
    t = time.time()
    pd.cited_titles(ts, "가" * 30000 + " 규정")
    assert time.time() - t < 1
