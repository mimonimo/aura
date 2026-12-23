"""vLLM 호출 계층.

공고 스키마 추출(guided_json — vLLM 구조화 출력으로 형식 보장)과
섹션 초안 생성. 수치는 근거에 있는 것만 쓰도록 프롬프트로 지시하되,
최종 보증은 프롬프트가 아니라 검증기가 한다(브리프 5.3 — 구조 수준 강제).
"""

from __future__ import annotations

import functools
import json as _json
import os
import time

try:
    from openai import OpenAI
except ImportError:  # 개발 장비에 openai 가 없어도 앱·테스트는 뜬다(생성 서버 호출 때만 필요)
    OpenAI = None  # type: ignore[assignment]

from zzaimy.app.llm_budget import purpose as _llm_purpose
from zzaimy.generate.schema import AnnouncementSchema
from zzaimy.retrieve.stub import Evidence

_SCHEMA_PROMPT = """다음은 국고사업 공고문 본문이다. 공고에서 아래 정보를 추출해 JSON으로 답하라.
- title: 사업명
- sections: 계획서에 써야 할 목차. 공고에 작성 항목·제출 목차가 있으면 항목별로
  나눠라(하나로 뭉치지 마라). 목차가 없으면 사업 개요/추진 계획/성과 관리/예산처럼
  공고 내용에서 유추되는 3~6개 항목으로 나눠라
- criteria: 평가지표. 반드시 배점표·심사기준에 적힌 것만 쓰고, points는 그 표의
  배점 숫자만 넣어라. 사업비·지원 금액·인원수 같은 수치를 배점으로 넣지 마라.
  배점표가 아예 없으면 criteria는 빈 배열로 둬라
- budget_limit_krw: 예산 상한 (원 단위 정수, 명시 없으면 null)

공고 본문에 없는 내용은 만들지 마라.

공고 본문:
{announcement}"""

_SECTION_PROMPT = """너는 전문대학의 국고사업 계획서 작성을 돕는 조력자다.
아래 섹션 초안을 한국어 공문서 문체로 작성하라.

[섹션] {section_name}
[요구사항] {requirements}
[평가지표] {criteria}
[방향성] {direction}

[인출된 근거 — 수치는 반드시 여기 있는 것만 쓰고, 근거 없는 수치 자리는 (근거 없음)으로 둘 것]
{evidence}

섹션 본문만 출력하라. 3~5문단. 예산·일정·추진체계처럼 표가 적합한 내용은
마크다운 파이프 표(| 열 | 열 | 형식, 머리글 구분줄 포함)로 작성하라 —
표의 수치도 근거에 있는 것만 쓴다."""


def describe_llm_error(e: BaseException) -> str:
    """LLM 호출 실패를 담당자 말로 — 예외 이름을 화면에 내보내지 않는다.

    OpenAI 호환 서버 공통 규약(401/403 인증, 404 모델 없음, 429 한도, 5xx 일시 불가)을 사람 말로 옮긴다.
    """
    name = type(e).__name__
    status = getattr(e, "status_code", None)
    if "Connection" in name or "Timeout" in name or "Connect" in name:
        return "AI 모델 서버가 연결되지 않아 답변을 만들지 못했습니다. 연결 후 다시 질문해 주세요."
    if "Authentication" in name or "PermissionDenied" in name or status in (401, 403):
        return "AI 모델 서버가 API 키를 거부했습니다. LLM 연결의 키를 확인해 주세요."
    if "NotFound" in name or status == 404:
        return "선택한 모델이 서버에 없습니다. LLM 연결에서 모델을 다시 골라 주세요."
    if "RateLimit" in name or status == 429:
        return "요청 한도를 넘었습니다. 잠시 후 다시 시도해 주세요."
    if status is not None and int(status) >= 500:
        return "AI 모델 서버가 일시적으로 응답하지 않습니다. 잠시 후 다시 시도해 주세요."
    return "답변을 만들지 못했습니다. 잠시 후 다시 시도해 주세요."


