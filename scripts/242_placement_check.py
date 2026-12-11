"""글 자리 점검 — 요청 하나가 문서의 어디를 바꿨는지 앞뒤 작업본을 맞대어 본다(12-11).

왜(12-11 사용자): 「절을 써 달라면 그 절에만, 고쳐 달라면 그것만」. 목차·표지·작성방법 상자나 다른 절에 글이 들어가면 안 된다.
시험 회차(runs/<시각>/turn_NN.hwpx = 요청 NN 뒤의 작업본, run.json 의 turns[].text = 요청 글)를 차례로 맞대어
요청마다 (1) 바뀐 필드(절 필드는 이어 쓰기 필드까지 한 절로) (2) 필드 밖에서 바뀐 문단(목차·표지·안내 상자·제목)
(3) 요청이 가리킨 필드 밖의 필드가 바뀌었는지를 적고 판정한다.

판정
- 정확: 바뀐 것이 모두 요청이 가리킨 필드(와 그 아래 절)이고, 필드 밖 변화는 그 절 자리에 넣은 표·도식, 그 절의 작성방법 상자·빈 서식 표 떼기뿐
- 범위 밖 수정: 요청이 가리키지 않은 필드가 바뀜, 또는 절 자리 안에서 표·안내 떼기가 아닌 필드 밖 글이 바뀜
- 목차·표지 침범: 첫 절 필드 앞(표지·신청서·목차)이나 목차 꼴 문단의 필드 밖 글이 바뀜
- 변화 없음: 아무것도 안 바뀜(가리킨 자리 안의 표 넣기·떼기도 변화로 센다)
- 앞 요청이 실행기 기준 시간 초과면 그 앞 작업본이 덜 끝난 판이라, 범위 밖 판정 뒤에 「앞 요청 시간 초과 — 섞였을 수 있음」 을 붙인다
요청이 어느 필드를 가리키는지는 요청 글과 필드 이름(제목)의 낱말·번호 겹침으로 고른다(사례별 규칙 없음). 못 고르면 「?」 로 두고
판정은 필드 밖 변화만으로 한다.

  python scripts/242_placement_check.py data/eval_sets/특성화2026_v4            # 회차 전부(같은 대화의 이어 한 회차는 이어 붙임)
  python scripts/242_placement_check.py data/eval_sets/특성화2026_v4 --runs 20261210-175439
  python scripts/242_placement_check.py --pair a.hwpx b.hwpx --ask "과제3 써 줘"
"""
from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from zzaimy.app import webhwp_write as ww  # noqa: E402

FRONT = "(앞쪽: 표지·신청서·목차)"
_TAG = re.compile(r"<[^>]+>")
_TOC_LINE = re.compile(r"(?:\.{3,}|·{3,}|…{2,}|\s{2,}|\t)\s*-?\s*\d{1,3}\s*-?\s*$")
_TOC_HEAD = re.compile(r"^\S{0,12}\s*목\s*차\b")
_GUIDE = re.compile(r"작성\s*방법|작성\s*요령|※|유의\s*사항|기재\s*요령")


# ---------------------------------------------------------------------------------------------------------------
# 문서 → 필드 값과 필드 밖 문단

def _text(frag: str) -> str:
    frag = ww._PARAMS.sub("", frag)
    frag = re.sub(r"</hp:p>|<hp:lineBreak\s*/>|<hp:tab\b[^>]*/>", " ", frag)
    return " ".join(ww._unq(_TAG.sub("", frag)).split())


