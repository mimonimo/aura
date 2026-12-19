"""사업 문서 의미 색인(grant_vec)에서 똑같은 벡터는 대표 하나만 HNSW 에 넣는다.

12-19 측정: 157만 조각 중 56만 개(35%)가 다른 조각과 벡터가 똑같다(양식 번호 「❶」 만 든 1칸 표, 같은 표가 든 여러 문서).
같은 벡터가 수백 개 모이면 HNSW 의 이웃 목록이 그 무더기끼리만 이어져, 그 근처로 내려온 질의는 무더기만 돌려받는다
(「교원 연구년 신청 자격은 무엇인가?」: 222개만 나오고 정확 검색 상위 60과 겹침 0, ef_search 1000 도 같음).
그러면 앱은 정확 검색(2.7~3.8초, CPU 4개)으로 물러난다.

바꾸는 것
- 열 둘을 더한다: ekey(벡터 지문 md5), rep_id(대표면 NULL, 아니면 대표의 chunk_id).
- HNSW 는 대표만(WHERE rep_id IS NULL). 앱은 색인으로 대표를 뽑고 rep_id 로 같은 벡터 조각을 모두 펼친 뒤 권한으로 거른다
  (펼친 조각의 거리는 대표와 같다 — 결과는 정확 검색과 같은 기준).
- 대표·지문은 트리거가 맞춘다: 넣기·벡터 바꾸기 때 지문과 대표를 정하고, 대표가 지워지거나 벡터가 바뀌면 남은 조각 중 하나를 대표로 올린다.
  지우는 길(문서 지우기·색인 맞추기·187)이 여럿이라 앱 코드가 아니라 표에 둔다.

순서(운영 VM, 무거운 작업은 하나씩 — vm-memory 규칙)
  --build   새 표 grant_vec_new 를 만든다(기존 표·검색은 그대로). 색인까지 수십 분.
  --check   새 표의 색인 검색이 정확 검색과 같은지 질의 묶음으로 잰다.
  --swap    만드는 동안 바뀐 조각을 맞추고 이름을 바꿔 끼운다(옛 표는 grant_vec_old).
  --drop-old  확인 뒤 옛 표를 지운다.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path.cwd() if (Path.cwd() / "data/platform").is_dir() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

TRIGGER_SQL = """
CREATE OR REPLACE FUNCTION grant_vec_rep_before() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    NEW.ekey := md5(NEW.emb::text);
    IF TG_OP = 'UPDATE' AND OLD.ekey IS NOT DISTINCT FROM NEW.ekey THEN
        NEW.rep_id := OLD.rep_id;
        RETURN NEW;
    END IF;
    SELECT g.chunk_id INTO NEW.rep_id FROM {t} g
     WHERE g.ekey = NEW.ekey AND g.rep_id IS NULL AND g.chunk_id <> NEW.chunk_id LIMIT 1;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION grant_vec_rep_after() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE nr bigint;
BEGIN
    IF OLD.rep_id IS NULL AND (TG_OP = 'DELETE' OR OLD.ekey IS DISTINCT FROM NEW.ekey) THEN
        SELECT min(g.chunk_id) INTO nr FROM {t} g WHERE g.rep_id = OLD.chunk_id;
        IF nr IS NOT NULL THEN
            UPDATE {t} SET rep_id = NULL WHERE chunk_id = nr;
            UPDATE {t} SET rep_id = nr WHERE rep_id = OLD.chunk_id;
        END IF;
    END IF;
    RETURN NULL;
END $$;