def _strip_fences(text: str) -> str:
    """모델이 JSON을 ```json 펜스로 감싸는 경우의 방어적 제거."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t
        t = t.rsplit("```", 1)[0]
    return t.strip()


# 생각하는 모델 대비 — 답이 비어 오면 한도를 넓혀 한 번만 다시 받는다.
# 바닥값은 측정 근거다: 생각하는 모델은 같은 질문에 생각 1,250자 안팎을 먼저 내고 답을 낸다.
_THINKING_FLOOR = int(os.environ.get("ZZAIMY_LLM_THINKING_FLOOR", "1500"))
_THINKING_CEILING = int(os.environ.get("ZZAIMY_LLM_THINKING_CEILING", "4096"))


def _rejects_extra(exc: Exception) -> bool:
    """서버가 확장 인자를 모른다고 거절했는지 — 문구가 아니라 상태 코드로 본다."""
    status = getattr(exc, "status_code", None)
    if status in (400, 422):
        return True
    return "unknown" in str(exc).lower() and "field" in str(exc).lower()


# 구조화 출력(response_format json_schema)을 거절하는 서버면 JSON 지시 + 파싱으로 물러난다. 거절인지는 상태 코드(400·422)와
# 오류 글에 구조화 출력 낱말이 있는지로 본다 — 그 밖의 400 은 아래 확장 인자 거절 처리로 넘긴다.
_SCHEMA_WORDS = ("response_format", "json_schema", "guided", "structured", "grammar", "format")
_DEFAULT_NO_THINK = {"chat_template_kwargs": {"enable_thinking": False}}
_DEFAULT_THINK = {"chat_template_kwargs": {"enable_thinking": True}}


def _has_args(eb: dict, want: dict) -> bool:
    """extra_body 에 want 의 값이 이미 다 들어 있는가(안쪽 dict 는 그 키만 견준다)."""
    for k, v in (want or {}).items():
        if isinstance(v, dict):
            inner = eb.get(k)
            if not isinstance(inner, dict) or any(inner.get(kk) != vv for kk, vv in v.items()):
                return False
        elif eb.get(k) != v:
            return False
    return True


def _thinking_on(kw: dict) -> bool:
    """이 호출에서 생각을 켰는가 — 연결 설정이 무엇이든 chat_template_kwargs.enable_thinking 이나 think 인자가 참이면."""
    eb = kw.get("extra_body") or {}
    ctk = eb.get("chat_template_kwargs") if isinstance(eb, dict) else None
    return bool((isinstance(ctk, dict) and ctk.get("enable_thinking")) or (isinstance(eb, dict) and eb.get("think") is True))


def _split_think(resp, thinking_on: bool = False) -> None:
    """서버가 생각 글을 본문 앞에 「…</think>」 로 붙여 보낸 응답에서 본문만 남긴다 — 생각 글은 reasoning_content 로 옮긴다.
    생각을 켠 호출(답변 깊이 「꼼꼼하게」)에서 생긴다(서버에 생각 나누기 설정이 없을 때). 생각이 없는 응답은 그대로.
    생각을 켠 호출이 한도에 걸려(finish_reason length) 닫는 표시 없이 끝나면 그 글은 전부 생각이다 — 본문을 비워 호출부의
    「빈 답이면 한도를 넓혀 다시」 로 보낸다(10-28 agent-v3: 끝나지 않은 생각 글이 초안과 함께 사업계획서 본문에 들어갔다)."""
    try:
        for ch in resp.choices or []:
            msg = ch.message
            c = getattr(msg, "content", None) or ""
            if thinking_on and c and "</think>" not in c and getattr(ch, "finish_reason", "") == "length":
                try:
                    if not getattr(msg, "reasoning_content", None):
                        msg.reasoning_content = c.replace("<think>", "").strip()
                except Exception:
                    pass
                msg.content = ""
                continue
            if "</think>" in c:
                thought, _, answer = c.rpartition("</think>")
                msg.content = answer.lstrip()
                try:
                    if not getattr(msg, "reasoning_content", None):
                        msg.reasoning_content = thought.replace("<think>", "").strip()
                except Exception:
                    pass
    except Exception:
        pass


def _normalize_reply(resp) -> None:
    """다른 계열 모델의 답 꼴을 한 꼴로 — 부르는 쪽(걸음 읽기·답 쓰기·서브 쓰기)은 message.content 만 본다(11-10 gpt-oss 연결).
    - harmony 표시(「<|channel|>final<|message|>…」)가 본문에 섞이면 final 채널만 본문으로, 생각 채널은 reasoning_content 로
    - 본문이 비고 생각 칸(reasoning·reasoning_content)에 harmony final 이 있으면 그것을 본문으로
    - 본문이 비고 도구 호출(tool_calls)로 왔으면 {"action", "args"} JSON 글을 본문으로
    - 생각 칸 이름이 reasoning 인 서버도 reasoning_content 로 맞춘다. 생각 글을 본문으로 올리지는 않는다(지어낸 답이 되지 않게)."""
    from zzaimy.generate import model_json

    try:
        for ch in resp.choices or []:
            msg = ch.message
            c = getattr(msg, "content", None) or ""
            r = getattr(msg, "reasoning_content", None) or getattr(msg, "reasoning", None) or ""
            if model_json.is_harmony(c):
                thought, final, call = model_json.harmony_parts(c)
                msg.content = final or call
                r = r or thought
            elif not c.strip() and model_json.is_harmony(r):
                _t, final, call = model_json.harmony_parts(r)
                if final or call:
                    msg.content = final or call
            if not (getattr(msg, "content", None) or "").strip():
                calls = getattr(msg, "tool_calls", None) or []
                if calls:
                    fn = getattr(calls[0], "function", None)
                    name = str(getattr(fn, "name", "") or "")
                    args = getattr(fn, "arguments", None) or "{}"
                    if name:
                        got = args if isinstance(args, dict) else (model_json.loads(str(args)) or {})
                        msg.content = _json.dumps({"action": name, "args": got}, ensure_ascii=False)
            if r and not getattr(msg, "reasoning_content", None):
                try:
                    msg.reasoning_content = r
                except Exception:
                    pass
    except Exception:
        pass


def _no_think_retry_args(cli, kw: dict) -> dict | None:
    """생각만 하다 빈 답을 낸 호출을 생각을 끈 채 한 번 더 보낼 인자 — 연결 설정(no_think)이 있으면 그것, 없으면 OpenAI 규약의
    reasoning_effort(낮게, 계열 이름을 보지 않는다). 이미 같은 인자를 보냈으면 None(같은 청을 되풀이하지 않게)."""
    eb = dict(kw.get("extra_body") or {})
    want = dict(getattr(cli, "_no_think", None) or {}) or {"reasoning_effort": "low"}
    if _has_args(eb, want):                        # 끄는 인자를 이미 보냈는데도 생각만 했다 — 규약 인자로 한 번 더
        want = {"reasoning_effort": "low"}
    if _has_args(eb, want):
        return None
    eb.update(want)
    return dict(kw, extra_body=eb)


def delta_thought(delta) -> str | None:
    """조각 응답 한 조각의 생각 글 — 서버마다 칸 이름이 다르다(옛 vLLM·DeepSeek 꼴 reasoning_content, 새 vLLM 은 reasoning).
    12-23 확인: 토르 vLLM 은 delta.reasoning 으로 보내 reasoning_content 만 읽던 곳이 생각 글을 놓쳤다(되풀이·멈춤 감시와 「생각하는 중」 표시가 못 봄)."""
    if delta is None:
        return None
    return getattr(delta, "reasoning_content", None) or getattr(delta, "reasoning", None) or None


def _with_effort_thinking(cli, kw: dict) -> dict:
    """답변 깊이 「꼼꼼하게」(app/effort)일 때 이 호출의 생각을 켠다 — 켜는 인자는 연결 설정(cli.think_extra), 모델 이름은 보지 않는다.
    호출부가 이미 켰으면(답 쓰기의 answer_gen_options) 그대로 둔다. 출력 한도가 있으면 생각 몫(think_tokens)을 문맥 한도 안에서
    더하고, 시간 제한을 정하지 않았으면 생각용 시간 제한을 준다. 「빠르게」·정하지 않은 호출은 손대지 않는다."""
    from zzaimy.app import effort

    think = getattr(cli, "think_extra", None)
    if not think or not effort.thinking():
        return kw
    eb = dict(kw.get("extra_body") or {})
    if _has_args(eb, think):
        return kw
    for k, v in think.items():                     # 같은 이름의 인자는 안쪽 값만 덮는다
        eb[k] = {**eb[k], **v} if isinstance(v, dict) and isinstance(eb.get(k), dict) else v
    out = dict(kw, extra_body=eb)
    add, asked = effort.think_tokens(), int(kw.get("max_tokens") or 0)
    if add and asked:
        room = add
        try:
            from zzaimy.app import llm_budget

            need = llm_budget.estimate_messages(kw.get("messages") or []) * llm_budget._CORRECTION.get(llm_budget._base(cli), 1.0)
            room = max(0, min(add, llm_budget.context_len(cli) - int(need) - asked))
        except Exception:
            pass
        out["max_tokens"] = asked + room
    if "timeout" not in kw and effort.think_timeout():
        out["timeout"] = effort.think_timeout()
    return out


def _flex_output(cli, kw: dict) -> dict:
    """출력 한도를 고정하지 않는다 — 호출부가 준 max_tokens 는 「적어도 이만큼」 으로 보고, 실제로 보내는 한도는
    이 연결의 문맥 한도에서 입력 어림을 뺀 남은 몫 전부로 넓힌다(11-17 사용자: 에이전트마다 고정한 한도가 문제, 최대한 유연하게).
    한도에 막혀 답이 잘리거나(추론을 끈 긴 답) 생각이 한도를 다 먹어 답이 비던 것(추론 켬 2/24)을 없앤다. 끝없이 쓰는 일은
    한도가 아니라 시간 제한(연결 timeout — 끊으면 vLLM 이 생성을 멈춘다)으로 막는다. vLLM 은 출력 몫을 미리 잡지 않고 실제로
    쓴 만큼만 메모리를 쓰므로 한도를 크게 줘도 동시 호출(서브 에이전트 여럿)에 부담이 없다. ZZAIMY_FLEX_OUTPUT=0 이면 예전처럼."""
    if kw.pop("_exact_max", False):
        # 호출부가 결과 앞부분만 쓰는 호출(서브 계획은 4000자만 씀) — 넓힌 출력은 버려지고 시간만 든다(12-09 v4 요청 29: 계획 864초)
        return kw
    if os.environ.get("ZZAIMY_FLEX_OUTPUT", "1") == "0" or not kw.get("max_tokens"):
        return kw
    try:
        from zzaimy.app import llm_budget as lb

        need = lb.estimate_messages(kw.get("messages") or []) * lb._CORRECTION.get(lb._base(cli), 1.0)
        room = lb.context_len(cli) - int(need) - lb.SAFETY_TOKENS
    except Exception:
        return kw
    asked = int(kw["max_tokens"])
    if room <= asked:
        return kw
    return dict(kw, max_tokens=room, _asked_tokens=asked)


def _is_overflow(exc: Exception) -> bool:
    t = str(exc).lower()
    return "maximum context length" in t or "max_model_len" in t or "context length" in t


def _rejects_schema(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    if status not in (400, 422):
        return False
    text = str(exc).lower()
    return any(w in text for w in _SCHEMA_WORDS)


def schema_as_prompt(kw: dict) -> dict:
    """response_format 을 빼고 같은 요구를 글 지시로 옮긴다 — 호출부는 지금처럼 JSON 을 파싱한다(울타리·앞뒤 글은 호출부가 걷는다)."""
    rf = kw.get("response_format") or {}
    if not isinstance(rf, dict) or rf.get("type") not in ("json_schema", "json_object"):
        return kw
    import json as _json

    schema = ((rf.get("json_schema") or {}).get("schema")) if rf.get("type") == "json_schema" else None
    note = ("\n\n[출력 형식] 다른 글 없이 JSON 객체 하나만 출력하라. 코드 울타리(```)를 쓰지 마라."
            + (" 다음 JSON 스키마를 따른다:\n" + _json.dumps(schema, ensure_ascii=False) if schema else ""))
    msgs = [dict(m) for m in (kw.get("messages") or [])]
    for m in reversed(msgs):
        if m.get("role") == "user":
            if isinstance(m.get("content"), str):
                m["content"] = m["content"] + note
            elif isinstance(m.get("content"), list):
                m["content"] = list(m["content"]) + [{"type": "text", "text": note.strip()}]
            break
    else:
        msgs.append({"role": "user", "content": note.strip()})
    out = {k: v for k, v in kw.items() if k != "response_format"}
    out["messages"] = msgs
    return out


_OLLAMA_CACHE: dict[str, bool] = {}


def is_ollama(base_url: str) -> bool:
    """이 주소의 서버가 Ollama 인가 — /api/version 이 답하면 Ollama 다. 주소별로 한 번만 묻는다.

    왜: 생각 모드를 끄는 인자가 서버마다 다르다. vLLM 은 chat_template_kwargs.enable_thinking,
    Ollama 는 reasoning_effort="none" 만 듣는다(vLLM 식 인자는 무시해 300토큰을 생각에 다 쓰고
    본문이 비지만, reasoning_effort="none" 이면 1초 안에 바로 답한다).
    """
    root = (base_url or "").rstrip("/")
    root = root[:-3] if root.endswith("/v1") else root
    if not root.startswith(("http://", "https://")):
        return False
    if root in _OLLAMA_CACHE:
        return _OLLAMA_CACHE[root]
    ok = False
    try:
        import urllib.request

        with urllib.request.urlopen(root + "/api/version", timeout=3) as r:
            ok = r.status == 200 and b"version" in r.read(200)
    except Exception:
        ok = False
    _OLLAMA_CACHE[root] = ok
    return ok


_VISION_CACHE: dict[tuple[str, str], bool] = {}


def model_can_see(base_url: str, model: str) -> bool:
    """Ollama 모델이 이미지를 읽을 수 있는가 — /api/show 의 capabilities 에 vision 이 있는지."""
    if not model or not is_ollama(base_url):
        return False
    root = base_url.rstrip("/")
    root = root[:-3] if root.endswith("/v1") else root
    key = (root, model)
    if key not in _VISION_CACHE:
        ok = False
        try:
            import json as _json
            import urllib.request

            req = urllib.request.Request(root + "/api/show", _json.dumps({"model": model}).encode(),
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=5) as r:
                ok = "vision" in (_json.loads(r.read()).get("capabilities") or [])
        except Exception:
            ok = False
        _VISION_CACHE[key] = ok
    return _VISION_CACHE[key]


def _caller() -> str:
    """이 호출을 시킨 곳(모듈.함수) — 생성 연결·문맥 맞추기 층은 건너뛴다. 학습 데이터의 갈래 나누기에 쓴다."""
    import inspect
    for fr in inspect.stack()[2:]:
        mod = fr.frame.f_globals.get("__name__", "")
        if mod.startswith(("zzaimy.generate", "zzaimy.app.llm_budget", "openai", "functools")):
            continue
        return f"{mod}.{fr.function}"
    return ""


def _record(kw: dict, resp) -> None:
    """ZZAIMY_LLM_RECORD(폴더)가 켜져 있으면 모델에 보낸 요청과 받은 답을 그대로 한 줄씩 남긴다 — Writer 학습 데이터를 플랫폼이
    실제로 보내는 꼴로 만들 때(K61). 기본은 꺼짐이고, 시험 DB 로 돌린 시나리오에서만 켠다(운영에서 켜지 않는다 — 문서 원문이 들어간다).
    기록 실패는 생성을 막지 않는다."""
    folder = os.environ.get("ZZAIMY_LLM_RECORD", "").strip()
    if not folder:
        return
    try:
        import datetime as _dt
        import json as _json
        from pathlib import Path as _P
        msg = resp.choices[0].message
        row = {"at": _dt.datetime.now().isoformat(timespec="seconds"), "caller": _caller(), "model": kw.get("model", ""),
               "messages": kw.get("messages"), "tools": kw.get("tools"), "response_format": kw.get("response_format"),
               "max_tokens": kw.get("max_tokens"), "temperature": kw.get("temperature"),
               "answer": getattr(msg, "content", None) or "",
               "tool_calls": [tc.model_dump() for tc in (getattr(msg, "tool_calls", None) or []) if hasattr(tc, "model_dump")],
               "finish": getattr(resp.choices[0], "finish_reason", "")}
        d = _P(folder)
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"llm-{_dt.date.today().isoformat()}.jsonl", "a", encoding="utf-8") as f:
            f.write(_json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


class VllmClient:
    def __init__(self, base_url: str | None = None, model: str | None = None,
                 role: str = "", *, timeout: float | None = None, max_retries: int | None = None) -> None:
        """role 을 주면 그 용도로 지정한 서버·모델을 쓴다(화면의 '용도별 지정')."""
        from zzaimy.generate import model_config

        cfg = model_config.current(role)      # 용도 지정 > 기본 연결 > 화면 설정 > 환경변수
        if base_url and base_url != cfg.get("base_url"):
            # 주소를 직접 준 호출(환경변수로 켠 질의 확장·LLM 재순위 등) — 등록 연결의 종류·키·설정을 끌어 쓰지 않는다(키가 다른 서버로 새지 않게)
            cfg = {**cfg, **model_config._options({}), "kind": "vllm", "connection_id": "", "external": False,
                   "vision_model": "", "api_key": os.environ.get("VLLM_API_KEY", "none")}
        if OpenAI is None:
            raise RuntimeError("openai 패키지가 없습니다(생성 서버 호출에 필요)")
        chosen_url = base_url or cfg["base_url"]
        if not base_url:
            # 같은 모델을 내는 내부 서버가 여럿이면 덜 바쁜 곳으로(llm_pool — 외부·키 다른 서버로는 넘기지 않는다)
            try:
                from zzaimy.generate import llm_pool, llm_connections as _lc
                if llm_pool.enabled():
                    chosen_url = llm_pool.pick(llm_pool.twins(cfg, _lc._load().get("connections") or [], _lc.resolve_key)) or chosen_url
            except Exception:
                chosen_url = base_url or cfg["base_url"]
        self._base_url = chosen_url
        self.kind = cfg.get("kind", "vllm")
        self.connection_id = cfg.get("connection_id", "")
        self.structured = cfg.get("structured") or "auto"
        self.context_default = int(cfg.get("context") or 0)
        # 시간 제한·재시도는 어느 OpenAI 호환 서버든 같은 규약(429·5xx 는 SDK 가 백오프 재시도)
        self.client = OpenAI(
            base_url=chosen_url, api_key=cfg["api_key"],
            timeout=float(timeout if timeout is not None else os.environ.get("ZZAIMY_LLM_TIMEOUT", "180")),
            max_retries=int(max_retries if max_retries is not None else os.environ.get("ZZAIMY_LLM_RETRIES", "3")),
        )
        self.model = model or cfg["model"] or self.client.models.list().data[0].id
        # 생각 끄기·켜기 인자 — 모델 계열마다 다르다. 연결 설정(no_think·think)이 있으면 그것, 없으면 내부 서버(vllm 종류)는
        # Qwen 식 chat_template_kwargs 가 기본(운영 그대로), 외부 연결은 보내지 않는다(모르는 인자를 거부한다)
        no_think = cfg.get("no_think")
        self._no_think = dict(no_think) if no_think is not None else (dict(_DEFAULT_NO_THINK) if self.kind == "vllm" else {})
        think = cfg.get("think")
        self.think_extra = dict(think) if think is not None else (
            dict(_DEFAULT_THINK) if no_think is None and self.kind == "vllm" else None)
        # 응답의 usage 를 연결·모델·날짜별로 기록한다 (한도 관리용) — SDK 호출은 그대로 감싼다
        try:
            _orig = self.client.chat.completions.create

            def _answer_is_empty(resp) -> bool:
                """생각만 하고 답을 못 낸 응답인지 — 생각하는 모델에서 한도가 모자랄 때 생긴다."""
                try:
                    choice = resp.choices[0]
                except (AttributeError, IndexError):
                    return False
                if (getattr(choice.message, "content", None) or "").strip():
                    return False
                thought = ""
                for field in ("reasoning", "reasoning_content"):
                    thought = thought or (getattr(choice.message, field, None) or "")
                return bool(thought) or getattr(choice, "finish_reason", "") == "length"

            # Ollama 자동 판별은 생각 끄기 인자를 연결에 따로 정하지 않았을 때만 쓴다
            ollama = self.kind == "vllm" and no_think is None and is_ollama(str(getattr(self.client, "base_url", "") or ""))
            _no_extra: list = []                                       # 확장 인자를 거절한 서버 — 한 번 겪으면 더 보내지 않는다
            _no_schema: list = ["x"] if self.structured == "prompt" else []   # 구조화 출력을 거절한 서버(또는 설정이 prompt)

            def _create(*a, _via=None, **kw):
                orig = _via or _orig                                   # with_options 사본이면 그 사본의 호출
                # 답 하나의 사용 기록(llm_budget.track) — create_fitted 를 거치지 않은 호출도 여기서 센다(진행 현황 사용량)
                try:
                    from zzaimy.app import llm_budget as _lb
                    _lb.note_direct(self, kw.get("messages"), kw.get("max_tokens"))
                except ImportError:
                    pass
                # 내 Claude 구독 연결(app/claude_bridge) — 이 요청을 보낸 사람이 연결을 켰고 살아 있으면 그 PC 의 Claude Code 로.
                # 못 하면(끊김·시간 초과·오류) None 이라 아래 교내 모델 길 그대로
                try:
                    from zzaimy.app import claude_bridge as _cb
                    _got = _cb.route(kw)
                    if _got is not None:
                        return _got
                except ImportError:
                    pass
                # Ollama 는 생각 끄기 인자가 다르다 — 호출부가 따로 정하지 않았으면 끈다
                if ollama and "reasoning_effort" not in kw and not (
                    kw.get("extra_body") or {}).get("reasoning_effort"):
                    eb = dict(kw.get("extra_body") or {})
                    eb.pop("chat_template_kwargs", None)
                    eb["reasoning_effort"] = "none"
                    kw = dict(kw, extra_body=eb)
                # 내부 vLLM 은 생각 모드가 기본으로 켜져 있다 — 호출부가 정하지 않았으면 끈다. 빠뜨린 호출이 출력 한도를
                # 생각에 다 써 느려지지 않게(반입 정체 읽기가 한 건 100초 걸리던 원인). 서버가 거절한 적이 있으면 보내지 않는다.
                # 끄는 인자는 연결 설정(no_think)을 따른다 — 호출부가 같은 이름의 인자를 정했으면 그 값이 먼저다
                elif self._no_think and not _no_extra and not (set(self._no_think) & set(kw.get("extra_body") or {})):
                    kw = dict(kw, extra_body={**(kw.get("extra_body") or {}), **self._no_think})
                # 우선순위(llm_gate) — 뒤에서 도는 일은 큰 수로 보내 담당자 요청이 먼저 처리되게(우선순위 스케줄 서버만)
                if self.kind == "vllm" and not ollama and not _no_extra:
                    from zzaimy.generate import llm_gate as _lg
                    if _lg.priority_on() and "priority" not in (kw.get("extra_body") or {}):
                        kw = dict(kw, extra_body={**(kw.get("extra_body") or {}), "priority": _lg.priority()})
                # 답변 깊이 「꼼꼼하게」(app/effort) — 이 요청의 호출은 생각을 켜고 출력 한도에 생각 몫을 더한다(내부 서버만, 거절한 적 없을 때)
                if not ollama and not _no_extra and self.think_extra:
                    kw = _with_effort_thinking(self, kw)
                if _no_schema and kw.get("response_format"):
                    kw = schema_as_prompt(kw)
                kw = _flex_output(self, kw)                           # 출력 한도는 남은 문맥 몫 전부(고정하지 않음)
                _asked = kw.pop("_asked_tokens", None)
                try:
                    from zzaimy.generate import llm_gate as _gate     # 동시 호출 수 문 — 몰리면 차례를 기다린다(11-10)
                    from zzaimy.generate import llm_pool as _pool     # 서버별 처리 중 수 — 쌍둥이 서버 고르기(llm_pool.pick)
                    from zzaimy.app import step_timing as _st  # 걸음 기록에 호출 수·기다림·생성 토큰(12-09: 서브 계획 654초가 어디서인지 몰랐다)
                    _t0 = time.monotonic()
                    with _gate.slot(), _pool.track(getattr(self, "_base_url", "") or ""):
                        _st.add("모델 · 차례 기다림", time.monotonic() - _t0)
                        _st.add("모델 · 호출 수", 1)
                        resp = orig(*a, **kw)
                    _st.add("모델 · 응답 기다림", time.monotonic() - _t0)
                    _u = getattr(resp, "usage", None)
                    if _u is not None and not kw.get("stream"):
                        _ct = getattr(_u, "completion_tokens", 0) or 0
                        _st.add("모델 · 생성 토큰", _ct)
                        try:                                  # 호출 이름표별(계획·쓰기·점검…) — 어디서 길게 쓰는지
                            from zzaimy.app import llm_budget as _lb2
                            _nm = " · ".join(str(_lb2._LABEL.get() or "기타").split(" · ")[:2])
                            _st.add(f"토큰 · {_nm}", _ct)
                        except Exception:
                            pass
                except TypeError:
                    raise
                except Exception as e:
                    # 넓힌 한도가 서버 실측 입력과 합쳐 문맥을 넘으면(입력 어림이 작았을 때) 호출부가 준 한도로 한 번 다시 보낸다
                    if _asked and _is_overflow(e):
                        kw = dict(kw, max_tokens=_asked)
                        resp = orig(*a, **kw)
                    # 서버가 구조화 출력을 거절하면 JSON 지시로 옮겨 다시 보낸다(설정이 json_schema 면 물러나지 않는다)
                    elif kw.get("response_format") and self.structured == "auto" and _rejects_schema(e):
                        _no_schema.append(True)
                        import logging
                        logging.getLogger(__name__).warning("구조화 출력을 서버가 거절해 JSON 지시로 물러납니다: %s", self.model)
                        kw = schema_as_prompt(kw)
                        resp = orig(*a, **kw)
                    # 서버가 모르는 확장 인자를 거부하면 한 번만 빼고 다시 보낸다
                    elif kw.get("extra_body") and _rejects_extra(e):
                        self._extra = {}
                        _no_extra.append(True)
                        kw = dict(kw, extra_body=None)
                        resp = orig(*a, **kw)
                    else:
                        raise
                if not kw.get("stream"):
                    _split_think(resp, _thinking_on(kw))              # 생각을 켠 호출의 「…</think>」 는 답이 아니다
                    _normalize_reply(resp)                            # harmony·생각 칸·도구 호출 꼴 → 본문(gpt-oss 등)
                    _record(kw, resp)
                    model_config.record_usage(
                        self.connection_id, kw.get("model", self.model), getattr(resp, "usage", None)
                    )
                    # 생각하는 모델은 한도를 생각에 다 써 답이 비어 돌아온다 — 한 번만 넓혀 다시 받는다
                    if _answer_is_empty(resp):
                        asked = int(kw.get("max_tokens") or 0)
                        wider = min(max(asked * 4, _THINKING_FLOOR), _THINKING_CEILING)
                        if wider > asked:
                            resp2 = orig(*a, **dict(kw, max_tokens=wider))
                            _split_think(resp2, _thinking_on(kw))     # 넓혀도 생각만 하다 끊기면 빈 답으로(호출부가 다룬다)
                            _normalize_reply(resp2)
                            model_config.record_usage(
                                self.connection_id, kw.get("model", self.model),
                                getattr(resp2, "usage", None),
                            )
                            resp = resp2
                    # 넓혀도 생각만 했다 — 생각을 켜 달라고 하지 않은 호출이면 생각을 끈 채 한 번 더(연결 설정의 끄기 인자, 없으면 reasoning_effort 낮게).
                    # 서버가 그 인자를 거절하면 받은 빈 답 그대로 돌려준다(호출부가 다룬다)
                    if _answer_is_empty(resp) and not _thinking_on(kw):
                        kw3 = _no_think_retry_args(self, kw)
                        if kw3 is not None:
                            try:
                                resp3 = orig(*a, **kw3)
                                _split_think(resp3, False)
                                _normalize_reply(resp3)
                                model_config.record_usage(self.connection_id, kw.get("model", self.model), getattr(resp3, "usage", None))
                                if (getattr(resp3.choices[0].message, "content", None) or "").strip():
                                    return resp3
                            except Exception:
                                pass
                return resp

            self.client.chat.completions.create = _create
            self.flex_aware = True                             # _create 가 _exact_max 를 받아 떼어 낸다(llm_budget._send)
            # with_options 로 만든 사본(시간 제한만 바꾼 호출)도 같은 규약을 거치게 — 사본의 생성 호출을 같은 방식으로 감싼다
            if hasattr(self.client, "with_options"):
                _with = self.client.with_options

                def _with_options(*wa, **wkw):
                    other = _with(*wa, **wkw)
                    inner = other.chat.completions.create

                    other.chat.completions.create = functools.partial(_create, _via=inner)
                    return other
                self.client.with_options = _with_options
                self.client.copy = _with_options
        except Exception:  # 가짜 클라이언트 등 — 기록만 건너뛴다
            pass
        # 외부 서버 연결이면 모든 생성 요청이 공통 관문을 거친다 — 개인정보를 토큰으로 바꿔 보내고 답에서 되돌린다(ADR-0044).
        # 관문을 씌우지 못하면 이 연결을 쓰지 않는다(원문 통과 금지).
        self.external = bool(cfg.get("external")) and (base_url is None or base_url == cfg.get("base_url"))
        if self.external:
            from zzaimy.generate import outbound

            try:
                outbound.guard_client(self.client)
            except Exception as e:
                raise RuntimeError("외부 연결의 개인정보 가림 관문을 준비하지 못해 이 연결을 쓰지 않습니다") from e
        # 문서 이미지 판독은 비전 모델이 따로 있으면 그것으로 (없으면 같은 모델).
        # 글 모델에 이미지를 보내면 거절당하거나 연결이 끊긴다. 그래서 따로 지정된
        # 모델이 있는지를 함께 알려, 호출부가 헛걸음하지 않게 한다.
        self.vision_model = cfg.get("vision_model") or self.model
        self.has_vision = bool(cfg.get("vision_model"))
        if not self.has_vision and self.kind == "vllm":
            # 비전 모델을 따로 지정하지 않아도, 기본 모델이 이미지를 읽을 수 있으면 쓴다
            self.has_vision = model_can_see(str(getattr(self.client, "base_url", "") or ""), self.model)
        # 생각 모드 끄기 인자는 내부 서버에만 보낸다(연결 설정이 있으면 그것) — 외부 API 는 모르는 인자를 거부한다
        self._extra = dict(self._no_think)

    @property
    def info(self) -> dict:
        """결과 기록에 남길 모델 정보(model_info — 서빙 이름·바탕 가중치·어댑터, 주소는 빼고). 연결·모델마다 한 번만 묻는다."""
        from zzaimy.generate import model_info

        try:
            return model_info.describe(self)
        except Exception:
            return {"name": self.model}

    @_llm_purpose("공고 구조 읽기")
    def extract_schema(self, announcement_text: str) -> AnnouncementSchema:
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "user", "content": _SCHEMA_PROMPT.format(announcement=announcement_text)}
            ],
            temperature=0.0,

            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "AnnouncementSchema",
                    "schema": AnnouncementSchema.model_json_schema(),
                },
            },
            extra_body=self._extra,
        )
        return AnnouncementSchema.model_validate_json(
            _strip_fences(resp.choices[0].message.content or "")
        )

    @_llm_purpose("절 초안 쓰기")
    def generate_section(
        self,
        section_name: str,
        requirements: str,
        criteria_text: str,
        direction: str,
        evidence: list[Evidence],
    ) -> str:
        evidence_block = "\n".join(
            f"- {e.text} (출처: {e.source_doc} p.{e.source_page})" for e in evidence
        )
        resp = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {
                    "role": "user",
                    "content": _SECTION_PROMPT.format(
                        section_name=section_name,
                        requirements=requirements,
                        criteria=criteria_text,
                        direction=direction,
                        evidence=evidence_block,
                    ),
                }
            ],
            temperature=0.3,

            extra_body=self._extra,
        )
        return (resp.choices[0].message.content or "").strip()
