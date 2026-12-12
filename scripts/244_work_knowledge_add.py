#!/usr/bin/env python3
"""회차 점검에서 찾은 실수·처방을 작업 방법 지식(app/work_knowledge)에 넣는다 — 12-12 사용자 「작업 반복하는 것도 학습되면 좋을 듯」.

마무리 검수 기록만이 아니라, 회차마다 자리 점검(242)·알림 다시 돌리기(243)·걸음 기록에서 개발 쪽이 찾아 고친 것도
같은 그래프에 「점검」 출처로 쌓는다. 같은 글이 이미 있으면 그 노드에 출처·확인 수만 더한다(add 의 비슷한 글 합치기).

    python scripts/244_work_knowledge_add.py docs/work_knowledge/eval_findings.json --base data/platform --ref v4-회차12

JSON: [{kind, title, text, keys, tools, status(확정|후보), treat: [처방 노드 title …]}]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from zzaimy.app import work_knowledge as wk  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file")
    ap.add_argument("--base", default="data/platform")
    ap.add_argument("--ref", required=True, help="출처 이름(회차 등)")
    a = ap.parse_args()
    items = json.loads(Path(a.file).read_text(encoding="utf-8"))
    base = Path(a.base)
    ids: dict[str, str] = {}
    for it in items:                                       # 처방부터 넣도록 treat 없는 것 먼저
        if it.get("treat"):
            continue
        ids[it["title"]] = wk.add(base, kind=it["kind"], title=it["title"], text=it["text"], keys=it.get("keys", ()),
                                  tools=it.get("tools", ()), status=it.get("status", "후보"),
                                  source={"from": "점검", "ref": f"eval:{a.ref}:{it['title']}"})
    g = wk.load(base)
    by_title = {n["title"]: n["id"] for n in g["nodes"]}
    for it in items:
        if not it.get("treat"):
            continue
        treat = [ids.get(t) or by_title.get(t) for t in it["treat"]]
        ids[it["title"]] = wk.add(base, kind=it["kind"], title=it["title"], text=it["text"], keys=it.get("keys", ()),
                                  tools=it.get("tools", ()), status=it.get("status", "후보"),
                                  source={"from": "점검", "ref": f"eval:{a.ref}:{it['title']}"}, treat=[t for t in treat if t])
    print(json.dumps(ids, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
