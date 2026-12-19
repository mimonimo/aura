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


class _RepConn:
    """대표 색인(scripts/245) — 색인은 대표만 돌려주고, rep_id 로 같은 벡터 조각을 펼친다."""
    def __init__(self, ok_docs, reps, members):
        self.ok_docs, self.reps, self.members = ok_docs, reps, members

    def execute(self, sql, args=()):
        conn = self

        class _R:
            def fetchone(self_):
                return (1,)

            def fetchall(self_):
                if sql.startswith("SELECT d.id FROM documents"):
                    return [(d,) for d in conn.ok_docs]
                if "rep_id = ANY" in sql:
                    want = set(args[0])
                    return [m for m in conn.members if m[2] in want]
                assert "rep_id IS NULL" in sql
                return conn.reps[:args[-1]]
        return _R()


def test_overfetch_expands_representatives_and_filters_after(monkeypatch):
    monkeypatch.setitem(gs._PG_REP, "v", True)
    # 대표 1(문서 9, 범위 밖)에 묶인 조각 2·3(문서 0) — 대표가 범위 밖이어도 묶인 조각은 나온다, 거리는 대표와 같다
    reps = [(1, 9, -0.9), (4, 0, -0.8), (5, 1, -0.7)]
    members = [(2, 0, 1), (3, 0, 1), (6, 9, 4)]
    got = gs._dense_pg_overfetch(_RepConn({0, 1}, reps, members), "[0]", 4, "", [])
    assert got == [2, 3, 4, 5]


class _SmallConn:
    """좁은 범위 — 범위 안 조각 수를 세고, 적으면 색인 없이 그 문서들의 조각만 정확히 정렬한다(계정 조건은 문서 목록으로 이미 걸렀다)."""
    def __init__(self):
        self.sql = []

    def execute(self, sql, args=()):
        self.sql.append((sql, args))

        class _R:
            def fetchone(self_):
                return (120,)

            def fetchall(self_):
                if sql.startswith("SELECT d.id FROM documents"):
                    return [(1,), (2,), (3,)]
                return [(11,), (12,)]
        return _R()


def test_rep_small_scope_sorts_only_allowed_docs():
    c = _SmallConn()
    got = gs._dense_pg_rep(c, "[0]", 5, " AND x", [], {2, 3, 99}, None)
    assert got == [11, 12]
    last_sql, last_args = c.sql[-1]
    assert "doc_id = ANY(?)" in last_sql and "rep_id" not in last_sql and last_args[0] == [2, 3]
    assert not any("hnsw" in s for s, _a in c.sql)       # 좁은 범위는 색인을 거치지 않는다