DROP TRIGGER IF EXISTS grant_vec_rep_b ON {t};
DROP TRIGGER IF EXISTS grant_vec_rep_a ON {t};
CREATE TRIGGER grant_vec_rep_b BEFORE INSERT OR UPDATE OF emb ON {t} FOR EACH ROW EXECUTE FUNCTION grant_vec_rep_before();
CREATE TRIGGER grant_vec_rep_a AFTER DELETE OR UPDATE OF emb ON {t} FOR EACH ROW EXECUTE FUNCTION grant_vec_rep_after();
"""


def _db():
    from zzaimy.app.db import Database
    return Database(ROOT / "data/platform/platform.db")


def _say(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def build(db, workers: int, mem: str) -> None:
    with db._conn() as c:
        c.execute("SET statement_timeout = 0")
        if c.execute("SELECT to_regclass('grant_vec_new')").fetchone()[0]:
            sys.exit("grant_vec_new 가 이미 있다 — --swap 하거나 지우고 다시")
        _say("새 표 채우기(대표 = 같은 벡터 중 가장 작은 조각 번호)")
        c.execute("""CREATE TABLE grant_vec_new AS
                     SELECT chunk_id, doc_id, emb, k AS ekey, NULLIF(min(chunk_id) OVER (PARTITION BY k), chunk_id) AS rep_id
                       FROM (SELECT chunk_id, doc_id, emb, md5(emb::text) AS k FROM grant_vec) s""")
        n, reps = c.execute("SELECT count(*), count(*) FILTER (WHERE rep_id IS NULL) FROM grant_vec_new").fetchone()
        _say(f"행 {n} · 대표 {reps} · 묶인 조각 {n - reps}")
        c.execute("ALTER TABLE grant_vec_new ADD PRIMARY KEY (chunk_id)")
        c.execute("CREATE INDEX grant_vec_new_doc ON grant_vec_new (doc_id)")
        c.execute("CREATE INDEX grant_vec_new_rep ON grant_vec_new (rep_id) WHERE rep_id IS NOT NULL")
        c.execute("CREATE INDEX grant_vec_new_ekey ON grant_vec_new (ekey)")
        _say("HNSW(대표만) 만들기")
        c.execute(f"SET maintenance_work_mem = '{mem}'")
        c.execute(f"SET max_parallel_maintenance_workers = {int(workers)}")
        c.execute("CREATE INDEX grant_vec_new_hnsw ON grant_vec_new USING hnsw (emb halfvec_ip_ops)"
                  " WITH (m = 16, ef_construction = 64) WHERE rep_id IS NULL")
        c.raw.execute(TRIGGER_SQL.format(t="grant_vec_new"))
        c.execute("ANALYZE grant_vec_new")
    _say("끝")


QUESTIONS = [
    "교원 연구년(연구안식년) 신청 자격은 무엇인가?\n\n[담당자 원문]\n교원 연구년 신청 자격은?",
    "졸업에 필요한 학점 요건은 무엇인가?", "교원 연구년 신청 자격", "졸업 학점 요건", "출장비 정산 절차",
    "예산 내역 성과지표 평가 기준", "LINC 사업 연차 평가 결과", "추진실적", "산학협력 성과 지표 달성도",
    "전문대학 혁신지원사업 자율성과지표", "현장실습 학생 만족도 조사 결과", "취업률 향상 프로그램 운영 실적",
    "교육과정 개편 위원회 구성", "장학금 지급 기준", "기자재 구입 예산 집행 내역", "지역 산업체 연계 교육 과정",
]


def check(db) -> None:
    """새 표: 대표 색인 → 펼치기 결과가 정확 검색(전체 행 정렬) 상위 60 과 얼마나 겹치나. 옛 표 색인도 함께."""
    from zzaimy.app import grant_search as G
    with db._conn() as c:
        c.execute("SET statement_timeout = 0")
        for q in QUESTIONS:
            v = G._encode([q])[0]
            vec = "[" + ",".join(f"{float(x):.5f}" for x in v) + "]"
            c.execute("SET enable_indexscan = off")
            ex = c.execute("SELECT chunk_id, emb <#> ?::halfvec FROM grant_vec_new ORDER BY 2 LIMIT 60", [vec]).fetchall()
            c.execute("SET enable_indexscan = on")
            ex_d = [round(float(r[1]), 4) for r in ex]
            c.execute("SET hnsw.ef_search = 300")
            c.execute("SET hnsw.iterative_scan = relaxed_order")
            t = time.time()
            reps = c.execute("SELECT chunk_id, emb <#> ?::halfvec FROM grant_vec_new WHERE rep_id IS NULL ORDER BY emb <#> ?::halfvec LIMIT 100",
                             [vec, vec]).fetchall()
            dist = {int(r[0]): float(r[1]) for r in reps}
            mem = c.execute("SELECT chunk_id, rep_id FROM grant_vec_new WHERE rep_id = ANY(?)", [list(dist)]).fetchall()
            allr = sorted([(d, cid) for cid, d in dist.items()] + [(dist[int(r[1])], int(r[0])) for r in mem])[:60]
            dt = time.time() - t
            got_d = [round(d, 4) for d, _ in allr]
            old = c.execute("SELECT chunk_id FROM grant_vec ORDER BY emb <#> ?::halfvec LIMIT 60", [vec]).fetchall()
            # 같은 거리 묶음은 어느 조각이 들어가도 같다 — 거리 목록으로 견준다
            same = sum(1 for a, b in zip(sorted(ex_d), sorted(got_d)) if abs(a - b) < 1e-3)
            ov_old = len({int(r[0]) for r in old} & {int(r[0]) for r in ex})
            _say(f"{q[:24]!r:28} 새 색인 {dt:.2f}s 거리 일치 {same}/60 · 옛 색인 겹침 {ov_old}/60")


def swap(db) -> None:
    with db._conn() as c:
        c.execute("SET statement_timeout = 0")
        with c.raw.transaction():
            c.execute("LOCK TABLE grant_vec IN EXCLUSIVE MODE")       # 맞추는 동안 색인 맞추기가 끼어들지 않게(읽기는 된다)
            gone = c.execute("DELETE FROM grant_vec_new n WHERE NOT EXISTS (SELECT 1 FROM grant_vec o WHERE o.chunk_id = n.chunk_id)").rowcount
            added = c.execute("INSERT INTO grant_vec_new (chunk_id, doc_id, emb) SELECT o.chunk_id, o.doc_id, o.emb FROM grant_vec o"
                              " WHERE NOT EXISTS (SELECT 1 FROM grant_vec_new n WHERE n.chunk_id = o.chunk_id)").rowcount
            moved = c.execute("UPDATE grant_vec_new n SET doc_id = o.doc_id FROM grant_vec o"
                              " WHERE o.chunk_id = n.chunk_id AND o.doc_id IS DISTINCT FROM n.doc_id").rowcount
            _say(f"만드는 동안 바뀐 것: 빠짐 {gone} · 새로 {added} · 문서 바뀜 {moved}")
            for old, new in (("grant_vec", "grant_vec_old"), ("grant_vec_new", "grant_vec")):
                c.execute(f"ALTER TABLE {old} RENAME TO {new}")
            for old, new in (("grant_vec_pkey", "grant_vec_old_pkey"), ("grant_vec_hnsw", "grant_vec_old_hnsw"), ("grant_vec_doc", "grant_vec_old_doc"),
                             ("grant_vec_new_pkey", "grant_vec_pkey"), ("grant_vec_new_hnsw", "grant_vec_hnsw"),
                             ("grant_vec_new_doc", "grant_vec_doc"), ("grant_vec_new_rep", "grant_vec_rep"), ("grant_vec_new_ekey", "grant_vec_ekey")):
                c.execute(f"ALTER INDEX {old} RENAME TO {new}")
            # 트리거 함수는 표 이름을 글로 품는다 — 새 이름으로 다시 만든다(옛 표에는 트리거가 없다)
            c.raw.execute(TRIGGER_SQL.format(t="grant_vec"))
    _say("바꿔 끼움 끝 — 앱은 다음 질의부터 대표 색인을 쓴다(열 rep_id 를 보고 고름)")


def drop_old(db) -> None:
    with db._conn() as c:
        c.execute("SET statement_timeout = 0")
        c.execute("DROP TABLE IF EXISTS grant_vec_old")
    _say("옛 표 지움")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--build", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--swap", action="store_true")
    g.add_argument("--drop-old", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--mem", default="8GB")
    a = ap.parse_args()
    db = _db()
    if a.build:
        build(db, a.workers, a.mem)
    elif a.check:
        check(db)
    elif a.swap:
        swap(db)
    else:
        drop_old(db)
