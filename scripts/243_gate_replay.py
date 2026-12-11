"""요청 범위·번호 확인 다시 돌리기 — 지난 시험 회차의 실제 요청과 쓰기 걸음에 지금 코드의 알림을 다시 대 본다(12-11).

왜(12-11 사용자 「문제 좀 안 생기게」): 요청 범위 알림·번호 확인을 넣은 뒤 실제 요청 꼴(「Ⅱ장 …, Ⅲ장 …」·「현황 1~3번」)마다
지나치게 막은 것이 회차를 돌려야 드러났다. 알림 규칙을 고치면 배포 전에 이 도구로 지난 요청 전부에 다시 대 보고,
글 자리 점검(242)이 「정확」 이라 한 요청에서 뜬 알림(잘못 막음 의심)이 늘지 않았는지 본다.

입력: 시험 묶음 폴더(runs/<시각>/turn_NN.hwpx·run.json)와 에이전트 걸음 기록(doc_agent_episodes.jsonl 에서 그 대화 것만 — 운영 VM 에서
grep 으로 받아 둔 파일). 요청 n 의 알림은 요청 n-1 뒤 작업본(turn_{n-1})으로 계산한다(그때 에이전트가 본 문서).

  python scripts/243_gate_replay.py data/eval_sets/특성화2026_v4 --episodes /tmp/ep_954_956.jsonl
  python scripts/243_gate_replay.py data/eval_sets/특성화2026_v4 --episodes ep.jsonl --show     # 알림 글까지
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from zzaimy.app import webhwp_agent as wa  # noqa: E402
from zzaimy.app import webhwp_write as ww  # noqa: E402

_spec = importlib.util.spec_from_file_location("placement", ROOT / "scripts" / "242_placement_check.py")
pc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pc)

WRITE_TOOLS = ("hwp_write", "delegate_section", "hwp_fill", "hwp_table_edit", "hwp_table_insert", "hwp_revise")


def _sec_names(data: bytes) -> list[str]:
    return [x["name"] for x in ww.fields(data) if x["name"].startswith("절:")]


def _as_field(name: str, names: list[str]) -> str | None:
    """걸음 인자의 절 이름 → 작업본의 절 필드 이름(「절:」 머리를 붙이거나 앞부분이 같은 것)."""
    n = str(name or "").strip()
    if not n:
        return None
    if n in names:
        return n
    n2 = n if n.startswith(("절:", "칸:")) else "절:" + n
    if n2 in names:
        return n2
    hit = [x for x in names if x.startswith(n2[:24])]
    return hit[0] if len(hit) == 1 else None


def _table_section(data: bytes, no) -> str | None:
    from zzaimy.app import webhwp_edit_ops as eo
    try:
        t = eo._pick_table(eo._Doc(data), no)
        return ww.section_before(data, t["sec"], t["s"])
    except Exception:
        return None


def targets_of(step: dict, data: bytes, names: list[str]) -> tuple[list[str], list]:
    """(번호 확인할 절 필드, 범위 확인할 자리) — 걸음의 도구·인자에서."""
    a = step.get("args") or {}
    act = step.get("action")
    if act == "hwp_write":
        f = _as_field(a.get("field"), names)
        return ([f] if f else []), ([f] if f else [])
    if act in ("delegate_section", "hwp_revise"):
        items = a.get("sections") if isinstance(a.get("sections"), list) else [a]
        fs = [_as_field((x or {}).get("section") or (x or {}).get("field"), names) for x in items if isinstance(x, dict)]
        fs = [f for f in fs if f]
        return fs, fs
    if act in ("hwp_table_edit", "hwp_table_insert"):
        no = a.get("table") or ((a.get("at") or {}).get("table") if isinstance(a.get("at"), dict) else None)
        sec = _table_section(data, no) if no is not None else None
        if sec is None and isinstance(a.get("at"), dict) and a["at"].get("field"):
            sec = _as_field(a["at"]["field"], names)
        return [], ([sec] if sec else [])
    if act == "hwp_fill":
        vals = a.get("values") if isinstance(a.get("values"), dict) else {}
        out = []
        for k in vals:
            nm = str(k) if str(k).startswith("칸:") else "칸:" + str(k)
            sec = ww.section_of_field(data, nm) if hasattr(ww, "section_of_field") else None
            if sec:
                out.append(sec)
        return [], out
    return [], []


def notes_for(data: bytes, req: str, step: dict, ctx: str | None) -> list[str]:
    names = _sec_names(data)
    fields, where = targets_of(step, data, names)
    out = []
    if wa.check_only(req) and step.get("action") in WRITE_TOOLS:
        out.append("점검 요청")
    for f in fields:
        n = wa.ref_note(data, req, f, ctx)
        if n:
            out.append("번호 확인: " + f)
            break
    if where:
        n = wa.scope_note(data, req, where)
        if n:
            out.append("범위 밖: " + ", ".join(str(w) for w in where[:2]))
    return out


def load_episodes(path: Path) -> dict[tuple[int, str], dict]:
    """(대화, 요청 글 앞 60자) → 마지막 걸음 기록(같은 요청을 다시 돌렸으면 뒤 것)."""
    out: dict[tuple[int, str], dict] = {}
    for ln in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        out[(int(e.get("session") or 0), str(e.get("request") or "")[:60])] = e
    return out


def run(root: Path, episodes: Path, show: bool) -> Counter:
    eps = load_episodes(episodes)
    tally: Counter = Counter()
    for ch in pc.chains(root):
        sid = ch["key"][1]
        print(f"\n## 프로젝트 {ch['key'][0]} · 대화 {sid}")
        ctx = None
        for st in ch["steps"]:
            if st["prev"] is None or not Path(st["prev"]).exists() or st["n"] == 1:
                continue
            e = eps.get((int(sid or 0), st["text"][:60]))
            if not e:
                continue
            prev_b = Path(st["prev"]).read_bytes()
            verdict = pc.compare(prev_b, st["snap"].read_bytes(), st["text"], ctx)["verdict"]
            notes = []
            shifted = False                                # 이 요청에서 표를 새로 넣은 뒤면 표 번호가 요청 앞 작업본과 달라 표 걸음은 세지 않는다
            for s in e.get("steps") or []:
                act = s.get("action")
                if act in WRITE_TOOLS and not (shifted and act in ("hwp_table_edit", "hwp_table_insert")):
                    notes += notes_for(prev_b, st["text"], s, ctx)
                if act == "hwp_table_insert" and "을 만들었다" in str(s.get("observation") or ""):
                    shifted = True
            uniq = list(dict.fromkeys(notes))
            ok = verdict == "정확"
            kind = ("잘못 막음 의심" if ok else "막을 만함") if uniq else ("조용함·정확" if ok else "조용함·범위 밖" if "범위 밖" in verdict else "조용함")
            tally[kind] += 1
            tally["알림 수"] += len(notes)
            print(f"- {st['n']:>2} {verdict:<10} 알림 {len(notes):>2}  「{st['text'][:44]}」")
            if show or (ok and uniq):
                for n in uniq[:4]:
                    print(f"      {n[:110]}")
            # 다음 요청의 장 맥락 — 이번 요청에서 마지막으로 쓴 절의 장
            names = _sec_names(st["snap"].read_bytes())
            chap = ww.field_chapters(st["snap"].read_bytes())
            last = [f for s in e.get("steps") or [] if s.get("action") == "hwp_write"
                    for f in [_as_field((s.get("args") or {}).get("field"), names)] if f]
            if last and chap.get(last[-1]) is not None:
                ctx = chap.get(last[-1])
    return tally


def main() -> None:
    ap = argparse.ArgumentParser(description="요청 범위·번호 확인 다시 돌리기")
    ap.add_argument("root", type=Path, help="시험 묶음 폴더(runs/ 가 있는 곳)")
    ap.add_argument("--episodes", type=Path, required=True, help="그 대화들의 걸음 기록(jsonl)")
    ap.add_argument("--show", action="store_true", help="모든 요청의 알림 글을 보인다")
    a = ap.parse_args()
    t = run(a.root, a.episodes, a.show)
    print("\n## 합계")
    for k in ("잘못 막음 의심", "막을 만함", "조용함·정확", "조용함·범위 밖", "조용함", "알림 수"):
        print(f"- {k}: {t.get(k, 0)}")


if __name__ == "__main__":
    main()
