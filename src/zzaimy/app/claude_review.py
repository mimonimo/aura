"""검토 담당 연결 — 로컬 에이전트가 문서를 쓰고 마치려 할 때, 개발자 계정에 연결된 Claude(로컬 구독, claude_bridge)가 검토 의견을 준다(12-12 사용자 요청).

흐름: 요청 → 로컬 에이전트 초안·작성 → (처음 마치려 할 때) 검토 담당에게 검토 꾸러미 → 의견을 에이전트 끝맺음 점검으로 돌려줌 → 에이전트가 고쳐 이어 함.
- 검토 의견은 에이전트가 고치는 데 쓴다. 검토 기록(무엇을 짚었나)·켜기는 개발자만 보는 화면(/dev/final-reviews·설정의 개발자 줄)에 둔다 —
  일반 화면에는 항목을 두지 않는다. 사용자 고지는 운영 측이 직접(구두로) 한다(12-12 사용자 결정).
  이 기록이 작업 방법 지식(GraphRAG)의 후보가 된다.
- 기본은 꺼짐. 개발자 계정만 켤 수 있고, 켠 계정이 검토 담당이 된다(그 계정의 연결 프로그램이 떠 있을 때만 — 없으면 검토 없이 지금처럼).
- 꾸러미는 요청 글·이번에 바뀐 절의 앞뒤 글·끝맺음·걸음 요약만. 보내기 전 보내기 전 가리기(generate/outbound)를 거친다.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

SETTING = "claude_review"
LOG_NAME = "claude_reviews.jsonl"
FIELD_CHARS = 5000            # 절 하나의 앞·뒤 글을 이만큼까지
TOTAL_CHARS = 60000           # 꾸러미 전체 상한
WAIT_S = 300.0                # 검토 답을 기다리는 최대 초 — 넘으면 검수 없이 마친다(요청이 오래 멈추지 않게)
ISSUE_CHARS = 300             # 짚은 점 한 줄 상한 — 긴 의견이 에이전트 지시를 밀어내지 않게
OK_MARK = "문제 없음"
_MASK_MARK = re.compile(r"\[\[[A-Z_]+_\d+\]\]")

_lock = threading.Lock()


def load(db) -> dict:
    try:
        v = json.loads(db.get_setting(SETTING, "") or "{}")
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def set_on(db, user: str, on: bool) -> dict:
    """검토 담당을 켜고 끈다 — 켜면 이 계정이 담당(호출부가 개발자 계정인지 확인한다)."""
    v = {"on": bool(on), "reviewer": user if on else "", "at": time.strftime("%Y-%m-%d %H:%M")}
    db.set_setting(SETTING, json.dumps(v, ensure_ascii=False))
    return v


def reviewer(db) -> str:
    """지금 검토를 맡길 계정 — 켜져 있고 그 계정의 연결 프로그램이 살아 있을 때만."""
    from zzaimy.app import claude_bridge
    v = load(db)
    who = str(v.get("reviewer") or "")
    if not (v.get("on") and who and claude_bridge.alive(who)):
        return ""
    # 담당 계정이 지금도 개발자인가 — 켠 뒤 역할이 바뀌거나 계정이 꺼졌으면 맡기지 않는다(보안 검토 12-12)
    f = claude_bridge._DB.get("role_of")
    try:
        if f is not None and f(who) != "dev":
            return ""
    except Exception:
        return ""
    return who


SYSTEM = (
    "너는 한국 대학 행정 문서(사업계획서·결과보고서 등)를 쓰는 로컬 에이전트의 작업을 검토하는 선임 검토자다. "
    "담당자 요청, 이번 요청에서 바뀐 절의 앞뒤 글, 에이전트의 끝맺음, 걸음 요약을 받는다.\n"
    "다음을 본다: (1) 자리 — 요청이 짚은 절·칸에 썼나, 목차·표지·다른 절을 건드리지 않았나, 서식 표를 두고 새 표를 붙이지 않았나 "
    "(2) 요청 반영 — 요청한 것을 다 했나, 고치라는 곳만 고쳤나 (3) 내용 — 근거 없는 수치·지어낸 사실, 앞 절과 어긋남, 되풀이 "
    "(4) 서식 — 양식 안내 잔재, 번호 체계, 표 꼴.\n"
    "답 꼴: 고칠 것이 없으면 첫 줄에 「문제 없음」 만. 있으면 줄마다 「- [자리] 문제 — 고칠 방법(에이전트가 쓸 도구·인자 수준으로 구체적으로)」, "
    "중요한 것부터 7개까지. 마지막 줄에 「[작업 방법] …」 으로 이 갈래 절·상황에서 다음에도 지킬 일반 원칙 한두 문장(특정 문서 값이 아닌 방법). "
    "작업 방법은 「~한다.」 로 끝나는 담백한 평서문으로 쓰고, 긴 줄표(—)·화살표·괄호 풀이·따옴표 강조는 쓰지 않는다. "
    "사실을 지어내지 않는다 — 꾸러미에 없는 것은 짐작으로 단정하지 않는다. "
    "[[KR_NAME_1]] 처럼 겹대괄호 표지는 보낼 때 개인정보를 가린 자리라 문서에는 원래 글이 있다 — 표지 자체를 문제로 짚지 않는다."
)


def changed_fields(before: bytes | None, after: bytes) -> list[tuple[str, str, str]]:
    """(필드 이름, 앞 글, 뒤 글) — 이번 요청에서 값이 바뀐 필드만, 문서 차례대로."""
    from zzaimy.app import webhwp_write as ww
    try:
        b = ww.field_values(before) if before else {}
        a = ww.field_values(after)
    except Exception:
        return []
    out = []
    for k, v in a.items():
        old = str(b.get(k, "") or "")
        new = str(v or "")
        if " ".join(old.split()) != " ".join(new.split()):
            out.append((k, old, new))
    return out


def packet(request: str, final_msg: str, before: bytes | None, after: bytes, steps: list[str]) -> list[dict]:
    parts = [f"[담당자 요청]\n{request.strip()[:3000]}", f"[에이전트 끝맺음(마치려던 글)]\n{final_msg.strip()[:3000]}"]
    ch = changed_fields(before, after)
    used = sum(len(x) for x in parts)
    if ch:
        body = []
        for name, old, new in ch:
            blk = (f"■ {name}\n- 앞: {old[:FIELD_CHARS] or '(비어 있었음)'}"
                   + ("…(줄임)" if len(old) > FIELD_CHARS else "")
                   + f"\n- 뒤: {new[:FIELD_CHARS]}" + ("…(줄임)" if len(new) > FIELD_CHARS else ""))
            if used + len(blk) > TOTAL_CHARS:
                body.append(f"■ (나머지 바뀐 필드 {len(ch) - len(body)}개는 길어서 줄임)")
                break
            body.append(blk)
            used += len(blk)
        parts.append("[이번 요청에서 바뀐 필드]\n" + "\n\n".join(body))
    else:
        parts.append("[이번 요청에서 바뀐 필드]\n없음(필드 값은 그대로 — 표·그림만 바뀌었을 수 있다)")
    if steps:
        parts.append("[걸음 요약(최근)]\n" + "\n".join(str(s)[:200] for s in steps[-40:]))
    return [{"role": "system", "content": SYSTEM}, {"role": "user", "content": "\n\n".join(parts)}]


def is_ok(text: str) -> bool:
    return str(text or "").strip().startswith(OK_MARK)


def issues(text: str) -> list[str]:
    return [ln.strip()[2:].strip() for ln in str(text or "").splitlines() if ln.strip().startswith("- ")]


def method_lines(text: str) -> list[str]:
    return [ln.split("]", 1)[-1].strip() for ln in str(text or "").splitlines() if ln.strip().startswith("[작업 방법]")]


def log(base: Path, rec: dict) -> None:
    """검토 기록(개발자 화면·작업 방법 후보) — data/platform/claude_reviews.jsonl 에 한 줄씩."""
    p = Path(base) / LOG_NAME
    try:
        with _lock, p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def recent(base: Path, limit: int = 100) -> list[dict]:
    p = Path(base) / LOG_NAME
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8", errors="ignore").splitlines()[-limit:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return list(reversed(out))


def review(db, base: Path, *, request: str, final_msg: str, before: bytes | None, after: bytes, steps: list[str],
           meta: dict) -> str:
    """검토를 받아 에이전트에게 돌려줄 글 — 검토 담당이 없거나 답이 없거나 「문제 없음」 이면 빈 글. 기록은 늘 남긴다(받았을 때)."""
    from zzaimy.app import claude_bridge
    who = reviewer(db)
    if not who:
        return ""
    t0 = time.monotonic()
    msgs = packet(request, final_msg, before, after, steps)
    # 보내기 전 가리기(generate/outbound) — 가린 글을 보내고 답에서 되돌린다. 가리지 못하면 보내지 않는다(보안 검토 12-12)
    from zzaimy.generate.outbound import OutboundBlocked, Vault, mask_messages
    vault = Vault()
    try:
        msgs = mask_messages(msgs, vault)
    except OutboundBlocked as e:
        log(base, {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "reviewer": who, "request": request[:500], "ok": None,
                   "error": f"가림 실패로 보내지 않음({str(e)[:80]})", **{k: v for k, v in meta.items() if k in ("session", "user", "fid", "dept")}})
        return ""
    text = claude_bridge.call_as(who, msgs, "검토", wait=WAIT_S)
    masked_methods = [m for m in (method_lines(text)[:3] if text else []) if "[[" not in m]   # 지식에는 가림을 되돌리기 전 글만(보안 검토 12-12)
    masked_issues = {i for i, x in enumerate(issues(text or "")) if _MASK_MARK.search(x)}
    if text is not None:
        text = vault.restore(text)
    rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "reviewer": who, "sec": round(time.monotonic() - t0, 1),
           "request": request[:500], "ok": None, "issues": [], "methods": [], **{k: v for k, v in meta.items() if k in ("session", "user", "fid", "dept")}}
    if text is None:
        rec["error"] = "답 없음(연결 끊김·시간 초과)"
        log(base, rec)
        return ""
    rec.update(ok=is_ok(text), issues=issues(text)[:10], methods=masked_methods, text=text[:6000])
    log(base, rec)
    if rec["methods"]:
        try:                                                 # 작업 방법 후보로 — 서로 다른 요청에서 거듭 나오면 확정(app/work_knowledge)
            from zzaimy.app import work_knowledge as _wk
            _wk.ingest_reviews(base, [rec])
        except Exception:
            pass
    # 가림 표지를 문서 글로 보고 짚은 점은 빼고 돌려준다 — 「정원」 이 이름으로 가려진 자리를 고치라 했다(12-12 첫 검수)
    keep = [x for i, x in enumerate(issues(text)) if i not in masked_issues and "가림" not in x]
    if is_ok(text) or not keep:
        return ""
    return "\n".join("- " + x[:ISSUE_CHARS] for x in keep[:7])