def snapshot(data: bytes) -> dict:
    """{"fields": {이름: 글}, "order": [절 이름…], "paras": [(글, 영역, 표 있나, 목차 꼴)]}.
    필드 값은 이어 쓰기 필드를 제 절에 잇는다. 필드 밖 문단은 모든 누름틀 값 자리를 「⟦이름⟧」 로 바꾼 뒤의 맨 바깥 문단 —
    영역은 그 문단 앞 마지막 절 필드(없으면 앞쪽)."""
    _, secs = ww._open(data)
    vals: dict[str, str] = {}
    order: list[str] = []
    paras: list[tuple[str, str, bool, bool]] = []
    where: dict[str, str] = {}                              # 필드 → 그 필드가 든 영역(칸 필드가 표지·신청서에 있나)
    region = FRONT
    for n in ww._sec_order(secs):
        xml = secs[n]
        cuts = []
        for m in ww._BEGIN.finditer(xml):
            name = ww._unq(m.group(2))
            sp = ww._span(xml, m.group(1), m.end())
            if not sp:
                continue
            if name.startswith("문단:"):                     # 공동 편집용으로 감싼 양식 글 — 필드 밖 글로 본다
                continue
            own = ww.section_of(name)
            v = _text(xml[sp[0]:sp[1]])
            if v and ww._is_own_hint(m.group(0), v):
                v = ""
            npic = xml[sp[0]:sp[1]].count("<hp:pic")              # 필드 안에 넣은 그림도 그 필드의 변화로(글이 그대로여도)
            if npic:
                v = " ".join(x for x in (v, "[그림]" * npic) if x)
            vals[own] = " ".join(x for x in (vals.get(own, ""), v) if x)
            if name.startswith("절:") and not ww.is_cont(name) and own not in order:
                order.append(own)
            cuts.append((sp[0], sp[1], own))
        # 값 자리를 표시로 바꾼다(겹친 필드는 바깥 것만)
        out, at = [], 0
        for a, b, own in sorted(cuts):
            if a < at:
                continue
            out.append(xml[at:a])
            out.append(f"<hp:t>⟦{own}⟧</hp:t>")
            at = b
        out.append(xml[at:])
        flat = "".join(out)
        for a, b in ww._top_paras(flat, len(flat)):
            blk = flat[a:b]
            t = _text(blk)
            marks = re.findall(r"⟦([^⟧]*)⟧", t)
            for mk in marks:
                if mk.startswith("절:"):
                    region = mk
            rest = " ".join(re.sub(r"⟦[^⟧]*⟧", " ", t).split())
            if not rest and "<hp:tbl" not in blk and "<hp:pic" not in blk:
                continue
            toc = bool(_TOC_LINE.search(rest[-200:])) or bool(_TOC_HEAD.match(rest))
            paras.append((rest, region, "<hp:tbl" in blk or "<hp:pic" in blk, toc, (blk.count("<hp:tbl"), blk.count("<hp:pic"))))
            for mk in marks:
                where.setdefault(mk, region if not mk.startswith("절:") else mk)
    return {"fields": vals, "order": order, "paras": paras, "where": where}


# ---------------------------------------------------------------------------------------------------------------
# 요청 → 가리킨 필드

_MARK = re.compile(r"^(?:[IVXⅠ-Ⅹ]+\.|\d+(?:[.\-]\d+)*\.?|[가-하]\.|\d+\)|[가-하]\)|\(\d+\)|\([가-하]\))\s*")
_STOP = set("써 줘 주세요 해 부분 내용 채워 작성 다시 좀 더 이랑 랑 과 와 및 의 을 를 이 가 도 에 는 은 하고 그리고 거 것 있는 있으면 "
            "보고 빠진 들어갔는지 맞춰 참고 해서 자료 올린 장 번 표 절".split())


def _words(s: str) -> set[str]:
    s = re.sub(r"[#’'\"「」『』()（）,.·‧~∼:：\-/]", " ", s)
    out = set()
    for w in s.split():
        w = re.sub(r"(이랑|랑|이나|으로|로|에서|에|을|를|은|는|이|가|과|와|도|의|만)$", "", w)
        if len(w) >= 2 and w not in _STOP:
            out.add(w)
    return out


def _nums(s: str) -> set[str]:
    return {m.rstrip(".") for m in re.findall(r"(?<![\d.])\d+(?:[.\-]\d+)+\.?|[Ⅰ-Ⅹ]", s)}


def _level(title: str) -> int:
    """절 단계 — 로마 숫자 장 0, 「1.」 1, 「1.1」「3-1」 2 …, 「1)」「(1)」「가.」 는 그 아래(10~)."""
    t = title[2:] if title.startswith("절:") else title
    if re.match(r"[Ⅰ-Ⅹ]", t):
        return 0
    m = re.match(r"(\d+(?:[.\-]\d+)*)\.?\s", t)
    if m:
        return len(re.findall(r"[.\-]", m.group(1))) + 1
    lv = ww.marker_level(t)
    if lv is not None:
        return lv + 10
    return 5


def _word_score(rw: set[str], name: str) -> float:
    title = re.sub(r"#\d+$", "", name.split(":", 1)[-1])
    nw = _words(_MARK.sub("", title))
    return sum(len(w) for w in rw for x in nw if w == x or (min(len(w), len(x)) >= 3 and (w in x or x in w))) / (1 + 0.02 * len(title))


def _with_children(order: list[str], picked: list[str]) -> set[str]:
    out: set[str] = set()
    for nm in picked:
        if nm not in order:
            continue
        i = order.index(nm)
        lv = _level(nm)
        out.add(nm)
        for j in range(i + 1, len(order)):
            if _level(order[j]) <= lv:
                break
            out.add(order[j])
    return out


