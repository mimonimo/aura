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
    monkeypatch.setattr(pd, "agent_doc_ids", lambda db_, sids: [(2, ""), (3, ""), (5, "")])
    g = pd.collect(db, None, 9)
    assert [d["id"] for d in g["rules"]] == [1, 2]
    assert [d["id"] for d in g["attached"]] == [4]
    assert [d["id"] for d in g["reference"]] == [3, 5]   # 검색으로 만난 다른 사업 지침은 참고


def test_library_search_hits_are_weak():
    from zzaimy.app.drafting import Materials as DraftMaterials
    m = DraftMaterials.__new__(DraftMaterials)
    m.sink = []
    m._sink([{"doc_id": 7, "title": "t", "text": "x"}], "문서함 검색")
    m._sink([{"doc_id": 8, "title": "t", "text": "x"}], "프로젝트 문서")
    assert [s["weak"] for s in m.sink] == [True, False]
