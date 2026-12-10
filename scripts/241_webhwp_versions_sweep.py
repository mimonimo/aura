#!/usr/bin/env python3
"""한글 문서함 앞 판 한꺼번에 정리 — 남기기 규칙(webhwp.version_policy: 최근 N 개 + 기간 안)을 문서함 전체에 한 번 적용한다.

저장할 때마다 그 문서의 판은 규칙대로 맞춰지지만, 규칙 전부터 쌓였거나 그 뒤 저장이 없던 문서의 판은 남는다. 이 스크립트가 그것을 맞춘다.
옛 판은 지우지 않고 부서 휴지통(.휴지통/.판/<폴더>)으로 옮기며, AURA 되돌리기 목록이 가리키는 판은 남긴다.
기본은 옮길 판의 수·크기만 보이고(읽기만), --apply 를 붙여야 옮긴다.

사용(VM, 운영 폴더에서 .env.local 과 함께):
  set -a; . ./.env.local; set +a
  PYTHONPATH=src .venv/bin/python scripts/241_webhwp_versions_sweep.py            # 볼 것만
  PYTHONPATH=src .venv/bin/python scripts/241_webhwp_versions_sweep.py --apply    # 옮기기
규칙을 바꾸려면 ZZAIMY_WEBHWP_VERSION_KEEP(판 수)·ZZAIMY_WEBHWP_VERSION_DAYS(일).
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

from zzaimy.app import webhwp  # noqa: E402
from zzaimy.app.db import Database  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="data/platform/platform.db")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()
    db_path = Path(args.db)
    base = db_path.parent
    db = Database(db_path)
    keep, days = webhwp.version_policy()
    todo = webhwp.sweep_versions(db, base, dry_run=True)
    size = sum(p.stat().st_size for p in todo if p.exists())
    by_dept = Counter(webhwp.dept_of_path(base, str(p)) or "?" for p in todo)
    print(f"규칙: 최근 {keep}개 + {days:g}일 안 · 옮길 판 {len(todo)}개 · {size / 1e6:.1f}MB")
    for d, n in by_dept.most_common():
        print(f"  {d}: {n}")
    if not args.apply:
        print("볼 것만 — 옮기려면 --apply")
        return 0
    moved = webhwp.sweep_versions(db, base)
    print(f"휴지통으로 옮김: {len(moved)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