def _chap(data: bytes | None) -> dict | None:
    try:
        return ww.field_chapters(data) if data is not None else None
    except Exception:
        return None


def asked_fields(request: str, snap: dict, data: bytes | None = None, chapter: str | None = None) -> set[str]:
    """요청 글이 가리키는 절(과 그 아래 절). 번호가 있으면 webhwp_write.ref_targets(장 맥락 — 요청의 「Ⅱ장」, 없으면 앞 요청이 쓴 장)로,
    없으면 필드 제목과 낱말 겹침으로. 칸 필드는 요청 낱말이 칸 이름과 겹치면, 「표지·신청서」 면 앞쪽 칸 모두."""
    rw = _words(request)
    order = snap["order"]
    picked: list[str] = []
    if data is not None:
        refs = ww.ref_targets(data, request)
        if refs:
            # 같은 번호가 여러 장에 있으면 장끼리 겨룬다 — 요청 낱말이 제목과 더 겹치는 장, 같으면 앞 요청이 쓴 장(chapter)
            by: dict[str, float] = {}
            for r in refs:
                by[r["chapter"]] = by.get(r["chapter"], 0.0) + _word_score(rw, r["name"])
            top = max(by.values())
            if chapter in by and by[chapter] >= 0.8 * top:
                keep = {chapter}                           # 앞 요청이 쓰던 장이 낱말로도 크게 뒤지지 않으면 그 장
            elif top > 0:
                keep = {c for c, v in by.items() if v == top}
            else:
                keep = set(by)
            refs = [r for r in refs if r["chapter"] in keep]
            exact = [r["name"] for r in refs if r["how"] == "같은 번호"]
            out = _with_children(order, exact) | {r["name"] for r in refs if r["how"] == "아래 항목"}
            return out | _cells(request, snap, rw, _chap(data))
    # 장만 짚은 요청(「Ⅱ장 쓰면서 그림 빠뜨린 데 봐 줘」) — 그 장의 절 전부
    chs = {m.group(1) for m in ww._REF_CHAPTER.finditer(request)}
    whole: set[str] = set()
    if chs and data is not None:
        chap = _chap(data) or {}
        whole = {n for n in order if chap.get(n) in chs}     # 장을 짚었으면 그 장 전부 + 아래 제목 낱말로 맞춘 절(「성과지표 … Ⅱ장 총괄표」 의 Ⅲ장 지표)
    scores = {name: _word_score(rw, name) for name in order}
    best_s = max(scores.values(), default=0.0)
    if best_s >= 2:
        # 낱말이 비슷하게 겹치는 후보 가운데 가장 위 단계(과제 제목이 그 아래 프로그램보다 넓다)
        near = [n for n in order if scores[n] >= 0.6 * best_s]
        lv = min(_level(n) for n in near)
        picked = [n for n in near if _level(n) == lv]
    out = _with_children(order, picked) if best_s >= 2 else set()
    return out | whole | _cells(request, snap, rw, _chap(data))


def _cells(request: str, snap: dict, rw: set[str], chap: dict | None = None) -> set[str]:
    out = {n for n in snap["fields"] if not n.startswith("절:") and rw & _words(n.split(":", 1)[-1])}
    if re.search(r"표지|신청서|요약", request):
        # 앞쪽 — 첫 절 앞, 또는 첫 장(Ⅰ.) 앞의 절 아래(신청서·대학 현황이 「1. 대학 현황」 같은 장 없는 절 아래에 있는 서식)
        front = lambda reg: reg == FRONT or (chap is not None and reg in chap and not chap.get(reg))
        out |= {n for n in snap["fields"] if not n.startswith("절:") and front(snap["where"].get(n))}
    return out


# ---------------------------------------------------------------------------------------------------------------
# 앞뒤 맞대기

