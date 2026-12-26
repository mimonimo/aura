"""답변에 섞인 중국어 낱말 고치기(12-15) — 로컬 모델이 「본문을填入했습니다」「错位」「写完」 처럼 중국어 낱말을 섞어 썼다.

본문(작업본)은 webhwp_agent.foreign_han 이 쓰기 전에 돌려보내지만, 대화 답글에는 그 점검이 없었다.
낱말 목록으로 바꾸지 않는다(하드코딩 금지) — 찾은 낱말과 앞뒤 글을 모델에 한 번 주고 한국어 낱말을 받아 그 자리만 바꾼다.
「」·『』·따옴표 안(양식 제목·자료 인용)은 그대로 둔다. 모델에 못 닿거나 답이 이상하면 원문 그대로(답글이 멈추지 않게).
"""
from __future__ import annotations

import json
import logging
import re

log = logging.getLogger(__name__)

_HAN = re.compile(r"[㐀-䶿一-鿿豈-﫿]+")
_QUOTED = re.compile(r"「[^」\n]*」|『[^』\n]*』|\"[^\"\n]*\"|'[^'\n]*'|`[^`\n]*`")
_HANGUL = re.compile(r"[가-힣]")

PROMPT = """다음 한국어 글에 중국어·한자 낱말이 섞였다. 낱말마다 앞뒤 글에 맞는 한국어 낱말 하나로 바꿔 JSON 객체 {{"섞인 낱말": "바꿀 한글 낱말"}} 만 답한다.
한글로 읽히는 말(예: 規定 → 규정, 填入 → 입력)로 쓰고 설명은 붙이지 않는다. 앞뒤 글에 이미 뜻이 있어 빼야 맞으면 빈 글("")로 답한다.

{items}"""


_PLACEHOLDER = {"한국어", "한국어 낱말", "바꿀 한글 낱말", "한글 낱말", "낱말", "섞인 낱말"}


_GLOSS = re.compile(r"([가-힣]+)\s?[(（]\s*[㐀-䶿一-鿿豈-﫿]+\s*[)）]")


def drop_gloss(text: str) -> str:
    """한글 낱말 뒤 괄호 속 한자 풀이를 뺀다 — 「학제(學制)」→「학제」. 한자만 바꾸면 「학제(학제)」 처럼 같은 말이 겹쳤다(12-19)."""
    if not text or not _GLOSS.search(text):
        return text
    quoted = [m.span() for m in _QUOTED.finditer(text)]          # 인용(양식 제목·자료 글) 안은 그대로
    return _GLOSS.sub(lambda m: m.group(0) if any(a <= m.start() < b for a, b in quoted) else m.group(1), text)


def stray(text: str) -> list[tuple[str, str]]:
    """인용 밖의 한자 낱말 [(낱말, 앞뒤 글)] — 한글 글 안에 섞인 것만."""
    if not text or not _HAN.search(text) or not _HANGUL.search(text):
        return []
    quoted = [m.span() for m in _QUOTED.finditer(text)]
    out: list[tuple[str, str]] = []
    for m in _HAN.finditer(text):
        if any(a <= m.start() < b for a, b in quoted) or any(w == m.group(0) for w, _ in out):
            continue
        out.append((m.group(0), text[max(0, m.start() - 15):m.end() + 15].replace("\n", " ")))
    return out[:12]


def _ask(found: list[tuple[str, str]], client=None) -> dict[str, str]:
    clients = [client] if client is not None else []
    if not clients:
        try:
            from zzaimy.generate.client import VllmClient
            clients = [VllmClient(role="review", timeout=15, max_retries=0), VllmClient(timeout=20, max_retries=0)]
        except Exception as e:                            # 연결 설정 없음 — 원문 그대로
            log.info("한자 고치기 연결 없음: %s", e)
            return {}
    items = "\n".join(f"- {w} : …{c}…" for w, c in found)
    # 답은 낱말 수만큼의 짧은 JSON — 상한이 없으면 모델이 JSON 뒤로 말을 늘어놓는 동안(초당 30토큰) 답 저장이 기다렸다(12-19 운영 21.4초)
    cap = 64 + 40 * len(found)
    import time as _t
    for cl in clients:
        try:
            t0 = _t.time()
            r = cl.client.chat.completions.create(model=cl.model, temperature=0.0, extra_body=cl._extra, max_tokens=cap,
                                                  messages=[{"role": "user", "content": PROMPT.format(items=items)}])
            raw = r.choices[0].message.content or ""
            if _t.time() - t0 > 5:
                u = getattr(r, "usage", None)
                log.warning("한자 고치기 느림: %.1f초 · 낱말 %d · 출력 %s토큰", _t.time() - t0, len(found), getattr(u, "completion_tokens", "?"))
            got: dict = {}
            pairs: list = []
            for blk in re.findall(r"\{[^{}]*\}", raw):      # 낱말마다 객체를 따로 내기도 한다 — 모두 합친다
                try:
                    obj = json.loads(blk)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    got.update(obj)
                    pairs += list(obj.items())
            if len(pairs) == len(found):
                # 열쇠를 한글로 바꿔 적기도 한다(「分析」 → {"분석": "분석"}, 12-19) — 낱말 수와 짝 수가 같으면 차례로 맞춘다
                for (w, _c), (k, v) in zip(found, pairs):
                    if w not in got and k not in {x for x, _ in found}:
                        got[w] = v
            # 지시문 자리 글(「한국어」「바꿀 한글 낱말」)을 값으로 그대로 내기도 한다 — 「위원장이 되며,한국어 위원은」(12-27 규정 QA 전수조사)
            ok = {w: str(got[w]).strip() for w, _ in found
                  if isinstance(got.get(w), str) and not _HAN.search(got[w]) and len(got[w]) <= 20
                  and str(got[w]).strip() not in _PLACEHOLDER}
            if ok:
                return ok
        except Exception as e:
            log.info("한자 고치기 실패: %s", e)
    return {}


def fix(text: str, client=None) -> str:
    text = drop_gloss(text)
    found = stray(text)
    if not found:
        return text
    rep = _ask(found, client)
    if not rep:
        return text
    quoted = [m.span() for m in _QUOTED.finditer(text)]

    def sub(m: re.Match) -> str:
        if any(a <= m.start() < b for a, b in quoted):
            return m.group(0)
        if m.group(0) not in rep:
            return m.group(0)
        k = rep[m.group(0)]
        if not k:
            return ""                                       # 뺄 낱말(앞뒤 글에 이미 뜻이 있음)
        # 앞 글자가 한글이면 띄운다 — 「본문을填入했습니다」→「본문을 입력했습니다」, 「부서填入」→「부서 입력」
        return (" " + k) if m.start() > 0 and _HANGUL.match(m.string[m.start() - 1]) else k

    out = _HAN.sub(sub, text)
    log.info("답변 한자 고침: %s", rep)
    return out
