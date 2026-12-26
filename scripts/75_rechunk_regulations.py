"""규정 조각 재분할 — 조각화 규칙이 바뀐 뒤 기존 문서에 소급 적용한다.

규칙은 반입 경로와 같다: chunk_document(조문형·서술형 자동 판별) → index_ready(잡음 관문).
문장 속 조 참조에서는 끊지 않고, 본문 없는 조각은 이웃과 합치며, 중복을 없애고 1,400자에서 자른다.
크기 분할 뒤에도 얇은 조각은 합치고, 표 블록은 행 단위로 나누며, 본문 없는 번호 줄은 표제여도 뺀다.

원문 선택: 기본은 documents.masked_text. 비전 판독·오타 교정을 거친 문서는
조각 본문이 교정본이라(masked_text는 교정 전) 기존 조각을 이어 붙여 쓴다.
reg_title·sector·dept는 기존 조각에서 그대로 가져온다.

실행 전 조각 표 전체를 JSON 으로 백업한다(되돌리기: 백업의 조각을 문서별로 add_regulation_chunks 로 다시 넣는다).
DB 는 앱과 같은 연결(Database — PostgreSQL·SQLite 모두)로 읽는다 — 운영이 PostgreSQL 로 옮긴 뒤 sqlite3 로 직접 열면
「file is not a database」 로 멈췄다(12-27).
조각 id가 바뀌므로 임베딩·합성 질의 세트가 낡는다 → 66_reindex.sh를 이어서.

실행(VM, .env.local 을 읽고): env PYTHONPATH=src .venv/bin/python scripts/75_rechunk_regulations.py [--dry-run] [--docs 1,2,3]
"""

from __future__ import annotations

import argparse
import gzip
import json
from datetime import datetime
from pathlib import Path

DB = Path("data/platform/platform.db")
BACKUP_DIR = Path("data/platform/backups")


def _source_text(row: dict, old_chunks: list[dict]) -> tuple[str, str]:
    note = row.get("parse_note") or ""
    corrected = ("오타 교정" in note) or ("비전 판독" in note)
    mt = (row.get("masked_text") or "").strip()
    old_len = sum(len(c["content"]) for c in old_chunks)
    if corrected or not mt or len(mt) < 0.8 * old_len:
        return "\n".join(c["content"] for c in old_chunks), "기존 조각 결합"
    return mt, "masked_text"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--docs", default="", help="이 문서 번호들만(쉼표)")
    args = ap.parse_args()

    import sys
    sys.path.insert(0, "src")
    from zzaimy.app.db import Database
    from zzaimy.app.regulations import chunk_document, index_ready

    if not DB.exists():
        print(f"{DB} 없음 — 멈춤(없는 경로를 주면 빈 DB 파일이 생긴다)")
        return 1
    only = {int(x) for x in args.docs.split(",") if x.strip()}
    db = Database(DB)
    with db._conn() as conn:
        docs = [dict(r) for r in conn.execute(
            "SELECT id, filename, parse_note, masked_text FROM documents"
            " WHERE doc_type='regulation' ORDER BY id")]
        old_all = [dict(r) for r in conn.execute(
            "SELECT id, doc_id, reg_title, heading, content, sector, dept, access_level"
            " FROM regulation_chunks ORDER BY id")]
    if only:
        docs = [d for d in docs if int(d["id"]) in only]
    by_doc: dict[int, list[dict]] = {}
    for c in old_all:
        by_doc.setdefault(c["doc_id"], []).append(c)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    if not args.dry_run:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        with gzip.open(BACKUP_DIR / f"regulation_chunks-{stamp}.json.gz", "wt",
                       encoding="utf-8") as f:
            json.dump(old_all, f, ensure_ascii=False)
        print(f"백업: {BACKUP_DIR}/regulation_chunks-{stamp}.json.gz ({len(old_all)} 조각)")

    tot_old = tot_new = 0
    for d in docs:
        old = by_doc.get(d["id"], [])
        if not old:
            continue
        text, src = _source_text(d, old)
        chunks, dropped = index_ready(d["id"], chunk_document(text))
        tot_old += len(old)
        tot_new += len(chunks)
        print(f"{d['id']:6d} {(d['filename'] or '')[:34]:<34} {src:<10} {len(old):4d} → {len(chunks):4d}"
              + (f" (잡음 {dropped} 제외)" if dropped else ""))
        if args.dry_run or not chunks:
            continue
        db.add_regulation_chunks(
            d["id"], old[0]["reg_title"], chunks,
            sector=old[0].get("sector") or "common", dept=old[0].get("dept") or "공통",
            access_level=old[0].get("access_level") or "public",
        )
    print(f"합계 {tot_old} → {tot_new} 조각" + (" (dry-run)" if args.dry_run else ""))
    if not args.dry_run:
        (DB.parent / ".reindex-needed").touch()
        print("재색인 필요 표시 — scripts/66_reindex.sh 를 이어서 실행")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