def compare(old: bytes, new: bytes, request: str = "", chapter: str | None = None) -> dict:
    """앞뒤 작업본 맞대기. chapter — 번호만 든 요청(「2.2 써 줘」)의 장 맥락(앞 요청이 쓴 장)."""
    a, b = snapshot(old), snapshot(new)
    changed = sorted(n for n in set(a["fields"]) | set(b["fields"])
                     if " ".join(a["fields"].get(n, "").split()) != " ".join(b["fields"].get(n, "").split()))
    asked = asked_fields(request, b, new, chapter) if request else set()
    # 표·그림 개수까지 맞댄다 — 「그림 자리」 상자를 그림으로 바꾸면 「표·그림 있음」 은 그대로라 변화가 안 보였다(12-11 v4 11회차 요청 2)
    ka = [(p[0], p[4]) for p in a["paras"]]
    kb = [(p[0], p[4]) for p in b["paras"]]
    sm = difflib.SequenceMatcher(None, ka, kb, autojunk=False)
    # 요청이 가리킨 자리 — 가리킨 절의 영역, 가리킨 칸이 든 영역(표지·신청서 칸이면 앞쪽도). 못 골랐으면 바뀐 필드의 영역
    base = asked or set(changed)
    allowed_regions = {b["where"].get(n, a["where"].get(n, n)) for n in base} | {n for n in base if n.startswith("절:")}
    outside: list[dict] = []
    inside = 0                                             # 가리킨 자리 안의 표 넣기·떼기·안내 떼기 — 「변화 없음」 이 아니다
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        olds, news = a["paras"][i1:i2], b["paras"][j1:j2]
        if op == "replace" and len(olds) == len(news) and all(
                x[3] and y[3] and re.sub(r"\d+", "#", x[0]) == re.sub(r"\d+", "#", y[0]) for x, y in zip(olds, news)):
            continue                                       # 목차 쪽 번호만 새로 매김 — 목차 새로 고침(글 자리 변화가 아니다)
        for side, ps in (("-", olds), ("+", news)):
            for t, reg, tbl, toc, _sig in ps:
                if not t and not tbl:
                    continue
                # 절 자리에 넣은 표·도식, 그 절의 작성방법 상자·빈 서식 표 떼기는 그 절 쓰기의 일부다
                if reg in allowed_regions and not toc:
                    if tbl:                                # 그 자리의 표 넣기·칸 채우기·빈 서식 표 떼기
                        inside += 1
                        continue
                    if side == "-" and _GUIDE.search(t):
                        inside += 1
                        continue
                kind = "목차" if toc else ("앞쪽" if reg == FRONT else "절자리")
                outside.append({"side": side, "region": reg, "kind": kind, "text": t, "table": tbl})
    # 가리킨 절 자리 안의 칸(그 절 표의 칸 필드)은 그 절 쓰기다
    stray = [n for n in changed if asked and n not in asked and b["where"].get(n, a["where"].get(n)) not in allowed_regions - {FRONT}]
    if not changed and not outside and not inside:
        verdict = "변화 없음"
    elif any(o["kind"] in ("목차", "앞쪽") for o in outside):
        verdict = "목차·표지 침범"
    elif outside or stray:
        verdict = "범위 밖 수정"
    else:
        verdict = "정확"
    return {"asked": sorted(asked), "changed": changed, "outside": outside, "stray": stray, "inside": inside, "verdict": verdict}


# ---------------------------------------------------------------------------------------------------------------
# 회차 묶기 — 같은 프로젝트·대화의 회차는 이어 한 회차(요청 번호가 이어진다)

def chains(root: Path, only: set[str] | None = None) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for rj in sorted((root / "runs").glob("*/run.json")):
        d = json.loads(rj.read_text(encoding="utf-8"))
        key = (d.get("project_id"), d.get("session_id"))
        for t in d.get("turns", []):
            snap = rj.parent / f"turn_{int(t['n']):02d}.hwpx"
            groups.setdefault(key, []).append({"n": int(t["n"]), "text": t.get("text", ""), "dir": rj.parent.name,
                                              "snap": snap if snap.exists() else None, "timed_out": bool(t.get("timed_out"))})
    out = []
    for key, ts in groups.items():
        by_n: dict[int, dict] = {}
        for t in ts:                                       # 같은 요청을 다시 돌린 것은 뒤 회차 것으로
            if t["snap"] is not None or t["n"] not in by_n:
                by_n[t["n"]] = t
        steps = []
        for n in sorted(by_n):
            t = by_n[n]
            if only and t["dir"] not in only:
                continue
            if t["snap"] is None:
                continue
            prev = by_n.get(n - 1, {}).get("snap") if n > 1 else root / "blank.hwpx"
            # 앞 요청이 실행기 기준 시간 초과면 그 작업본은 앞 요청이 끝나기 전에 찍힌 것 — 앞 요청의 늦은 쓰기가 이번 변화에 섞인다
            # (12-11 v4 10회차 요청 41: 요청 40 이 마저 채운 「타 사업 중복 여부」 열이 요청 41 의 범위 밖 변화로 잡힘)
            steps.append({**t, "prev": prev, "key": key, "prev_late": bool(by_n.get(n - 1, {}).get("timed_out"))})
        if steps:
            out.append({"key": key, "steps": steps})
    return out


