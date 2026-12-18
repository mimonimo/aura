"""pgvector 조밀 검색 — 계정 조건은 색인 뒤 문서 목록으로 거르고, 색인이 같은 벡터 무더기에 갇히면 정확 검색으로(12-19)."""
from zzaimy.app import grant_search as gs


def test_collapsed_detects_duplicate_cluster():
    assert gs._collapsed([-0.4963] * 20, 20)
    assert not gs._collapsed([-0.6 + i * 0.003 for i in range(20)], 20)
    assert not gs._collapsed([-0.5, -0.5], 20)          # 몇 개뿐이면 판단하지 않는다


class _Conn:
    def __init__(self, ok_docs, rows):
        self.ok_docs, self.rows, self.sql = ok_docs, rows, []

    def execute(self, sql, args=()):
        self.sql.append(sql)
        conn = self

        class _R:
            def fetchall(self_):
                if sql.startswith("SELECT d.id FROM documents"):
                    return [(d,) for d in conn.ok_docs]
                return conn.rows[:args[-1]]
        return _R()


def test_overfetch_filters_by_allowed_docs():
    rows = [(100 + i, i % 3, -0.9 + i * 0.01) for i in range(30)]
    c = _Conn({0, 1}, rows)
    got = gs._dense_pg_overfetch(c, "[0]", 5, " AND 1=1", [])
    assert got and all(rows[cid - 100][1] in {0, 1} for cid in got)
    assert got == sorted(got, key=lambda cid: rows[cid - 100][2])


def test_overfetch_gives_up_when_collapsed_or_empty():
    assert gs._dense_pg_overfetch(_Conn({0}, [(i, 0, -0.5) for i in range(200)]), "[0]", 20, "", []) is None
    assert gs._dense_pg_overfetch(_Conn(set(), [(1, 0, -0.5)]), "[0]", 5, "", []) == []
