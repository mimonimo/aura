"""「생각 과정」 보이는 꼴: 저장된 생각(chat_cot:<답 id>)은 그대로 두고 화면에 보일 때만 다듬는다(12-07).

- 걸음마다 「[N단계: 이름] 생각」 으로 쌓인 글을 걸음 단위로 나눈다. 단계 표시가 없는 글은 한 덩어리.
- 이어진 걸음의 생각이 앞 것과 거의 같으면(글자 겹침 SIMILAR 넘게) 하나로 묶고 몇 번인지(×3) 센다: 「담당자가 자료를 차차 주겠다고
  했으니…」 가 3·4·5단계에 거의 그대로 되풀이되던 것.
- 도구 코드 이름(hwp_start 등)은 작업 내역과 같은 우리말 이름으로 바꾼다. 말로 바꿀 이름이 없는 밑줄 이름은 「도구」.
- 걸음마다 한 줄 요지(첫 문장)와 전문을 함께 돌려준다(화면은 요지만 보이고 눌러서 전문).
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

SIMILAR = 0.8                      # 이어진 두 생각의 글자 겹침이 이보다 크면 하나로 묶는다
GIST_MAX = 90                      # 요지 한 줄 최대 글자

_STEP = re.compile(r"^\[(\d+)단계(?:\s*[:：]\s*([^\]]*))?\]\s*(.*)$")
_CODE = re.compile(r"(?<![A-Za-z0-9_])([a-z][a-z0-9]*(?:_[a-z0-9]+)+|[a-z]{3,})(?![A-Za-z0-9_])")
_SENT = re.compile(r"^(.+?(?:[.!?。]|다\.|요\.))(?:\s|$)", re.S)


def tool_words(extra: dict | None = None) -> dict:
    """도구 이름 → 화면 이름. 끝맺음 글 바꾸기(doc_agent.TOOL_WORDS)·기안기 편집 도구(webhwp_edit_ops.LABELS) 표를 쓰고,
    작업 내역 단계 이름 표(extra, main 의 _TOOL_LABELS)가 있으면 그것이 앞선다."""
    words: dict = {}
    try:
        from zzaimy.app import doc_agent
        words.update(doc_agent.TOOL_WORDS)
    except Exception:
        pass
    try:
        from zzaimy.app import webhwp_edit_ops
        words.update(webhwp_edit_ops.LABELS)
    except Exception:
        pass
    words.update(extra or {})
    return words


def plain_names(text: str, words: dict) -> str:
    """글 속 도구 코드 이름을 화면 이름으로. 밑줄 든 낯선 이름은 「도구」, 밑줄 없는 영어 낱말은 표에 있을 때만 바꾼다."""
    def sub(m: re.Match) -> str:
        w = m.group(1)
        if w in words:
            return str(words[w])
        return "도구" if "_" in w else w
    return _CODE.sub(sub, str(text or ""))


def gist(text: str) -> str:
    """한 줄 요지: 첫 문장(없으면 앞부분), 길면 줄임표."""
    t = " ".join(str(text or "").split())
    m = _SENT.match(t)
    g = m.group(1) if m else t
    return g if len(g) <= GIST_MAX else g[:GIST_MAX - 1].rstrip() + "…"


def _similar(a: str, b: str) -> bool:
    a, b = " ".join(a.split()), " ".join(b.split())
    if not a or not b:
        return a == b
    return SequenceMatcher(None, a, b, autojunk=False).ratio() > SIMILAR


def entries(cot: str, labels: dict | None = None) -> list[dict]:
    """저장된 생각 글 → 화면에 보일 걸음 목록.
    [{"steps": "3~5단계" | "", "label": "마무리", "gist": 첫 문장, "text": 전문, "count": 묶인 수}]"""
    words = tool_words(labels)
    raw: list[dict] = []
    cur: dict | None = None
    for line in str(cot or "").splitlines():
        m = _STEP.match(line.strip())
        if m:
            cur = {"n": int(m.group(1)), "label": (m.group(2) or "").strip(), "lines": [m.group(3)]}
            raw.append(cur)
        else:
            if cur is None:
                cur = {"n": None, "label": "", "lines": []}
                raw.append(cur)
            cur["lines"].append(line)
    out: list[dict] = []
    for r in raw:
        text = plain_names("\n".join(r["lines"]).strip(), words)
        label = plain_names(r["label"], words)
        if not text and not label:
            continue
        last = out[-1] if out else None
        if last is not None and last["label"] == label and _similar(last["text"], text):
            last["count"] += 1
            if r["n"] is not None:
                last["_to"] = r["n"]
            continue
        out.append({"label": label, "text": text, "count": 1, "_from": r["n"], "_to": r["n"]})
    for e in out:
        a, b = e.pop("_from"), e.pop("_to")
        e["steps"] = "" if a is None else (f"{a}단계" if b in (None, a) else f"{a}~{b}단계")
        e["gist"] = gist(e["text"])
    return out
