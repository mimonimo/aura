"""어휘 색인 수(n·df)는 색인이 바뀔 때까지 기억한다 — 10분마다 다시 세던 것(질문마다 0.4~2.3초, 12-19)."""
from zzaimy.app import grant_lex


def test_counts_kept_until_index_changes(monkeypatch):
    monkeypatch.setattr(grant_lex, "_COUNTS", {})
    calls = []

    def count():
        calls.append(1)
        return len(calls)
    assert grant_lex._counted(("df", "db", "교육"), (1, 0, 0), count) == 1
    assert grant_lex._counted(("df", "db", "교육"), (1, 0, 0), count) == 1      # 색인 그대로 — 다시 세지 않는다
    assert grant_lex._counted(("df", "db", "교육"), (2, 0, 0), count) == 2      # 넣기가 늘었다 — 다시 센다
    assert len(calls) == 2


def test_counts_fall_back_to_ttl_without_token(monkeypatch):
    monkeypatch.setattr(grant_lex, "_CACHE", {})
    n = []
    assert grant_lex._counted(("n", "x"), None, lambda: n.append(1) or 7) == 7
    assert grant_lex._counted(("n", "x"), None, lambda: n.append(1) or 8) == 7  # 10분 기억(예전 규칙)
