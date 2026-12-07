"""대화 요청 대기열(11-12) — 답을 쓰는 동안 보낸 글 요청을 버리지 않고 차례로 처리한다.

긴 서식 작성(특성화 사업계획서 86단계)은 한 단계 답이 끝날 때마다 사람이 다음 요청을 넣어야 했다 — 답을 쓰는 중에는 보내기 단추가 막히고
서버도 그 사이 온 요청을 버렸다. 이제 그 사이 온 요청은 대화별 대기열(settings 「chat_queue:{대화}」)에 들어가고, 지금 답이 끝나면
다음 것이 같은 길(chat_routes.begin_request)로 시작한다. 담당자는 요청을 여러 개 넣어 두고 자리를 비울 수 있다.

넣기·꺼내기는 LOCK 안에서 「지금 답을 쓰는 중인가」 확인과 함께 한다 — 끝나는 순간에 온 요청이 대기열에 갇히거나 두 답이 겹치지 않게.

즉시 보내기(12-07): 고른 요청을 맨 앞으로 옮기고 지금 답에 멈춤 신호(request_stop)를 건다. 답 만들기는 진행 걸음·흘려 쓰기마다
check_stop 으로 신호를 보고 Stopped 를 던져 물러나며, 물러나는 끝(main._answer_task)이 맨 앞 요청을 같은 길로 시작한다.
Stopped 는 BaseException 이라 걸음 안의 「except Exception」(화면 표시 실패를 삼키는 곳)에 걸리지 않고 끝까지 올라간다.
요청마다 id 가 있어 화면이 가리킨 요청과 서버가 다루는 요청이 어긋나지 않는다(차례 번호는 그사이 앞 요청이 시작되면 밀린다).
"""
from __future__ import annotations

import json
import threading
import time
import uuid

LIMIT = 100                      # 한 대화에 쌓아 둘 수 있는 요청 수
PREVIEW = 5                      # 상태 응답에 보일 앞 몇 건
LOCK = threading.RLock()
FULL = 4000                      # 「고치기」 로 입력칸에 되돌릴 글 상한(상태 응답에 싣는 몫)

_STOP: set[int] = set()          # 멈춤 신호가 걸린 대화 — 답 만들기가 다음 걸음에서 보고 물러난다


class Stopped(BaseException):
    """멈춤 신호를 본 답 만들기가 던진다 — 걸음 안의 except Exception 을 지나 답 만들기 끝까지 올라간다."""


def request_stop(session_id: int) -> None:
    _STOP.add(int(session_id))


def stop_requested(session_id: int) -> bool:
    return int(session_id) in _STOP


def clear_stop(session_id: int) -> None:
    _STOP.discard(int(session_id))


def check_stop(session_id: int) -> None:
    """멈춤 신호가 걸렸으면 Stopped 를 던진다 — 진행 걸음·흘려 쓰기 콜백이 부른다."""
    if int(session_id) in _STOP:
        raise Stopped()


def item_id(item: dict) -> str:
    """요청의 id — 예전에 넣은 것(id 없음)은 넣은 시각으로."""
    return str(item.get("id") or item.get("at") or "")


def _key(session_id: int) -> str:
    return f"chat_queue:{int(session_id)}"


def items(db, session_id: int) -> list[dict]:
    try:
        v = json.loads(db.get_setting(_key(session_id), "") or "[]")
    except ValueError:
        return []
    return [x for x in v if isinstance(x, dict) and str(x.get("q") or "").strip()] if isinstance(v, list) else []


def _save(db, session_id: int, rows: list[dict]) -> None:
    if rows:
        db.set_setting(_key(session_id), json.dumps(rows, ensure_ascii=False))
    else:
        db.delete_setting(_key(session_id))


def add(db, session_id: int, item: dict) -> int:
    """대기열 끝에 넣는다 — 넣은 뒤 건수. 상한이면 ValueError."""
    with LOCK:
        rows = items(db, session_id)
        if len(rows) >= LIMIT:
            raise ValueError(f"대기 중인 요청이 {LIMIT}건이라 더 넣지 못했습니다")
        rows.append({**item, "id": item.get("id") or uuid.uuid4().hex[:12], "at": item.get("at") or time.time()})
        _save(db, session_id, rows)
        return len(rows)


def pop(db, session_id: int) -> dict | None:
    """맨 앞 요청을 꺼낸다(없으면 None)."""
    with LOCK:
        rows = items(db, session_id)
        if not rows:
            return None
        first, rest = rows[0], rows[1:]
        _save(db, session_id, rest)
        return first


def _find(rows: list[dict], qid: str) -> int:
    return next((i for i, x in enumerate(rows) if item_id(x) == str(qid)), -1)


def take(db, session_id: int, qid: str) -> dict | None:
    """id 로 가리킨 요청을 빼고 돌려준다(「지우기」·「고치기」). 이미 시작됐거나 없으면 None."""
    with LOCK:
        rows = items(db, session_id)
        i = _find(rows, qid)
        if i < 0:
            return None
        got = rows.pop(i)
        _save(db, session_id, rows)
        return got


def to_front(db, session_id: int, qid: str) -> bool:
    """id 로 가리킨 요청을 맨 앞으로(「즉시 보내기」). 없으면 False."""
    with LOCK:
        rows = items(db, session_id)
        i = _find(rows, qid)
        if i < 0:
            return False
        rows.insert(0, rows.pop(i))
        _save(db, session_id, rows)
        return True


def clear(db, session_id: int) -> int:
    with LOCK:
        n = len(items(db, session_id))
        _save(db, session_id, [])
        return n


def preview(db, session_id: int) -> dict:
    """상태 응답용 — {queued: 건수, next: [{i, id, text(첫 줄 앞 60자), full(고치기용 글), criteria(함께 고른 기준 문서 수)}…]}."""
    rows = items(db, session_id)
    return {"queued": len(rows),
            "next": [{"i": i, "id": item_id(x), "text": (str(x.get("q") or "").strip().splitlines() or [""])[0][:60],
                      "full": str(x.get("q") or "").strip()[:FULL], "criteria": len(x.get("criteria") or [])} for i, x in enumerate(rows[:PREVIEW])]}


def waiting_sessions(db) -> list[int]:
    """대기열이 남은 대화 — 서버를 다시 켠 뒤 이어서 시작할 때."""
    out = []
    for k in db.settings_with_prefix("chat_queue:"):
        try:
            sid = int(k.split(":", 1)[1])
        except (IndexError, ValueError):
            continue
        if items(db, sid):
            out.append(sid)
    return out