def run(root: Path, only: set[str] | None, show_ok: bool) -> Counter:
    tally: Counter = Counter()
    for ch in chains(root, only):
        print(f"\n## 프로젝트 {ch['key'][0]} · 대화 {ch['key'][1]}")
        ctx: str | None = None
        for st in ch["steps"]:
            if st["prev"] is None or not Path(st["prev"]).exists():
                print(f"- {st['n']:>2} [{st['dir']}] 앞 작업본 없음 — 건너뜀  「{st['text'][:40]}」")
                tally["앞 작업본 없음"] += 1
                continue
            if st["n"] == 1:
                print(f"- {st['n']:>2} [{st['dir']}] 작업본 만들기(빈 서식 → 필드) — 판정 밖")
                tally["작업본 만들기"] += 1
                continue
            new_b = st["snap"].read_bytes()
            r = compare(Path(st["prev"]).read_bytes(), new_b, st["text"], ctx)
            if st.get("prev_late") and r["verdict"] in ("범위 밖 수정", "목차·표지 침범"):
                r["verdict"] += "(앞 요청 시간 초과 — 섞였을 수 있음)"
            tally[r["verdict"]] += 1
            # 다음 요청의 장 맥락 — 이번에 바뀐 절 필드가 든 장(번호만 든 「2.2 써 줘」 를 읽는 기준)
            basis = [n for n in (r["asked"] or r["changed"]) if n.startswith("절:")]
            chs = Counter(c for c in (ww.field_chapters(new_b).get(n) for n in basis) if c is not None)
            if chs:
                ctx = chs.most_common(1)[0][0]
            print(f"- {st['n']:>2} [{st['dir']}] {r['verdict']}  「{st['text'][:50]}」")
            print(f"    가리킨: {_short(r['asked'])}")
            print(f"    바뀐 필드({len(r['changed'])}): {_short(r['changed'])}" + (f" · 그 자리 표·안내 변화 {r['inside']}곳" if r.get('inside') else ""))
            if r["stray"]:
                print(f"    가리킨 밖 필드: {_short(r['stray'])}")
            for o in _pairs(r["outside"])[:6]:
                print(f"    필드 밖 [{o['kind']}·{o['region'][:24]}]{' 표' if o['table'] else ''} {o['text']}")
            if len(r["outside"]) > 6:
                print(f"    … 필드 밖 변화 {len(r['outside'])}건")
    return tally


def _pairs(outside: list[dict]) -> list[dict]:
    """「-」 옛 글과 「+」 새 글이 짝이면 처음 다른 곳 앞뒤만 보인다."""
    olds = [o for o in outside if o["side"] == "-"]
    news = [o for o in outside if o["side"] == "+"]
    out = []
    for o in outside:
        if o["side"] == "-" and news:
            n = max(news, key=lambda x: difflib.SequenceMatcher(None, o["text"][:300], x["text"][:300]).ratio())
            if difflib.SequenceMatcher(None, o["text"][:300], n["text"][:300]).ratio() > 0.5:
                news.remove(n)
                k = next((i for i, (p, q) in enumerate(zip(o["text"], n["text"])) if p != q), min(len(o["text"]), len(n["text"])))
                out.append({**o, "text": f"~ …{o['text'][max(0, k - 25):k + 35]!r} → {n['text'][max(0, k - 25):k + 35]!r}"})
                continue
        if o["side"] == "-" or o in news:
            out.append({**o, "text": f"{o['side']} {o['text'][:70]!r}"})
    del olds
    return out


def _short(names, k: int = 8) -> str:
    names = list(names)
    s = ", ".join(n[:28] for n in names[:k])
    return s + (f" 외 {len(names) - k}" if len(names) > k else "") if names else "-"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("root", nargs="?")
    ap.add_argument("--runs", nargs="*")
    ap.add_argument("--pair", nargs=2)
    ap.add_argument("--ask", default="")
    ap.add_argument("--ok", action="store_true")
    a = ap.parse_args()
    if a.pair:
        r = compare(Path(a.pair[0]).read_bytes(), Path(a.pair[1]).read_bytes(), a.ask)
        print(json.dumps(r, ensure_ascii=False, indent=1))
        return
    tally = run(Path(a.root), set(a.runs) if a.runs else None, a.ok)
    print("\n## 합계")
    for k, v in tally.most_common():
        print(f"- {k}: {v}")


if __name__ == "__main__":
    main()
