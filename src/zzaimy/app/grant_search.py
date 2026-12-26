"""사업 문서 계열 검색 — 국고 사업 문서(계획서·실적보고서·평가·지침 …)의 조각을 찾는다(ADR-0049).

절대 규칙 6: 문서 계열을 단일 색인으로 합치지 않는다 — 규정 계열(regulation_chunks·chunk_embeddings.npz)과 따로 둔다.
들어온 길(DGX 원본 동기화·DGX 가벼운 처리·문서함 업로드·채팅 첨부)과 상관없이 문서함의 업무 문서(국고사업·일반 행정) 조각은 모두 이 색인에 — 채용·입학(지원자 개인정보가 많은 서류)은 넣지 않는다 —
들어간다 — 1분 주기 동기화(scripts/170 --quick)가 새 조각만 임베딩해 덧붙인다(build_increment).

순서(에이전트 리즈닝 앞 단계와 같은 꼴, graph/retrieve):
  ① 그래프로 질문의 사업·연차·갈래를 좁힌다 — 그 사업 문서들의 조각만 후보(사업을 못 찾으면 전체)
  ② 후보 안에서 어휘(Kiwi 명사·희소 가중) 순위와 임베딩(Embed v2, 규정 계열과 같은 모델) 순위를 RRF 로 섞는다
  ③ 상위 조각을 사업 > 연차 > 문서 > 절 경로와 함께 낸다
열람: 문서의 access_level 이 public 이거나 본인 소유만(규정 계열과 같은 원칙, 절대 규칙 4 — 검색 단계에서 거른다).
"""

from __future__ import annotations

import contextvars
import json
import os
import re
import logging
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from zzaimy.app import paths as _paths

log = logging.getLogger(__name__)
INDEX = _paths.index_npz().parent / "grant_embeddings.npz"
TEXT_KINDS = ("text", "table", "image_text")
TOP_K = 60
LEX_KEEP = int(os.environ.get("ZZAIMY_GRANT_LEX_KEEP", "1"))   # 섞은 순위에 늘 남기는 어휘 상위 조각 수(173: 1 이 정답 문서@5 63.7%·짝 91.2%, 0 은 62.5%·93.8%, 3 은 62.5%·88.7% — 회차 차이 ±4pt 안)
# 어휘 축 가중(RRF) — 규정 검색의 0.4 를 그대로 쓰면 드문 낱말(사업 이름·고유명사)로 어휘 1위인 조각이 임베딩 후보 60개 뒤로 밀려 빠진다.
# 값은 scripts/173 비교로 정한다(ZZAIMY_GRANT_LEX_W)
def _lex_w() -> float:
    try:
        return float(os.environ.get("ZZAIMY_GRANT_LEX_W", "0.4"))
    except ValueError:
        return 0.4
_lock = threading.Lock()
_cache: dict = {"mtime": None, "ids": None, "vecs": None}

# 그래프 단계 실험 스위치 — 운영 기본("")은 그래프 단계(이름 맞추기, ZZAIMY_GRAPH_READ=1 이면 27B 읽기)를 그대로 쓴다.
# "fulltext": 그래프 단계를 끈다(사업 좁히기·그래프 절·관계 근거 없이 전체 조각에서 어휘+임베딩만) — 풀텍스트 RAG 대조군.
# "graph": 운영 기본과 같다(실험 기록에 이름만 남긴다). "graph_read": 그래프 단계에서 질문을 27B 로 읽는다(측정용 강제).
# 비교 실험(scripts/188)과 관리자 대화의 실험 선택에서만 바꾼다.
GRAPH_MODES = ("", "fulltext", "graph", "graph_read")
GRAPH_MODE: contextvars.ContextVar[str] = contextvars.ContextVar("grant_graph_mode", default="")


@contextmanager
def graph_mode(mode: str | None):
    """이 블록 안의 사업 문서 검색(답변·문서 에이전트가 부르는 것까지)을 실험 모드로. 모르는 값이면 운영 기본."""
    token = GRAPH_MODE.set(mode if mode in GRAPH_MODES else "")
    try:
        yield
    finally:
        GRAPH_MODE.reset(token)


def _text(c: dict) -> str:
    if c.get("kind") == "table":
        from zzaimy.app.render import table_text
        try:
            return table_text(c.get("content") or "", keep_blanks=True)   # 가려 넣은 조각 읽기 — 빈 칸 자리 지킴
        except Exception:
            return str(c.get("content") or "")
    return str(c.get("content") or "")


def corpus(db, doc_ids: set[int] | None = None, user: str | None = None, depts: list[str] | None = None) -> list[dict]:
    """사업 문서 조각 — 글이 있는 조각만, 열람 가능한 문서만(+ RAG 공간의 부서)."""
    dsql, dargs = _access(None, depts)
    q = ("SELECT c.id, c.doc_id, c.seq, c.kind, c.content, d.filename, d.owner, d.access_level FROM doc_chunks c"
         " JOIN documents d ON d.id = c.doc_id WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed' AND c.kind IN (?, ?, ?)" + dsql)
    with db._conn() as conn:
        rows = conn.execute(q, (*TEXT_KINDS, *dargs)).fetchall()
    out = []
    for r in rows:
        did = int(r[1])
        if doc_ids is not None and did not in doc_ids:
            continue
        if user is not None and (r[7] or "public") != "public" and (r[6] or "") != user:
            continue
        c = {"id": int(r[0]), "doc_id": did, "seq": int(r[2]), "kind": r[3], "filename": r[5]}
        c["content"] = _text({"kind": r[3], "content": r[4]})
        out.append(c)
    return out


PREV = INDEX.with_suffix(".prev.npz")


def _read(path: Path):
    import numpy as np
    with np.load(path) as z:
        ids, vecs = z["ids"], z["vectors"]
    if vecs.ndim != 2 or len(ids) != len(vecs):
        raise ValueError(f"색인 모양이 맞지 않음: ids {len(ids)} · vectors {vecs.shape}")
    return ids, vecs


def _check(path: Path) -> int:
    """색인 파일 검사(벡터 본체는 읽지 않는다) — 번호 배열과 벡터 머리의 모양, 벡터 본체 길이가 맞는지. 조각 수를 돌려준다.

    수 GB 색인을 검사하려고 통째로 다시 읽으면 메모리가 모자라므로 머리와 길이만 본다."""
    import zipfile

    import numpy as np
    with zipfile.ZipFile(path) as zf:
        with zf.open("ids.npy") as f:
            ids = np.lib.format.read_array(f)
        info = zf.getinfo("vectors.npy")
        with zf.open(info) as f:
            version = np.lib.format.read_magic(f)
            reader = np.lib.format.read_array_header_1_0 if version == (1, 0) else np.lib.format.read_array_header_2_0
            shape, _fortran, dtype = reader(f)
            head = f.tell()
    if len(shape) != 2 or shape[0] != len(ids):
        raise ValueError(f"색인 모양이 맞지 않음: ids {len(ids)} · vectors {shape}")
    if info.file_size - head < shape[0] * shape[1] * np.dtype(dtype).itemsize:
        raise ValueError("색인 벡터 본체가 잘렸음")
    return int(len(ids))


def _load():
    """색인 읽기 — 깨졌으면 직전 정상본(.prev), 그것도 없으면 (None, None)(검색은 어휘 단독으로 계속)."""
    if not INDEX.exists():
        return None, None
    mt = INDEX.stat().st_mtime
    with _lock:
        if _cache["mtime"] != mt:
            try:
                ids, vecs = _read(INDEX)
            except Exception as e:
                log.warning("사업 문서 색인 읽기 실패(%s) — 직전 정상본으로", type(e).__name__)
                try:
                    ids, vecs = _read(PREV)
                except Exception:
                    return None, None
            _cache.update(mtime=mt, ids=ids, vecs=vecs)
        return _cache["ids"], _cache["vecs"]


def _encode(texts: list[str], timeout: float | None = None):
    """토르의 임베딩 서비스(Embed v2, 규정 계열·질의와 같은 모델). 없으면 예외 — 부르는 쪽이 어휘 단독으로 간다."""
    from zzaimy.app.embed_search import remote_vectors
    v = remote_vectors(texts, timeout=timeout)
    if v is None:
        raise RuntimeError("임베딩 서비스 없음")
    return v


BATCH_TIMEOUT = 90.0   # 묶음 색인 — 토르가 검토·판독으로 바쁘면 64조각에 질의 기본값(8초)을 넘긴다


def _encode_batch(texts: list[str]):
    """묶음 임베딩 — 실패하면 반으로 나눠 다시. 한 조각만 남아도 실패하면 그 자리는 None(색인에서 빼고 다음 회차에 다시)."""
    try:
        return list(_encode(texts, timeout=BATCH_TIMEOUT))
    except RuntimeError:
        if len(texts) == 1:
            return [None]
        mid = len(texts) // 2
        return _encode_batch(texts[:mid]) + _encode_batch(texts[mid:])


