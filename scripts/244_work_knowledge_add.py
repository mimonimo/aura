#!/usr/bin/env python3
"""회차 점검에서 찾은 실수·처방을 작업 방법 지식(app/work_knowledge)에 넣는다 — 12-12 사용자 「작업 반복하는 것도 학습되면 좋을 듯」.

마무리 검수 기록만이 아니라, 회차마다 자리 점검(242)·알림 다시 돌리기(243)·걸음 기록에서 개발 쪽이 찾아 고친 것도
같은 그래프에 「점검」 출처로 쌓는다. 같은 글이 이미 있으면 그 노드에 출처·확인 수만 더한다(add 의 비슷한 글 합치기).

    python scripts/244_work_knowledge_add.py docs/work_knowledge/eval_findings.json --base data/platform --ref v4-회차12

JSON: [{kind(스킬|방법|절차|실수), title, text 또는 desc, keys, tools, status(확정|후보), treat: [처방 title …], warn: [주의할 실수 title …],
       steps·checks·examples(스킬)}]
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
    ap.add_argument("file", nargs="?")
    ap.add_argument("--rename", help="옛 제목 → 새 제목 JSON(이름 다듬기)")
    ap.add_argument("--texts", help="제목 → 새 글(text·desc·steps·checks·examples) JSON(문구 다듬기)")
    ap.add_argument("--base", default="data/platform")
    ap.add_argument("--ref", default="", help="출처 이름(회차 등)")
    a = ap.parse_args()
    if a.rename:
        print("이름 바꿈", wk.rename(Path(a.base), json.loads(Path(a.rename).read_text(encoding="utf-8"))))
    if a.texts:
        print("글 바꿈", wk.set_texts(Path(a.base), json.loads(Path(a.texts).read_text(encoding="utf-8"))))
    if (a.rename or a.texts) and not a.file:
        return 0
    items = json.loads(Path(a.file).read_text(encoding="utf-8"))
    base = Path(a.base)
    ids: dict[str, str] = {}

    def put(it: dict, rel: bool) -> str:
        by_title = {n["title"]: n["id"] for n in wk.load(base)["nodes"]}
        res = lambda ts: [x for x in (ids.get(t) or by_title.get(t) for t in ts or []) if x]
        return wk.add(base, kind=it["kind"], title=it["title"], text=it.get("text") or it.get("desc", ""), keys=it.get("keys", ()),
                      tools=it.get("tools", ()), status=it.get("status", "후보"),
                      source={"from": "점검", "ref": f"eval:{a.ref}:{it['title']}"},
                      treat=res(it.get("treat")) if rel else None, warn=res(it.get("warn")) if rel else None,
                      **{f: it[f] for f in wk.SKILL_FIELDS if it.get(f)})
    links = [it for it in items if not (it.get("text") or it.get("desc"))]    # 글 없이 제목·관계만 — 있는 노드끼리 잇기만
    items = [it for it in items if it.get("text") or it.get("desc")]
    for it in items:                                       # 먼저 노드를 다 넣고(이어질 제목이 생기게), 다음에 처방·주의 잇기
        ids[it["title"]] = put(it, False)
    for it in items:
        if it.get("treat") or it.get("warn"):
            put(it, True)
    for it in links:
        ids[it["title"]] = f"이음 {wk.link(base, it['title'], '주의', it.get('warn') or []) + wk.link(base, it['title'], '처방', it.get('treat') or [])}"
    print(json.dumps(ids, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
