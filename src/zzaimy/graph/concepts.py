"""같은 뜻 묶기 — 문서·사업마다 따로 생긴 단위과제·성과지표 노드를 개념(concept) 노드로 이어 준다(12-12 사용자:
「온톨로지면 문서 사이, 비슷한 말끼리도 이어져야 — 어디서는 이것, 다른 데서는 저것인데 같은 걸 뜻하는 것」).

- 같은 뜻(same_as): 이름이 같거나 띄어쓰기·괄호 꼬리((%)·(명))·기호·(예시)만 다른 노드를 개념 하나에 잇는다.
  노드끼리 모두 잇지 않고 개념 하나로 모은다 — 「취업률」 이 사업 40곳에 있어도 선이 40개.
- 비슷한 말(similar_to): 개념끼리 이름 글자가 아주 비슷한 것(두 글자 묶음 겹침 0.85 이상, 단위가 다르면 빼고) — 추정이라 유사도 기준으로 남긴다.
- 그래프를 지을 때마다(scripts/157) 처음부터 다시 계산한다 — 문서가 늘면 따라온다.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict


TYPES = ("indicator", "unit")
SIMILAR = 0.85
_JUNK = re.compile(r"【|】|작성방법|OOO|○○|ㅇㅇ|재\s*작성|요망|\(예시\)|예시\)")
_COMMON_GRAM = 400            # 이보다 많은 이름에 나오는 두 글자는 후보 찾기에 쓰지 않는다(「사업」「운영」 같은 것)


_UNIT = re.compile(r"[(\[［（]\s*(%|％|명|건|점|개|개소|개사|천원|백만원|억원|만원|원|회|시간|학점|과목|팀|\d{1,2}|[ivxIVX]{1,4})\s*[)\]］）]")
_CODE = re.compile(r"^\s*(?:\[\s*(?:과제|서식|핵심|자율|별지|붙임|별첨|양식|표|그림)?\s*[\d①-⑳][^\]]{0,14}\]|\[\s*(?:핵심|자율)[^\]]{0,24}\]|[(（]\s*예시\s*[)）])\s*")


def unit_of(label: str) -> str:
    """이름 끝 단위 표지((%)·[명]·(천원)) — 번호((1)·(2))는 단위가 아니다."""
    us = [u for u in _UNIT.findall(str(label or "")) if not re.fullmatch(r"\d{1,2}|[ivxIVX]{1,4}", u)]
    return {"％": "%"}.get(us[-1], us[-1]) if us else ""


def key_of(label: str) -> str:
    """같은 뜻 열쇠 — 띄어쓰기·기호·단위 괄호·번호 괄호·앞 꼬리표([과제1-3]·(예시))만 다른 이름은 같다.
    괄호 안 내용(「(글로컬대학)」「(총괄)」)은 다른 것을 가리키므로 남긴다."""
    s = _CODE.sub("", str(label or ""))
    s = _UNIT.sub("", s)
    return re.sub(r"[\s·ㆍ‧∙•,./\-'\"「」『』()（）\[\]:：]", "", s).lower()


def _grams(k: str) -> set[str]:
    return {k[i:i + 2] for i in range(len(k) - 1)}


def _jac(a: set, b: set) -> float:
    return len(a & b) / max(1, len(a | b))


def plan(rows: list[tuple[str, str, str]]) -> tuple[list[tuple], list[tuple]]:
    """(노드 id, 갈래, 이름) 목록 → (개념 노드들, 관계들) — DB 없이 셈만(시험하기 쉽게)."""
    groups: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
    for nid, typ, label in rows:
        if typ not in TYPES or not label or len(label) > 80 or _JUNK.search(label):
            continue
        k = key_of(label)
        if len(k) < 2:
            continue
        groups[(typ, k)].append((nid, label))
    # 단위가 서로 다른 것(만족도 % · 만족도 점)은 다른 개념 — 단위 없는 이름은 가장 흔한 단위 쪽에 붙인다
    split: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for (typ, k), mem in groups.items():
        us = Counter(unit_of(l) for _, l in mem if unit_of(l))
        if len(us) <= 1:
            split[(typ, k)] = mem
            continue
        top = us.most_common(1)[0][0]
        for nid, l in mem:
            u = unit_of(l) or top
            split.setdefault((typ, k if u == top else f"{k}#{u}"), []).append((nid, l))
    groups = defaultdict(list, split)
    units = {g: Counter(unit_of(l) for _, l in mem).most_common(1)[0][0] for g, mem in groups.items()}
    # 비슷한 말 — 같은 갈래 안에서 두 글자 묶음으로 후보를 좁혀 견준다
    sim: list[tuple[tuple, tuple, float]] = []
    for typ in TYPES:
        keys = [k for (t, k) in groups if t == typ and len(k) >= 4]
        grams = {k: _grams(k) for k in keys}
        df = Counter(g for k in keys for g in grams[k])
        index: dict[str, list[str]] = defaultdict(list)
        for k in keys:
            for g in grams[k]:
                if df[g] <= _COMMON_GRAM:
                    index[g].append(k)
        for k in keys:
            cand = Counter(o for g in grams[k] if df[g] <= _COMMON_GRAM for o in index[g] if o > k)
            need = max(2, int(len(grams[k]) * 0.6))
            for o, n in cand.items():
                if n < need:
                    continue
                j = _jac(grams[k], grams[o])
                ua, ub = units[(typ, k)], units[(typ, o)]
                same_but_digits = re.sub(r"\d", "", k) == re.sub(r"\d", "", o)    # 10월·12월, 2차·5차 — 다른 회차이지 비슷한 말이 아니다
                if j >= SIMILAR and not same_but_digits and not (ua and ub and ua != ub):      # 단위가 다른 지표(비율 % · 수 명)는 다른 것
                    sim.append(((typ, k), (typ, o), round(j, 2)))
    in_sim = {a for a, _, _ in sim} | {b for _, b, _ in sim}
    nodes, edges = [], []
    cid: dict[tuple[str, str], str] = {}
    for (typ, k), mem in groups.items():
        if len(mem) < 2 and (typ, k) not in in_sim:
            continue
        c = f"concept:{typ}:{hashlib.sha1(k.encode()).hexdigest()[:12]}"
        cid[(typ, k)] = c
        names = Counter(lbl for _, lbl in mem)
        label = names.most_common(1)[0][0]
        nodes.append((c, "concept", label, {"of": typ, "key": k, "n_members": len(mem),
                                            "names": [n for n, _ in names.most_common(8)]}, None))
        for nid, lbl in mem:
            same = key_of(lbl) == k and lbl.strip() == label.strip()
            edges.append((nid, c, "same_as", "식별자 일치",
                          [f"이름 「{lbl[:60]}」" + (" 이 같음" if same else f" — 「{label[:60]}」 과 표기만 다름(띄어쓰기·괄호·기호)")]))
    for a, b, j in sim:
        if a in cid and b in cid:
            la = next(n[2] for n in nodes if n[0] == cid[a])
            lb = next(n[2] for n in nodes if n[0] == cid[b])
            edges.append((cid[a], cid[b], "similar_to", "유사도", [f"「{la[:50]}」 · 「{lb[:50]}」 이름 글자 겹침 {j}"], j))
    return nodes, edges


def link(db) -> dict:
    """그래프의 단위과제·성과지표를 개념 노드로 다시 묶는다(옛 개념·같은 뜻·비슷한 말 관계는 지우고)."""
    from zzaimy.graph import kg_store
    with db._conn() as conn:
        rows = [tuple(r) for r in conn.execute("SELECT id, type, label FROM kg_nodes WHERE type IN ('indicator', 'unit')").fetchall()]
    nodes, edges = plan(rows)
    with db._conn() as conn:
        conn.execute("DELETE FROM kg_edges WHERE kind IN ('same_as', 'similar_to')")
        conn.execute("DELETE FROM kg_nodes WHERE type = 'concept'")
        kg_store.put_nodes(conn, nodes)
        kg_store.put_edges(conn, edges)
    return {"concepts": len(nodes), "same_as": sum(1 for e in edges if e[2] == "same_as"),
            "similar_to": sum(1 for e in edges if e[2] == "similar_to")}