_PG_DIM: dict[str, int | None] = {"n": None}   # pgvector 색인의 벡터 차원(모델 교체 감지)
PG_EF_SEARCH = 300          # 측정(scripts/178): ef 300 에서 recall@10 0.915·@50 0.963, 질의 15ms
PG_EF_SEARCH_REP = 1000     # 대표만 담은 색인(scripts/245): 300→1000 이 질의 21→52ms, 정확 검색 상위 60 적중 45→60·55→59(12-19, 질문 16)


_DENSE_LAST = threading.local()   # 마지막 조밀 검색의 질문 임베딩 시간·경로(index/exact) — 검색 단계 기록용
OVERFETCH = (100, 1000, 5000)     # 색인에서 먼저 뽑는 후보 수(모자라면 다음 값, 그래도 모자라면 정확 검색)


def _collapsed(dists: list[float], top_k: int) -> bool:
    """색인 결과가 같은 벡터 무더기에 갇혔나 — 「추진실적」 같은 짧은 조각이 똑같은 벡터로 수백 개 있으면 HNSW 가 그 무더기만 돌려준다
    (12-19 측정: 「LINC 사업 연차 평가 결과」 20개가 모두 같은 거리, 정확 검색과 겹침 0/20)."""
    if len(dists) < max(4, top_k // 2):
        return False
    return len({round(d, 4) for d in dists}) <= max(2, len(dists) // 4)


def _dense_pg_overfetch(conn, vec: str, top_k: int, acc: str, acc_args: list,
                        scope_docs: set[int] | None = None, allowed: set[int] | None = None,
                        ok_docs: set[int] | None = None) -> list[int] | None:
    """계정·부서 조건을 벡터 검색 SQL 에 함께 넣으면 플래너가 HNSW 색인을 버리고 전체를 정렬해 3~8초가 걸렸다(12-19 측정, 조건 없을 땐 0.03초).
    색인으로 가까운 후보를 넉넉히 뽑고, 볼 수 있는 문서 목록(같은 _access 조건, documents 만 읽어 0.1초)으로 거른다.
    거른 뒤 top_k 를 못 채우거나 결과가 한 무더기에 갇혔으면 None — 부르는 쪽이 정확 검색으로 간다(권한 조건은 어느 길이든 같다)."""
    if ok_docs is None:
        ok_docs = _ok_docs(conn, acc, acc_args, scope_docs)
    if not ok_docs:
        return []
    reps = _has_rep(conn)
    for pool in OVERFETCH:
        if reps:
            # 같은 벡터는 대표 하나만 색인에 있다(scripts/245) — 대표를 뽑고 같은 벡터 조각을 모두 펼친 뒤 거른다(거리는 대표와 같다).
            # 대표의 문서가 범위 밖이어도 묶인 조각은 범위 안일 수 있어, 문서 조건은 펼친 뒤에만 건다
            got = conn.execute("SELECT g.chunk_id, g.doc_id, g.emb <#> ?::halfvec AS dist FROM grant_vec g WHERE g.rep_id IS NULL"
                               " ORDER BY g.emb <#> ?::halfvec LIMIT ?", [vec, vec, int(pool)]).fetchall()
            dist = {int(r[0]): float(r[2]) for r in got}
            rows = [(int(r[0]), int(r[1]), float(r[2])) for r in got]
            if dist:
                rows += [(int(r[0]), int(r[1]), dist[int(r[2])]) for r in conn.execute(
                    "SELECT chunk_id, doc_id, rep_id FROM grant_vec WHERE rep_id = ANY(?)", [list(dist)]).fetchall()]
            seen_all = len(got) < pool
        else:
            rows = conn.execute(
                "SELECT g.chunk_id, g.doc_id, g.emb <#> ?::halfvec AS dist FROM grant_vec g JOIN documents d ON d.id = g.doc_id"
                " WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed' ORDER BY g.emb <#> ?::halfvec LIMIT ?",
                [vec, vec, int(pool)]).fetchall()
            seen_all = len(rows) < pool
        kept = sorted((float(r[2]), int(r[0])) for r in rows if r[1] is not None and int(r[1]) in ok_docs
                      and (allowed is None or int(r[0]) in allowed))[:top_k]
        if _collapsed([d for d, _c in kept], top_k):
            return None
        if len(kept) >= top_k or seen_all:                # 다 찼거나, 색인 전체를 봤다(있는 만큼이 전부)
            return [c for _d, c in kept]
    return None


def _ok_docs(conn, acc: str, acc_args: list, scope_docs: set[int] | None) -> set[int]:
    """볼 수 있는 사업 문서 번호(같은 _access 조건, documents 만 읽어 0.1초) — 범위가 있으면 그 안에서만."""
    ok = {int(r[0]) for r in conn.execute(
        "SELECT d.id FROM documents d WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed'" + acc, tuple(acc_args)).fetchall()}
    if scope_docs is not None:
        ok &= {int(x) for x in scope_docs}
    return ok


SMALL_SCOPE_CHUNKS = 50000   # 범위 안 조각이 이만큼 아래면 색인 없이 바로 정확 검색(문서 번호 색인, 12-19 측정 300건 0.07초)


def _dense_pg_rep(conn, vec: str, top_k: int, acc: str, acc_args: list, scope_docs: set[int] | None,
                  allowed: set[int] | None) -> list[int]:
    """대표 색인 표(scripts/245)의 조밀 순위. 볼 수 있는 문서 번호를 먼저 구해 — 계정 조건을 벡터 질의에 넣으면 플래너가 전체를 훑는다 —
    좁은 범위는 그 문서들의 조각만 정확히 정렬, 넓으면 대표 색인으로 뽑아 거르고, 못 채우면 같은 정확 정렬로."""
    ok = _ok_docs(conn, acc, acc_args, scope_docs)
    if not ok:
        _DENSE_LAST.path = "scoped" if scope_docs is not None or allowed is not None else "exact"
        return []
    small = allowed is not None and len(allowed) <= SMALL_SCOPE_CHUNKS
    if not small and len(ok) <= 5000:
        n_ = conn.execute("SELECT count(*) FROM grant_vec WHERE doc_id = ANY(?)", [sorted(ok)]).fetchone()
        small = bool(n_) and int(n_[0]) <= SMALL_SCOPE_CHUNKS
    if not small:
        conn.execute(f"SET hnsw.ef_search = {PG_EF_SEARCH_REP}")
        got = _dense_pg_overfetch(conn, vec, top_k, acc, acc_args, allowed=allowed, ok_docs=ok)
        if got is not None:
            _DENSE_LAST.path = "index" if scope_docs is None and allowed is None else "scoped-index"
            return got
    _DENSE_LAST.path = "scoped" if scope_docs is not None or allowed is not None else "exact"
    sql = "SELECT chunk_id FROM grant_vec WHERE doc_id = ANY(?)"
    args_: list = [sorted(ok)]
    if allowed is not None:
        sql += " AND chunk_id = ANY(?)"
        args_.append(sorted(int(x) for x in allowed))
    if not small:
        conn.execute("SET max_parallel_workers_per_gather = 4")
    try:
        rows = conn.execute(sql + " ORDER BY emb <#> ?::halfvec, chunk_id LIMIT ?", [*args_, vec, int(top_k)]).fetchall()
    finally:
        if not small:
            conn.execute("RESET max_parallel_workers_per_gather")
    return [int(r[0]) for r in rows]


_PG_REP: dict = {"v": None, "at": 0.0}


def _has_rep(conn) -> bool:
    """grant_vec 에 대표 열(rep_id)이 있나 — 있으면 색인은 대표만 담는다(scripts/245). 표를 바꿔 끼우는 순간 옛 질의로 남지 않게
    「없음」 은 1분만 기억한다(있음은 계속)."""
    if _PG_REP["v"] is None or (not _PG_REP["v"] and time.time() - _PG_REP["at"] > 60):
        try:
            _PG_REP["v"] = bool(conn.execute(
                "SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = 'grant_vec'"
                " AND column_name = 'rep_id'").fetchone())
            _PG_REP["at"] = time.time()
        except Exception:
            return False
    return bool(_PG_REP["v"])


def _dense_pg(db, qv, top_k: int, scope_docs: set[int] | None, user: str | None, depts: list[str] | None,
              allowed: set[int] | None = None) -> list[int] | None:
    """pgvector(표 grant_vec, halfvec + HNSW) 로 조밀 순위 — 권한·부서·범위를 같은 SQL 에서 거른다. 못 쓰면 None(배열 방식으로).
    범위(문서)·허용 조각 목록은 배열 하나로 넘긴다(= ANY(?)) — 사업 하나가 문서 1만 건을 넘어 인자 수 한도에 걸리지 않게."""
    if (scope_docs is not None and not scope_docs) or (allowed is not None and not allowed):
        return []
    acc, args = _access(user, depts)
    acc_args = list(args)
    vec = "[" + ",".join(f"{float(x):.5f}" for x in qv) + "]"
    scope_sql = ""
    if scope_docs is not None:
        scope_sql += " AND g.doc_id = ANY(?)"
        args = [*args, sorted(int(x) for x in scope_docs)]
    if allowed is not None:
        scope_sql += " AND g.chunk_id = ANY(?)"
        args = [*args, sorted(int(x) for x in allowed)]
    try:
        with db._conn() as conn:
            if getattr(conn, "dialect", "") != "postgres":
                return None
            if _PG_DIM.get("n") is None:                                  # 색인 차원 — 한 번만 읽는다
                r_ = conn.execute("SELECT vector_dims(emb::vector) FROM grant_vec LIMIT 1").fetchone()
                _PG_DIM["n"] = int(r_[0]) if r_ and r_[0] else 0
            if _PG_DIM["n"] and _PG_DIM["n"] != len(qv):              # 임베딩 모델을 바꿔 차원이 다르다 — 어휘 단독(색인 재생성 전까지)
                from zzaimy.app.embed_search import dims_ok

                class _Shape:
                    shape = (0, _PG_DIM["n"])
                dims_ok(qv, _Shape(), "사업 문서 의미 검색(pgvector)")
                return []
            conn.execute(f"SET hnsw.ef_search = {PG_EF_SEARCH}")
            conn.execute("SET hnsw.iterative_scan = relaxed_order")      # 거르는 조건이 있어도 k 개를 채운다
            if _has_rep(conn):
                return _dense_pg_rep(conn, vec, top_k, acc, acc_args, scope_docs, allowed)
            exact = False
            _DENSE_LAST.path = "scoped"
            if scope_docs is None and allowed is None:
                got = _dense_pg_overfetch(conn, vec, top_k, acc, acc_args)
                if got is not None:
                    _DENSE_LAST.path = "index"
                    return got
                exact = True
                _DENSE_LAST.path = "exact"                                             # 색인이 못 채웠거나 갇혔다 — 색인 없이 정확히
            if exact:
                conn.execute("SET enable_indexscan = off")
                conn.execute("SET max_parallel_workers_per_gather = 4")    # 정확 검색 3.3→2.5초(12-19 측정, VM 8코어)
            try:
                rows = conn.execute(
                    "SELECT g.chunk_id FROM grant_vec g JOIN documents d ON d.id = g.doc_id"
                    f" WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed'{acc}{scope_sql}"
                    " ORDER BY g.emb <#> ?::halfvec LIMIT ?", [*args, vec, int(top_k)]).fetchall()
            finally:
                if exact:
                    conn.execute("SET enable_indexscan = on")
                    conn.execute("RESET max_parallel_workers_per_gather")
        return [int(r[0]) for r in rows]
    except Exception as e:                                              # 표·확장이 없거나 연결 문제 — 배열 방식으로
        log.warning("pgvector 조밀 검색 실패(%s) — 배열 방식으로", type(e).__name__)
        return None


def dense_ids(question: str, allowed: set[int] | None, top_k: int = TOP_K, scope_docs: set[int] | None = None,
              user: str | None = None, db=None, pool: int = 3000, depts: list[str] | None = None) -> list[int]:
    """임베딩 순위. allowed 를 주면 그 조각만(옛 경로). 아니면 유사도 상위 pool 개를 뽑고 범위·열람 권한은 SQL 로 거른다 —
    범위가 좁으면(사업 하나) 그 범위의 조각 번호만 놓고 유사도를 잰다."""
    _t = time.time()
    try:
        qv = _encode([question])[0]
        _DENSE_LAST.encode = round(time.time() - _t, 2)
    except Exception as e:  # 임베딩 서비스가 없으면 어휘 단독
        log.warning("사업 문서 임베딩 질의 실패: %s", e)
        return []
    # 기본은 pgvector(ADR-0057) — 배열 파일(5GB 넘음)을 앱 메모리에 올리지 않는다. 표가 없으면(개발 환경·SQLite) 배열로
    if db is not None and os.environ.get("ZZAIMY_DENSE_BACKEND", "pgvector") == "pgvector":
        got = _dense_pg(db, qv, top_k, scope_docs, user, depts, allowed=allowed)
        if got is not None:
            return got
    ids, vecs = _load()
    if ids is None or not len(ids):
        return []
    import numpy as np
    q = np.asarray(qv, dtype=np.float32)
    from zzaimy.app.embed_search import dims_ok
    if not dims_ok(q, vecs, "사업 문서 의미 검색"):           # 임베딩 모델을 바꿔 차원이 다르면 어휘 단독(색인 재생성 전까지)
        return []
    if allowed is not None:
        sims = vecs @ q
        out = []
        for i in np.argsort(-sims):
            cid = int(ids[i])
            if cid in allowed:
                out.append(cid)
                if len(out) >= top_k:
                    break
        return out
    if scope_docs is not None:
        in_scope = scoped_chunk_ids(db, scope_docs, user, depts)
        if not in_scope:
            return []
        pos = _positions(ids)
        idx = np.array([pos[c] for c in in_scope if c in pos], dtype=np.int64)
        if not len(idx):
            return []
        sims = vecs[idx] @ q
        order = idx[np.argsort(-sims)[:top_k]]
        return [int(ids[i]) for i in order]
    sims = vecs @ q
    top = np.argpartition(-sims, min(pool, len(sims) - 1))[:pool]
    top = top[np.argsort(-sims[top])]
    cand = [int(ids[i]) for i in top]
    ok = permitted(db, cand, user, depts)
    return [c for c in cand if c in ok][:top_k]


def _positions(ids) -> dict[int, int]:
    """조각 번호 → 색인 행 — 색인 판(mtime)마다 한 번 만든다."""
    with _lock:
        if _cache.get("pos_mtime") != _cache.get("mtime") or _cache.get("pos") is None:
            _cache["pos"] = {int(c): i for i, c in enumerate(ids)}
            _cache["pos_mtime"] = _cache.get("mtime")
        return _cache["pos"]


def _access(user: str | None, depts: list[str] | None = None) -> tuple[str, list]:
    """열람 권한(+ RAG 공간의 부서, ADR-0053) 조건. depts 가 None 이면 부서로 자르지 않는다.
    범위 밖 갈래(지출·계약 증빙, 절대 규칙 11 — doc_routing.excluded_kinds)는 여기서 늘 뺀다(어휘·의미·범위 검색이 모두 이 조건을 쓴다)."""
    from zzaimy.app.doc_routing import excluded_kinds
    sql, args = "", []
    ex = excluded_kinds()
    if ex:
        sql += f" AND COALESCE(d.kind, '') NOT IN ({','.join('?' * len(ex))})"
        args += list(ex)
    if user is not None:
        # 전체 공개 · 본인이 올린 문서 · 부서 RAG 문서(부서 제한)는 그 부서가 이 계정의 범위(depts)일 때만. 담당자 한정은 본인만
        if depts:
            sql += (" AND (COALESCE(d.access_level, 'public') = 'public' OR COALESCE(d.owner, '') = ?"
                    f" OR (d.access_level = 'dept' AND COALESCE(d.dept, '공통') IN ({','.join('?' * len(depts))})))")
            args += [user, *depts]
        else:
            sql += " AND (COALESCE(d.access_level, 'public') = 'public' OR COALESCE(d.owner, '') = ?)"
            args.append(user)
    if depts is not None:
        if not depts:
            return " AND 1 = 0", []
        sql += f" AND COALESCE(d.dept, '공통') IN ({','.join('?' * len(depts))})"
        args += list(depts)
    return sql, args


def scoped_chunk_ids(db, scope_docs: set[int], user: str | None, depts: list[str] | None = None) -> list[int]:
    acc, args = _access(user, depts)
    ids = sorted(scope_docs)
    out: list[int] = []
    with db._conn() as conn:
        for i in range(0, len(ids), 5000):
            part = ids[i:i + 5000]
            out += [int(r[0]) for r in conn.execute(
                "SELECT c.id FROM doc_chunks c JOIN documents d ON d.id = c.doc_id WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed'"
                f" AND c.kind IN (?, ?, ?) AND c.doc_id IN ({','.join('?' * len(part))})" + acc,
                (*TEXT_KINDS, *part, *args)).fetchall()]
    return out


def permitted(db, chunk_ids: list[int], user: str | None, depts: list[str] | None = None) -> set[int]:
    if not chunk_ids:
        return set()
    acc, args = _access(user, depts)
    with db._conn() as conn:
        return {int(r[0]) for r in conn.execute(
            "SELECT c.id FROM doc_chunks c JOIN documents d ON d.id = c.doc_id WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed'"
            f" AND c.kind IN (?, ?, ?) AND c.id IN ({','.join('?' * len(chunk_ids))})" + acc,
            (*TEXT_KINDS, *chunk_ids, *args)).fetchall()}


def chunks_by_ids(db, chunk_ids: list[int]) -> list[dict]:
    """최종 후보 조각만 본문까지 읽는다."""
    if not chunk_ids:
        return []
    with db._conn() as conn:
        rows = conn.execute(
            "SELECT c.id, c.doc_id, c.kind, c.content, d.filename, c.seq FROM doc_chunks c JOIN documents d ON d.id = c.doc_id"
            f" WHERE c.id IN ({','.join('?' * len(chunk_ids))})", list(chunk_ids)).fetchall()
    return [{"id": int(r[0]), "doc_id": int(r[1]), "kind": r[2], "content": _text({"kind": r[2], "content": r[3]}),
             "filename": r[4], "seq": int(r[5])} for r in rows]


PER_DOC = 2
SECTION_FIRST = 12                 # 그래프 절 축이 후보 앞에 두는 절 조각 수
SECTION_POOL = 200                 # 그 12개를 고를 같은 제목 절의 범위(순위로 고른다)
_QUOTED = re.compile(r"[「『\"“]([^」』\"”]{2,60})[」』\"”]")


def _chunk_docs(db, ids: list[int]) -> dict[int, int]:
    """조각 번호 → 문서 번호."""
    ids = list(dict.fromkeys(int(i) for i in ids))
    out: dict[int, int] = {}
    with db._conn() as conn:
        for i in range(0, len(ids), 500):
            part = ids[i:i + 500]
            out.update({int(a): int(b) for a, b in conn.execute(
                f"SELECT id, doc_id FROM doc_chunks WHERE id IN ({','.join('?' * len(part))})", part).fetchall()})
    return out


def section_phrases(question: str, skip: list[str] | tuple = ()) -> list[str]:
    """질문에 묶어 적은 이름 가운데 절 이름 후보 — 그래프 좁히기가 문서 이름으로 쓴 것(skip)은 뺀다."""
    return [m for m in _QUOTED.findall(question or "") if m not in set(skip)]


def section_hits(db, question: str, scope_docs: set[int] | None, limit: int = 12, skip: list[str] | tuple = ()) -> list[int]:
    """질문에 묶어 적은 절 이름(「행사 개요」)과 제목이 같은 절의 첫 조각 — 범위(사업·연차·갈래) 안 문서에서 그래프 절 노드로.
    어휘·임베딩 후보만으로는 같은 제목의 절이 상위에 들지 못하는 경우가 있어 그래프로 직접 찾는다. skip: 문서 이름이었던 것."""
    phrases = [re.sub(r"\s+", "", m) for m in section_phrases(question, skip)]
    if not phrases or not scope_docs or len(phrases[0]) < 2:
        return []
    ids = sorted(scope_docs)[:5000]
    with db._conn() as conn:
        rows = conn.execute(
            "SELECT doc_id, label, props FROM kg_nodes WHERE type = 'section'"
            f" AND doc_id IN ({','.join('?' * len(ids))}) AND REPLACE(label, ' ', '') LIKE ? LIMIT 200",
            (*ids, f"%{phrases[0]}%")).fetchall()
        picked: list[tuple[int, int]] = []
        for did, label, props in rows:
            core = re.sub(r"^[\s\dⅠ-Ⅹ.()가-하\-]{0,6}", "", re.sub(r"\s+", "", label or ""))
            if core != phrases[0] and len(core) > len(phrases[0]) + 6:
                continue                                    # 제목이 그 이름이거나 번호만 붙은 것만(긴 제목 속 일부는 아니다)
            seqs = (json.loads(props or "{}").get("chunks") or [])[:1]
            if seqs:
                picked.append((int(did), int(seqs[0])))
            if len(picked) >= limit:
                break
        out: list[int] = []
        for did, seq in picked:
            r = conn.execute("SELECT id FROM doc_chunks WHERE doc_id = ? AND seq = ?", (did, seq)).fetchone()
            if r:
                out.append(int(r[0]))
    return out


def rerank_hits(question: str, chunks: list[dict], skip: list[str] | tuple = ()) -> list[dict]:
    """질문에 묶어 적은 문구(「절 이름」·"…")가 있으면 그 문구가 든 조각을 앞으로 — 순서는 그 안에서 그대로(안정 정렬).
    skip: 그래프 좁히기가 문서 이름으로 쓴 것(조각 본문에는 없는 이름이라 앞세울 기준이 아니다)."""
    phrases = [re.sub(r"\s+", "", m) for m in section_phrases(question, skip)]
    if not phrases:
        return chunks
    def has(c):
        t = re.sub(r"\s+", "", c.get("content") or "")
        return any(p and p in t for p in phrases)
    return sorted(chunks, key=lambda c: not has(c))


EXPAND_BELOW = 400
EXPAND_TO = 1200


def quality_filter(chunks: list[dict]) -> list[dict]:
    """근거가 될 수 없는 조각(목차·쪽 번호·정형 문구·같은 본문 중복)을 뺀다 — 규정 검색과 같은 품질 판정(SEARCH 강도).
    이웃 확장 뒤에 판정한다(제목 조각은 본문이 붙어 살아남고, 목차는 확장해도 목차). 다 빠지면 그대로 둔다.
    절 이름이 그대로 든 목차 줄이 걸리면 답에 본문 근거가 없어진다."""
    from zzaimy.app.chunk_quality import Strictness, assess
    seen: set[str] = set()
    out = []
    for c in chunks:
        body = re.sub(r"\s+", " ", c.get("content") or "").strip()
        if not body or body in seen:
            continue
        seen.add(body)
        try:
            ok = assess(c.get("content") or "").keep(Strictness.SEARCH)
        except Exception:
            ok = True
        if ok:
            out.append(c)
    return out or chunks


def expand_many(db, chunks: list[dict]) -> None:
    """짧은 조각들의 뒤 조각을 한 번에 가져와 content 를 늘린다(제자리)."""
    short = [c for c in chunks if len(c.get("content") or "") < EXPAND_BELOW and c.get("seq") is not None]
    if not short:
        return
    # 조각마다 바로 뒤 6개까지만(큰 문서의 조각 전체를 읽지 않게)
    cond = " OR ".join("(doc_id = ? AND seq > ? AND seq <= ?)" for _ in short)
    args = [x for c in short for x in (c["doc_id"], c["seq"], c["seq"] + 6)]
    with db._conn() as conn:
        rows = conn.execute(f"SELECT doc_id, seq, kind, content FROM doc_chunks WHERE ({cond}) AND kind IN (?, ?, ?)"
                            " ORDER BY doc_id, seq", (*args, *TEXT_KINDS)).fetchall()
    by_doc: dict[int, list[tuple[int, str]]] = {}
    for r in rows:
        by_doc.setdefault(int(r[0]), []).append((int(r[1]), _text({"kind": r[2], "content": r[3]})))
    for c in short:
        text = c.get("content") or ""
        for seq, t in by_doc.get(c["doc_id"], []):
            if seq <= c["seq"]:
                continue
            if len(text) >= EXPAND_TO:
                break
            text += "\n" + t
        c["content"] = text[:EXPAND_TO]


def expand(db, hit: dict) -> str:
    """걸린 조각이 짧으면(절 제목·한 줄) 같은 문서의 뒤 조각을 이어 본문까지 붙인다(이웃 조각 확장).
    제목만 건네면 답이 「내용을 확인하기 어렵다」로 끝나기 쉽다."""
    text = hit.get("content") or ""
    if len(text) >= EXPAND_BELOW or hit.get("seq") is None:
        return text
    with db._conn() as conn:
        rows = conn.execute("SELECT kind, content FROM doc_chunks WHERE doc_id = ? AND seq > ? AND kind IN (?, ?, ?) ORDER BY seq LIMIT 6",
                            (hit["doc_id"], hit["seq"], *TEXT_KINDS)).fetchall()
    for r in rows:
        if len(text) >= EXPAND_TO:
            break
        text += "\n" + _text({"kind": r[0], "content": r[1]})
    return text[:EXPAND_TO]


def search(db, question: str, k: int = 6, user: str | None = None, prefer_docs: set[int] | None = None,
           depts: list[str] | None = None, reader=None, graph: bool | None = None, light: bool = False) -> dict:
    """질문 → {steps, hits:[{chunk_id, doc_id, content, path, score}]}. steps 는 리즈닝 단계 기록(graph/retrieve 와 같은 말).
    reader: 질문을 온톨로지 말(사업·연차·갈래·관계)로 읽는 모델(graph.question_read.reader_for). 없으면 이름 맞추기.
    graph: False 면 그래프 단계를 건너뛴다(풀텍스트 RAG 대조 실험). None 이면 GRAPH_MODE(실험 모드, 기본은 켬)를 따른다.
    light: 모델 질문 읽기를 하지 않는다(이름 맞추기만) — 에이전트가 이미 근거를 찾은 뒤의 보탬 검색(12-15)."""
    from zzaimy.app.embed_search import rrf_merge
    from zzaimy.app.regulations import _lexical_ids, extract_nouns
    from zzaimy.graph import kg_store
    from zzaimy.graph import retrieve as gr

    steps: list[str] = []
    scope_docs: set[int] | None = None
    program_docs: set[int] | None = None
    path_of: dict[int, list[str]] = {}
    cover: list[tuple[str, set[int]]] = []
    partners: dict = {}
    doc_names: list[str] = []
    mode = GRAPH_MODE.get()
    timing: dict[str, float] = {}                 # 단계별 걸린 초 — 서버 안에서만 느린 까닭을 찾으려고 기록에 남긴다(12-19)
    _tm = [time.time()]

    def mark(name: str) -> None:
        now = time.time()
        timing[name] = round(timing.get(name, 0.0) + now - _tm[0], 2)
        _tm[0] = now
    if graph is None:
        graph = mode != "fulltext"
    if graph and reader is None and mode == "graph_read" and not light:
        from zzaimy.graph.question_read import reader_for
        reader = reader_for("answer", force=True)
    if not graph:
        steps.append("[실험 · 풀텍스트] 그래프 단계를 끄고 사업 문서 전체 조각에서 어휘·임베딩으로만 찾는다")
    else:
        try:
            sc = gr.scope(db, question, reader=reader)
            steps += sc.steps
            scope_docs, program_docs, path_of, cover, partners = sc.docs, sc.program_docs, sc.path_of, sc.cover, sc.partners
            doc_names = list(getattr(sc, "doc_names", []) or [])
        except Exception as e:
            log.warning("그래프 좁히기 실패: %s", e)
    mark("graph")
    if prefer_docs:
        # 프로젝트가 참조로 붙인 과거 사업 묶음의 문서부터(그래프로 좁힌 범위와 겹치면 그 겹침, 아니면 묶음 전체)
        narrowed = (prefer_docs & scope_docs) if scope_docs else set()
        scope_docs = narrowed or set(prefer_docs)
        steps.append(f"[참조 보관 사업] 프로젝트가 참조한 과거 사업 문서 {len(scope_docs)}건에서 먼저 찾는다")
    from zzaimy.app import grant_lex
    query = extract_nouns(question)
    lq = grant_lex.lex_terms(question)          # 색인과 같은 규칙(영문 약칭·붙여 쓴 복합 명사)
    have, want = grant_lex.coverage(db)
    if want and have >= 0.5 * want:
        # 색인 경로 — 후보 조각만 읽는다(범위·열람 권한은 SQL 에서). 색인에 아직 없는 새 조각은 임베딩 축이 찾는다.
        # 기준을 높게 잡으면 새 문서가 들어오는 동안 옛 경로(조각 전체 읽기)로 물러나 검색이 수십 초로 느려진다
        mark("coverage")
        # 어휘·의미 검색은 서로 기대지 않고 둘 다 DB 를 기다린다 — 함께 돌려 합이 아니라 긴 쪽만 기다린다(결과는 같다)
        from concurrent.futures import ThreadPoolExecutor

        def _dense_job():
            t_ = time.time()
            got = dense_ids(question, None, scope_docs=scope_docs, user=user, db=db, depts=depts)
            return got, round(time.time() - t_, 2), getattr(_DENSE_LAST, "encode", None), getattr(_DENSE_LAST, "path", None)
        with ThreadPoolExecutor(max_workers=1) as _ex:
            _fut = _ex.submit(contextvars.copy_context().run, _dense_job)
            lex = grant_lex.rank(db, lq, scope_docs, user, depts=depts) if lq else []
            mark("lex")
            timing["lex_parts"] = grant_lex.last_parts()      # 누적 초: 연결·df·권한 문서·후보 받기·점수
            den, timing["dense"], timing["dense_encode"], timing["dense_path"] = _fut.result()
        mark("dense_wait")
        if not lex and not den and program_docs and scope_docs is not None and scope_docs != program_docs:
            steps.append("좁힌 문서에서 맞는 조각이 없어 그 사업 문서 전체에서 찾는다")
            lex = grant_lex.rank(db, lq, program_docs, user, depts=depts) if lq else []
            den = dense_ids(question, None, scope_docs=program_docs, user=user, db=db, depts=depts)
        if not lex and not den and scope_docs is not None:
            steps.append("그 사업의 문서 조각에서 맞는 것이 없어 사업 문서 전체에서 찾는다")
            lex = grant_lex.rank(db, lq, None, user, depts=depts) if lq else []
            den = dense_ids(question, None, scope_docs=None, user=user, db=db, depts=depts)
        mark("widen")
        merged = rrf_merge(lex[:TOP_K], den, w_a=_lex_w(), w_b=1.0) if den else lex
        # 어휘 상위는 지킨다 — 드문 낱말(사업 이름·고유명사)이 정확히 맞은 조각이 임베딩 후보에 밀려 빠지지 않게. 섞은 순위 앞쪽(k)에
        # 없으면 그 바로 뒤에 둔다(재순위·문서당 상한은 그대로 거친다)
        keep = [c for c in lex[:LEX_KEEP] if c not in merged[:k]]
        if keep:
            merged = merged[:k] + keep + [c for c in merged[k:] if c not in keep]
        sec = section_hits(db, question, scope_docs, limit=SECTION_POOL, skip=doc_names)
        if sec:
            # 그래프 절 노드는 열람 권한을 모른다 — 어휘·임베딩 축과 같은 조건(열람 권한·부서 범위·범위 밖 갈래)으로 거른다
            ok = permitted(db, sec, user, depts)
            sec = [c for c in sec if c in ok]
        if len(sec) > SECTION_FIRST:
            # 같은 제목의 절이 많으면(단위과제·협약반마다 같은 서식) 어느 것을 앞에 둘지를 DB 순서가 아니라 이미 섞은 순위로 —
            # 어휘·임베딩이 질문과 가깝다고 본 조각이 든 문서의 절부터. 순위에 문서가 없는 절은 그 뒤에 원래 순서대로
            doc_of = _chunk_docs(db, [*sec, *merged[:TOP_K]])
            doc_rank: dict[int, int] = {}
            for i, c in enumerate(merged[:TOP_K]):          # 문서마다 그 문서 조각의 가장 높은 순위
                doc_rank.setdefault(doc_of.get(c, -1), i)
            sec = sorted(sec, key=lambda c: doc_rank.get(doc_of.get(c, -1), TOP_K))[:SECTION_FIRST]
        if sec:
            # 그래프 축 — 질문에 묶어 적은 절 이름이 있으면 범위 안 문서에서 그 제목의 절(그래프 절 노드)을 바로 후보 앞에
            steps.append(f"[그래프 절] 「{section_phrases(question, doc_names)[0][:30]}」 제목의 절 조각 {len(sec)}개를 먼저")
            merged = sec + [c for c in merged if c not in set(sec)]
        mark("section")
        by_id = {c["id"]: c for c in chunks_by_ids(db, merged[: k * 6])}
        pool = f"색인 {have}개"
    else:
        # 색인이 덜 찼으면 옛 방식(조각 전체) — 색인 동기화가 따라잡는 동안만
        chunks = corpus(db, scope_docs, user, depts)
        if not chunks and scope_docs is not None:
            steps.append("그 사업의 문서 조각이 없어 사업 문서 전체에서 찾는다")
            chunks = corpus(db, None, user, depts)
        allowed = {c["id"] for c in chunks}
        lex = _lexical_ids(query, chunks, 1) if query else []
        den = dense_ids(question, allowed)
        merged = rrf_merge(lex[:TOP_K], den, w_a=_lex_w(), w_b=1.0) if den else lex
        by_id = {c["id"]: c for c in chunks}
        pool = f"{len(chunks)}개"
    mark("chunks")
    hits = []
    cands = [by_id[c] for c in merged[: k * 6] if c in by_id]
    rerank_on = os.environ.get("ZZAIMY_GRANT_RERANK", "0") == "1" and len(cands) > 1
    # 이웃 확장은 한 번의 쿼리로 — 재순위를 쓰면 후보 전체, 아니면 위쪽만(후보마다 따로 물으면 질의당 수 초가 걸린다)
    expand_many(db, cands if rerank_on else cands[: k * 2])
    cands = quality_filter(cands)
    if rerank_on:
        # 재순위(Rerank v1, 토르) — 문서 이름을 제목으로 붙여 묻는다. 켤지는 scripts/173 비교 수치로 정한다
        from zzaimy.app.rerank import rerank_chunks
        for c in cands:
            c.setdefault("reg_title", c.get("filename") or "")
        cands = rerank_chunks(question, cands)
        steps.append("[재순위] 후보 조각을 재순위 모델로 다시 정렬")
    mark("expand")
    order = rerank_hits(question, cands, skip=doc_names)
    newest = _newest_in_family(db, {c["doc_id"] for c in order})
    per_doc: dict[int, int] = {}
    for c in order:
        cid = c["id"]
        if newest.get(c["doc_id"], c["doc_id"]) != c["doc_id"]:
            continue                                     # 같은 문서의 옛 판 — 후보에 든 최종본(원본 수정 시각이 가장 늦은 판)을 쓴다
        if per_doc.get(c["doc_id"], 0) >= PER_DOC:
            continue                                     # 한 문서가 상위를 다 차지하지 않게
        per_doc[c["doc_id"]] = per_doc.get(c["doc_id"], 0) + 1
        hits.append({"chunk_id": cid, "doc_id": c["doc_id"], "content": c["content"][:EXPAND_TO], "filename": c["filename"],
                     "path": path_of.get(c["doc_id"], []) + [c["filename"]]})
        if len(hits) >= k:
            break
    mark("order")
    moved = _promote_revisions(db, hits, user, depts, question)
    if any(moved.values()):
        steps.append(f"[최신 개정판] 옛 개정판 조각 — 같은 글 {moved['same']}개·고쳐진 조항 {moved['revised']}개를 최신 판 조각으로,"
                     f" 최신 판에 없는 글 {moved['stale']}개는 옛 판 표시")
    for why, n in _cover_relations(db, lq, hits, order, cover, user, depts, path_of, partners):
        steps.append(f"[관계 근거] {why} 쪽 근거가 상위에 없어 그 문서에서 {n}개를 더함")
    mark("revisions_cover")
    steps.append(f"[3단계: 근거 선택] 사업 문서 조각 {pool} 중 어휘 {len(lex)}·임베딩 {len(den)} 순위를 섞어 {len(hits)}개")
    return {"steps": steps, "hits": hits, "timing": timing}


PARTNER_MAX = 3      # 짝 문서로 더 담는 조각 수 상한
PARTNER_POOL = 200   # 순위에 없는 짝 문서들 안에서 다시 찾을 때 볼 조각 수


def _cover_relations(db, lq, hits: list[dict], order: list[dict], cover, user, depts, path_of,
                     partners: dict | None = None) -> list[tuple[str, int]]:
    """질문이 관계(계획↔실적·앞 단계 사업·평가)를 물었으면 관계의 양쪽이 근거에 들어가게 한다(제자리).
    먼저 짝 — 근거에 든 문서의 짝 문서(그 계획서의 실적보고서 등)를 한 조각씩. 그다음 묶음 — 관계 한쪽 문서가 하나도
    없으면 그쪽에서 한 조각. 순위 안에 있으면 그 조각, 없으면 그 문서 안에서 같은 낱말로 다시 찾은 첫 조각."""
    from zzaimy.app import grant_lex
    added = []

    def pick_in(ds: set[int]):
        pick = next((c for c in order if c["doc_id"] in ds), None)
        if pick is None and lq:
            try:
                ids = grant_lex.rank(db, lq, ds, user, depts=depts)[:4]
                cands = quality_filter(chunks_by_ids(db, ids)) if ids else []
                pick = cands[0] if cands else None
            except Exception:
                pick = None
        return pick

    def put(pick, why):
        hits.append({"chunk_id": pick["id"], "doc_id": pick["doc_id"], "content": pick["content"][:EXPAND_TO],
                     "filename": pick["filename"], "path": path_of.get(pick["doc_id"], []) + [pick["filename"]], "relation": why})
        added.append((why, 1))

    # 짝 — 근거에 든 문서마다 아직 근거에 없는 짝 가운데 질문과 가장 맞는 것 하나(검색 순위에 있으면 그 순위, 없으면 짝 문서들
    # 안에서 같은 낱말로 다시 찾은 순위). 문서 짝은 같은 사업·연차의 계획서 × 실적보고서를 모두 잇기 때문에 첫 짝만 보면 근거마다
    # 같은 문서가 나와 실적보고서 하나만 담긴다 — 상위 문서마다 서로 다른 짝을 담아 관계 건너편도 여러 문서로 고르게
    partners = partners or {}
    have = {x["doc_id"] for x in hits}
    pos: dict[int, int] = {}
    for i, c in enumerate(order):
        pos.setdefault(c["doc_id"], i)
    want = {o for h in hits for _w, o in partners.get(h["doc_id"], []) if o not in have}
    lex_pick: dict[int, dict] = {}
    missing = {d for d in want if d not in pos}
    if missing and lq:
        try:
            ids = grant_lex.rank(db, lq, missing, user, depts=depts)[:PARTNER_POOL]
            rank_of = {cid: i for i, cid in enumerate(ids)}
            got = sorted(chunks_by_ids(db, ids), key=lambda c: rank_of.get(c["id"], len(ids)))
            expand_many(db, got)
            for c in quality_filter(got):
                lex_pick.setdefault(c["doc_id"], c)
        except Exception:
            lex_pick = {}
    lex_pos = {d: i for i, d in enumerate(lex_pick)}

    def rank_key(d: int):
        return (0, pos[d]) if d in pos else (1, lex_pos[d]) if d in lex_pos else None

    n_pair = 0
    for h in list(hits):
        if n_pair >= PARTNER_MAX:
            break
        cands = [(why, o) for why, o in partners.get(h["doc_id"], []) if o not in have and rank_key(o) is not None]
        if not cands:
            continue
        why, other = min(cands, key=lambda x: rank_key(x[1]))
        pick = next((c for c in order if c["doc_id"] == other), None) or lex_pick[other]
        put(pick, why)
        have.add(other)
        n_pair += 1
    for why, ds in cover or []:
        if not ds or any(h["doc_id"] in ds for h in hits):
            continue
        pick = pick_in(ds)
        if pick is not None:
            put(pick, why)
    return added


REVISED_MIN = 0.6     # 최신 판 조각과 이만큼 겹치면 같은 조항이 고쳐진 것으로 본다(SequenceMatcher 비율)


def _promote_revisions(db, hits: list[dict], user: str | None, depts: list[str] | None, question: str = "") -> dict:
    """「이름 · 개정일」 옛 판에서 고른 조각을 최신 개정판 기준으로 바꾼다(제자리). 돌려주는 것: {same, revised, stale} 수.

    - 최신 판에 글이 똑같은 조각이 있으면 그 조각으로(같은 조항이 판마다 그대로면 어느 판이 걸릴지 정해지지 않는다).
    - 똑같지 않아도 많이 겹치는 조각(REVISED_MIN 이상)이 있으면 고쳐진 조항으로 보고 최신 글로 바꾼다
      (옛 판의 폐지된 기준을 답에 인용하지 않게).
    - 최신 판에 비슷한 글도 없으면 옛 판 그대로 두되 옛 판이라고 적는다(삭제된 조항일 수 있다).
    질문에 그 판의 연도가 있으면(「2014년 학칙에서」) 옛 판을 묻는 것이라 건드리지 않는다. 열람 권한은 permitted 로 다시 본다.
    """
    import difflib

    out = {"same": 0, "revised": 0, "stale": 0}
    seen = {h["chunk_id"] for h in hits}
    for h in list(hits):
        m = _REV_DATE.search(h.get("filename") or "")
        rev = _revision(h.get("filename") or "")
        if not m or not rev or rev[1][:4] in (question or ""):
            continue
        found, kind, newest_name = None, "", ""
        try:
            with db._conn() as conn:
                orig = conn.execute("SELECT content, kind FROM doc_chunks WHERE id = ?", (h["chunk_id"],)).fetchone()
                if not orig:
                    continue
                docs = conn.execute("SELECT id, filename FROM documents WHERE doc_type IN ('grant', 'auto') AND status = 'reviewed'"
                                    " AND filename LIKE ? AND id <> ?",
                                    (h["filename"][: m.start()].rstrip() + "%", h["doc_id"])).fetchall()
                newer = sorted(((r2[1], int(r[0]), r[1]) for r in docs if (r2 := _revision(r[1] or "")) and r2[0] == rev[0]
                                and r2[1] > rev[1]), reverse=True)
                for _, did, name in newer:
                    rows = conn.execute("SELECT id, seq, kind, content FROM doc_chunks WHERE doc_id = ? AND kind IN (?, ?, ?)",
                                        (did, *TEXT_KINDS)).fetchall()
                    if not rows or not permitted(db, [int(rows[0][0])], user, depts):
                        continue                                  # 볼 수 없는 판은 건너뛰고 그다음 판
                    newest_name = name
                    exact = next((r for r in rows if r[3] == orig[0]), None)
                    if exact:
                        found, kind = (int(exact[0]), int(exact[1]), did, name, exact[2], exact[3]), "same"
                    else:
                        best, score = None, 0.0
                        for r in rows:
                            sm = difflib.SequenceMatcher(None, orig[0], r[3] or "", autojunk=False)
                            if sm.real_quick_ratio() < REVISED_MIN or sm.quick_ratio() < REVISED_MIN:
                                continue
                            sc = sm.ratio()
                            if sc > score:
                                best, score = r, sc
                        if best is not None and score >= REVISED_MIN:
                            found, kind = (int(best[0]), int(best[1]), did, name, best[2], best[3]), "revised"
                    break                                         # 볼 수 있는 가장 늦은 판 하나만 본다
        except Exception as e:
            log.warning("최신 개정판 찾기 실패: %s", e)
            continue
        if not found:
            if newest_name:
                h["content"] = f"[옛 개정판 — 최신 「{newest_name}」에는 같은 글이 없음] " + (h.get("content") or "")
                out["stale"] += 1
            continue
        cid, seq, did, name, k2, text = found
        if cid in seen:
            hits.remove(h)
            continue
        seen.add(cid)
        content = expand(db, {"content": _text({"kind": k2, "content": text}), "doc_id": did, "seq": seq})
        path = list(h.get("path") or [])[:-1] + [name]
        h.update({"chunk_id": cid, "doc_id": did, "filename": name, "content": content[:EXPAND_TO], "path": path})
        out[kind] += 1
    return out


# 화면 이름 「규정 이름 · 2014년 2월 03일」 의 날짜는 통과·제정·개정일(doc_title.display_name) — 같은 규정의 판이다
_REV_DATE = re.compile(r"\s·\s*((?:19|20)\d{2})\s*[년.\-/]\s*(\d{1,2})\s*[월.\-/]\s*(\d{1,2})\s*일?\.?\s*$")


def _revision(filename: str) -> tuple[str, str] | None:
    """「이름 · 개정일」 → (이름 열쇠, 'YYYYMMDD'). 그 꼴이 아니면 None."""
    from zzaimy.app.doc_family import family_key
    m = _REV_DATE.search(filename or "")
    if not m:
        return None
    base = family_key(filename[: m.start()])
    return (base, f"{m.group(1)}{int(m.group(2)):02d}{int(m.group(3)):02d}") if base else None


def _newest_in_family(db, doc_ids: set[int]) -> dict[int, int]:
    """후보 문서 → 후보 안 같은 계열(family) 가운데 최종본(원본 수정 시각이 가장 늦은 판, 같으면 번호가 큰 것). 계열이 없거나 혼자면 자기.

    「이름 · 개정일」 로 이름 붙은 규정은 개정일만 다른 판의 계열 열쇠가 달라 서로 묶이지 않으므로
    날짜를 뗀 이름으로 묶고 개정일이 늦은 판을 고른다. 저장된 family 는 그대로 둔다(반입 중복 판정이 개정판을 막지 않게).
    """
    if len(doc_ids) < 2:
        return {}
    try:
        with db._conn() as conn:
            ph = ",".join("?" * len(doc_ids))
            rows = conn.execute(f"SELECT d.id, d.family, COALESCE(MAX(a.mtime), 0), d.filename FROM documents d"
                                f" LEFT JOIN archive_files a ON a.doc_id = d.id"
                                f" WHERE d.id IN ({ph}) GROUP BY d.id, d.family, d.filename", list(doc_ids)).fetchall()
    except Exception:
        return {}
    best: dict[str, tuple[str, float, int]] = {}
    fam_of: dict[int, str] = {}
    for did, fam, mt, name in rows:
        rev = _revision(name or "")
        if rev:
            fam, date = "rev:" + rev[0], rev[1]
        elif fam:
            date = ""
        else:
            continue
        fam_of[int(did)] = fam
        key = (date, float(mt or 0), int(did))
        if fam not in best or key > best[fam]:
            best[fam] = key
    return {did: best[f][2] for did, f in fam_of.items()}


def build_increment(db, batch: int = 128, limit: int = 20000) -> dict:
    """색인에 없는 사업 문서 조각만 임베딩해 덧붙인다(지워진 조각은 뺀다). 글 = 문서 이름 + 본문 1200자(규정 계열과 같은 길이)."""
    import fcntl

    import numpy as np
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    # 색인 쓰기는 한 번에 하나 — 부르는 길(1분 주기·색인 주기)과 상관없이 색인 파일 옆 잠금으로(두 쓰기가 섞이면 색인이 깨진다)
    lockf = open(INDEX.with_suffix(".lock"), "a")
    try:
        fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lockf.close()
        return {"added": 0, "removed": 0, "total": 0, "pending": 0, "busy": True}
    try:
        return _build_increment(db, batch, limit)
    finally:
        fcntl.flock(lockf, fcntl.LOCK_UN)
        lockf.close()


def _renamed_chunks(db, live: set[int]) -> set[int]:
    """임베딩한 글은 「문서 이름 + 본문」이다 — 이름이 바뀐 문서의 조각은 옛 이름으로 임베딩돼 있으니 다시 계산할 대상으로 낸다.
    문서마다 임베딩 때의 이름을 옆 파일(grant_embeddings.names.json)에 두고 지금 이름과 견준다. 처음에는 지금 이름을 적기만 한다."""
    names_f = INDEX.with_suffix(".names.json")
    try:
        old = {int(k): v for k, v in json.loads(names_f.read_text(encoding="utf-8")).items()}
    except (OSError, ValueError):
        old = None
    with db._conn() as conn:
        now = {int(r[0]): r[1] or "" for r in conn.execute(
            "SELECT id, filename FROM documents WHERE doc_type IN ('grant', 'auto') AND status = 'reviewed'").fetchall()}
        changed = {d for d, n in now.items() if old is not None and d in old and old[d] != n}
        hit = set()
        if changed:
            ids = sorted(changed)
            for i in range(0, len(ids), 1000):
                part = ids[i:i + 1000]
                hit |= {int(r[0]) for r in conn.execute(
                    f"SELECT id FROM doc_chunks WHERE doc_id IN ({','.join('?' * len(part))})", part).fetchall()}
    if old != now:
        INDEX.parent.mkdir(parents=True, exist_ok=True)
        tmp = names_f.with_suffix(".tmp")
        tmp.write_text(json.dumps(now, ensure_ascii=False), encoding="utf-8")
        tmp.replace(names_f)
    return hit & live


def _build_increment_pg(db, batch: int, limit: int) -> dict:
    """pgvector 표(grant_vec)만 보고 색인을 따라잡는다(ADR-0057) — 표에 없는 살아 있는 조각을 임베딩해 넣고, 사라진 조각은 뺀다.
    배열 파일(npz)은 쓰지 않는다. 화면·점검이 읽는 메타(grant_embeddings.json)는 그대로 적는다."""
    with db._conn() as conn:
        live = {int(r[0]) for r in conn.execute(
            "SELECT c.id FROM doc_chunks c JOIN documents d ON d.id = c.doc_id"
            " WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed' AND c.kind IN (?, ?, ?)", TEXT_KINDS).fetchall()}
        have = {int(r[0]) for r in conn.execute("SELECT chunk_id FROM grant_vec").fetchall()}
    # 색인을 만든 임베딩 모델 — 서비스의 모델이 바뀌었으면 새 벡터를 옛 공간에 섞지 않고 멈춘다(전체를 다시 만들 일, 계획해서)
    from zzaimy.app.embed_search import served_model_name
    try:
        old_meta = json.loads(INDEX.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        old_meta = {}
    model = served_model_name()
    if model and old_meta.get("model") and old_meta["model"] != model:
        INDEX.with_suffix(".json").write_text(json.dumps({**old_meta, "model_mismatch": {"index": old_meta["model"], "now": model}},
                                                         ensure_ascii=False), encoding="utf-8")
        log.warning("사업 문서 색인 모델(%s)과 지금 임베딩 서비스 모델(%s)이 달라 증분을 멈춘다 — 전체 재색인 필요", old_meta["model"], model)
        return {"added": 0, "removed": 0, "total": len(have), "pending": 0, "model_mismatch": True}
    renamed = _renamed_chunks(db, live) & have           # 이름이 바뀐 문서의 조각 — 빼고 새 이름으로 다시 넣는다
    have -= renamed
    todo = sorted(live - have)
    gone = sorted((have | renamed) - live) + sorted(renamed)
    removed = pg_drop(db, gone)
    added = failed = 0
    new = _fetch(db, todo[:limit])
    for i in range(0, len(new), batch):
        part = new[i:i + batch]
        got = _encode_batch([f"{c['filename']}\n{c['content'][:1200]}" for c in part])
        keep = [(c, v) for c, v in zip(part, got) if v is not None]
        failed += len(part) - len(keep)
        if not keep:
            if failed >= batch * 3:
                raise RuntimeError("임베딩 서비스 없음")
            continue
        added += pg_put(db, [(c["id"], c["doc_id"], x) for c, x in keep])
    total = len(have) + len(renamed) - removed + added       # have 에서 이미 뺀 이름 바뀜 조각은 removed 에도 들어 있다
    INDEX.parent.mkdir(parents=True, exist_ok=True)
    INDEX.with_suffix(".json").write_text(json.dumps({"n_chunks": total, "added": added, "removed": removed, "renamed": len(renamed),
                                                      "backend": "pgvector", "model": model or old_meta.get("model") or ""},
                                                     ensure_ascii=False), encoding="utf-8")
    return {"added": added, "removed": removed, "total": total, "pending": max(0, len(todo) - limit)}


def _build_increment(db, batch: int, limit: int) -> dict:
    import os

    import numpy as np
    with db._conn() as conn:
        pg = _pg_ready(conn)
    if pg and os.environ.get("ZZAIMY_DENSE_BACKEND", "pgvector") == "pgvector":
        return _build_increment_pg(db, batch, limit)
    _cache["mtime"] = None                                 # 디스크의 현재 판으로 시작
    ids, vecs = _load()
    have = set(int(i) for i in ids) if ids is not None else set()
    # 번호만 먼저 — 본문은 새로 넣을 조각만 읽는다(조각 50만 개를 매번 통째로 읽지 않게)
    with db._conn() as conn:
        live = {int(r[0]) for r in conn.execute(
            "SELECT c.id FROM doc_chunks c JOIN documents d ON d.id = c.doc_id"
            " WHERE d.doc_type IN ('grant', 'auto') AND d.status = 'reviewed' AND c.kind IN (?, ?, ?)", TEXT_KINDS).fetchall()}
    todo = sorted(live - have)
    new = _fetch(db, todo[:limit])
    keep_mask = np.array([int(i) in live for i in ids]) if ids is not None and len(ids) else None
    if keep_mask is not None and keep_mask.all():
        keep_mask = None                                   # 빠진 조각이 없으면 걸러 낸 사본을 만들지 않는다
    new_ids: list[np.ndarray] = []
    new_vecs: list[np.ndarray] = []
    added = 0
    failed = 0
    for i in range(0, len(new), batch):
        part = new[i:i + batch]
        got = _encode_batch([f"{c['filename']}\n{c['content'][:1200]}" for c in part])
        keep = [(c, v) for c, v in zip(part, got) if v is not None]
        failed += len(part) - len(keep)
        if not keep:
            if failed >= batch * 3:
                raise RuntimeError("임베딩 서비스 없음")   # 서비스가 아예 안 되면 이번 회차는 여기까지
            continue
        new_vecs.append(np.asarray([x for _c, x in keep], dtype=np.float32))
        new_ids.append(np.array([c["id"] for c, _x in keep], dtype=np.int64))
        pg_put(db, [(c["id"], c["doc_id"], x) for c, x in keep])          # pgvector 표에도 바로(ADR-0057)
        added += len(keep)
    # 남길 것과 새것을 한 번에 한 배열로 — 묶음마다 vstack 하면 색인 크기(5GB)만 한 사본이 묶음 수만큼 생겼다 지워진다
    n_keep = int(keep_mask.sum()) if keep_mask is not None else (len(ids) if ids is not None else 0)
    dim = (vecs.shape[1] if vecs is not None and vecs.ndim == 2 and len(vecs) else
           (new_vecs[0].shape[1] if new_vecs else 0))
    out_ids = np.concatenate([(ids[keep_mask] if keep_mask is not None else ids) if ids is not None
                              else np.zeros((0,), dtype=np.int64), *new_ids]) if (added or n_keep) else np.zeros((0,), dtype=np.int64)
    out_vecs = None
    if dim and (added or (keep_mask is not None and n_keep != len(ids))):
        out_vecs = np.empty((n_keep + added, dim), dtype=np.float32)
        if n_keep:
            if keep_mask is not None:
                np.compress(keep_mask, vecs, axis=0, out=out_vecs[:n_keep])
            else:
                out_vecs[:n_keep] = vecs
        pos = n_keep
        for v in new_vecs:
            out_vecs[pos:pos + len(v)] = v
            pos += len(v)
        new_vecs.clear()
    removed = (len(ids) - n_keep) if ids is not None else 0
    if removed and keep_mask is not None:
        pg_drop(db, [int(i) for i in ids[~keep_mask]])                 # 지워진 조각은 pgvector 표에서도
    if added or removed:
        tmp = INDEX.with_name(f".{INDEX.stem}.{os.getpid()}.tmp.npz")
        # 압축하지 않는다 — 벡터는 거의 줄지 않고, 수 GB 를 회차마다 압축하면 색인 속도가 크게 떨어진다
        np.savez(tmp, ids=out_ids, vectors=out_vecs if out_vecs is not None else np.zeros((0, 1)))
        out_vecs = None
        ids = vecs = None
        _cache.update(mtime=None, ids=None, vecs=None)
        try:
            _check(tmp)                                    # 검사한 뒤에만 바꾼다(본체를 다시 읽지 않고)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise
        if INDEX.exists():
            try:
                _check(INDEX)
                INDEX.replace(PREV)                        # 직전 정상본을 남긴다
            except Exception:
                pass                                       # 깨진 것은 정상본으로 남기지 않는다
        tmp.replace(INDEX)
        (INDEX.with_suffix(".json")).write_text(json.dumps({"n_chunks": int(len(out_ids)), "added": added, "removed": removed},
                                                           ensure_ascii=False), encoding="utf-8")
    return {"added": added, "removed": removed, "total": int(len(out_ids)), "pending": max(0, len(todo) - limit)}


def _pg_ready(conn) -> bool:
    if getattr(conn, "dialect", "") != "postgres":
        return False
    return bool(conn.execute("SELECT to_regclass('grant_vec')").fetchone()[0])


def pg_put(db, rows: list[tuple]) -> int:
    """(조각 번호, 문서 번호, 벡터) 들을 pgvector 표(grant_vec)에 넣는다 — 이미 있으면 바꾼다. 표가 없으면 아무것도 하지 않는다."""
    if not rows:
        return 0
    try:
        with db._conn() as conn:
            if not _pg_ready(conn):
                return 0
            conn.raw.execute("SET statement_timeout = 0")
            vals = [(int(c), int(d) if d is not None else None, "[" + ",".join(f"{float(x):.5f}" for x in v) + "]") for c, d, v in rows]
            conn.executemany("INSERT INTO grant_vec (chunk_id, doc_id, emb) VALUES (?, ?, ?::halfvec)"
                             " ON CONFLICT (chunk_id) DO UPDATE SET doc_id = excluded.doc_id, emb = excluded.emb", vals)
        return len(rows)
    except Exception as e:
        log.warning("pgvector 표 넣기 실패(%s) — 다음 맞추기(178 --load)에서 채운다", type(e).__name__)
        return 0


def pg_drop(db, chunk_ids: list[int]) -> int:
    if not chunk_ids:
        return 0
    try:
        with db._conn() as conn:
            if not _pg_ready(conn):
                return 0
            for i in range(0, len(chunk_ids), 5000):
                part = chunk_ids[i:i + 5000]
                conn.execute(f"DELETE FROM grant_vec WHERE chunk_id IN ({','.join('?' * len(part))})", part)
        return len(chunk_ids)
    except Exception as e:
        log.warning("pgvector 표 지우기 실패(%s)", type(e).__name__)
        return 0


def _fetch(db, chunk_ids: list[int]) -> list[dict]:
    """조각 번호 → 색인용 글(문서 이름 포함)."""
    out = []
    with db._conn() as conn:
        for i in range(0, len(chunk_ids), 500):
            part = chunk_ids[i:i + 500]
            rows = conn.execute(
                "SELECT c.id, c.kind, c.content, d.filename, c.doc_id FROM doc_chunks c JOIN documents d ON d.id = c.doc_id"
                f" WHERE c.id IN ({','.join('?' * len(part))})", part).fetchall()
            for r in rows:
                out.append({"id": int(r[0]), "filename": r[3], "content": _text({"kind": r[1], "content": r[2]}), "doc_id": int(r[4])})
    out.sort(key=lambda c: c["id"])
    return out
