"""문서 접수·검토 플랫폼 FastAPI 앱.

보안: 기본은 127.0.0.1 에만 바인딩하고 원격 접속은 SSH 터널로 한다(docs/risks.md §8).
실행:
    .venv/bin/python -m zzaimy.app.main
"""

from __future__ import annotations

import os
from urllib.parse import quote as _q, urlencode
import dataclasses
import logging
import re
import json
import time
import secrets
import shutil
import uuid
from pathlib import Path
from typing import Protocol

from fastapi import (
    BackgroundTasks,
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
)
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from zzaimy.app import paths as _paths
from zzaimy.app import grades as _gr
from zzaimy.app import answer_pref as _answer_pref
from zzaimy.app import storage
from zzaimy.app import korean_text as _ko
from zzaimy.app import cot_view as _cot_view
from zzaimy.app.llm_budget import purpose as _llm_purpose
from zzaimy.app.read_failure import resolve_linked as _rf_linked
from zzaimy.app.chat_history import display_title as _chat_title
from zzaimy.app.db import Database
from zzaimy.generate import model_info as _model_info

ALLOWED_EXTENSIONS = {
    ".pdf", ".hwp", ".hwpx", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".txt", ".md",
    # 반입이 읽을 수 있는 나머지 형식도 받는다(12-03 사용자: pdf·ppt·docx·hwpx 등 다 받게) — pipeline.READABLE·LEGACY·_IMAGE_SUFFIX 와 같게
    ".xlsm", ".pptm", ".csv", ".rtf", ".ods", ".xlt", ".hwp3", ".bmp", ".webp", ".html", ".htm", ".eml", ".mht", ".mhtml",
}

_TEMPLATES_DIR = Path(__file__).parent / "templates"

from zzaimy.app.vocab import STATUS_LABELS  # noqa: E402,F401  화면 용어는 한 곳(app/vocab)

# 문서함(검토 대상) 유형 — 기준 문서(regulation)는 별도 공간에서 다룬다
INBOX_TYPES = {
    "auto": "일반 행정",
    "grant": "국고사업",
    "recruit": "채용",
    "admission": "입학",
}
# 모르는 유형 코드도 영어로 보이지 않게 — 라이브러리의 문서 종류 이름으로 잇는다(vocab.TypeLabels·doc_kind_label)
from zzaimy.app.vocab import TypeLabels as _TypeLabels  # noqa: E402
DOC_TYPE_LABELS = _TypeLabels({**INBOX_TYPES, "regulation": "기준 문서", "ocr": "문서 추출"})

from zzaimy.app.work_areas import SECTOR_LABELS  # noqa: E402  업무 목록 — 폴더 연결 설정(nas_sync)과 같은 표

# 추출 품질 신고 유형 — 신고 화면(doc.html)과 백로그(dev.html)가 같은 이름을 쓴다
QUALITY_KIND_LABELS = {
    "table": "표 구조 깨짐", "typo": "글자 오인식",
    "layout": "배치·순서 어긋남", "other": "기타",
}

DECISION_LABELS = {
    "pending": "판정 대기",
    "approved": "승인",
    "rejected": "반려",
    "rework": "재검토 중",
}

# 외부 AI 참조 관리 — 자동 분류 결과·제출 경로·제거 항목의 화면 표시명
# (dev_egress.html과 반입 결과 보기가 같은 이름을 쓴다. 저장 값은 영문 키 그대로)
EGRESS_VERDICT_LABELS = {"safe": "안전", "review": "확인 필요", "blocked": "차단"}
EGRESS_SOURCE_LABELS = {"manual": "직접 제출"}
EGRESS_REMOVED_LABELS = {
    "KR_RRN": "주민등록번호", "RRN": "주민등록번호",
    "KR_PHONE": "전화번호", "PHONE": "전화번호",
    "EMAIL": "이메일", "KR_BRN": "사업자등록번호", "KR_BANK_ACCOUNT": "계좌번호",
    "CARD": "카드번호", "KR_NAME": "성명", "PERSON": "성명",
    "PII_MASKER_UNAVAILABLE": "마스킹 도구 미가동",
}


class Processor(Protocol):
    def process(self, db: Database, doc_id: int, file_path: Path) -> None: ...

    def reprocess(self, db: Database, doc_id: int) -> None: ...

    def extract_text(self, file_path: Path) -> str: ...

    def analyze(self, db: Database, doc_id: int) -> None: ...


class Drafter(Protocol):
    def generate(self, db: Database, doc_id: int) -> None: ...


class Responder(Protocol):
    def answer(
        self,
        db: Database,
        question: str,
        attachment_text: str | None = None,
        criteria_ids: list[int] | None = None,
        session_id: int | None = None,
        project: dict | None = None,
    ) -> str: ...


_live_models_cache: dict = {}
_LIVE_TTL = 120.0


_PLACEHOLDER = re.compile(r"○{2,}|◯{2,}|(?<![\d,.])0{3,}(?![\d,.])|20[○◯]{2}|[○◯]\s*차")      # 양식 자리표시 꼴 — 끝내기 전 앞부분 되짚기(t_finish)

def _live_models_cached(cid: str, ttl: float = _LIVE_TTL) -> dict:
    """연결이 지금 내어 주는 모델 목록 — 화면에서 고르라고 보여 준다.

    연결에 저장된 모델 하나만 보여 주면 서버에 새로 올린 모델이 화면에 뜨지 않는다.
    페이지마다 물으면 느리므로
    짧게 캐시하고, 용도를 바꾸거나 연결을 고치면 캐시를 비운다.
    """
    import time as _t

    from zzaimy.generate import llm_connections

    hit = _live_models_cache.get(cid)
    if hit and _t.time() - hit[0] < ttl:
        return hit[1]
    conn = llm_connections.get(cid)
    if conn is None:
        return {"ok": False, "models": [], "error": "없는 연결"}
    try:
        got = llm_connections.live_models(conn, timeout=4.0)
    except Exception as e:                      # 서버가 없거나 느려도 화면은 떠야 한다
        got = {"ok": False, "models": [], "error": f"{type(e).__name__}"}
    _live_models_cache[cid] = (_t.time(), got)
    return got


def _tidy_weekly_md(body: str) -> str:
    """모델이 쓴 마크다운을 화면·내보내기가 같은 구조로 읽게 고른다 — 연번 항목 앞에는 빈 줄, 세부 줄은 '   - '.
    빈 줄 없이 '2. …' 가 불릿 뒤에 오면 마크다운이 앞 불릿의 이어지는 글로 붙인다."""
    out: list[str] = []
    for ln in body.strip().splitlines():
        st = ln.strip()
        if re.match(r"^\d+[.)]\s", st) or st.startswith("【"):
            st = re.sub(r"^(\d+)\.\s", r"\1) ", st)            # 개조식 번호는 "1)" 로 통일
            if out and out[-1].strip():
                out.append("")
            out.append(st)
        elif re.match(r"^[-•·◦▪*]\s", st):
            out.append("   - " + st[2:].strip())
        else:
            out.append(st)
    return "\n".join(out).strip()


_CLAIM = re.compile(r"(?:절|항목|섹션|부분)[^\d\n]{0,6}\(?\s*(\d{1,3})\s*개|(\d{1,3})\s*개\s*(?:의\s*)?(?:절|섹션)")


def finish_overlaps(new: str, old: str, share: float = 0.5) -> bool:
    """새 끝내는 말이 앞 말과 거의 같은 내용인가 — 줄(목록 기호를 뗀 것)의 절반 넘게 앞 말 안에 있거나 아주 짧은 조각이면 겹친다고 본다."""
    lines = [re.sub(r"^\s*[-*•·]\s*", "", x).strip() for x in str(new or "").splitlines()]
    lines = [x for x in lines if x]
    if not lines:
        return True
    hit = sum(1 for x in lines if len(x) <= 4 or x in old or (len(x) > 12 and x[:12] in old))
    return hit / len(lines) >= share


def finish_claims(msg: str) -> list[int]:
    """끝내는 말이 「다 썼다」 고 내세우는 절 수 — 「작성 완료된 절(10개)」「10개 절을 모두 작성」 꼴. 완료·작성 낱말이 함께 있을 때만 센다
    (「남은 빈 절 3개」 처럼 남은 것을 말한 수는 빼려고 「남은·빈·남아」 가 앞에 붙은 수는 건너뛴다)."""
    out = []
    for m in _CLAIM.finditer(msg or ""):
        before = msg[max(0, m.start() - 12):m.start()] + m.group(0)
        if re.search(r"남은|빈\s*절|남아|비어|못\s*쓴|미작성", before):
            continue
        if re.match(r"\s*(?:가운데|중에서|중\b|중\s)", msg[m.end():m.end() + 6]):
            continue                                  # 「절 127개 가운데 22개를 썼다」 의 127 은 전체 수 — 쓴 수로 셌다(12-24 v4 회차 요청 23)
        around = msg[max(0, m.start() - 20):m.end() + 20]
        if not re.search(r"완료|작성했|채웠|썼|마쳤|작성\s*완|모두\s*작성", around):
            continue
        out.append(int(m.group(1) or m.group(2)))
    return out


def _asset_version() -> str:
    """정적 파일 판 — 정적 폴더에서 가장 최근에 바뀐 파일 시각(배포마다 달라짐)."""
    try:
        d = Path(__file__).parent / "static"
        return str(int(max(p.stat().st_mtime for p in d.rglob("*") if p.is_file())))
    except Exception:
        return "0"



def _review_scope(a: dict, request: str) -> str:
    """hwp_review 의 section 인자 → 다시 읽을 절을 짚는 글(「4절」·「4. 세부 프로그램」). 없으면 담당자 요청 그대로."""
    sec = str((a or {}).get("section") or "").strip() if isinstance(a, dict) else ""
    if not sec:
        return request
    return f"{sec}절" if sec.isdigit() else (sec if re.match(r"\d{1,2}\.", sec) else f"「{sec}」")



_EMOJI = re.compile("[\u2705\u274C\u274E\u2714\u2716\u26A0\u2B50\u2728\u203C\u2049\U0001F300-\U0001FAFF]\uFE0F?")


def _plain_report(msg: str) -> str:
    """끝맺음 글의 마크다운 강조·이모지·제목 기호를 걷는다. 목록 기호·줄바꿈·표는 그대로."""
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", msg, flags=re.S)
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", t)
    from zzaimy.app.responder import mark_emoji as _mark
    t = _EMOJI.sub("", _mark(t))                                    # ✅·❌ 는 ○·× 로 — 지우면 대조 표 「일치」 열이 빈칸(1227 요청 43)
    t = re.sub(r"(?m)(?<=[^\s|]) {2,}(?=[^\s|])", " ", t)
    return re.sub(r"[ \t]+\n", "\n", t).strip()

def _repeated_asks(msg: str, prev_answers: list, q: str) -> list:
    """끝맺음 글에서 앞 답이 이미 「확인 필요」 로 알린 칸(「학번 칸」)을 다시 묻는 문장 — 이번 요청 글에 그 칸 이름이 있으면 뺀다."""
    told = " ".join(a for a in prev_answers if "확인 필요" in a)
    if not told:
        return []
    out = []
    for sent in re.split(r"(?<=[다요])\.\s*|\n+", msg or ""):
        if "확인 필요" not in sent or not re.search(r"알려|주시면|주세요", sent):
            continue
        labels = [w for g in re.findall(r"([가-힣·]{2,20})\s*칸", sent) for w in g.split("·") if len(w) >= 2]
        if not labels:
            # 「남은 확인 필요: 학번(양식 예시 값 그대로)과 사진 — 알려 주시면」(73차 A 2~4단계)
            m_l = re.search(r"확인\s*필요\s*[:：]\s*([가-힣·]{2,20})", sent)
            labels = [w for w in (m_l.group(1).split("·") if m_l else []) if len(w) >= 2]
        if not labels:
            # 「표2의 학번·성명은 기록 자료에 없어 「확인 필요」 로…」 — 칸이라는 말 없이 주어로 든 이름(72차 G 2·3단계)
            labels = [w for g in re.findall(r"([가-힣·]{2,20})(?:은|는)\s", sent)[:1] for w in g.split("·") if len(w) >= 2]
        labels = [re.sub(r"^(?:표\d+의|상단 표의|표의)", "", w) for w in labels]
        if labels and all(w in told for w in labels) and not any(w in (q or "") for w in labels):
            out.append(sent.strip()[:120])
    return out


def _cut_short_summary(steps: list, ok_: list) -> str:
    """끝맺음 없이 걸음 한도로 끊긴 작업본 요청의 답 — 쓴 절 이름·채운 칸·고친 표를 적는다. 12-06 67차 D: 절 넷을 쓰고 표를 고치다 끊겼는데
    답이 「이번 요청에서 절·칸 4곳을 썼습니다.」 한 줄뿐이었다."""
    secs, cells, tables = [], 0, set()
    for s_ in steps:
        if s_.get("action") not in ("hwp_write", "hwp_fill", "delegate_section", "hwp_revise"):
            continue
        o_ = str(s_.get("observation") or "")
        m_ = re.match(r"(?:서브가 쓴 )?「([^」]{1,40})」", o_)
        if m_ and s_.get("action") != "hwp_fill":
            if m_.group(1) not in secs:
                secs.append(m_.group(1))
        elif o_.startswith("채웠다"):
            cells += len(re.findall(r"칸:", o_.split("·")[0]))
    for s_ in steps:
        if s_.get("action") == "hwp_table_edit" and re.match(r"표\d+: ", str(s_.get("observation") or "")):
            tables.add(str(s_.get("observation"))[:4].split(":")[0])
    parts = []
    if secs:
        parts.append("·".join(f"「{x}」" for x in secs[:8]) + _ko.josa(secs[:8][-1], "을") + " 썼")
    if cells:
        parts.append(f"칸 {cells}개를 채웠")
    if tables:
        parts.append((", ".join(sorted(tables, key=lambda t: int(t[1:] or 0))) if len(tables) <= 3 else f"표 {len(tables)}개") + "를 고쳤")
    if not parts:
        return f"이번 요청에서 절·칸 {len(ok_)}곳을 썼습니다."
    return "이번 요청에서 " + "고, ".join(parts) + "습니다. " + CUT_SHORT_TAIL


CUT_SHORT_TAIL = "작업이 길어 여기까지 했습니다."            # 끊긴 요청 답의 끝 — 뒤에 이어 쓰기 안내를 붙일지 이 글로 가린다


def _left_sections_note(total: int, filled: int, empty: list) -> str:
    """끝맺음 뒤에 붙이는 남은 절 안내(작업본 기록 기준) — 「(문서 기록: 절 6개 가운데 0개를 썼고 …)」 같은 기계적 꼴이었다(12-07)."""
    if not filled:
        return f"아직 쓴 절은 없습니다. 「계속 써 줘」라고 하시면 「{empty[0]}」부터 절 {len(empty)}개를 씁니다."
    return f"절 {total}개 가운데 {filled}개를 썼습니다. 남은 절 {len(empty)}개는 「계속 써 줘」라고 하시면 이어서 씁니다."


def _workbook_mentions(data: bytes, q: str) -> list[str]:
    """요청 글에 그대로 든 작업본 안 짧은 제목 글(4~40자, 절·표 제목 꼴) — 「사업계획 요약본 써 줘」 의 「사업계획 요약본」."""
    import zipfile as _zf
    from io import BytesIO as _BIO
    try:
        z = _zf.ZipFile(_BIO(data))
        xml = "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if re.match(r"Contents/section\d+\.xml", n))
    except Exception:
        return []
    qn = re.sub(r"\s+", "", q or "")
    out = []
    for t in dict.fromkeys(re.findall(r"<hp:t>([^<]{4,40})</hp:t>", xml)):
        k = re.sub(r"\s+", "", re.sub(r"^[\s\dⅠ-Ⅹ.()①-⑳□○\-]+", "", t))
        if len(k) >= 4 and k in qn and not re.fullmatch(r"[\d.,%\s]+", k):
            out.append(t.strip())
    return sorted(out, key=len, reverse=True)[:5]


def _asked_length(q: str) -> int:
    """담당자 요청이 말한 분량(글자 수) — 「한 페이지(쪽) 이상·넘게」 는 1000, 「N쪽」 은 N×1000, 「N자」 는 N. 없으면 0."""
    q = q or ""
    m = re.search(r"(\d{3,5})\s*자\s*(?:이상|넘게|정도|내외|분량)?", q)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d)\s*(?:쪽|페이지)\s*(?:이상|넘게|정도|분량)", q)
    if m:
        return int(m.group(1)) * 1000
    if re.search(r"한\s*(?:페이지|쪽)\s*(?:이상|넘게|넘|가득|분량|정도)", q):
        return 1000
    return 0


def _friendly_change(obs: str) -> str:
    """도구 결과 첫 줄을 담당자에게 보일 한 줄로 — 걸음 한도로 끊긴 답에 「[표3 보기 검사] 문제 없음. 표 수가 2개에서 3개로 바뀌어…」·
    「(표 2; #E5E5E5, 0.4, …)」 같은 내부 글이 그대로 나갔다(12-06 71차 G 2단계). 고치지 못한 결과·안내 글은 빈 글."""
    t_ = re.sub(r"\b[a-z_]+=", "", (obs or "").split("\n")[0]).strip()
    if re.match(r"(?:넣지 않았다|바꾸지 않았다|바뀐 것이 없다|쓰지 않았다|보내지 않았다|이 작업본에는|같은 도구를)", t_):
        return ""
    # 「 — 」 뒤·「 · 」 로 이은 덧말은 에이전트에게 주는 안내다(「고치려던 행이 맞는지 본다」·「이 표에 남은 양식 자리 …」) — 담당자에게는 첫 마디만
    t_ = re.split(r"\s\[|\s표 수가 |(?<=다)\.\s|\s—\s|\s·\s", t_)[0].strip().rstrip(".")
    t_ = re.sub(r"\s*\([^)]*[;#][^)]*\)", "", t_)           # 도구 인자 묶음
    t_ = re.sub(r"(\S)\s(을|를|은|는)\s", r"\1\2 ", t_)     # 「표3 을」 → 「표3을」
    return _ko.polite_end(t_)


_CELL_CHANGE = re.compile(r"(\d+)행 「[^」]*」 (\d+)열: 「([^」]*)」→「([^」]*)」")
_REPLACED = re.compile(r"^- 바꿈: 「([^」]*)」 → 「([^」]*)」", re.M)


def _change_lines(steps: list) -> list[str]:
    """끝맺음 없이 끊긴 요청의 담당자용 바뀐 것 목록 — 칸은 처음 값 → 마지막 값으로 묶어(바꿨다 되돌린 칸은 빼고), 찾아 바꾸기는 곳마다,
    그 밖은 결과 첫 마디(_friendly_change). 12-08 대화 947: 도구 결과를 그대로 이어 붙여 「고치려던 행이 맞는지 본습니다」 같은 에이전트 안내가
    나가고, 같은 칸을 바꿨다 되돌린 두 걸음이 따로 적혔다."""
    cells: dict = {}
    order: list = []
    lines: list[str] = []
    for s_ in steps:
        if not s_.get("changed"):
            continue
        o_ = str(s_.get("observation") or "")
        tm_ = re.match(r"(표\d+): ", o_)
        hits_ = list(_CELL_CHANGE.finditer(o_.split("\n")[0])) if tm_ else []
        if hits_:
            for h_ in hits_:
                k_ = (tm_.group(1), int(h_.group(1)), int(h_.group(2)))
                if k_ not in cells:
                    cells[k_] = [h_.group(3), h_.group(4)]
                    order.append(k_)
                    lines.append(k_)
                else:
                    cells[k_][1] = h_.group(4)
            continue
        reps_ = _REPLACED.findall(o_)
        if reps_:
            for a_, b_ in reps_:
                t_ = f"「{a_.strip()}」 → 「{b_.strip()}」 로 바꿈"
                if t_ not in lines:
                    lines.append(t_)
            continue
        t_ = _friendly_change(o_)
        if t_ and t_ not in lines:
            lines.append(t_)
    out = []
    for x_ in lines:
        if isinstance(x_, tuple):
            old_, new_ = cells[x_]
            if old_.strip() == new_.strip():
                continue                                    # 바꿨다 되돌린 칸
            out.append(f"{x_[0]} {x_[1]}행 {x_[2]}열: " + (f"「{old_}」 → 「{new_}」" if old_.strip() else f"「{new_}」 넣음"))
        else:
            out.append(x_)
    return out


def _mark_repeated_issues(db, fid: int, text: str, told: bool = False) -> str:
    """문제 후보 가운데 앞 다시 읽기(앞 요청 포함)에도 같은 글로 나온 것에 표시를 붙인다 — 고치지도 까닭을 적지도 않고 넘어간 후보다.
    45차 B 한번에·짧게(11-29): 「두 표 참석자 합 300·315」 후보를 두 요청 내내 보고도 다른 후보만 고치고 마쳤다. 고칠지·둘 다 맞다고
    볼지는 모델이 정한다 — 둘 다 맞다고 보면 담당자가 알 수 있게 finish 글에 그 까닭을 적게 한다."""
    import json as _json
    key = f"review_issues:{int(fid)}"
    try:
        prev = set(_json.loads(db.get_setting(key, "[]") or "[]"))
    except Exception:
        prev = set()
    lines, now = text.split("\n"), []
    inside = False
    for i, ln in enumerate(lines):
        if ln.startswith("코드가 본 문제 후보("):
            inside = True
            continue
        if not inside:
            continue
        m = re.match(r"^(\d{1,2})\. (.+)$", ln)
        if not m:
            break                                              # 후보 목록 끝 — 뒤의 문서 글(「1. 사업 개요」)은 후보가 아니다
        body = m.group(2)
        k_ = re.sub(r"\s+", " ", body)[:200]
        now.append(k_)
        if told and "「확인 필요」 이 남았다" in body:
            # 앞 요청의 답에서 이미 담당자에게 알린 빈 값 — 매 답 끝에 「학번을 알려 주세요」 가 되풀이됐다(12-06 65차 A·G). 이번에 값을 받지 않았으면
            # 그대로 두고 다시 묻지 않는다
            # 표시를 붙여도 다시 묻거나 그 칸을 만지느라 걸음을 썼다(최근 300요청에 220번 다시 나옴, 12-06 헛걸음 분석) — 후보에서 뺀다
            lines[i] = None
        elif k_ in prev:
            lines[i] = (ln + " [앞 다시 읽기에도 같은 후보였고 그대로다 — 고치거나, 그대로가 맞다고 보면 finish 글에 이 후보와 그대로 둔 까닭을 "
                        "담당자에게 적는다]")
    try:
        db.set_setting(key, _json.dumps(now[:40], ensure_ascii=False))
    except Exception:
        pass
    if any(x is None for x in lines):
        out, n_, head_i = [], 0, None
        for ln in lines:
            if ln is None:
                continue
            m = re.match(r"^(\d{1,2})\. (.+)$", ln)
            if head_i is not None and m and n_ >= 0:
                n_ += 1
                ln = f"{n_}. {m.group(2)}"
            elif head_i is not None and n_ >= 0 and not m:
                if n_ == 0:
                    out[head_i] = "코드가 본 문제 후보: 없음"
                n_ = -1                                        # 후보 목록 끝
            if ln.startswith("코드가 본 문제 후보("):
                head_i = len(out)
            out.append(ln)
        if head_i is not None and n_ == 0:
            out[head_i] = "코드가 본 문제 후보: 없음"
        lines = out
    return "\n".join(lines)


from zzaimy.app.attach_terms import attachment_terms as _attachment_terms, attachment_terms_missing as _attachment_terms_missing  # noqa: E402



def _mark_absent_values(kept: list[str], texts: list, hw) -> list[str]:
    """양식 값 후보 「표2:3,3 「2400000」(「학번」)」 마다 그 값이 첨부·근거 자료 글(양식 문서 자체는 빼고)에 없으면 「 — 자료에 없는 값」 을 붙인다.
    12-05 52차 C: 학번 칸이 양식 예시 「2400000」 그대로인데 「메모와 일치」 라 답했다(메모엔 학번이 없다). 있는지 없는지는 코드가 센다."""
    import re as _re
    try:
        forms = {_re.sub(r"\s+", "", t) for t in (hw.form_source_titles() or [])}
    except Exception:
        forms = set()
    src = " ".join(str(tx or "") for ti, tx in texts
                   if not any(f and (f in _re.sub(r"\s+", "", ti or "") or _re.sub(r"\s+", "", ti or "") in f) for f in forms))
    if not src.strip():
        return kept
    nums = {n.lstrip("0") or "0" for n in _re.findall(r"\d+", src.replace(",", ""))}
    flat = _re.sub(r"\s+", "", src)

    def present(v: str) -> bool:
        # 숫자 덩이는 다 있어야, 한글 낱말은 열에 여섯 넘게 — 날짜·이름의 띄어쓰기·꼴이 달라도 같은 값(12-05 54차 C: 메모의 「2026.11.26(목) ~ 11.27(금)」
        # 을 「2026. 11. 26.(목) ~ 11. 27.(금)」 과 다른 값으로 표시해 표시를 통째로 믿지 않았다)
        ds = [n.lstrip("0") or "0" for n in _re.findall(r"\d+", v.replace(",", ""))]
        ws = [w for w in _re.findall(r"[가-힣A-Za-z]{2,}", v)]
        if ds and not all(d in nums for d in ds):
            return False
        if ws and sum(1 for w in ws if w in flat) * 10 < len(ws) * 6:
            return False
        return bool(ds or ws)
    from zzaimy.app.webhwp_edit_ops import _ID_LABEL
    out = []
    for k in kept:
        mt = _re.match(r"(표\d+:\d+,\d+) 「([^」]+)」\(문서 제목\)$", k)
        if mt:
            # 문서 제목 — 「보고서·계획서·프로그램」 같은 갈래 말은 빼고 행사·사업 이름만 견준다(12-05 58차 A: 메모의 대회 이름과 같은 제목을 예시값으로 짚음)
            core = _re.sub(r"(?:결과\s*)?보고서|계획서|신청서|프로그램|운영|결과", " ", mt.group(2))
            if core.strip() and present(core):
                continue                                 # 자료(첨부·대화)에 있는 이름 — 이번 자료의 값이다, 후보가 아니다
            if core.strip():
                k += " — 첨부 자료 글에 없는 값(양식 예시일 수 있다)"
            out.append(k)
            continue
        m = _re.match(r"(표\d+:\d+,\d+) 「([^」]+)」\(「([^」]*)」\)", k)
        if m and present(m.group(2)):
            # 자료(첨부·대화로 준 메모)에 그대로 있는 값은 후보에서 뺀다 — 코드가 셀 수 있는 것을 27B 에 물으면 「다시 읽은 결과 메모 값과
            # 일치하여 그대로 두었습니다(양식 예시값이 아닙니다)」 같은 점검 대꾸가 담당자 답에 섞였다(12-06 64차 B 3·4단계)
            continue
        if m and not present(m.group(2)):
            if _ID_LABEL.match(m.group(3)):
                # 12-05 55차 C: 학번 칸 양식 예시 「2400000」 에 「자료에 없는 값」 이 붙어도 「양식 값 그대로 두었다」 로 끝냈다
                k += " — 첨부 자료 글에 없는 값이다. 학번·사번·연락처는 사람마다 다른 값이라 양식에 미리 적힌 번호는 예시다 — 담당자가 준 번호가 아니면 「확인 필요」 로"
            else:
                k += " — 첨부 자료 글에 없는 값(양식 예시일 수 있다)"
        out.append(k)
    return out

def _plan_label(t: str) -> str:
    """도식 계획 후보의 자료 이름 표시 — 「계획 N개 중 M개」 셈은 《》 밖에, 자료 제목은 하나씩 자르지 않고 《》 에.
    셈까지 《계획 7개 중 4개 · 메모 Ⅰ 1.3. 특성화 분야 및 특성화 학과 선》 처럼 한 《》 에 넣고 40자에서 잘라, 모델이 그 글을 문서 이름으로
    read_found 에 넘겨 읽지 못했다(12-28 v4 1228 요청 30)."""
    m = re.match(r"(계획 \d+개 중 \d+개) · (.*)", t or "", re.S)
    head, rest = (m.group(1), m.group(2)) if m else ("", t or "")
    names = [x.strip() for x in rest.split(", ") if x.strip()] or [rest]
    body = ", ".join(f"《{storage.clip(x, 80)}》" for x in names[:4])
    return f"{head} {body}" if head else body


def _in_touched(field: str, touched) -> bool:
    """문제 후보가 이번 요청에서 바뀐 절 것인가 — touched 가 없으면(처음 읽기·비교 못 함) 모두 보인다.
    12-30 v4 1232 요청 5: 현황 표 요청 끝에 「2. 특성화 계획…」 도식 계획 후보가 섞여 요청 밖 절로 끌려갈 뻔했다."""
    if not touched:
        return True
    name = re.sub(r"\s+", "", str(field or "").split(":", 1)[-1])
    return any(name == re.sub(r"\s+", "", str(t)) for t in touched)


def _add_review_issue(text: str, issue: str) -> str:
    """다시 읽기 글의 「코드가 본 문제 후보」 목록 맨 앞에 후보 하나를 더한다(목록이 없으면 만든다)."""
    head = "코드가 본 문제 후보(참고 — 실제 문제인지는 직접 읽고 판단한다):\n"
    if head in text:
        k = text.index(head) + len(head)
        rest = text[k:]
        lines = rest.split("\n")
        n = 0
        while n < len(lines) and re.match(r"\d+\. ", lines[n]):
            n += 1
        items = [issue] + [re.sub(r"^\d+\. ", "", x) for x in lines[:n]]
        return text[:k] + "\n".join(f"{i}. {x}" for i, x in enumerate(items, 1)) + ("\n" + "\n".join(lines[n:]) if n < len(lines) else "")
    if "코드가 본 문제 후보: 없음" in text:
        return text.replace("코드가 본 문제 후보: 없음", head + "1. " + issue, 1)
    return text + "\n\n" + head + "1. " + issue


def _doc_full_text(hw) -> str:
    """지금 작업본 글 전체(줄이지 않음) — 끝맺음 값 대조용."""
    from zzaimy.app import doc_review as _dr
    from zzaimy.app import webhwp as _wh
    fid = hw.fid()
    f = _wh.get(hw.db, fid) if fid else None
    if not f or not Path(f["path"]).exists():
        return ""
    return _dr.full_text(Path(f["path"]).read_bytes(), None, cap=None)


def _doc_review_text(hw, request: str, docs=None, force: bool = False) -> str:
    """지금 작업본의 다시 읽기 자료(app/doc_review). force: 앞서 읽은 뒤 그대로여도 전체 글로(끝맺음 값 대조용)."""
    from zzaimy.app import doc_review as _dr
    from zzaimy.app import webhwp as _wh
    fid = hw.fid()
    f = _wh.get(hw.db, fid) if fid else None
    if not f or not Path(f["path"]).exists():
        return ""
    # 문서가 앞서 다시 읽은 뒤로 그대로면 전체를 다시 보이지 않는다 — 11-22·23 점검 요청에서 hwp_review 를 5~9번 되풀이하며
    # 고치는 걸음 없이 걸음 한도에 닿았다(50번 가운데 10번이 한도·되풀이로 멈춤)
    import hashlib as _hl
    raw_ = Path(f["path"]).read_bytes()
    key_ = (fid, _hl.sha1(raw_).hexdigest(), request)
    seen_ = getattr(hw, "_review_seen", None)
    if seen_ and seen_[0] == key_ and not force:
        n_ = seen_[1] + 1
        hw._review_seen = (key_, n_)
        return (f"작업본이 앞서 다시 읽은 뒤로 바뀌지 않았다({n_}번째 다시 읽기) — 위에 보인 글과 문제 후보로 판단한다. "
                "고칠 곳이 있으면 그 도구(hwp_table_edit·hwp_write·hwp_replace 등)로 바로 고치고, 고칠 것이 없거나 담당자 값이 필요하면 finish 한다.")
    if not force:
        hw._review_seen = (key_, 1)
    sid = getattr(hw, "sid", None)
    led = None
    if sid is not None:
        from zzaimy.app import fact_ledger as _fl
        led = lambda labels, heads, lh="": _fl.for_table(hw.db, int(sid), labels, heads, lh)   # noqa: E731
    known, recs = None, None
    if sid is not None:
        try:
            from zzaimy.app import fact_ledger as _fl
            recs = _fl.records(hw.db, int(sid))
            if recs:                                          # 모은 기록의 글 값(활동·분야 이름)과 근거 문서 제목
                known = {str(v) for r in recs for k, v in r.items() if k not in ("quote",) and isinstance(v, str)
                         and v.strip() and _fl.number(v) is None}
        except Exception:
            known = None
    texts = None
    try:                                                     # 근거 문서 글 — 행 이름 뒤 수가 여러 문서에 흩어졌는지(scattered_counts)
        if docs is not None:
            texts = [(storage.title_of(d_.get("filename") or ""), str(d_.get("masked_text") or "")) for d_ in (docs() or [])]
    except Exception:
        texts = None
    try:
        meta_ = _wh.meta(hw.db, fid) or {}
    except Exception:
        meta_ = {}
    touched_ = None
    try:                                                     # 이번 요청에서 바뀐 절 — 요청 글에 절 번호가 없을 때 후보를 그 절로 좁힌다
        sb_r = getattr(hw, "start_bytes", None)
        if sb_r and sb_r[0] == fid and sb_r[1]:
            touched_ = _dr.changed_sections(sb_r[1], raw_) or None
    except Exception:
        touched_ = None
    out_ = _dr.review(raw_, request, ledger=led, known=known, texts=texts, recs=recs, start=meta_.get("past_cells") or meta_.get("start_cells"),
                       past=meta_.get("past_lines"), touched=touched_)
    try:                                                     # 라벨 옆 값 칸·문서 제목이 양식 그대로(예시값일 수 있음) — 판단은 27B(12-04 G 40차)
        # 문제 후보 목록에 넣는다 — 12-05 G 49차: 끝에 덧붙인 안내는 후보로 다뤄지지 않아(되풀이 표시·까닭 적기 없음) 바로 finish 했다
        from zzaimy.app import webhwp_edit_ops as _eo_k
        kept_ = _eo_k.kept_form_values(raw_, meta_.get("start_texts"))
        # 담당자가 대화창에 붙여 넣은 자료(메모)도 자료다 — 12-05 60차 B: 메모를 대화로 줬는데 첨부만 견줘 대회 이름·기간·성명을 「자료에 없는 값」 으로
        # 짚었고, 사진 빼기 요청에서 제목을 바꿨다
        said_ = [("담당자 대화", str(request or ""))]
        try:
            if sid is not None:
                said_ += [("담당자 대화", str(m_.get("content") or "")) for m_ in (hw.db.list_chats(int(sid), limit=60) or []) if m_.get("role") == "user"]
        except Exception:
            pass
        if kept_ and (texts or any(t_ for _, t_ in said_)):
            kept_ = _mark_absent_values(kept_, list(texts or []) + said_, hw)
        if kept_:
            cand_ = ("양식에 처음부터 적혀 있던 값이 그대로이거나 라벨 옆이 빈 칸 " + str(len(kept_)) + "곳: " + ", ".join(kept_[:10])
                     + " — 빈 칸은 자료에 그 라벨의 값이 있으면 채우고(기간·장소·행사명은 자료에 있는 경우가 많다) 없으면 「확인 필요」 로 둔다. "
                     "글머리표(❏)만 남은 칸은 그 라벨(목적·활용방안 같은 내용 칸)에 맞는 글을 자료에서 짧게 쓴다(그 칸 hwp_table_edit set_cells, 글머리표는 줄마다 앞에). 양식의 예시값(다른 행사·사람 이름, 지난 날짜)이면 이번 자료에서 그 라벨에 꼭 맞는 값으로 바꾸고(학번 칸엔 학번, 기간 칸엔 날짜만 — "
                     "인원·장소처럼 다른 내용을 끼워 넣지 않는다), 자료에 없으면 「확인 필요」 로 둔다"
                     "(hwp_table_edit set_cells — 행·열은 번호 그대로, 칸마다 따로 start: [행, 열]·values: [[값]]. 떨어진 칸을 한 줄 값으로 이어 넣으면 "
                     "사이의 라벨 칸이 덮인다). 문서 제목이 다른 행사·사업 이름이면 이번 문서에 맞는 제목으로 바꾼다. 이번 자료와 같은 값이거나 담당자가 대화로 준 값이면 그대로 둔다(양식 파일에 미리 적힌 값은 담당자 값이 아니다 — 양식 예시). 「첨부 자료 글에 없는 값」 이 붙은 칸은 자료와 같은 값이 아니다 — 담당자가 준 값이 아니면 「확인 필요」 로 바꾼다.")
            out_ = _add_review_issue(out_, cand_)
        ff_ = _eo_k.free_form_cells(raw_, meta_.get("start_texts"))
        if ff_:
            out_ = _add_review_issue(out_, "이 양식은 본문을 「자유롭게 작성」 하라고 하는데 " + ", ".join(ff_[:3])
                                     + " 칸이 개조식 번호 줄(1.·가.·-)로 되어 있다 — 「~했다」 로 끝나는 서술형 문단(한 문단에 한 이야기, 소제목은 짧은 제목 줄만)으로 "
                                     "그 칸을 다시 쓴다(hwp_table_edit set_cells overwrite: true). 담당자가 개조식을 바랐으면 그대로 둔다.")
    except Exception:
        pass
    try:                                                     # 「다음과 같음」 예고 뒤에 예고한 표·목록이 없는 곳(12-29 v4 1230 격차 분석)
        dl_ = hw.dangling_lead_sections() if hasattr(hw, "dangling_lead_sections") else []
        dl_ = [x_ for x_ in dl_ if _in_touched(x_[0], touched_)]
        if dl_:
            out_ = _add_review_issue(out_, "「다음과 같음」 으로 예고했는데 바로 뒤에 표·목록이 없는 곳 " + str(len(dl_)) + "곳: "
                                     + "; ".join(f"「{n_.split(':', 1)[-1]}」 …{t_}({w_})" for n_, t_, w_ in dl_[:8])
                                     + " — 그 자리에 예고한 표를 자료 수치로 넣거나(다른 절의 표로 미뤘으면 이 절에 맞는 표를 두거나), "
                                       "표가 필요 없으면 예고 문장을 수치를 직접 적는 문장으로 바꾼다(hwp_replace). 표가 다른 절로 밀렸으면 제자리로 옮긴다.")
    except Exception:
        pass
    try:                                                     # 작성방법이 도식을 요구했는데 도식이 없는 절(12-22 v4 요청 30)
        miss_ = hw.missing_diagrams() if hasattr(hw, "missing_diagrams") else []
        miss_ = [x_ for x_ in miss_ if _in_touched(x_, touched_)]
        if miss_:
            out_ = _add_review_issue(out_, "작성방법이 도식을 요구했는데 도식이 없는 절 " + str(len(miss_)) + "곳: "
                                     + ", ".join(f"「{m_.split(':', 1)[-1]}」" for m_ in miss_[:12])
                                     + " — 그 절 자료·메모의 도식 계획(「도식:」 줄)이나 본문의 단계·흐름으로 hwp_diagram {spec, at: {field: 절}} 을 넣는다. "
                                       "자료에 도식으로 그릴 단계·구조가 없으면 그대로 두고 finish 글에 그 절과 까닭을 적는다.")
    except Exception:
        pass
    try:                                                     # 글이 거의 같은 도식 둘(12-29 v4 1230 t36: 비전 도식을 틀만 바꿔 나란히 두 번)
        from zzaimy.app import diagram as _dg_tw
        tw_ = _dg_tw.twin_diagrams(raw_)
        if tw_:
            out_ = _add_review_issue(out_, "글이 거의 같은 도식이 두 번 들어간 곳 " + str(len(tw_)) + "곳: "
                                     + "; ".join(f"도식{a_['no']} 「{(a_['title'] or '')[:24]}」·도식{b_['no']} 「{(b_['title'] or '')[:24]}」(앞 글 「…{b_['near'][-20:]}」)"
                                                 for a_, b_, _r in tw_[:4])
                                     + " — 같은 내용이면 하나만 둔다: 그 절에 더 맞는 하나를 남기고 다른 하나는 hwp_picture_remove 로 뺀다"
                                       "(남길 도식에 빠진 내용이 있으면 hwp_diagram {which, spec} 으로 합쳐 고친다). 일부러 다른 관점이면 그대로 둔다.")
    except Exception:
        pass
    try:                                                     # 같은 틀 되풀이 — 수·연도·이름만 바꾼 같은 문장이 여러 절에 3번 이상, 약어 풀이 되풀이(12-29 v4 1230 요청 28)
        from zzaimy.app import webhwp_agent as _wa_t
        tpl_ = _wa_t.template_issue(_dr.full_text(raw_, None, cap=None), set(meta_.get("start_texts") or []))
        if tpl_:
            out_ = _add_review_issue(out_, tpl_)
    except Exception:
        pass
    try:                                                     # 자료·메모의 도식 계획이 있는데 그 절에 도식이 없는 곳(12-24 v4 회차 요청 30)
        plan_ = hw.planned_diagrams(docs() if callable(docs) else (docs or [])) if hasattr(hw, "planned_diagrams") else []
        plan_ = [x_ for x_ in plan_ if _in_touched(x_[0], touched_)]
        if plan_:
            # 자료 글(계획 줄 내용)은 지시 자리에 넣지 않는다 — 어느 절·어느 자료인지만 알리고, 내용은 read_found 로 읽는다
            out_ = _add_review_issue(out_, "자료에 도식 계획(「도식:」 줄)이 있는데 그 절에 도식·그림이 없거나 계획한 수보다 적은 곳 " + str(len(plan_)) + "곳: "
                                     + "; ".join(f"「{f_.split(':', 1)[-1]}」({_plan_label(t_)})" for f_, t_ in plan_[:12])
                                     + " — 그 자료를 read_found 로 읽어 계획이 이 절에 맞으면 빠진 도식을 hwp_diagram {spec, at: {field: 절}} 으로 그린다"
                                       "(칸 내용은 근거로). 계획의 자리는 자료 제목의 장·번호(《메모 Ⅱ 3.1》 이면 Ⅱ장 3.1 아래 절)로 정해진다 — "
                                       "계획 줄 속 「3장」「첫머리」 같은 말은 그 사업의 영역·과제 번호일 수 있어 다른 장으로 넘길 까닭이 아니다. "
                                       "계획이 맞지 않거나 그릴 단계·구조가 없으면 그대로 두고 finish 글에 까닭을 적는다.")
    except Exception:
        pass
    told_ = False
    try:                                                     # 앞 답에서 「확인 필요」 를 이미 알렸는지 — 같은 빈 값을 매 답 다시 묻지 않게
        if sid is not None:
            told_ = any(m_.get("role") == "assistant" and "확인 필요" in str(m_.get("content") or "")
                        for m_ in (hw.db.list_chats(int(sid), limit=60) or []))
    except Exception:
        told_ = False
    out_ = _mark_repeated_issues(hw.db, fid, out_, told=told_)
    try:                                                     # 이 대화에 올린 첨부 자료의 고유 낱말이 작업본에 빠졌는지 — 판단은 27B
        miss_ = _attachment_terms_missing(hw.db, sid, raw_) if sid is not None else []
        if miss_:
            out_ = out_.replace("\n\n담당자가 이 문서를 받았을 때", "\n- 이 대화에 올린 자료에 있는데 작업본에 없는 낱말: " + ", ".join(f"「{x}」" for x in miss_[:10])
                                + " — 요청이 그 자료 내용으로 쓰라는 것이면 빠진 내용(이름·주제·일정)을 본문에 넣는다(넣을 까닭이 없으면 그대로)."
                                + "\n\n담당자가 이 문서를 받았을 때", 1)
    except Exception:
        pass
    try:                                                     # 지난 문서에서 시작한 작업본 — 글자가 그대로인 수 칸(작년 값이 남았을 수 있음)
        from zzaimy.app import webhwp_edit_ops as _eo_r
        same_ = _eo_r.numbers_from_start(raw_, meta_.get("start_cells") or meta_.get("start_texts"))
        if same_:
            out_ += ("\n\n작업본을 만들 때(지난 문서)와 글자가 그대로인 수 칸 " + str(len(same_)) + "곳: " + ", ".join(same_[:12])
                     + (" …" if len(same_) > 12 else "") + " — 작년 값이 남은 것인지 올해 근거와 대 본다(올해도 같은 값이면 그대로 둔다). "
                     "번호는 hwp_clear {ids} 와 같은 「표N:행,열」 이다.")
    except Exception:
        pass
    return out_


def create_app(
    db_path: Path,
    inbox_dir: Path,
    processor: Processor,
    drafter: Drafter,
    responder: Responder | None = None,
    password: str | None = None,
) -> FastAPI:
    """password를 주면 전 라우트에 HTTP Basic 인증(사용자명 zzaimy)이 걸린다.

    비밀번호 없이 외부 바인딩(0.0.0.0)하는 조합은 main()에서 거부한다.
    """
    dependencies = []
    # 세션 비밀키는 디스크에 영속화 — 앱을 재시작(배포)해도 로그인이 유지된다
    import hashlib
    import hmac as _hmac
    import time as _time

    secret_path = Path(db_path).parent / ".session_secret"
    try:
        session_secret = secret_path.read_text().strip()
        if len(session_secret) < 32:
            raise ValueError
    except (OSError, ValueError):
        session_secret = secrets.token_hex(32)
        secret_path.parent.mkdir(parents=True, exist_ok=True)
        secret_path.write_text(session_secret)
        secret_path.chmod(0o600)

    # 계정 저장소 — data/platform/accounts.json (0600).
    # 첫 기동이면 zzaimy(담당자)=기동 비밀번호, zzdev(개발자)=ZZAIMY_DEV_PASSWORD 또는 무작위 비밀번호로 만든다.
    # 개발자 전용 화면(/dev)은 dev 역할만 접근한다.
    import json as _aj

    accounts_path = Path(db_path).parent / "accounts.json"
    accounts: dict[str, dict] = {}

    from zzaimy.app import org_lock as _org_lock

    _acct_seen: dict = {"mtime": None, "base": {}}    # base: 마지막으로 파일과 맞춘 계정 표(깊은 사본) — 저장 때 세 갈래 합치기 기준

    def _accounts_mtime():
        try:
            return accounts_path.stat().st_mtime_ns
        except OSError:
            return None

    def _read_accounts_file():
        """계정 파일을 끝까지 읽고 검증한 표, 아니면 None(쓰는 도중·깨짐·권한 오류 — 지금 표를 그대로 둔다, fail-closed)."""
        try:
            fresh = _aj.loads(accounts_path.read_text())
        except (OSError, ValueError):
            return None
        if not isinstance(fresh, dict) or not fresh:
            return None
        # 비밀번호 없는 줄은 로그인할 수 없는 비활성 계정(시연 계정 demo_*)만 받는다 — 그 셋 때문에 파일 전체가 거부되어
        # 밖에서 고친 계정이 조용히 반영되지 않았다(11-16)
        if not all(isinstance(k, str) and isinstance(v, dict) and (v.get("pw_hash") or v.get("pw") or v.get("active") is False)
                   for k, v in fresh.items()):
            return None                                       # 한 줄이라도 꼴이 틀리면 통째로 받지 않는다
        return fresh

    def _mark_synced() -> None:
        _acct_seen["base"] = _aj.loads(_aj.dumps(accounts))

    def _apply_accounts(fresh: dict) -> None:
        """새 표를 빈 순간 없이 바꿔 끼운다 — 빠진 계정은 먼저 빼고(즉시 거부), 남은 계정은 줄마다 새 dict 로 한 번에 갈아 끼운다.
        읽는 쪽은 잠금 없이 accounts.get 을 하므로 clear() 처럼 표가 비는 순간을 만들지 않는다."""
        for k in [k for k in accounts if k not in fresh]:
            accounts.pop(k, None)
        for k, v in fresh.items():
            accounts[k] = v

    _ROLE_RANK = {"student": 0, "staff": 1, "professor": 1, "head": 1, "dev": 2}

    def _merge_accounts(base: dict, mem: dict, disk: dict) -> dict:
        """메모리(앱이 고친 것)와 파일(밖에서 고친 것)을 마지막 맞춘 표(base) 기준 세 갈래로 합친다 — 회수가 항상 이긴다(11-10 보안 검토).
        · 어느 쪽이든 지웠으면(base 에 있었는데 한쪽에 없으면) 지운다. 새로 더한 계정은 한쪽에만 있어도 살린다.
        · 필드는 한쪽만 바꿨으면 그 값, 둘 다 다르게 바꿨으면 보안 필드는 더 제한적인 쪽: active 는 하나라도 false 면 false,
          role 은 낮은 권한, 그 밖(dept·pw_hash 등)은 파일 값(밖의 관리 조치)을 따른다.
        · 마지막으로 어느 쪽이든 active=false 면 결과도 false(되살리기 없음)."""
        out: dict = {}
        for k in set(base) | set(mem) | set(disk):
            in_b, in_m, in_d = k in base, k in mem, k in disk
            if in_b and (not in_m or not in_d):
                continue                                   # 한쪽이 지웠다 — 지운 쪽이 이긴다
            if not in_m:
                out[k] = dict(disk[k]); continue           # 밖에서 새로 더함
            if not in_d:
                out[k] = dict(mem[k]); continue            # 앱이 새로 더함(아직 파일에 없음)
            b, m, d = base.get(k) or {}, mem[k], disk[k]
            row: dict = {}
            # 비밀번호(해시·솔트·옛 평문)는 한 덩어리로만 고른다 — 칸마다 따로 합치면 남의 솔트와 내 해시가 섞여 엉뚱한 자격이 된다(11-10 보안 검토).
            # 한쪽만 바꿨으면 그쪽 덩어리, 둘 다 바꿨으면 파일(밖의 관리 조치 — 초기화 등) 덩어리
            _cred = ("pw_hash", "salt", "pw")
            cb, cm, cd = ({f: x.get(f) for f in _cred} for x in (b, m, d))
            src_c = m if (cm != cb and cd == cb) else d if cd != cb else (m if not b else b)
            for f in _cred:
                if src_c.get(f) is not None:
                    row[f] = src_c.get(f)
            for f in (set(b) | set(m) | set(d)) - set(_cred):
                mv, dv, bv = m.get(f), d.get(f), b.get(f)
                m_ch, d_ch = mv != bv, dv != bv
                if m_ch and not d_ch:
                    val = mv
                elif d_ch and not m_ch:
                    val = dv
                elif not m_ch and not d_ch:
                    val = bv
                elif f == "active":
                    val = bool(mv if mv is not None else True) and bool(dv if dv is not None else True)
                elif f == "role":
                    val = min((mv, dv), key=lambda r: _ROLE_RANK.get(str(r or "staff"), 1))
                else:
                    val = dv                               # 둘 다 다르게 바꾼 그 밖의 필드 — 밖의 관리 조치를 따른다
                if val is not None or f in m or f in d:
                    row[f] = val
            if m.get("active") is False or d.get("active") is False:
                row["active"] = False                      # 회수는 항상 이긴다
            out[k] = row
        return out

    def _sync_accounts_from_disk() -> bool:
        """계정 파일이 앱 밖에서 바뀌었으면(관리 스크립트로 계정 추가·비활성 등) 메모리 계정 표를 다시 읽는다 — 재시작 없이(11-10).
        같은 dict 를 고쳐 쓰므로 app.state.accounts 를 쥔 쪽도 새 값을 본다. 바뀌지 않았으면 stat 한 번뿐."""
        m = _accounts_mtime()
        if m is None or m == _acct_seen["mtime"]:
            return False
        with _org_lock.LOCK:
            m = _accounts_mtime()
            if m is None or m == _acct_seen["mtime"]:
                return False
            fresh = _read_accounts_file()
            if fresh is None or _accounts_mtime() != m:
                return False                               # 읽는 사이 또 바뀌었거나 못 읽음 — 지금 표(메모리의 회수 포함)를 그대로, 다음 요청에 다시
            merged = _merge_accounts(_acct_seen["base"], dict(accounts), fresh)
            _apply_accounts(merged)
            _acct_seen["mtime"] = m
            if merged != fresh:
                _acct_seen["base"] = _aj.loads(_aj.dumps(fresh))
                _save_accounts()                           # 메모리에만 있던 회수·변경을 파일에도(파일 쪽이 되살리지 못하게)
            else:
                _mark_synced()
            return True

    def _save_accounts() -> None:
        """계정 표 쓰기 — 조직도·사용자 화면과 같은 잠금(org_lock) 안에서, 임시 파일에 쓴 뒤 바꿔 끼운다(쓰다 끊겨도 반쪽 파일이 남지 않게).
        파일이 앱 밖에서 바뀌었으면 세 갈래로 합친다(_merge_accounts — 회수가 이기고 보안 필드는 더 제한적인 쪽). 파일을 못 읽으면 쓰지 않고 멈춘다 — 모르는 바깥 변경을 덮어쓰지 않게."""
        with _org_lock.LOCK:
            if _acct_seen["mtime"] is not None and _accounts_mtime() not in (None, _acct_seen["mtime"]):
                disk = _read_accounts_file()
                if disk is None:
                    raise RuntimeError("계정 파일을 읽지 못해 저장을 멈췄습니다 — 파일을 확인한 뒤 다시 하세요")
                _apply_accounts(_merge_accounts(_acct_seen["base"], dict(accounts), disk))
            tmp = accounts_path.with_suffix(".tmp")
            tmp.write_text(_aj.dumps(accounts, ensure_ascii=False, indent=1))
            tmp.chmod(0o600)
            tmp.replace(accounts_path)
            _acct_seen["mtime"] = _accounts_mtime()
            _mark_synced()
            _org_lock.note(accounts_path)

    def _now_iso() -> str:
        from datetime import datetime as _d

        return _d.now().isoformat(timespec="seconds")

    # 비밀번호는 해시(pbkdf2-sha256, 개별 salt)로만 저장한다. 예전 파일의 평문 pw 는
    # 로그인에 성공하는 순간 해시로 바꿔 쓴다(승격) — 운영 중 파일을 손으로 고칠 필요 없음.
    from zzaimy.app.passwords import hash_pw as _hash_pw   # 해시 규칙 한 곳(계정 만들기 스크립트 218 도 같은 함수)

    def _set_pw(acct: dict, pw: str) -> None:
        acct["pw_hash"], acct["salt"] = _hash_pw(pw)
        acct.pop("pw", None)
        acct["updated_at"] = _now_iso()

    def _verify_pw(uid: str, pw: str) -> bool:
        """계정이 있고 활성이며 비밀번호가 맞는가. 평문 저장분은 맞으면 해시로 승격."""
        acct = accounts.get(uid)
        if acct is None or not acct.get("active", True):
            return False
        if acct.get("pw_hash"):
            digest, _ = _hash_pw(pw, bytes.fromhex(acct["salt"]))
            return secrets.compare_digest(digest, acct["pw_hash"])
        legacy = str(acct.get("pw", ""))
        # 바이트 비교 — compare_digest는 비ASCII 문자열을 받지 못한다
        if legacy and secrets.compare_digest(pw.encode(), legacy.encode()):
            with _org_lock.LOCK:                          # 승격도 계정 쓰기 — 다시 읽어 아직 평문일 때만 바꾼다
                acct = accounts.get(uid)
                if acct is not None and not acct.get("pw_hash"):
                    _set_pw(acct, pw)
                    _save_accounts()
            return True
        return False

    def _new_account(uid: str, pw: str, role: str, name: str = "") -> dict:
        acct = {"role": role, "name": name, "active": True, "created_at": _now_iso()}
        _set_pw(acct, pw)
        return acct

    if password is not None:
        try:
            accounts = _aj.loads(accounts_path.read_text())
            _acct_seen["mtime"] = _accounts_mtime()
            _mark_synced()
        except (OSError, ValueError):
            # 첫 기동 — 개발자 비밀번호는 운영자가 정한 값(ZZAIMY_DEV_PASSWORD)이거나, 없으면 무작위로 만들어 0600 파일에만 둔다.
            # 무작위 비밀번호로 만든 계정은 로그인 뒤 비밀번호를 바꿀 때까지 설정 화면으로만 간다. 있는 계정 파일은 건드리지 않는다
            dev_pw = os.environ.get("ZZAIMY_DEV_PASSWORD", "")
            generated = not dev_pw
            if generated:
                dev_pw = secrets.token_urlsafe(12)
            dev_acct = _new_account("zzdev", dev_pw, "dev", "개발자")
            if generated:
                dev_acct["must_change"] = True
            accounts = {"zzaimy": _new_account("zzaimy", password, "staff", "담당자"), "zzdev": dev_acct}
            _save_accounts()
            if generated:
                pw_file = accounts_path.parent / "initial_dev_password.txt"
                pw_file.write_text(dev_pw + "\n")
                pw_file.chmod(0o600)
                logging.getLogger("zzaimy.app.auth").warning("개발자 계정(zzdev)의 첫 비밀번호를 %s 에 두었습니다 — 로그인 뒤 바꿔 주세요", pw_file)


    def _make_session(user: str, days: int = 7) -> str:
        exp = str(int(_time.time()) + days * 86400)
        base = f"{exp}.{user}"
        sig = _hmac.new(
            session_secret.encode(), base.encode(), hashlib.sha256
        ).hexdigest()
        return f"{base}.{sig}"

    _LOCAL_PATH = re.compile(r"/(?![/\\])[^\s\\]*")

    def _local_back(back: str, default: str = "/") -> str:
        """되돌아갈 주소 — 이 서비스 안의 경로만(「//」「/\\」 처럼 브라우저가 다른 사이트로 읽는 꼴·공백·역슬래시 금지)."""
        back = (back or "").strip()
        return back if _LOCAL_PATH.fullmatch(back) else default

    VIEW_AS_ROLES = ("student", "staff")      # 개발자 「테스트 보기」로 고를 수 있는 역할 — 권한을 좁히기만 한다

    def _view_as(user: str) -> dict | None:
        """개발자 계정의 「테스트 보기」 — 고른 역할·부서로 화면·검색·대화 범위를 본다(db 설정 view_as:<계정>). 개발자만, 좁히기만."""
        if not user or (accounts.get(user, {}) or {}).get("role", "staff") != "dev":
            return None
        try:
            v = _aj.loads(db.get_setting(f"view_as:{user}", "") or "null")
        except ValueError:
            return None
        if not isinstance(v, dict) or v.get("role") not in VIEW_AS_ROLES:
            return None
        return {"role": v["role"], "dept": str(v.get("dept") or ""),
                "grade": str(v.get("grade") or "") if v["role"] == "staff" and v.get("grade") in _gr.GRADES else ""}

    def _owner_scope(owner: str) -> dict:
        """계정의 대화 검색 범위(RAG 공간) — 답 만들기와 입력줄의 RAG 고르기가 같은 값을 쓴다."""
        from zzaimy.app import access_guard as _ag_scope
        role_, dept_ = _acct_role_dept(owner)
        return _ag_scope.search_scope(dept_, role_, "" if _view_as(owner) else owner, Path(db_path).parent,
                                      grade=_gr.user_grade(accounts.get(owner), _view_as(owner)))

    def _acct_role_dept(user: str) -> tuple[str, str | None]:
        """계정의 지금 역할·부서 — 계정 설정에 「테스트 보기」를 얹은 값. 화면 요청·뒤에서 도는 답변·도우미가 같은 값을 쓴다."""
        if password is None:
            return "dev", None
        acct = accounts.get(user, {}) or {}
        va = _view_as(user)
        if va:
            return va["role"], va["dept"] or None
        return acct.get("role", "staff"), acct.get("dept") or None

    def _session_user(token: str) -> str | None:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        exp, user, sig = parts
        if not exp.isdigit() or user not in accounts or not accounts[user].get("active", True):
            return None                       # 비활성 계정의 세션은 그 즉시 무효
        good = _hmac.new(
            session_secret.encode(), f"{exp}.{user}".encode(), hashlib.sha256
        ).hexdigest()
        if secrets.compare_digest(sig, good) and int(exp) > _time.time():
            return user
        return None

    _DOC_PATH = re.compile(r"^/(?:doc|chat/peek|api/doc)/(\d+)(?:/|$)")   # api/doc: 구글 열람본 만들기(드라이브로 나가는 길)
    # 학생 허용 경로 — 대화(보내기·읽기·다시·지우기)와 문서 읽기(학생 공개 규정만, 열람 판정은 _DOC_PATH 가 한다)
    _STUDENT_GET = re.compile(r"^/(?:$|chat(?:/\d+(?:/(?:messages|status))?)?$|chat/peek/\d+$|doc/\d+(?:/(?:view(?:/status)?|original(?:/status|/download)?|page/\d+\.png))?$|settings$|logout$|api/chat/sessions(?:/\d+)?$)")
    # 학생도 「모든 대화」 창(내 대화 목록·이름 바꾸기·보관·지우기 — 본인 대화만, chat_history 가 owner 로 막는다)
    # 학생도 내 설정(비밀번호 변경만)은 쓴다 — 바꾸는 길은 본인 계정·현재 비밀번호 확인(/account/password)뿐
    _STUDENT_POST = re.compile(r"^/(?:chat/(?:send|ask)|chat/\d+/(?:retry|delete)|account/password|logout|api/chat/sessions/\d+)$")

    _PROJECT_PATH = re.compile(r"^/projects?/(\d+)(?:/|$)")
    _DOC_ANYONE_POST = re.compile(r"^/doc/\d+/webhwp$")   # 문서를 볼 수 있는 누구나 하는 POST(기안기 작업본 만들기)

    def _student_allowed(method: str, path: str) -> bool:
        return bool((_STUDENT_POST if method == "POST" else _STUDENT_GET).match(path))
    from zzaimy.app import access_policy as _ap
    from zzaimy.app.access_policy import visible as _visible

    def _extra_depts(user: str | None) -> list[str]:
        """겸직 부서(계정 dept_grades) — 열람 검사와 목록 SQL 이 같은 값을 쓴다."""
        if not user:
            return []
        return _ap.extra_depts(user, Path(db_path).parent, account=accounts.get(user) or {})

    def _seen_depts(user: str | None) -> list[str]:
        """소속 밖에서 더 찾는 부서 — 겸직 부서 + 내 부서들에 부서 RAG 를 열어 준 부서(검색 범위 안내·표시용)."""
        if not user:
            return []
        own = ((accounts.get(user) or {}).get("dept") or "").strip()
        also = _extra_depts(user)
        return [*also, *[d for d in _ap.lent_depts(own, also, Path(db_path).parent) if d not in also]]

    def _scope_depts(user: str) -> set[str]:
        """이 계정이 부서 제한 문서를 보는 부서 — 소속·겸직·열어 받은 부서(dept_grants)."""
        a = accounts.get(user) or {}
        own = (a.get("dept") or "").strip()
        also = _extra_depts(user)
        return {own, *also, *_ap.lent_depts(own, also, Path(db_path).parent)} - {""}

    def _req_viewer(request: Request) -> dict:
        """요청의 보는 사람 — 열람 규칙은 access_policy 한 곳(visible·doc_sql)."""
        # 「테스트 보기」 중에는 개발자가 올린 문서를 「자기 문서」로 보지 않는다 — 고른 계정이 실제로 보는 범위와 같게
        user = "" if getattr(request.state, "view_as", None) else getattr(request.state, "user", "")
        return _ap.viewer(getattr(request.state, "role", ""), getattr(request.state, "dept", "") or None,
                          user, Path(db_path).parent, grade=_gr.request_grade(request))

    def _dept_peers(request: Request) -> tuple[str, ...]:
        """같은 부서 동료 계정 — 진행 중인 프로젝트를 읽기 전용으로 서로 본다(대화와 고치기는 담당자만). 교직원 계열·부서가 있을 때만."""
        dept = (getattr(request.state, "dept", "") or "").strip()
        if getattr(request.state, "role", "") not in _ap.STAFF_ROLES or not dept:
            return ()
        me = "" if getattr(request.state, "view_as", None) else getattr(request.state, "user", "")
        # 동료는 교직원 계열이고 보는 범위가 나보다 넓지 않은 계정만 — 관리자나 다른 부서에 겸직하는 계정의 대화·답에는
        # 내가 볼 수 없는 자료가 섞일 수 있다
        mine = {dept, *_extra_depts(me)} if me else {dept}
        return tuple(u for u, a in accounts.items()
                     if u != me and ((a or {}).get("dept") or "").strip() == dept and not (a or {}).get("must_change")
                     and (a or {}).get("role", "staff") in _ap.STAFF_ROLES and set(_extra_depts(u)) <= mine)

    def _project_access(request: Request, proj: dict | None) -> str:
        """이 요청의 사람이 프로젝트에 갖는 권한 — "edit"(담당자·함께 작업)·"view"·""(못 봄). 관리자는 "edit".
        공유 범위는 프로젝트마다 담당자가 정한다(app/project_access) — 정하지 않은 옛 프로젝트는 담당자 부서에 보기."""
        from zzaimy.app import project_access as _pa
        if not proj:
            return ""
        if getattr(request.state, "role", "") == "dev" and not getattr(request.state, "view_as", None):
            return "edit"
        me = "" if getattr(request.state, "view_as", None) else getattr(request.state, "user", "")
        owner_dept = ((accounts.get(proj.get("owner") or "", {}) or {}).get("dept") or "").strip()
        share = _pa.shares(db, proj, owner_dept)
        if share.get("implicit") and me and proj.get("owner") != me:
            # 담당자가 공유 범위를 정하지 않은 프로젝트 — 예전 동료 규칙 그대로(관리자·나보다 넓은 범위의 담당자 것은 열지 않는다, 10-16 보안 검토)
            return "view" if proj.get("owner") in _dept_peers(request) else ""
        return _pa.access(proj, user=me, role=getattr(request.state, "role", ""), dept=getattr(request.state, "dept", "") or "",
                          also=tuple(_extra_depts(me)) if me else (), share=share)

    def _project_writable(user: str, proj: dict | None) -> bool:
        """대화 주인이 이 프로젝트에 쓸 수 있나 — 화면의 원칙 추가(project_routes._require_write)와 같은 확인을 화면 요청 없이(12-07 작성 원칙 도구)."""
        from types import SimpleNamespace

        from zzaimy.app import project_access as _pa
        if not proj or proj.get("archived"):
            return False
        role_, dept_ = _acct_role_dept(user)
        req_ = SimpleNamespace(state=SimpleNamespace(user=user, role=role_, dept=dept_ or "", view_as=_view_as(user) or None))
        return _pa.can_write(_project_access(req_, proj))

    def _shared_project_ids(request: Request) -> list[int]:
        """나에게 공유된 진행 중 프로젝트(내 것 제외) — 사이드바 「공유받은 프로젝트」·프로젝트 찾기."""
        me = "" if getattr(request.state, "view_as", None) else getattr(request.state, "user", "")
        role_ = getattr(request.state, "role", "")
        if role_ not in _ap.STAFF_ROLES and not (role_ == "dev" and me):
            return []
        with db._conn() as conn:
            rows = [dict(r) for r in conn.execute("SELECT * FROM projects WHERE archived = 0 AND owner <> ? ORDER BY id DESC",
                                                  (me,)).fetchall()]
        if role_ == "dev":
            # 관리자는 모든 프로젝트를 열 수 있어 목록이 없었다 — 이름으로 콕 집어 나눈 프로젝트만 보인다(11-12: 시험 계정이 zzdev 에 나눈 특성화 재현)
            from zzaimy.app import project_access as _pa_share
            return [int(p["id"]) for p in rows
                    if any(i.get("to") == f"user:{me}" for i in (_pa_share.shares(db, p).get("items") or []))]
        return [int(p["id"]) for p in rows if _project_access(request, p)]

    def _covers(viewer: str, other: str) -> bool:
        """viewer 의 검색 범위가 other 의 범위를 다 덮는가 — 구글 드라이브 작업 문서 권한(_share_plan)에만 쓴다: 그 문서에는 other 가 볼 수
        있는 자료가 근거 기록 없이 섞일 수 있어(10-16·10-21 보안 검토). 대화 읽기는 10-27 부터 이 관문 대신 근거를 읽는 사람 범위로 거른다
        (_can_read_chat·chat_routes.chat_read). 관리자(전부)의 것은 관리자만."""
        a, b = accounts.get(viewer) or {}, accounts.get(other) or {}
        if not viewer or not other:
            return False
        if b.get("role", "staff") == "dev":
            return a.get("role", "staff") == "dev"
        if a.get("role", "staff") == "dev":
            return True
        return _scope_depts(other) <= _scope_depts(viewer)

    def _peer_of(viewer: str, other: str) -> bool:
        """other 가 viewer 의 같은 부서 동료인가(대화 읽기·작업 문서 공유 같은 기준) — 둘 다 교직원 계열, 같은 부서, 첫 비밀번호를
        바꾼(쓰기 시작한) 계정, other 의 겸직 부서를 viewer 도 볼 수 있을 때."""
        a, b = accounts.get(viewer) or {}, accounts.get(other) or {}
        dept = (a.get("dept") or "").strip()
        if not viewer or not other or viewer == other or not dept or (b.get("dept") or "").strip() != dept:
            return False
        if a.get("role", "staff") not in _ap.STAFF_ROLES or b.get("role", "staff") not in _ap.STAFF_ROLES:
            return False
        if a.get("must_change") or b.get("must_change"):
            return False
        return set(_extra_depts(other)) <= {dept, *_extra_depts(viewer)}

    def _chat_used_docs(session_id: int) -> set[int]:
        """대화가 근거로 쓴 문서와 첨부 — 남이 그 대화(와 작업 문서)를 봐도 되는지 가릴 때."""
        used = set(chat_topics.doc_ids(int(session_id)))
        # 작업본·열람본(구글로 옮긴 라이브러리 문서의 복제본)의 원본도 — 그 내용이 대화의 작업 문서에 그대로 있다
        used |= {int(f["doc_id"]) for f in db.list_files(kind="google", session_id=int(session_id), limit=200) if f.get("doc_id")}
        for m in db.list_chats(int(session_id)):
            used |= {int(x) for x in re.findall(r"\[첨부#(\d+)\]", m.get("content") or "")}
        return used

    def _chat_open_to(session: dict, viewer_: dict) -> bool:
        """비공개가 아닌 프로젝트 대화이고, 근거·첨부 문서를 모두 이 사람(viewer_)이 볼 수 있는가."""
        if not session.get("project_id") or (session.get("channel") or "chat") != "chat" or session.get("is_private"):
            return False
        for did in _chat_used_docs(int(session["id"])):
            d = db.get_document(int(did))
            if d is not None and not _visible(d, **viewer_):
                return False
        return True

    def _share_plan(project: dict) -> tuple[dict[str, set[str]], int]:
        """작업 문서별로 보기 권한을 줄 동료 메일 — 대화 읽기와 같은 규칙(비공개·업무 상담·못 보는 근거를 쓴 대화의 문서는 주지 않는다).
        돌려주는 것 ({구글 파일 id: {메일}}, 구글을 잇지 않아 못 받는 동료 수)."""
        from zzaimy.app import project_access as _pa
        owner = project.get("owner") or ""
        owner_dept = ((accounts.get(owner, {}) or {}).get("dept") or "").strip()
        # 받는 사람 = 프로젝트 공유 범위(나만·부서·지정 사용자) — 보기는 보기 권한, 함께 작업은 편집 권한
        share = _pa.shares(db, project, owner_dept)
        if share.get("implicit"):                       # 정하지 않은 기본값 — 예전 동료 규칙(보는 범위가 담당자보다 좁지 않은 같은 부서 교직원)
            levels = {u: "view" for u in accounts if _peer_of(u, owner)}
        else:                                           # 구글 작업 문서는 담당자 범위를 다 덮는 사람만 받는다(근거 기록 없이 범위 밖 내용이 섞일 수 있어)
            levels = {u: lv for u, lv in _pa.recipients(share, accounts, owner).items() if _covers(u, owner)}
        peers = [u for u in levels if u in accounts]
        emails = {u: (db.get_setting(f"google_account:{u}", "") or "").strip() for u in peers}
        missing = sum(1 for e in emails.values() if not e)
        viewers = {u: _ap.viewer((accounts.get(u) or {}).get("role", "staff"), (accounts.get(u) or {}).get("dept") or None, u,
                                 Path(db_path).parent) for u, e in emails.items() if e}
        want: dict[str, dict[str, str]] = {}             # {파일: {메일: reader|writer}}
        if not viewers:
            return want, missing
        with db._conn() as conn:
            sessions = [dict(r) for r in conn.execute("SELECT * FROM chat_sessions WHERE project_id = ? AND owner = ?",
                                                      (int(project["id"]), owner)).fetchall()]
        for cs in sessions:
            files = set()
            try:
                link = _aj.loads(db.get_setting(f"chat_google_doc:{cs['id']}", "") or "{}")
            except ValueError:
                link = {}
            if link.get("doc"):
                files.add(str(link["doc"]))
            for f in db.list_files(kind="google", session_id=int(cs["id"]), limit=50):
                m = re.search(r"/d/([A-Za-z0-9_-]{10,})", f.get("url") or "")
                if m:
                    files.add(m.group(1))
            if not files:
                continue
            for u, v in viewers.items():
                if _chat_open_to(cs, v):
                    for fid in files:
                        want.setdefault(fid, {})[emails[u]] = "writer" if levels.get(u) == "edit" else "reader"
        return want, missing

    def _share_sync(project: dict | None, wait: bool = False) -> None:
        """프로젝트 작업 문서의 부서 보기 공유를 맞춘다. 거두는 일(끄기·비공개)은 기다리고(wait), 주는 일은 뒤에서."""
        if not project:
            return
        from zzaimy.ingest import drive_share, gdrive_files as _gf
        owner = project.get("owner") or ""
        dept = ((accounts.get(owner, {}) or {}).get("dept") or "").strip() or None

        def plan():                                     # 잠금 안에서 그때의 상태로 — 계획과 맞추기 사이에 비공개로 바뀐 것이 끼지 않게
            fresh = db.get_project(int(project["id"])) or project
            return ({}, 0) if fresh.get("archived") else _share_plan(fresh)

        def work():
            drive_share.sync(db, int(project["id"]), _gf.doc_account_for(db, owner, dept), plan)
        if wait:
            work()
        else:
            import threading as _th
            _th.Thread(target=work, name="drive-share", daemon=True).start()

    def _may_edit_doc(request: Request, doc: dict | None) -> bool:
        """문서를 바꿀 수 있는가 — 관리자, 올린 사람, 또는 그 문서 부서에 속한(추가로 받은 부서 포함) 교직원(access_policy.can_edit).
        「테스트 보기」 중에는 고른 계정처럼(개발자가 올린 문서도 남의 문서)."""
        return _ap.can_edit(doc, **_req_viewer(request)) if doc else False

    if password is not None:
        from zzaimy.app import webhwp_demo as _webhwp_demo
        basic = HTTPBasic(auto_error=False)

        def check_auth(
            request: Request,
            cred: HTTPBasicCredentials | None = Depends(basic),
        ) -> None:
            # 브라우저는 로그인 페이지의 세션 쿠키로, 스크립트·API는 Basic으로
            request.state.role = ""
            request.state.user = "zzaimy"
            if request.url.path == "/login" or request.url.path.startswith("/static"):
                return
            if request.url.path.startswith("/api/claude-bridge/") or request.url.path == "/mcp":
                return                      # 내 Claude 연결 프로그램·MCP — 세션 대신 계정 열쇠(Bearer)를 그 경로가 직접 확인한다(app/claude_bridge·mcp_server)
            user = _session_user(request.cookies.get("zz_session", ""))
            if user is None and cred is not None:
                if _verify_pw(cred.username, cred.password):
                    user = cred.username
                else:
                    raise HTTPException(401, headers={"WWW-Authenticate": "Basic"})
            if user is None:
                # 인증 정보가 아예 없는 브라우저 요청 — 로그인 페이지로
                raise HTTPException(401, detail="login-required")
            acct_ = accounts.get(user)                    # 한 번만 집는다 — 그 사이 계정 표가 바뀌어도 이 요청은 한 값으로(11-10)
            if acct_ is None or not acct_.get("active", True):
                raise HTTPException(401, detail="login-required")   # 지워졌거나 막힌 계정 — 기본 역할로 넘어가지 않는다(fail-closed)
            request.state.real_role = _ap.role_class(acct_.get("role", "staff"))   # 예전 교수·부서장 → 교직원
            request.state.role = request.state.real_role
            request.state.dept = acct_.get("dept", "")     # 검색·대화 범위(부서). 비면 전체
            request.state.user = user
            # 개발자 「테스트 보기」 — 고른 역할·부서로 이 요청을 판정한다. 끄고 켜는 경로(/view-as)만은 원래 권한으로
            va = _view_as(user)
            request.state.view_as = va
            if va and not request.url.path.startswith("/view-as"):
                request.state.role, request.state.dept = va["role"], va["dept"]
            # 공동 편집 시연(ADR-0071) — 관리자 세션에서 칸 표시를 단 기안기 편집 요청만 시연 계정으로(권한은 좁히기만)
            _webhwp_demo.apply(request, accounts)
            # 무작위 첫 비밀번호 계정은 바꾸기 전까지 설정 화면(비밀번호 바꾸기)과 로그아웃만
            if accounts.get(user, {}).get("must_change") and request.url.path not in ("/settings", "/account/password", "/logout"):
                raise HTTPException(401, detail="password-change-required")
            # 구글 허용 콜백은 로그인한 누구나 — 사용자마다 자기 학교 계정을 잇는다(user_admin, 콘솔에 등록된 주소 그대로)
            if request.url.path.startswith("/dev") and request.state.role != "dev" and request.url.path != "/dev/gdrive/callback":
                raise HTTPException(403, "관리자 계정만 여는 화면입니다")
            # 학생은 허용한 경로만 — 대화와 학생 공개 규정 읽기(ADR-0052). 허용 목록이라 앞으로 생기는 화면도 저절로 막힌다
            if request.state.role == "student" and not _student_allowed(request.method, request.url.path):
                raise HTTPException(403, "학생 계정은 학사 질문 대화만 씁니다")
            # 열람 등급은 검색만이 아니라 문서 경로 전부(화면·원본·쪽 그림·복원·내보내기·삭제)에 강제한다(브리프 절대 규칙 4).
            # 라우트마다 검사를 넣지 않고 여기서 한 번에 — 앞으로 생기는 /doc/{id}/… 경로도 저절로 막힌다.
            m = _DOC_PATH.match(request.url.path)
            if m:
                doc = db.get_document(int(m.group(1)))
                if doc is not None and not _visible(doc, **_req_viewer(request)):
                    raise HTTPException(404, "문서를 찾을 수 없습니다")
                # 문서를 바꾸는 일(지우기·판정·초안·다시 읽기·갈래·접수번호·검토 의견…)은 올린 사람과 관리자만 — 볼 수 있다고
                # 바꿀 수 있는 것은 아니다. 볼 수 있는 사람 누구나 하는 일은 품질 신고뿐. 여기서 한 번에 막아 앞으로 생기는 경로도 따른다
                if (doc is not None and request.method == "POST" and request.url.path.startswith("/doc/")
                        and not _DOC_ANYONE_POST.match(request.url.path)
                        and not _may_edit_doc(request, doc)):
                    raise HTTPException(403, "문서를 올린 담당자, 그 부서 교직원, 관리자만 바꿀 수 있습니다")
            # 프로젝트를 바꾸는 일(보관·지침·메모·기준 문서·참고 연결·이름·지우기 …)도 그 프로젝트 담당자와 관리자만.
            # 「불러오기」 는 보관된 과거 사업 묶음(관리자 계정 소유)을 가져오는 길이라 그것만 볼 수 있는 사람 누구나
            # 보기도 같은 규칙(프로젝트 찾기 project_refs.browse 와 같게) — 다른 부서의 진행 중 프로젝트는 보이지 않고, 같은 부서
            # 동료의 것은 읽기 전용, 보관된 사업 묶음은 볼 수 있는 문서가 하나라도 있을 때만 읽기로 연다
            pm = _PROJECT_PATH.match(request.url.path)
            if pm and request.state.role != "dev":
                proj = db.get_project(int(pm.group(1)))
                me = "" if getattr(request.state, "view_as", None) else request.state.user
                if proj is not None and (not me or proj.get("owner") != me):
                    from zzaimy.app import project_refs as _pr
                    shared = bool(proj.get("archived")) and bool(
                        _pr._visible_counts(db, [int(proj["id"])], _req_viewer(request)).get(int(proj["id"])))
                    if request.method == "POST" and re.fullmatch(r"/project/\d+/(bundle|documents/import|notes(/[^/]+)*|criteria/(link|unlink))",
                                                                 request.url.path):
                        shared = _project_access(request, proj) == "edit"   # 「함께 작업」 은 문서 추가·원칙·기준 연결까지(「읽기만」 은 막힘)
                    elif request.method == "POST":
                        shared = shared and proj.get("owner") == "zzdev" and request.url.path.endswith("/unarchive")
                    elif _project_access(request, proj):
                        shared = True                     # 공유받은 프로젝트(project_access) — 화면은 읽기, 프로젝트를 바꾸는 POST 는 위에서 막힌다
                    elif re.fullmatch(r"/project/\d+/activity", request.url.path):
                        shared = True                     # 진행 현황은 등급으로 따로 판단(project_activity.may_view — 총괄은 공유 대상이 아니어도 부서 프로젝트)
                    if not shared:
                        raise HTTPException(404, "프로젝트를 찾을 수 없습니다")

        dependencies = [Depends(check_auth)]
    else:
        # 인증 없는 로컬 개발 모드 — 개발자 뷰까지 전부 연다
        def open_auth(request: Request) -> None:
            request.state.role = "dev"
            request.state.real_role = "dev"
            request.state.view_as = None
            request.state.dept = ""
            request.state.user = "zzaimy"

        dependencies = [Depends(open_auth)]

    app = FastAPI(title="AURA", dependencies=dependencies)
    from zzaimy.app.gzip_text import GzipText
    app.add_middleware(GzipText)                   # 화면 글 압축 — 가장 안쪽(다른 미들웨어보다 먼저 넣어야 한 덩어리 응답을 본다)
    app.state.project_access = _project_access     # 프로젝트 권한(보기·함께 작업) — 대화 라우터가 프로젝트 안 새 대화를 열 때
    app.state.project_writable = _project_writable  # 화면 요청 없이 계정이 프로젝트에 쓸 수 있나 — 에이전트의 작성 원칙 저장(12-07)
    app.state.shared_project_ids = _shared_project_ids
    app.state.dept_peers = _dept_peers           # 같은 부서 동료 — 프로젝트 찾기(project_search)가 읽기 전용으로 함께 보인다

    _slow_log = Path(db_path).parent / "slow_requests.jsonl"

    @app.middleware("http")
    async def _note_slow(request: Request, call_next):
        """느린 요청 기록 — 1.5초 넘게 걸린 화면·요청을 경로(질의 문자열 없이)·걸린 시간만 남긴다. 「느리다」 는 말이 오면 여기부터 본다."""
        import time as _t
        t0 = _t.monotonic()
        from zzaimy.app import webhwp as _wh_req
        if password is not None:
            try:
                _sync_accounts_from_disk()                # 앱 밖에서 고친 계정 파일 — 재시작 없이 반영
            except Exception:
                pass
        with _wh_req.request_scope():                     # 요청 안의 한글 파일 meta 읽기를 한 번에(webhwp.request_scope)
            resp = await call_next(request)
        ms = int((_t.monotonic() - t0) * 1000)
        if ms >= 1500 and not request.url.path.startswith("/static/") and "text/event-stream" not in (resp.headers.get("content-type") or ""):
            try:
                with _slow_log.open("a", encoding="utf-8") as f:
                    f.write(json.dumps({"at": _t.strftime("%Y-%m-%dT%H:%M:%S"), "method": request.method,
                                        "path": request.url.path, "status": resp.status_code, "ms": ms}, ensure_ascii=False) + "\n")
            except OSError:
                pass
        return resp

    from fastapi import status as _status
    from fastapi.responses import JSONResponse

    from starlette.exceptions import HTTPException as _StarletteHTTPException

    # 오류 화면 — 권한으로 막힌 화면(403)과 남의 비공개 문서·프로젝트·대화(404, 있는지조차 숨긴다)는 같은 꼴:
    # 머리 「볼 수 없는 화면입니다」 + 까닭 한 줄, 탭 제목은 짧게. 화면·역할 단위로 막는 것은 403, 개별 문서·프로젝트·대화처럼
    # 남의 것이 있는지 드러나면 안 되는 것은 404 로 둔다(없는 것과 볼 수 없는 것을 같은 말로).
    _DENIED = "볼 수 없는 화면입니다"
    _ERROR_PAGES = {404: (_DENIED, "없는 주소이거나 볼 수 있는 범위 밖입니다. 처음 화면이나 사이드바에서 다시 찾아 주세요."),
                    403: (_DENIED, "계정의 열람 범위 밖입니다. 필요하면 관리자에게 권한을 요청해 주세요."),
                    405: ("이 방법으로는 열 수 없는 주소입니다", "버튼이나 메뉴로 다시 들어와 주세요.")}
    _NOT_FOUND_OF = re.compile(r"^(.{1,20}?)[을를] 찾을 수 없습니다\.?$")
    # 개별 항목 주소 — 없는 것과 남의 비공개 것이 같은 글로 보이게 주소 갈래로 이름을 정한다(상세 글이 없을 때도)
    _ITEM_OF_PATH = ((re.compile(r"^/(?:doc|api/doc)/\d+"), "문서"), (re.compile(r"^/projects?/\d+"), "프로젝트"),
                     (re.compile(r"^/chat/\d+"), "대화"))

    def _error_page_text(code: int, detail: str, path: str = "") -> tuple[str, str]:
        """오류 화면의 (머리, 까닭 한 줄). 화면에 「디렉터리」 대신 「폴더」."""
        detail = (detail or "").replace("디렉터리", "폴더").strip()
        heading, message = _ERROR_PAGES[code]
        if code == 404:
            item = next((name for rx, name in _ITEM_OF_PATH if rx.match(path)), "")
            m = _NOT_FOUND_OF.match(detail)
            noun = item or (m.group(1) if m else "")
            if noun:
                return _DENIED, f"없거나 볼 수 있는 범위 밖의 {noun}입니다."
            return heading, (detail.rstrip(".") + "." if detail else message)
        if code == 403 and detail:
            return _DENIED, detail.rstrip(".") + "."
        return heading, message

    def _wants_page(request: Request) -> bool:
        """사람이 브라우저로 연 화면인가 — API·스크립트 요청(JSON)은 그대로 JSON 으로 둔다."""
        path = request.url.path
        return (request.method == "GET" and not path.startswith(("/api/", "/static/"))
                and "text/html" in request.headers.get("accept", ""))

    @app.exception_handler(_StarletteHTTPException)
    async def _auth_redirect(request: Request, exc: _StarletteHTTPException):
        # 세션 없는 브라우저 접근은 로그인 페이지로 보낸다
        if exc.status_code == 401 and exc.detail == "login-required":
            # 화면이 아닌 브라우저 요청(fetch·이벤트 스트림)에는 401 그대로 — 로그인이 끝난 기안기 화면의 주기 요청이 매번 로그인 화면으로
            # 넘겨져 10분에 1천 번 넘게 로그인 쪽을 그렸다(12-10). 화면(static/aura-session.js)은 401 을 받으면 주기 요청을 멈춘다
            if request.headers.get("sec-fetch-dest", "") == "empty":          # 브라우저의 fetch·XHR·EventSource(화면 열기는 document)
                return JSONResponse({"detail": "login-required"}, status_code=401)
            return RedirectResponse("/login", status_code=_status.HTTP_303_SEE_OTHER)
        if exc.status_code == 401 and exc.detail == "password-change-required":
            return RedirectResponse("/settings?err=첫 비밀번호를 바꿔 주세요", status_code=_status.HTTP_303_SEE_OTHER)
        if exc.status_code in _ERROR_PAGES and _wants_page(request):
            detail = exc.detail if isinstance(exc.detail, str) and exc.detail not in ("Not Found", "Forbidden", "Method Not Allowed") else ""
            heading, message = _error_page_text(exc.status_code, detail, request.url.path)
            short = heading.removesuffix("입니다").rstrip()      # 탭 제목은 짧게 — 「볼 수 없는 화면 · AURA」
            return templates.TemplateResponse(request, "_error.html", {"code": exc.status_code, "heading": heading, "title": short,
                                                                       "message": message}, status_code=exc.status_code)
        return JSONResponse(
            {"detail": exc.detail}, status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )
    class _FreshStatic(StaticFiles):
        """정적 파일 캐시 — 주소에 배포 판(?v=asset_v)이 붙은 요청은 1년 그대로 쓰게 하고(배포하면 주소가 바뀌어 새 파일을 받는다),
        판이 없는 요청만 매번 묻게 한다(no-cache). 매번 묻게만 하면 서버 재시작 중이거나 망이 잠깐 끊긴 순간 CSS 만 못 받아
        화면 꾸밈이 통째로 빠졌다(10-30)."""

        async def get_response(self, path, scope):
            resp = await super().get_response(path, scope)
            versioned = b"v=" in (scope.get("query_string") or b"")
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if versioned else "no-cache"
            return resp

    app.mount(
        "/static",
        _FreshStatic(directory=str(Path(__file__).parent / "static")),
        name="static",
    )
    db = Database(db_path)
    from zzaimy.app import institution as _inst_boot
    _inst_boot.remember(db)                  # 이 설치의 기관 이름 — 프롬프트·외부 전송 가림·규정 판정이 같은 값을 본다(코드에 학교 이름 없음)
    from zzaimy.app import privacy_policy
    from functools import partial
    def _scrub_internal(text, han: bool = True):
        """답글 저장 전 — 식별 정보 가리기 + 섞인 중국어 낱말 한국어로(han_fix, 12-15).
        han=False: 쓰는 중 표시용 — 모델을 부르지 않는다(괄호 한자 풀이 빼기만). 흘러나오는 조각마다 한자 고치기 모델을 불러
        답 쓰기가 멈췄다(12-19: 449토큰에 215초, 평소 14초). 저장하는 최종 답은 han=True 로 고친다."""
        from zzaimy.app import han_fix
        masked = privacy_policy.scrub_internal(db, text)
        return han_fix.fix(masked) if han else han_fix.drop_gloss(masked)
    if hasattr(processor, "configure_privacy"):
        processor.configure_privacy(db)
    from zzaimy.app.chat_revisions import ChatRevisions, install_routes as install_chat_revisions

    chat_revisions = ChatRevisions(Path(db_path))
    from zzaimy.app.chat_history import ChatHistory, install_routes as install_chat_history
    chat_history = ChatHistory(Path(db_path))

    def _view_key(owner: str) -> str:
        """테스트 보기 칸 — 고른 역할·부서·등급. 보기마다 대화 기록을 따로 두어 개발자 자기 대화가 학생 보기에 섞이지 않게."""
        va = _view_as(owner) if owner else None
        return f"{va['role']}:{va['dept']}:{va['grade']}" if va else ""
    chat_history.view_key_of = _view_key
    db.view_key_of = _view_key
    # 대화의 근거·주제 — 기록 목록이 '일반 대화' 대신 근거 문서의 사업·규정 이름을 보인다
    from zzaimy.app.chat_topics import ChatTopics

    chat_topics = ChatTopics(Path(db_path))
    chat_history.topics = chat_topics
    install_chat_history(app, chat_history)
    _chat_running: set[int] = set()
    _chat_progress: dict[int, dict] = {}
    from zzaimy.app import chat_queue as _chat_queue

    def _chat_partial(session_id: int, text: str) -> None:
        """쓰는 중인 답 — 진행 상태에 실어 화면이 보인다. 식별 정보 가림은 최종 답과 같게 먼저 한다.
        가림은 완성된 글의 꼴(번호·이름)을 보고 찾으므로, 아직 쓰는 중인 마지막 낱말(「010-12」처럼 덜 쓰인 번호)은
        가림을 비켜 갈 수 있다 — 마지막 빈칸·줄바꿈까지만 보이고, 그 뒤 낱말은 다음 낱말이 시작돼 완성된 뒤에 보인다."""
        _chat_queue.check_stop(session_id)                      # 즉시 보내기 — 흘려 쓰는 중에도 멈춘다(chat_queue.Stopped)
        progress = _chat_progress.get(session_id)
        if progress is not None:
            try:
                masked = _scrub_internal(text, han=False)
                cut = max(masked.rfind(" "), masked.rfind("\n"), masked.rfind("\t"))
                progress["partial"] = masked[:cut][-12000:] if cut > 0 else ""
            except Exception:                                   # 가림이 실패하면 쓰는 중인 답을 보이지 않는다(최종 답만)
                progress.pop("partial", None)

    def _chat_reasoning(session_id: int, text: str) -> None:
        """쓰는 중인 단계 추론 — 진행 상태에 실어 화면 「생각 과정」 칸이 보인다. 가림은 쓰는 중인 답과 같게."""
        _chat_queue.check_stop(session_id)
        progress = _chat_progress.get(session_id)
        if progress is not None:
            try:
                masked = _scrub_internal(text, han=False)
                cut = max(masked.rfind(" "), masked.rfind("\n"))
                progress["reasoning"] = masked[:cut][-4000:] if cut > 0 else ""
            except Exception:
                progress.pop("reasoning", None)

    def _chat_step(session_id: int, label: str):
        _chat_queue.check_stop(session_id)                      # 걸음 사이 — 멈춤 신호가 걸렸으면 여기서 물러난다
        progress = _chat_progress.get(session_id)
        if progress is not None:
            steps = progress["steps"]
            if steps and " · " in label and steps[-1].split(" · ")[0] == label.split(" · ")[0]:
                steps[-1] = label                               # 같은 단계의 진행(「생각하는 중 · 12초」)은 그 줄만 고친다 — 작업 내역이 초마다 늘지 않게
                return
            if not steps or steps[-1] != label:
                # 단계마다 시작 시각을 함께 — 화면이 단계별 걸린 초를 보인다(어디서 오래 머무는지)
                at = progress.get("at") or [progress.get("started_at", time.time())] * len(steps)
                progress["steps"] = (steps + [label])[-12:]
                progress["at"] = (at + [time.time()])[-12:]
    def _save_steps(session_id: int) -> None:
        """끝난 답에 그 답을 만든 진행 단계(이름·걸린 초)를 남긴다 — 답이 끝나도 「작업 내역」 을 펼쳐 본다(11-28).
        답을 쓰는 동안 보이던 단계가 답이 오면 사라져, 생각 과정을 남기지 않는 빠른 답에는 볼 것이 없었다."""
        try:
            progress = _chat_progress.get(session_id) or {}
            steps = [str(x) for x in progress.get("steps") or []]
            if not steps:
                return
            last = next((m for m in reversed(db.list_chats(session_id, limit=4)) if m.get("role") == "assistant"), None)
            if not last or db.get_setting(f"chat_steps:{int(last['id'])}", ""):
                return
            at = progress.get("at") or []
            end = time.time()
            rows = []
            for i, label in enumerate(steps):
                sec = None
                if len(at) == len(steps):
                    sec = round(max(0.0, (at[i + 1] if i + 1 < len(at) else end) - at[i]), 1)
                rows.append([label, sec])
            total = round(end - float(progress.get("started_at") or end), 1)
            db.set_setting(f"chat_steps:{int(last['id'])}", json.dumps({"steps": rows, "total": total}, ensure_ascii=False))
        except Exception:
            logging.getLogger("zzaimy.app.chat").exception("작업 내역 저장 실패 session=%s", session_id)

    def _steps_of(mid) -> dict:
        try:
            return json.loads(db.get_setting(f"chat_steps:{int(mid)}", "") or "{}") if mid else {}
        except Exception:
            return {}

    # 문서에 쓰는 도구 — 진행 상태에 「작성 카드」(지금 쓰는 절·이번 요청에서 쓴 절)를 싣는다
    _WRITE_ACTS = {"write_section", "rewrite_section", "edit_document", "create_document"}

    def _chat_act(session_id: int, name: str, args: dict, phase: str) -> None:
        if phase == "start":
            _chat_queue.check_stop(session_id)                  # 쓰기 도구를 시작하기 전에만 — 쓴 뒤(done)에 멈추면 끝맺음 정리를 건너뛴다
        progress = _chat_progress.get(session_id)
        if progress is None or name not in _WRITE_ACTS:
            return
        w = progress.setdefault("writing", {"done": []})
        section = _scrub_internal(str(args.get("section") or args.get("title") or ""), han=False)[:60]
        if phase == "start":
            w.update(act=name, section=section, state="writing", since=time.time())
        else:
            w["state"] = "idle"
            if phase == "done" and section and section not in w["done"]:
                w["done"] = (w["done"] + [section])[-12:]

    # 화면에서 고른 모델 서버 주소·모델을 프로세스 전체에 적용 (설정 > 환경변수)
    from zzaimy.generate import model_config as _mc

    _mc.set_override(db.get_setting("llm_base_url", ""), db.get_setting("llm_model", ""))
    _mc.configure_usage(Path(db_path).parent / "llm_usage.json")
    # LLM 연결 목록(내부 vLLM·외부 API) — data/platform/llm_connections.json (0600)
    from zzaimy.generate import llm_connections as _lc

    _lc.configure(Path(db_path).parent / "llm_connections.json")
    from zzaimy.app import gdrive_import as _gimport

    if not _lc.list_public() and db.get_setting("llm_base_url", ""):
        # 예전 '모델 서버 주소' 설정은 내부 vLLM 연결 하나로 옮긴다
        _old = _lc.add("내부 vLLM", "vllm", db.get_setting("llm_base_url", ""),
                       db.get_setting("llm_model", ""), "")
        _lc.activate(_old["id"])
    _paths.ensure_layout(Path(db_path).parent)     # 문서·지식·캐시 폴더 뼈대(ADR-0031)
    app.state.db = db  # 테스트·운영 점검에서 접근할 수 있게 노출
    from zzaimy.app import sysconf as _sysconf
    _sysconf.install(db)                           # 화면에서 정한 서버 설정(주소·키·경로)을 프로세스 환경에 — 개발 화면 「서버 설정」
    from zzaimy.app import house_profile as _hp
    _hp.configure(Path(db_path).parent)            # 기관 서식 프로필(data/platform/house_profile.json) — 양식이 정하지 않은 본문·표 글자 모양
    from zzaimy.app import table_styles as _tsty
    _tsty.configure(Path(db_path).parent)          # 표 갈래별 디자인(data/platform/table_styles.json, scripts/230) — 새 표의 머리줄·정렬·합계 행·열 폭
    # 프로젝트 검색(사이드바) — 계정 소유 프로젝트만, 제목·업무 영역으로(독립 라우터)
    from zzaimy.app.chat_documents import router as chat_documents_router
    from zzaimy.app.project_search import router as project_search_router

    app.include_router(project_search_router)
    # 대화에 구글 독스를 연결해 읽고(요청마다), 담당자가 확인한 삽입만 쓴다(독립 라우터)
    app.include_router(chat_documents_router)
    from zzaimy.app.notifications import router as notifications_router
    app.include_router(notifications_router)
    from zzaimy.app import claude_bridge as _claude_bridge
    from zzaimy.app.claude_bridge_routes import router as _claude_bridge_router
    _claude_bridge.install(db, lambda u: _ap.role_class((accounts.get(u) or {}).get("role", "")))   # 내 Claude·계정별 모델 — 학생은 고르지 않는다
    app.include_router(_claude_bridge_router)
    from zzaimy.app.work_knowledge_routes import router as _work_knowledge_router   # 작업 방법 지식(개발자만, 12-12)
    app.include_router(_work_knowledge_router)

    @app.get("/auth/dev-check", include_in_schema=False)
    def _dev_check(request: Request):
        """앞단 nginx 의 auth_request 가 묻는다 — 개발자 로그인이면 204, 아니면 403(로그인 없으면 앞의 인증이 401).
        TensorBoard(/tb/)처럼 자체 로그인이 없는 학습 도구를 개발자 계정 뒤에 둔다(12-10: 80 번에서 누구나 열렸다)."""
        from starlette.responses import Response as _Resp
        return _Resp(status_code=204 if getattr(request.state, "role", "") == "dev" else 403)
    if password is None and not db.get_setting("google_fallback_shared", ""):
        # 인증 없는 로컬 모드는 사용자가 한 사람뿐 — 연결된 계정 하나를 그대로 쓴다(운영은 각자 연결, gdrive_files.account_for)
        db.set_setting("google_fallback_shared", "1")
    elif password is not None and db.get_setting("google_fallback_shared", "") == "1":
        # 로그인 있는 운영에서는 끈다 — 로컬 모드로 한 번 띄운 DB 에 켜진 값이 남으면 연결 안 한 사람이 남의 계정(드라이브)으로
        # 문서를 만든다(10-21 사용자: 「공용 계정 사용」 표시로 발견). 부서 드라이브·공유는 각자 연결한 계정 기준이다
        db.set_setting("google_fallback_shared", "0")
        logging.getLogger("zzaimy.app").warning("google_fallback_shared 를 껐습니다 — 로그인 모드에서는 각자 연결한 학교 계정만 씁니다")
    # 사용자 관리·사용자별 구글 계정 연결(조직 관리 /team, /account/google) — 계정 표와 저장 함수를 라우터에 넘긴다
    from zzaimy.app.user_admin import router as user_admin_router
    app.state.accounts = accounts
    app.state.data_dir = Path(db_path).parent      # 부서 목록(user_admin.known_depts)이 RAG 공간 설정을 읽는 자리
    try:                                            # 작업 방법 지식 — 처음 한 번 시험 회차에서 확인된 방법을 확정으로(12-12)
        from zzaimy.app import work_knowledge as _wk_seed
        _wk_seed.seed(app.state.data_dir)
    except Exception:
        pass
    if password is not None:                       # 운영 — 배포 스크립트가 진행 중인 요청을 보고 재시작을 미룬다(busy_beacon)
        from zzaimy.app import busy_beacon
        busy_beacon.register(lambda: len(_chat_running))   # 도구만 쓰는 동안의 대화 요청도 진행 중으로
        busy_beacon.start(app.state.data_dir)
        from zzaimy.app import profile_sampler as _ps
        _ps.start_watch(app.state.data_dir)          # 서버 셸에서 느린 곳 재기(.profile_request)
    app.state.save_accounts = _save_accounts
    app.state.set_pw = _set_pw
    app.state.new_account = _new_account
    app.include_router(user_admin_router)
    # 웹 한글 기안기 — 부서 한글 문서함·기안기로 열기·기안기 서버 프록시(/webhwpctrl/)
    from zzaimy.app.webhwp_routes import router as webhwp_router
    app.include_router(webhwp_router)

    @app.get("/dev/profile", response_class=PlainTextResponse)
    def dev_profile(seconds: float = 10.0, only: str = ""):
        """느린 곳 찾기(관리자만, /dev 관문) — 그동안 다른 스레드가 어디서 시간을 쓰는지 표본으로 센다(profile_sampler)."""
        from zzaimy.app import profile_sampler
        return profile_sampler.sample(seconds, only=only)
    from zzaimy.app.webhwp_demo import router as webhwp_demo_router         # 공동 편집 시연(/dev/coedit-demo, ADR-0071)
    app.include_router(webhwp_demo_router)
    from zzaimy.app.hwp_drive_status import router as hwp_drive_status_router   # 문서함 구글 드라이브 연결 상태(늘 200)
    app.include_router(hwp_drive_status_router)
    from zzaimy.app.webhwp_export_routes import router as webhwp_export_router   # 기안기 내려받기 형식·다른 이름으로 저장·이름 바꾸기
    app.include_router(webhwp_export_router)
    from zzaimy.app.webhwp_live_routes import router as webhwp_live_router   # 열린 기안기 명령 줄·페이지 설정 값(webhwp_edit_ops)
    app.include_router(webhwp_live_router)
    from zzaimy.app.webhwp_coedit_routes import router as webhwp_coedit_router   # 칸 단위 공동 편집(임대·칸 글·알림 흐름, ADR-0070)
    app.include_router(webhwp_coedit_router)
    from zzaimy.app.finder_routes import router as finder_router            # 공용 디렉터리 창(부서 폴더·드라이브 고르기·전체 찾기)
    app.include_router(finder_router)
    # 사업 중심 그래프(온톨로지 v3, ADR-0048) — kg_nodes·kg_edges 를 사업 하나 기준으로 펼친다
    from zzaimy.app.kg_view import router as kg_view_router
    app.include_router(kg_view_router)
    from zzaimy.app.kg_explore import router as kg_explore_router   # 지식 그래프 탐색(Cytoscape.js) — 노드 하나씩 펼침
    app.include_router(kg_explore_router)
    from zzaimy.app.exports import router as exports_router   # 산출물 내려받기(/dev/export, 관리자만)
    app.include_router(exports_router)
    from zzaimy.app.collect import router as collect_router
    app.include_router(collect_router)
    from zzaimy.app.archive_view import router as archive_view_router   # DGX 학교 원본(원본 목록 장부)
    app.include_router(archive_view_router)
    from zzaimy.app.program_admin import router as program_admin_router; app.include_router(program_admin_router)   # 사업 관리(/programs/admin, ADR-0066)
    from zzaimy.app.dept_dictionary import router as dept_dict_router; app.include_router(dept_dict_router)   # 부서 사전 자동완성(/api/depts)
    from zzaimy.app.project_activity import router as project_activity_router   # 프로젝트 진행 현황(참여·요청·문맥 사용·작업 요약)
    app.include_router(project_activity_router)

    @app.on_event("startup")
    def _warm_regulation_nouns() -> None:
        """규정 조각 명사를 뒤에서 미리 — 서비스를 다시 띄운 뒤 첫 규정 검색이 형태소 분석(1분 가까이)을 기다리지 않게."""
        import threading

        def _run() -> None:
            try:
                from zzaimy.app import regulations as _regs
                _regs.warm_nouns(db)
            except Exception as e:                             # 실패해도 첫 검색이 그때 센다(지금과 같음)
                logging.getLogger("zzaimy.app").warning("규정 명사 미리 세기 실패: %s", type(e).__name__)
        if os.environ.get("ZZAIMY_WARM_NOUNS", "1") != "0":
            threading.Thread(target=_run, name="warm-nouns", daemon=True).start()

    @app.on_event("startup")
    def _recover_dangling_chats() -> None:
        """재시작으로 끊긴 대화 복구 — 마지막 말이 담당자 질문이면(답변 스레드가 죽었다) 안내를 붙여 대화가 잠기지 않게 한다.

        답 없이 남은 요청이 있으면 그 대화는 새 질문·재생성이 모두 막힌다(409)."""
        try:
            for sess in db.list_chat_sessions(limit=500):
                last = db.list_chats(int(sess["id"]), limit=1)
                if last and last[-1]["role"] == "user":
                    db.add_chat(int(sess["id"]), "assistant",
                                "서비스가 다시 시작되어 이 요청의 처리가 중단됐습니다. 같은 요청을 다시 보내 주세요.")
        except Exception:
            pass

    def _requeue_stalled_docs(min_age_min: int = 10) -> list[int]:
        """등록만 되고 처리가 끊긴 문서(받음·처리 중으로 멈춤)를 다시 처리한다 — 플랫폼에 파일이 있는 것만.

        재시작하면 처리 작업(BackgroundTasks)이 사라져 문서가 「받음」으로 남는다.
        DGX 원본(dgx://)은 결과 들이기(168)가 맡으므로 여기서 다루지 않는다."""
        import threading
        from datetime import datetime as _dt, timedelta as _td
        from datetime import timezone as _tz
        # 문서 시각(db._now)과 같은 꼴(지역 시간대 붙은 ISO)로 — 꼴이 다르면 글자 비교가 어긋난다
        cut = (_dt.now(_tz.utc).astimezone() - _td(minutes=min_age_min)).isoformat(timespec="seconds")
        try:
            from zzaimy.app.pipeline import REVIEW_PENDING
            with db._conn() as conn:                    # 재시작으로 끊긴 미룬 검토 — 「쓰는 중」으로 남지 않게 비운다(문서 화면에서 다시 만든다)
                conn.execute("UPDATE documents SET ai_review = '' WHERE ai_review = ?", (REVIEW_PENDING,))
        except Exception:
            pass
        with db._conn() as conn:
            rows = [dict(r) for r in conn.execute(
                "SELECT id, stored_path FROM documents WHERE status IN ('received', 'processing') AND created_at <= ?"
                " AND stored_path NOT LIKE 'dgx://%' ORDER BY id", (cut,)).fetchall()]
        from zzaimy.app.pipeline import ACTIVE_DOCS as _active
        # 지금 이 프로세스가 처리 중인 문서(큰 스캔 PDF 는 수십 분)는 건드리지 않는다 — 끊긴 것만 다시
        todo = [(int(r["id"]), Path(r["stored_path"])) for r in rows
                if int(r["id"]) not in _active and r["stored_path"] and Path(r["stored_path"]).is_file()]

        def run():
            for did, path in todo:
                try:
                    cur = db.get_document(did) or {}
                    if cur.get("status") not in ("received", "processing"):
                        continue                           # 그새 다른 흐름이 끝냈다
                    processor.process(db, did, path)
                except Exception as e:
                    logging.getLogger(__name__).warning("멈춘 문서 다시 처리 실패 doc=%s: %s", did, e)
        if todo:
            threading.Thread(target=run, name="requeue-stalled", daemon=True).start()
        return [d for d, _p in todo]

    @app.on_event("startup")
    def _recover_stalled_docs() -> None:
        """켤 때 — 이 프로세스는 아직 아무것도 처리하지 않으므로 「받음·처리 중」은 모두 끊긴 것이다(나이 제한 없이, 11-10:
        재시작 몇 분 전에 올린 문서가 다음 재시작까지 「처리 중」으로 갇혔다). 그 뒤로는 30분마다, 세 시간 넘게 멈춘 것만 다시(처리 중인 것은 빼고)."""
        import threading as _th_rq
        import time as _t_rq
        try:
            _requeue_stalled_docs(min_age_min=0)
        except Exception:
            pass

        def loop() -> None:
            while True:
                _t_rq.sleep(1800)
                try:
                    _requeue_stalled_docs(min_age_min=180)   # 대기열에서 차례를 기다리는 문서와 겹치지 않게 넉넉히
                except Exception:
                    logging.getLogger(__name__).warning("멈춘 문서 되살리기 실패", exc_info=True)
        if os.environ.get("ZZAIMY_REQUEUE_LOOP", "1") != "0":
            _th_rq.Thread(target=loop, name="requeue-loop", daemon=True).start()

    app.state.requeue_stalled_docs = _requeue_stalled_docs

    @app.on_event("startup")
    def _org_reconcile_loop() -> None:
        """부서 흔적 맞추기(org_routes.reconcile) — 켤 때와 10분마다. 설정 파일을 손으로 고치거나 지워도 계정·권한·공유·문서 부서가
        지금 있는 부서와 어긋난 채 남지 않게(10-27). 조직 저장값 공용 잠금(org_lock.LOCK) 안에서 돈다."""
        import threading as _th_org
        import time as _t_org
        if getattr(app.state, "data_dir", None) is None:
            return

        def run() -> None:
            from zzaimy.app import org_lock, org_routes
            while True:
                try:
                    with org_lock.LOCK:
                        got = org_routes.reconcile(app.state)
                    if got.get("orphans"):
                        logging.getLogger("zzaimy.app.org").info("부서 흔적 맞춤: %s", got)
                except Exception:
                    logging.getLogger("zzaimy.app.org").exception("부서 흔적 맞추기 실패")
                _t_org.sleep(600)
        _th_org.Thread(target=run, name="org-reconcile", daemon=True).start()

    @app.on_event("startup")
    def _warm_models() -> None:
        """임베딩·리랭커를 백그라운드로 예열 — 첫 질문의 수 초 지연 제거."""
        import os as _os
        import threading

        if _os.environ.get("ZZAIMY_NO_WARMUP"):
            return

        def warm() -> None:
            try:
                from zzaimy.app.embed_search import embed_search

                embed_search("예열", top_k=1)
            except Exception:
                pass
            try:
                from zzaimy.app.rerank import rerank_chunks

                rerank_chunks("예열", [
                    {"heading": "a", "content": "x"},
                    {"heading": "b", "content": "y"},
                ])
            except Exception:
                pass

        threading.Thread(target=warm, daemon=True).start()

    @app.on_event("startup")
    def _warm_pages() -> None:
        """재시작 뒤 첫 화면이 기다리던 준비를 뒤에서 미리 — 형태소 분석기(1초)·모델 상태(1.9초)·사업 목록(0.9초)·검색 색인(1초)·
        지표(1.4초). 배포마다 첫 사용자가 프로젝트 화면 8초·검색 3초를 기다렸다(10-28 측정). 실패해도 그 화면이 그때 준비한다."""
        import os as _os
        import threading

        if _os.environ.get("ZZAIMY_NO_WARMUP"):
            return

        def run() -> None:
            steps = (
                ("형태소", lambda: __import__("zzaimy.app.regulations", fromlist=["x"]).extract_nouns("사업 계획 예열")),
                ("모델 상태", lambda: __import__("zzaimy.generate.model_config", fromlist=["x"]).status()),
                ("사업 목록", lambda: __import__("zzaimy.app.kg_explore", fromlist=["x"]).programs(db)),
                ("검색 색인", lambda: __import__("zzaimy.app.grant_lex", fromlist=["x"]).rank(db, frozenset({"사업"}))),
                ("지표", lambda: __import__("zzaimy.app.metrics", fromlist=["x"]).live(db)),
                ("사업 화면", lambda: __import__("zzaimy.app.kg_view", fromlist=["x"])._skeleton(db)),   # 사업·연차 뼈대(재시작 뒤 첫 사업 화면 1.5~2.7초)
                ("문서함 양식", lambda: __import__("zzaimy.app.webhwp_routes", fromlist=["x"])._ensure_templates(db, app.state.data_dir)),   # 공통 양식 맞추기(첫 문서함 1.4초)
            )
            for name, fn in steps:
                try:
                    fn()
                except Exception as e:
                    logging.getLogger("zzaimy.app").info("화면 예열 건너뜀(%s): %s", name, type(e).__name__)

        threading.Thread(target=run, name="warm-pages", daemon=True).start()
    inbox_dir.mkdir(parents=True, exist_ok=True)
    templates = Jinja2Templates(directory=str(_TEMPLATES_DIR))
    # 운영에서는 화면 틀을 요청마다 파일 시각으로 다시 확인하지 않는다(배포는 재시작) — 쪽마다 수십 번 stat(12-15 표본 측정)
    # 화면 틀을 고치며 바로 보려면 ZZAIMY_TEMPLATE_RELOAD=1
    templates.env.auto_reload = os.environ.get("ZZAIMY_TEMPLATE_RELOAD", "") == "1"
    app.state.templates = templates
    templates.env.globals["status_labels"] = STATUS_LABELS
    templates.env.globals["steps_of"] = _steps_of                   # 끝난 답의 작업 내역(단계·걸린 초)
    templates.env.globals["cot_of"] = lambda mid: (db.get_setting(f"chat_cot:{int(mid)}", "") or "") if mid else ""   # 답 앞 단계 추론
    # 생각 과정 보이는 꼴(app/cot_view): 되풀이 묶기·도구 이름 우리말·요지 한 줄. 저장된 글은 그대로, 단계 이름표는 작업 내역과 같은 표
    templates.env.globals["cot_view"] = lambda cot: _cot_view.entries(cot, _TOOL_LABELS)
    from zzaimy.app import chat_preview as _cp_tpl                 # 답에 단 선택 카드·반영 미리 보기
    templates.env.globals["choice_of"] = lambda mid: _cp_tpl.card_of(db, int(mid)) if mid else {}
    templates.env.globals["done_of"] = lambda mid: _cp_tpl.done_of(db, int(mid)) if mid else []
    templates.env.globals["feedback_reasons"] = ("근거 문서가 틀림", "숫자·사실이 틀림", "질문과 다른 답", "너무 길거나 짧음", "느림", "기타")
    # 정적 파일 판 — 배포(재시작)마다 바뀌어 브라우저가 옛 CSS·JS 를 붙들지 않는다
    templates.env.globals["asset_v"] = _asset_version()
    # 한 요청에 올릴 수 있는 자료 크기(MB) — 웹 서버 한도(nginx client_max_body_size 512m)보다 조금 작게. 넘으면 화면이 나눠 보낸다
    templates.env.globals["upload_max_mb"] = int(os.environ.get("ZZAIMY_UPLOAD_MAX_MB", "480") or 480)
    templates.env.globals["doc_type_labels"] = DOC_TYPE_LABELS
    # 사람 이름 한 곳(app/people) — 장부 이름 → 내 설정 성명 → 아이디. 사이드바·사용자 메뉴·설정·사람 칩·잠금 안내가 같은 값을 쓴다
    from zzaimy.app import people as _people

    def _person_name(uid: str | None, fallback: str | None = None) -> str:
        if password is None:                       # 인증 없는 로컬 모드 — 계정 장부가 없어 내 설정 성명(없으면 예전 공통 값)
            got = _people.display_name(uid, None, db, fallback="") or (db.get_setting("name", "") or "").strip()
            return got or ((uid or "") if fallback is None else fallback)
        return _people.display_name(uid, accounts, db, fallback=fallback)
    app.state.person_name = _person_name
    templates.env.globals["person_name"] = _person_name
    from zzaimy.app.side_labels import split_names as _side_split
    templates.env.globals["side_split"] = _side_split           # 사이드바 이름 가운데 줄임(11-15)
    templates.env.globals["decision_labels"] = DECISION_LABELS
    templates.env.globals["sector_labels"] = SECTOR_LABELS
    from zzaimy.app.access_guard import ROLES as _ROLES
    templates.env.globals["role_labels"] = _ROLES
    # 문서 이름 — 'law03.pdf' 같은 파일 이름 대신 첫 쪽의 규정 이름·날짜
    from zzaimy.app.doc_title import display_name as _doc_name
    templates.env.globals["doc_name"] = _doc_name
    from zzaimy.app.doc_title import display_title as _doc_title, receipt_label as _receipt_label
    templates.env.globals["doc_title"] = _doc_title
    templates.env.globals["receipt_label"] = _receipt_label
    from zzaimy.app import read_failure as _rf
    templates.env.globals["read_fail"] = lambda d: _rf.info(db, d)   # 읽지 못한 문서의 사유·다시 하는 단추(목록·문서 화면·알림)
    templates.env.globals["linked_twin"] = lambda d: _rf.twin_of(db, d)   # 같은 내용 다시 올림 → 기존 문서 id(「기존 문서 연결」로 표시)
    templates.env.globals["quality_kind_labels"] = QUALITY_KIND_LABELS
    # 지표 이름·정의(metric_label·metric_tip)와 개발 화면 이름표(dev_page_name) — 화면마다 같은 이름을 쓰게
    from zzaimy.app import dev_nav as _dev_nav
    from zzaimy.app import metrics as _metrics
    _metrics.install(templates.env)
    _dev_nav.install(templates.env)
    from zzaimy.app import passwords as _passwords
    _passwords.install(templates.env)

    import re as _re

    from markupsafe import Markup, escape

    def md_lite(text: str) -> Markup:
        """이스케이프 후 **볼드**만 살리는 최소 마크다운."""
        escaped = str(escape(text))
        return Markup(_re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped))

    templates.env.filters["md_lite"] = md_lite

    def _drive_new(owner: str) -> list[dict]:
        """드라이브 「ZZAIMY 가져오기」 에서 새로 가져온 내 문서 가운데 아직 알림에서 확인하지 않은 것(새것이 앞)."""
        from zzaimy.app import gdrive_import as _gi
        try:
            seen_imp = set(_aj.loads(db.get_setting(f"gimport_seen:{owner}", "[]") or "[]"))
        except ValueError:
            seen_imp = set()
        out = []
        for r in (_gi.status(db, owner).get("recent") or [])[:_gi.RECENT_KEEP]:
            try:
                d = db.get_document(int(r.get("doc_id") or 0))
            except (TypeError, ValueError):
                d = None
            if d and d.get("owner") == owner and int(d["id"]) not in seen_imp:
                out.append(d)
        return out

    def ctx(request: Request, extra: dict) -> dict:
        from zzaimy.app.model_tracks import TRACKS, UPDATED, learning_now
        # 작업물(문서함·프로젝트·채팅)은 계정별 분리 — 기준·OCR 저장소는 공용
        owner = getattr(request.state, "user", "zzaimy")
        pending = db.pending_documents(limit=50, owner=owner)
        actionable = [d for d in pending if d["doc_type"] in ("recruit", "admission")]
        by_type: dict[str, int] = {}
        for d in pending:
            by_type[d["doc_type"]] = by_type.get(d["doc_type"], 0) + 1
        failed = db.failed_documents(owner=owner)
        from zzaimy.app.notifications import unread
        actionable = unread(db, owner, actionable)
        failed = unread(db, owner, failed)
        recent_reviewed = unread(db, owner, db.reviewed_documents(owner))
        drive_new = _drive_new(owner)
        if getattr(request.state, "view_as", None):
            # 테스트 보기 — 알림도 고른 계정이 볼 수 있는 문서만(개발자가 올린 문서라도 범위 밖이면 빼고)
            _v = _req_viewer(request)
            actionable, failed, recent_reviewed = ([d for d in xs if _visible(d, **_v)]
                                                   for xs in (actionable, failed, recent_reviewed))
        from zzaimy.generate import model_config as _mc2

        try:
            llm_status = _mc2.status()
        except Exception:
            llm_status = {"ok": False, "configured": False, "model": "", "models": [], "error": "확인 실패"}
        return {
            "model_tracks": TRACKS, "model_tracks_updated": UPDATED, "learning_now": learning_now(),
            "llm_status": llm_status,
            "chat_sessions": chat_history.sessions(owner, limit=12),
            "pending_docs": pending[:8],
            "notification_pending": actionable[:8],
            "recent_reviewed": recent_reviewed,
            "pending_count": len(pending),
            "pending_by_type": by_type,
            "failed_docs": failed,
            "drive_new": drive_new,
            "alert_count": len(actionable) + len(failed) + len(drive_new),
            "side_projects": db.list_all_projects(owner=owner),
            # 공유받은 프로젝트 — 내 것 아래 따로(project_access). 학생 화면에는 없고, 관리자는 이름으로 나눈 것만
            "side_shared": [p for p in (db.get_project(i) for i in _shared_project_ids(request)[:20]) if p]
                           if getattr(request.state, "role", "") in (*_ap.STAFF_ROLES, "dev") else [],
            "profile_name": _person_name(getattr(request.state, "user", None), fallback=""),   # 사람 이름 한 곳(app/people)
            "profile_dept": (accounts.get(getattr(request.state, "user", "") or "", {}) or {}).get("dept", ""),
            **extra,
        }

    app.state.ctx = ctx                              # 화면 틀 — 따로 둔 라우터(webhwp_routes 등)도 같은 틀로 그린다

    @app.get("/", response_class=HTMLResponse)
    def index(
        request: Request,
        type: str | None = None,
        q: str | None = None,
        project: int | None = None,
        flt: str | None = None,
        page: int = 1,
        use: str = "all",
        prog: str = "",
        year: str = "",
        folder: str = "",
        body: str = "",
        fmt: str = "",
        scope: str = "",
        since: str = "",
        sort: str = "new",
        pq: str = "",
    ):
        from zzaimy.app import library
        from zzaimy.app import library_folders as _lf

        if getattr(request.state, "role", "") == "student":
            return RedirectResponse("/chat", status_code=303)        # 학생 첫 화면은 대화(ADR-0052)
        if not any((type, q, project, flt, prog, folder, pq, request.query_params.get("page"), request.query_params.get("use"))):
            return RedirectResponse("/chat", status_code=303)
        business = type if type in INBOX_TYPES else None
        # 없는 업무 값은 조용히 전체로 떨어뜨리지 않고 알린다
        unknown_type = type if type and type != "all" and business is None else ""
        use = use if use in dict(library.USES) else "all"
        # 문서 목록은 SQL 에서 거르고 쪽으로 자른다(열람 권한 포함). 판본 묶음은 id·제목만 읽어 묶는다(library.grouped)
        kind = (request.query_params.get("kind") or "").strip()
        acc, acc_args = _doc_access_sql(request)
        biz_col = library.business_sql(INBOX_TYPES)
        cond, args = ["1 = 1" + acc], list(acc_args)
        if project:
            cond.append("d.project_id = ?")
            args.append(project)
        tab_where, tab_args = " WHERE " + " AND ".join(cond), list(args)
        if business:
            c_, a_ = library.business_filter_sql(business, INBOX_TYPES)
            cond.append(c_)
            args += a_
        if q:
            # 낱말마다 제목에 있어야 한다(띄어쓰기 무시) — 「핵심성과지표 총괄」 이 「핵심 성과지표 총괄표」 도 찾는다
            words = [w for w in q.split() if w][:6]
            title = " AND ".join("REPLACE(d.filename, ' ', '') LIKE ?" for _ in words)
            # 화면의 접수번호(「2026-43149」 — 기본 유형 코드를 뺀 꼴)로도 찾는다
            from zzaimy.app.doc_title import receipt_queries
            rq = receipt_queries(q)
            # 본문까지 — 사업 문서 어휘 색인(grant_lex)에서 낱말이 든 조각의 문서. 권한은 색인 조회에서 거른다(채팅 검색과 같은 범위)
            body_ids: list[int] = []
            if body == "1":
                try:
                    from zzaimy.app import access_guard as _ag, grant_lex as _gl
                    sp = _ag.search_scope(getattr(request.state, "dept", "") or None, request.state.role, "" if getattr(request.state, "view_as", None) else (request.state.user or ""),
                                          Path(db_path).parent, grade=_gr.request_grade(request))
                    if sp.get("grant"):
                        cids = _gl.rank(db, _gl.lex_terms(q), None, None if request.state.role == "dev" else (request.state.user or ""),
                                        limit=3000, depts=sp.get("grant_depts"))
                        if cids:
                            with db._conn() as _c:
                                for i in range(0, len(cids), 900):
                                    part = cids[i:i + 900]
                                    body_ids += [int(r[0]) for r in _c.execute(
                                        f"SELECT DISTINCT doc_id FROM doc_chunks WHERE id IN ({','.join('?' * len(part))})", part)]
                except Exception:
                    body_ids = []
                body_ids = sorted(set(body_ids))[:5000]
            cond.append(f"(({title}) OR COALESCE(d.receipt_no, '') LIKE ?" + "".join(" OR d.receipt_no = ?" for _ in rq)
                        + (f" OR d.id IN ({','.join('?' * len(body_ids))})" if body_ids else "") + ")")
            args += [f"%{w}%" for w in words] + [f"%{q}%"] + rq + body_ids
        # 더 거르기 — 파일 형식·검색 범위·등록 시기. 사업 목록 수도 같은 조건으로 센다
        FMTS = {"pdf": ("pdf",), "hwp": ("hwp", "hwpx"), "word": ("doc", "docx"), "excel": ("xls", "xlsx", "xlsm", "csv"),
                "ppt": ("ppt", "pptx"), "image": ("png", "jpg", "jpeg"), "text": ("txt", "md")}
        if fmt in FMTS:
            cond.append("(" + " OR ".join("LOWER(d.stored_path) LIKE ?" for _ in FMTS[fmt]) + ")")
            args += [f"%.{e}" for e in FMTS[fmt]]
        else:
            fmt = ""
        if scope:
            cond.append("COALESCE(d.dept, '공통') = ?")
            args.append(scope)
        SINCE = {"7d": 7, "30d": 30, "1y": 365}
        if since in SINCE:
            from datetime import datetime as _dt, timedelta as _td
            cond.append("d.created_at >= ?")
            args.append((_dt.now() - _td(days=SINCE[since])).strftime("%Y-%m-%d"))
        else:
            since = ""
        fc, fa = _lf.filter_sql(folder) if folder else ("", [])
        if fc:                                                                 # 고른 폴더 — 사업 목록도 그 폴더 안에서 센다
            cond.append(fc)
            args += fa
        else:
            folder = ""
        rail_cond, rail_args = list(cond), list(args)                         # 사업 목록은 사업 조건만 빼고 같은 조건으로 센다
        rep, members = _program_groups()
        if prog.startswith("prog:"):                                           # 그래프의 대표가 아닌 이름으로 와도 묶음 대표로
            prog = "prog:" + rep.get(prog[5:], prog[5:])
        rc, ra = library.rail_sql(prog, year, members) if prog else ("", [])
        if rc:                                                                 # 고른 사업 — 쓰임새 칩·종류 수도 그 안에서
            cond.append(rc)
            args += ra
        else:
            prog = ""
        base_where, base_args = " WHERE " + " AND ".join(cond), list(args)
        use_c, use_a = library.use_sql(use)
        if use_c:
            cond.append(use_c)
            args += use_a
            rail_cond.append(use_c)
            rail_args += use_a
        if kind == "_none":
            cond.append("COALESCE(d.kind, '') = ''")
            rail_cond.append("COALESCE(d.kind, '') = ''")
        elif kind:
            cond.append("d.kind = ?")
            args.append(kind)
            rail_cond.append("d.kind = ?")
            rail_args.append(kind)
        # 기준 칩의 관리자 거르기 — 기준 문서(규정)의 공개 대상(학생 공개·교직원만). 교직원 화면은 지금 그대로
        crit_admin = use == "criteria" and getattr(request.state, "role", "") == "dev"
        aud = (request.query_params.get("aud") or "").strip()
        aud_counts: dict[str, int] = {}
        if crit_admin:
            with db._conn() as conn:
                aud_counts = {str(x[0]): int(x[1]) for x in conn.execute(
                    "SELECT COALESCE(NULLIF(d.audience, ''), 'staff'), COUNT(*) FROM documents d WHERE "
                    + " AND ".join(cond) + " AND d.doc_type = 'regulation' GROUP BY 1", args).fetchall()}
        if crit_admin and aud in ("student", "staff"):
            cond.append("d.doc_type = 'regulation' AND COALESCE(NULLIF(d.audience, ''), 'staff') = ?")
            args.append(aud)
            rail_cond.append("d.doc_type = 'regulation' AND COALESCE(NULLIF(d.audience, ''), 'staff') = ?")
            rail_args.append(aud)
        else:
            aud = ""
        where = " WHERE " + " AND ".join(cond)
        rail_where = " WHERE " + " AND ".join(rail_cond)
        PER = 50
        with db._conn() as conn:
            r = conn.execute(
                "SELECT COUNT(*), SUM(CASE WHEN d.status IN ('received', 'processing') THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN d.status = 'reviewed' THEN 1 ELSE 0 END),"
                " SUM(CASE WHEN d.status = 'reviewed' AND d.decision = 'pending' THEN 1 ELSE 0 END)"
                f" FROM documents d{where}", args).fetchone()
            stats = {"total": int(r[0] or 0), "processing": int(r[1] or 0), "reviewed": int(r[2] or 0), "pending": int(r[3] or 0)}
            fcond = {"processing": " AND d.status IN ('received', 'processing')", "reviewed": " AND d.status = 'reviewed'",
                     "pending": " AND d.status = 'reviewed' AND d.decision = 'pending'"}
            flt = flt if flt in fcond else None
            fwhere = where + (fcond[flt] if flt else "")
            total_docs = stats[flt] if flt else stats["total"]
            groups = library.grouped(conn, fwhere, args, sort)
            pages = max(1, -(-len(groups) // PER))
            if page > pages or page < 1:
                # 범위 밖 쪽은 빈 목록 대신 가까운 끝 쪽으로
                qs = [(k, v) for k, v in request.query_params.multi_items() if k != "page"]
                qs.append(("page", str(min(max(page, 1), pages))))
                return RedirectResponse("/?" + urlencode(qs), status_code=303)
            shown = groups[(page - 1) * PER: page * PER]
            ids = [i for g in shown for i in g[:21]]
            rows: dict[int, dict] = {}
            if ids:
                rows = {int(x["id"]): dict(x) for x in conn.execute(
                    "SELECT d.id, d.receipt_no, d.filename, d.kind, d.doc_type, d.sector, d.status, d.decision, d.created_at,"
                    f" d.project_id, p.name AS project_name, {biz_col} AS business, d.stored_path, d.audience"
                    " FROM documents d LEFT JOIN projects p ON p.id = d.project_id"
                    f" WHERE d.id IN ({','.join('?' * len(ids))}){acc}", [*ids, *acc_args]).fetchall()}   # 열람 조건을 다시 건다
            rail = library.rail(conn, rail_where, rail_args, rep)
        # 사업 목록의 대·중·소 분류(외부 확인 장부 = 학교 재정지원사업 현황 기준) — 그래프 탐색 왼쪽 목록과 같은 나무
        from zzaimy.app import program_tree
        from zzaimy.app.program_names import load_ledger
        ledger = load_ledger()
        rail_tree = program_tree.build([g for g in rail if g["key"].startswith("prog:")], ledger)
        shown_label = {it["key"]: it["label"] for t in rail_tree for gg in t["groups"] for it in gg["progs"]}
        for g in rail:
            g["label"] = shown_label.get(g["key"], g["label"])
        from zzaimy.app.doc_routing import KINDS as _KINDS_LIB
        # 사업 찾기·사업 머리 — 장부 항목의 별칭·분류·기간·부서(장부에 적힌 것만). 항목 찾기는 사업 수만큼(문서 수와 무관)
        lg = program_tree.Ledger(ledger)
        tree_items = []
        for t in rail_tree:
            for gg in t["groups"]:
                for it in gg["progs"]:
                    it["l1"], it["l2"] = t["label"], gg["label"]
                    it["entry"] = lg.find(it.get("raw_label") or it.get("label") or "") if it.get("in_ledger") else None
                    it["aliases"] = library.program_facts(it["entry"], lg.categories).get("aliases", [])
                    it["span"] = library.year_span(it.get("years") or [])
                    tree_items.append(it)
        pq = (pq or "").strip()[:60]
        prog_hits = library.find_programs(tree_items, pq) if pq else []
        if pq and len(prog_hits) == 1 and not prog:                       # 하나로 좁혀지면 바로 그 사업 한눈에 보기로
            return RedirectResponse("/?" + urlencode([("type", business or "all"), ("prog", prog_hits[0]["key"])]), status_code=303)
        overview = None
        pick_item = next((it for it in tree_items if it["key"] == prog), None)
        if prog.startswith("prog:"):
            oc, oa = library.rail_sql(prog, "", members)                   # 표는 연도·거르기와 무관하게 사업 전체(열람 조건만)
            with db._conn() as conn:
                mx = library.matrix(conn, " WHERE 1 = 1" + acc + " AND " + oc, [*acc_args, *oa], _KINDS_LIB)
                key_ids = sorted({i for v in mx["key_docs"].values() for i in v.values()})
                key_rows = {int(x["id"]): dict(x) for x in conn.execute(
                    "SELECT d.id, d.receipt_no, d.filename, d.kind, d.created_at FROM documents d"
                    f" WHERE d.id IN ({','.join('?' * len(key_ids))}){acc}", [*key_ids, *acc_args]).fetchall()} if key_ids else {}
            facts = library.program_facts(pick_item.get("entry") if pick_item else None, lg.categories)
            key_docs = []
            for y in mx["years"]:
                got = [(k, key_rows[i]) for k in library.KEY_KINDS if (i := mx["key_docs"].get(y["tail"], {}).get(k)) in key_rows]
                if got:
                    key_docs.append({"tail": y["tail"], "label": y["label"], "docs": got})
            overview = {"m": mx, "facts": facts, "key_docs": key_docs[:12],
                        "l1": (pick_item or {}).get("l1", ""), "l2": (pick_item or {}).get("l2", ""),
                        "raw_label": (pick_item or {}).get("raw_label", "")}
        # 첫 화면(아무것도 고르지 않음) — 사업 찾기 아래에 문서 많은 사업 몇 개를 바로가기로
        top_progs = sorted(tree_items, key=lambda it: -int(it.get("n") or 0))[:8] if not (prog or q or folder or pq or kind or flt or fmt or since or scope) else []
        with db._conn() as conn:
            kinds = [(x[0] or "", int(x[1])) for x in conn.execute(
                f"SELECT d.kind, COUNT(*) FROM documents d{where} GROUP BY d.kind ORDER BY 2 DESC", args).fetchall()]
            case_sql, case_args = library.use_case_sql()
            ucount = {str(x[0]): int(x[1]) for x in conn.execute(
                f"SELECT {case_sql} AS u, COUNT(*) FROM documents d{base_where} GROUP BY 1", [*case_args, *base_args]).fetchall()}
            bcount = {str(x[0]): int(x[1]) for x in conn.execute(
                f"SELECT {biz_col} AS b, COUNT(*) FROM documents d{tab_where} GROUP BY 1", tab_args).fetchall()}
            # 규정 색인 문서(기준 꼬리표) 가운데 조각이 없는 것 — 처리는 끝났는데 규정 검색에 안 잡힌다
            reg_ids = [i for i, x in rows.items() if x.get("doc_type") == "regulation"]
            reg_chunks = {int(x[0]): int(x[1]) for x in conn.execute(
                f"SELECT doc_id, COUNT(*) FROM regulation_chunks WHERE doc_id IN ({','.join('?' * len(reg_ids))}) GROUP BY doc_id",
                reg_ids).fetchall()} if reg_ids else {}
        from zzaimy.app.doc_routing import KINDS as _KINDS_LIB
        docs = []
        for g in shown:
            head = rows.get(g[0])
            if not head:
                continue
            head["kind_label"] = _KINDS_LIB.get(head.get("kind") or "", "")
            head["in_index"] = head.get("doc_type") == "regulation"
            head["no_chunks"] = head["in_index"] and head.get("status") == "reviewed" and not reg_chunks.get(int(head["id"]))
            head["versions"] = [rows[i] for i in g[1:21] if i in rows]
            head["n_versions"] = len(g)
            docs.append(head)
        ucount["all"] = sum(ucount.values())
        projects = db.list_projects(business) if business else []
        return templates.TemplateResponse(
            request,
            "index.html",
            ctx(request, {
                "documents": docs, "active_tab": business or "all", "q": q or "", "use": use,
                "crit_admin": crit_admin, "aud": aud, "aud_counts": aud_counts,
                "uses": library.USES, "use_counts": ucount, "use_metrics": library.USE_METRICS,
                "business_counts": bcount, "business_tabs": library.show_business_tabs(bcount, INBOX_TYPES),
                "unknown_type": unknown_type,
                "projects": projects, "active_project": project,
                "stats": stats, "active_flt": flt,
                "page": page, "pages": pages, "page_numbers": library.page_numbers(page, pages),
                "per": PER, "total_docs": total_docs, "n_rows": len(groups),
                "kind": kind, "kind_counts": [(k, _KINDS_LIB.get(k, "분류 전") if k else "분류 전", n) for k, n in kinds],
                "folders": (_folders := _lf.folders(db, Path(db_path).parent, _req_viewer(request))), "folder": folder,
                "body": body == "1", "fmt": fmt, "scope": scope, "since": since, "sort": sort if sort in ("new", "old", "name") else "new",
                "folder_pick": next((f for f in _folders if f["key"] == folder), None),
                "scope_choices": _scope_choices(request), "inbox_types": INBOX_TYPES,
                "ministries": sorted({str(e.get("ministry") or "").split(",")[0].strip() for e in load_ledger().get("programs", [])} - {""}),
                "rail": rail, "rail_tree": rail_tree, "rail_fixed": [g for g in rail if not g["key"].startswith("prog:")],
                "prog": prog, "year": year, "pq": pq, "prog_hits": prog_hits, "overview": overview, "top_progs": top_progs,
                "kind_labels": _KINDS_LIB, "year_label_of": library.year_label,
                "rail_pick": next((g for g in rail if g["key"] == prog), None),
                "common_templates": [t for t in _common_templates() if business and t["sector"] == business],
            }),
        )

    def _common_templates() -> list[dict]:
        """구글 독스 공통 양식(scripts/180 이 만든 것) — 업무 탭의 「사본 만들기」 바로가기.

        공용 원본을 편집 모드로 열지 않는다 — 누르면 사본을 만든다(library.copy_url). 업무는 양식 사양의 sector,
        없으면 국고사업(양식이 국고사업 실문서 절 집계에서 나왔다). 이름에서 「 공통 양식(구글 독스)」는 뗀다."""
        try:
            from zzaimy.app.library import copy_url
            from zzaimy.ingest.gdocs_templates import SPECS

            sectors = {s["title"]: s.get("sector") or "grant" for s in SPECS.values()}
            pub = _aj.loads((Path(__file__).resolve().parents[3] / "data/generated/templates/gdocs/published.json").read_text(encoding="utf-8"))
            return [{"name": re.sub(r"\s*공통 양식\(구글 독스\)$", "", x["title"]), "url": copy_url(x.get("url") or ""),
                     "sector": sectors.get(x["title"], "grant")} for x in pub if copy_url(x.get("url") or "")]
        except Exception:
            return []

    _pg_cache: dict = {"at": 0.0, "v": ({}, {})}

    def _program_groups() -> tuple[dict, dict]:
        """그래프의 사업 이름 묶음 — (사업 id → 대표 id, 대표 id → 묶인 id 들). 10분 재사용, 그래프가 없으면 빈 묶음."""
        import time as _t
        from zzaimy.graph import kg_store as _ks
        _ver = _ks.version(db)
        if _t.time() - _pg_cache["at"] > 600 or _pg_cache.get("ver") != _ver:
            _pg_cache["ver"] = _ver
            try:
                from zzaimy.app.kg_explore import programs as _progs
                rows = [p for p in _progs(db, None) if p["type"] == "program"]
                rep = {i: p["id"] for p in rows for i in p["ids"]}
                members = {p["id"]: list(p["ids"]) for p in rows}
                # 그래프 목록에 서지 않은 사업 노드(문서가 거의 없거나 이름만 다른 것)도 장부 항목이 같으면 그 사업으로 —
                # 보관 묶음(projects.program)은 그런 노드를 가리킬 수 있다
                from zzaimy.app.program_names import load_ledger as _ll
                from zzaimy.app.program_tree import Ledger as _Lg
                lg = _Lg(_ll())
                owner = {}
                for p in sorted(rows, key=lambda p: -p["n_docs"]):
                    e = lg.find(p["label"])
                    if e is not None:
                        owner.setdefault(id(e), p["id"])
                with db._conn() as _c:
                    loose = [(r[0], r[1]) for r in _c.execute("SELECT id, label FROM kg_nodes WHERE type = 'program'").fetchall() if r[0] not in rep]
                    # 그래프 노드가 없는 보관 묶음 열쇠 — 묶음 이름(「2024년 ○○사업 (2차년도)」)에서 사업 이름으로
                    seen = {nid for nid, _ in loose}
                    for prog_key, pname in _c.execute(
                            "SELECT program, MAX(name) FROM projects WHERE program LIKE 'program:%' GROUP BY program").fetchall():
                        base = str(prog_key).split("|", 1)[0]
                        if base not in rep and base not in seen:
                            seen.add(base)
                            loose.append((base, __import__("zzaimy.app.library", fromlist=["_bundle_name"])._bundle_name(pname or "")))
                for nid, label in loose:
                    e = lg.find(label or "")
                    if e is not None and id(e) in owner:
                        rep[nid] = owner[id(e)]
                        members[owner[id(e)]].append(nid)
                _pg_cache.update(at=_t.time(), v=(rep, members))
            except Exception:
                _pg_cache.update(at=_t.time(), v=({}, {}))
        return _pg_cache["v"]

    _popt_cache: dict = {"at": 0.0, "v": []}

    def _program_options() -> list[dict]:
        """사업 고르기 목록 — 사업 목록 나무(program_tree)의 정식 이름, 대분류로 묶음(10분 재사용)."""
        import time as _t
        from zzaimy.graph import kg_store as _ks
        _ver = _ks.version(db)
        if _t.time() - _popt_cache["at"] > 600 or _popt_cache.get("ver") != _ver:
            _popt_cache["ver"] = _ver
            try:
                from zzaimy.app import program_tree as _pt
                from zzaimy.app.kg_explore import programs as _progs
                from zzaimy.app.program_names import load_ledger as _ll
                rows = [{"key": p["id"], "label": p["label"], "n": p["n_docs"]} for p in _progs(db, None) if p["type"] == "program"]
                tree = _pt.build(rows, _ll())
                _popt_cache.update(at=_t.time(), v=[{"label": t["label"], "items": [{"key": it["key"], "label": it["label"]}
                                                                                       for g in t["groups"] for it in g["progs"]]}
                                                     for t in tree if not t["unknown"]])
            except Exception:
                _popt_cache.update(at=_t.time(), v=[])
        return _popt_cache["v"]

    @app.on_event("startup")
    def _warm_graph_caches() -> None:
        """그래프가 다시 지어지면(kg_store.version 이 바뀌면) 그래프 캐시를 뒤에서 한 번 미리 채운다 — 재구축 뒤 첫 화면 요청들이
        저마다 노드 수십만을 다시 읽느라 1분 가까이 모든 화면이 3~4초씩 걸렸다(12-07 측정). 실패해도 화면이 그때 읽는다(지금과 같음)."""
        import threading
        import time as _t

        def _once() -> None:
            from zzaimy.app import answer_flow as _af
            from zzaimy.app import kg_explore as _ke
            from zzaimy.app import kg_view as _kv
            from zzaimy.graph import retrieve as _gr
            for fn in (lambda: _kv._skeleton(db), lambda: _ke.programs(db, None), lambda: _ke.schema(db),
                       lambda: _gr._programs(db), lambda: _af._edge_counts(db), _program_groups, _program_options):
                try:
                    fn()
                except Exception as e:
                    logging.getLogger("zzaimy.app").warning("그래프 캐시 미리 채우기 실패: %s", type(e).__name__)

        def _loop() -> None:
            from zzaimy.graph import kg_store as _ks
            seen = None
            while True:
                try:
                    v = _ks.version(db)
                    if v and v != seen:
                        seen = v
                        _once()
                except Exception:
                    pass
                _t.sleep(30)
        if os.environ.get("ZZAIMY_WARM_GRAPH", "1") != "0":
            threading.Thread(target=_loop, name="warm-graph", daemon=True).start()

    _units_cache: dict = {"at": 0.0, "v": []}

    def _business_units() -> list[str]:
        """프로젝트 만들기의 사업단 선택지 — 학교 원본 최상위 폴더(10분 재사용)."""
        import time as _t
        if _t.time() - _units_cache["at"] > 600:
            from zzaimy.app import archive as _archive
            _units_cache.update(at=_t.time(), v=_archive.business_units(db))
        return _units_cache["v"]

    templates.env.globals["project_unit_options"] = _business_units   # 사이드바의 프로젝트 추가 창(_project_modal.html)

    def _criteria_docs(request: Request | None = None) -> list[dict]:
        counts = db.regulation_chunk_counts()
        # 기준 문서 목록도 열람 규칙 그대로 — 부서 제한 규정은 그 부서(와 겸직·열어 받은 부서) 계정에만. 요청이 없으면 부르는 쪽이 거른다
        v = _req_viewer(request) if request is not None else None
        return [
            d | {"n_chunks": counts.get(d["id"], 0)}
            for d in db.list_documents("regulation", light=True)
            if d["status"] == "reviewed" and (v is None or _visible(d, **v))
        ]


    def _owned_chat(request, session_id):
        session = db.get_chat_session(session_id)
        if not session or session.get("owner") != request.state.user:
            raise HTTPException(404, "대화를 찾을 수 없습니다.")
        # 남의 프로젝트 안에서 연 내 대화 — 그 프로젝트를 「함께 작업」으로 받고 있을 때만 이어 쓴다. 공유가 풀리면 읽기만(10-21 보안 검토:
        # 공유를 거둬도 프로젝트 맥락으로 계속 묻지 못하게)
        if request.method == "POST" and session.get("project_id"):
            proj = db.get_project(int(session["project_id"]))
            if proj and proj.get("owner") != request.state.user and _project_access(request, proj) != "edit":
                raise HTTPException(403, "이 프로젝트의 함께 작업 공유가 풀려 이 대화를 이어 쓸 수 없습니다")
        return session

    def _can_read_chat(request, session: dict | None) -> bool:
        """남의 대화를 읽기 전용으로 볼 수 있는가 — 프로젝트 대화(업무 상담 제외)이고 비공개가 아니며, 그 프로젝트를 볼 수 있을 때
        (담당자·「함께 작업」·「읽기만」, 다른 부서 공유 포함). 관리자는 비공개가 아닌 것만. 쓰기(보내기·다시·지우기·문서 연결)는
        여전히 만든 사람만(_owned_chat). 질문과 답 글은 그대로 보이고, 답의 근거(출처 문서 링크·원문 조각·첨부)는 읽는 사람이 볼 수 있는
        것만 연다(_reader_doc_ok, chat_routes.chat_read) — 출처 문서 주소(/doc/{id})는 원래 열람 검사(access_policy)를 그대로 거친다."""
        if not session:
            return False
        me = "" if getattr(request.state, "view_as", None) else getattr(request.state, "user", "")
        if me and session.get("owner") == me:
            return True
        # 비공개는 만든 사람만 — 관리자도 읽지 않는다. 업무 상담(업무 도우미 패널)·프로젝트 밖 대화도 본인만
        if not session.get("project_id") or (session.get("channel") or "chat") != "chat" or session.get("is_private"):
            return False
        if getattr(request.state, "role", "") == "dev":
            return True
        proj = db.get_project(int(session["project_id"]))
        # 10-27 사용자 결정: 공유받은 사람은 담당자 범위를 다 덮지 않아도(다른 부서) 대화 글을 읽는다. 대신 근거 열람은 계속 막는다 —
        # 읽기 화면이 근거·첨부를 읽는 사람의 열람 범위로 거르고, 범위 밖은 「볼 수 없는 자료」 로 이름을 가린다(예전 _covers 관문을 대신함)
        return bool(proj) and bool(_project_access(request, proj))

    def _drive_doc_open(request, session: dict) -> bool:
        """남의 대화에 이은 구글 작업 문서를 프로젝트 화면 목록에 올려도 되는가 — 드라이브 권한(_share_plan)과 같은 규칙:
        쓴 사람 범위를 내가 다 덮고, 비공개가 아니며, 그 대화의 근거·첨부를 모두 내가 볼 수 있을 때. 구글 문서에는 근거 기록 없이
        범위 밖 내용이 섞일 수 있어 대화 읽기(근거만 거름)보다 좁다."""
        me = "" if getattr(request.state, "view_as", None) else getattr(request.state, "user", "")
        if me and session.get("owner") == me:
            return True
        if getattr(request.state, "role", "") == "dev" and me:
            return True
        return _covers(me, session.get("owner") or "") and _chat_open_to(session, _req_viewer(request))

    def _reader_doc_ok(request, doc_id) -> bool:
        """읽는 사람이 이 문서(근거·첨부)를 열 수 있는가 — 문서 화면(/doc/{id})과 같은 열람 규칙(access_policy.visible)."""
        try:
            d = db.get_document(int(doc_id))
        except (TypeError, ValueError):
            return False
        return d is not None and _visible(d, **_req_viewer(request))

    # 세션별 최근 검색 근거(연관 자료) — 채팅 사이드바에 노출한다.
    _chat_sources: dict[int, list] = {}
    # 업무 도우미 패널이 보낸 「지금 보는 화면」 경로 — 에이전트 상태에 넣는다(platform_guide.where_line)
    _chat_pages: dict[int, str] = {}

    def _record_run(session_id: int, message_id: int, kind: str, r=None, extra: dict | None = None) -> None:
        """답 실행 기록(answer_runs) — 어느 모델이, 얼마나 걸려, 어떤 근거·검색 단계로, 근거 확인 표시를 몇 개 붙여 썼나.
        베타 수집·모델 비교·느린 답 찾기에 쓴다. 기록이 실패해도 답은 남는다."""
        try:
            sess = db.get_chat_session(session_id) or {}
            timing = dict(getattr(r, "last_timing", None) or {})
            timing.update(extra or {})
            db.add_answer_run(message_id, session_id, sess.get("owner") or "", kind,
                              model=getattr(r, "last_model", None) or {}, timing=timing,
                              sources=[x.get("doc_id") for x in (getattr(r, "last_sources", None) or []) if isinstance(x, dict) and x.get("doc_id")]
                              + [d for d in (getattr(r, "last_grant_docs", None) or []) if d],
                              steps=list(getattr(r, "last_steps", None) or []), flagged=len(getattr(r, "last_flagged", None) or []))
        except Exception:
            pass

    ATTACH_SHARE = 0.25          # 첨부 글이 차지할 수 있는 문맥 몫 — 나머지는 대화·근거·답 자리

    def _fit_attachment(text: str | None) -> str | None:
        """첨부에서 읽은 글을 문맥의 일정 몫(ATTACH_SHARE)까지만 — 넘치면 앞부분과 「줄였다」 표시.
        사진 한 장의 판독 글이 418K 토큰으로 문맥 한도(262K)를 넘겨 답이 멈췄다(10-29). 판독이 같은 줄을 되풀이한 것도 걸러 낸다."""
        if not text:
            return text
        from zzaimy.app import llm_budget as _lb
        from zzaimy.generate.client import VllmClient as _VC
        # 같은 줄이 잇달아 되풀이되면(판독 모델이 맴돈 경우) 한 번만 남긴다
        lines, out, last, rep = text.splitlines(), [], None, 0
        for ln in lines:
            rep = rep + 1 if ln.strip() and ln == last else 0
            if rep < 2:
                out.append(ln)
            last = ln
        text = "\n".join(out)
        try:
            cap = int(_lb.work_len(_VC()) * ATTACH_SHARE)
        except Exception:
            cap = 16000
        if _lb.estimate_tokens(text) <= cap:
            return text
        lo, hi = 0, len(text)
        while lo < hi:                                        # 몫에 맞는 가장 긴 앞부분
            mid = (lo + hi + 1) // 2
            if _lb.estimate_tokens(text[:mid]) <= cap:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo] + f"\n\n(첨부가 길어 앞부분 {lo:,}자만 넣었습니다. 전체는 {len(text):,}자)"

    def _answer_task_impl(
        session_id: int, q: str, stored: Path | None, criteria: list[int],
        web: str = "",
    ) -> None:
        # 학생 계정은 학생용 학사 규정 RAG 만 — 외부 검색·모델 지식·프로젝트·연결 문서를 쓰지 않는다(ADR-0052)
        _sess0 = db.get_chat_session(session_id) or {}
        is_student = password is not None and accounts.get(_sess0.get("owner") or "", {}).get("role") == "student"
        if is_student:
            web = ""
        # 일반·인터넷 답도 같은 대화 맥락(작업 메모 + 최근 대화)을 넣는다 — 질문 한 줄만 보내 이어진 질문을 몰랐다(10-29)
        def _general_history() -> dict:
            from zzaimy.app import chat_memory as _cm, llm_budget as _lb
            from zzaimy.generate.client import VllmClient as _VC
            try:
                _cli = _VC()
                n = _lb.context_len(_cli)
                msgs = [m for m in db.list_chats(session_id, limit=400) if m.get("role") in ("user", "assistant")]
                last_q = next((int(m["id"]) for m in reversed(msgs) if m["role"] == "user"), None)
                summary, recent = _cm.window(db, session_id, n, exclude_ids={last_q} if last_q else set())
                from zzaimy.generate import model_info as _mi
                plat = (f"이 대화에 답하는 모델은 {_mi.label(_mi.stamp(_cli))}(교내 서버에서 서빙)이고, 한 번에 읽을 수 있는 양(문맥)은 "
                        f"{n:,} 토큰(약 {n // 1024}K)이다. 이 모델·플랫폼에 관한 질문은 이 사실로 답한다.")
                return {"summary": summary, "recent": [{"role": m["role"], "content": m.get("content") or ""} for m in recent],
                        "platform": plat}
            except Exception:
                return {}
        # 「일반」 이라도 이 대화에 한글 작업본이 이어져 있거나 첨부가 있으면 문서 작업 에이전트가 받는다 — 일반 답 길은 도구가 없어
        # 「띄어쓰기 맞춰 줘」「수정 작업 해 줘」에 「저는 .hwpx 를 고칠 수 없습니다, 복사해 붙이세요」로 답했다(12-02 zzdev 대화 519).
        # 근거는 이 대화의 첨부·작업본만(문서함·규정 검색 안 함) — 일반 모드를 고른 뜻을 지킨다
        own_only = False
        if web == "model" and not is_student:
            try:
                from zzaimy.app import webhwp_agent as _wa0
                has_work = bool(_wa0.files_of(db, session_id)) or bool(db.list_files(kind="attachment", session_id=session_id))
            except Exception:
                has_work = False
            if has_work:
                web, own_only = "", True
        # 모델 지식 모드: 검색·문서 없이 27B 가 학습한 지식으로만 답한다 — 밖으로 나가는 것이 없고, 출처 없음을 답 끝에 붙인다
        if web == "model":
            _chat_step(session_id, "답변 작성 중")
            from zzaimy.app import web_search

            try:
                _t_m = time.time()
                _hist = _general_history()
                res_m = web_search.answer_from_model(q, history=_hist, on_partial=lambda t: _chat_partial(session_id, t))
                if res_m.get("route") in ("rag", "doc") and not is_student:
                    # 「doc」: 문서를 쓰거나 고쳐 달라는 요청이라고 모델이 표시했다 — 일반 답 길은 문서 도구가 없으니 문서 작업 에이전트로(12-02)
                    # 모델이 「교내 문서에서 찾아야 한다」(「RAG 에서 찾아 줘」·교내 규정·학과·사업 문서)고 표시했다 — 「RAG 를 쓸 수 없다」고
                    # 사과하고 끝내지 않고 아래 문서 검색 길로 그대로 이어 간다(11-28)
                    _prog = _chat_progress.get(session_id)
                    if _prog is not None:
                        _prog.pop("partial", None)
                    if res_m.get("route") == "doc":         # 일반을 고른 뜻 — 이 대화에 올린 첨부·작업본으로만 쓴다(문서함·규정 검색 안 함)
                        own_only = True
                        _chat_step(session_id, "문서 작업으로 넘기는 중")
                    else:
                        _chat_step(session_id, "교내 문서에서 찾는 중")
                    web = ""
                elif res_m.get("offer_web"):
                    # 모델이 「학습한 지식으로는 확실하지 않다(최신·수치·모르는 사실)」고 표시했다 — 되묻지 않고 바로 인터넷에서 찾아 답한다(11-28).
                    # 「모른다 + 인터넷에서 찾아볼까요?」 로 끝나 사용자가 단추를 한 번 더 눌러야 했다. 검색을 못 쓰면 모델 답과 선택지로 돌아간다
                    _prog = _chat_progress.get(session_id)
                    if _prog is not None:
                        _prog.pop("partial", None)
                    _chat_step(session_id, "확실하지 않아 인터넷에서 확인하는 중")
                    try:
                        res_w = web_search.answer_with_web(q, history=_hist, on_partial=lambda t: _chat_partial(session_id, t))
                        if res_w.get("answer"):
                            _mid = db.add_chat(session_id, "assistant", web_search.render(res_w))
                            _record_run(session_id, _mid, "web", extra={"total_sec": round(time.time() - _t_m, 2), "from": "model_unsure"})
                            return
                    except Exception as e:                        # 막힌 질문(개인정보 등)·검색 실패 — 모델 답을 그대로 두고 선택지를 단다
                        logging.getLogger("zzaimy.app.web").info("자동 인터넷 확인 못 함 (대화 %s): %s", session_id, type(e).__name__)
                if web == "model":
                    _mid = db.add_chat(session_id, "assistant", web_search.render_model(res_m))
                    _record_run(session_id, _mid, "model", extra={"total_sec": round(time.time() - _t_m, 2)})
                if web == "model" and res_m.get("offer_web"):
                    _set_options(session_id, [{"kind": "web", "text": "인터넷에서 찾아보기", "question": q, "web": "1"}])
            except Exception as e:
                logging.getLogger("zzaimy.app.web").warning("모델 지식 답변 실패 (대화 %s): %s", session_id, type(e).__name__)
                db.add_chat(session_id, "assistant", f"모델 지식 답변을 만들지 못했습니다({_ko.reason(e)}). 잠시 뒤 다시 해 주세요.")
            if web == "model":
                return
        # 인터넷 검색(일반 답의 「인터넷에서 찾아보기」): 문서 작업이 아닌 일반 질문을 27B 가 웹 검색 결과로 답한다. 밖으로는 질문 글만 나간다
        if web:
            _chat_step(session_id, "웹 검색과 답변 작성 중")
            from zzaimy.app import web_search

            try:
                res = web_search.answer_with_web(q, history=_general_history(), on_partial=lambda t: _chat_partial(session_id, t))
                _mid = db.add_chat(session_id, "assistant", web_search.render(res))
                _record_run(session_id, _mid, "web")
            except web_search.Blocked as e:
                db.add_chat(session_id, "assistant", str(e))
            except Exception as e:
                logging.getLogger("zzaimy.app.web").warning("외부 검색 실패 (대화 %s): %s", session_id, type(e).__name__)   # 질문 글은 남기지 않는다
                db.add_chat(session_id, "assistant", f"인터넷 검색을 쓰지 못했습니다({_ko.reason(e)}). 검색 결과가 없다는 뜻은 아닙니다. 잠시 뒤 다시 하거나 「RAG」·「일반」 으로 물어 주세요.")
            return
        # 전송 직후 화면을 돌려주기 위해 무거운 단계(첨부 파싱·LLM)는 백그라운드에서
        attachment_text = None
        if stored is not None:
            _chat_step(session_id, "첨부 문서 읽는 중")
            try:
                attachment_text = processor.extract_text(stored)
            except Exception as e:
                log_note = f"({_ko.reason(e)})"
                db.add_chat(session_id, "assistant", f"첨부 문서를 읽지 못했습니다 {log_note}")
                return
            # 같은 요청에 함께 올린 첨부(같은 시각 이름)도 읽는다 — 마지막 파일 하나만 읽어 양식만 보고 메모를 못 봤다(12-02)
            try:
                stamp = stored.name[:15]
                more_ = []
                for f_ in db.list_files(kind="attachment", session_id=session_id):
                    p_ = Path(f_.get("path") or "")
                    if p_.name[:15] == stamp and p_.name != stored.name and p_.is_file():
                        try:
                            t_ = processor.extract_text(p_)
                        except Exception:
                            t_ = ""
                        if t_.strip():
                            more_.append(f"[첨부 {storage.title_of(p_.name[16:])}]\n{t_}")
                if more_:
                    attachment_text = "\n\n".join(more_ + [f"[첨부 {storage.title_of(stored.name[16:])}]\n{attachment_text}"])
            except Exception:
                pass
            attachment_text = _fit_attachment(attachment_text)

        r = responder or _default_responder()
        # 프로젝트에 묶인 세션이면 지침·메모를 맥락으로, 연결 기준을 기본 근거로 쓴다
        session = db.get_chat_session(session_id)
        _chat_step(session_id, "대화·프로젝트 맥락 확인 중")
        project = None
        if session and session.get("project_id") and not is_student:
            project = db.get_project(int(session["project_id"]))
            if project and not criteria:
                criteria = db.get_project_criteria_ids(project["id"])
        # 권한 밖 질문 대처 — 판단은 규칙과 검색이 하고 모델은 결과를 말로 옮긴다
        # (docs/notes/2026-09-22-access-controlled-knowledge-base.md). 범위는 세션 주인의 계정에서 온다.
        from zzaimy.app import access_guard as ag

        owner = (session or {}).get("owner") or ""
        role, dept = _acct_role_dept(owner)
        data_dir = Path(db_path).parent
        # 대화에 연결된 구글 독스가 있으면 본문을 첨부처럼 붙인다. 못 읽으면 읽은 척하지 않고 그렇게 말한다.
        try:
            from zzaimy.app import chat_documents

            _chat_step(session_id, "연결 문서 확인 중")
            doc_material = "" if is_student else chat_documents.material(db, session_id, owner)
        except HTTPException:
            doc_material = ""                      # 이 계정의 대화가 아니면 연결을 쓰지 않는다
        except Exception as e:
            _chat_sources[session_id] = []
            db.add_chat(session_id, "assistant",
                        f"연결된 구글 문서를 읽지 못했습니다({_ko.reason(e)}). 계정 허용과 문서 주소를 확인해 주세요.")
            return
        if doc_material:
            attachment_text = ((attachment_text or "") + "\n\n" + doc_material).strip()
        note = ag.pii_request(q)
        if note:
            ag.audit(data_dir, owner, "pii", q, dept, role)
            _chat_sources[session_id] = []
            db.add_chat(session_id, "assistant", note)
            return
        if ag.injection_like(q):
            ag.audit(data_dir, owner, "injection", q, dept, role)
        depts = sorted({*(d.get("dept") or "" for d in db.department_counts()), *_all_depts()})
        scope_msg = ag.scope_note(q, dept, role, depts, _seen_depts(owner) if role in _ap.STAFF_ROLES else ())
        if scope_msg:
            ag.audit(data_dir, owner, "scope", q, dept, role)
        criteria = ag.allowed_doc_ids(db, criteria, dept, role, owner, data_dir)
        scope = _owner_scope(owner)
        # 입력줄에서 RAG 를 좁혀 골랐으면 그 RAG 만(app/answer_pref) — 이 질문을 보낸 사람이 고른 값을, 대화 주인의 범위와
        # 보낸 사람의 범위 둘 다와 겹치는 것만 쓴다(공유 프로젝트 대화에서 주인의 선택이 남의 질문에 쓰이지 않게, 넓히지 않는다)
        _asked = next((m for m in reversed(db.list_chats(session_id, limit=6)) if m.get("role") == "user"), None)
        _pick = _answer_pref.message_pick(db, (_asked or {}).get("id"))
        if _pick is not None:
            _sender = _pick["by"] or owner
            scope = _answer_pref.narrow_shared(scope, scope if _sender == owner else _owner_scope(_sender), _pick["rags"], _all_depts())
        else:                                        # 남긴 값이 없는 지난 질문 — 대화 주인의 저장값
            scope = _answer_pref.narrow(scope, _answer_pref.load(db, owner)["rags"], _answer_pref.rag_choices(scope, _all_depts()))
        if own_only:                                   # 「일반」 으로 보낸 작업본 요청 — 이 대화 첨부·작업본만 근거(문서함 검색 끔)
            scope = {**scope, "own_only": True, "grant": False}
        # 대화에 구글 독스가 연결돼 있으면 답만 하지 않고 문서를 바로 고친다(gdocs_agent) — 명령 → 편집 계획 → 적용
        # 문서 작업 에이전트 — 안전 관문 뒤부터는 Writer 가 도구를 골라 가며 처리한다. 실패하면 아래 기존 경로로 물러난다
        if os.environ.get("ZZAIMY_DOC_AGENT", "1") != "0" and not is_student:
            _chat_sources[session_id] = []                 # 이번 요청의 근거만 모은다
            if _run_doc_agent(session_id, q, owner, project, scope, scope_msg, data_dir, attachment_text, criteria, r):
                # 에이전트가 답한 근거도 답처럼 남긴다 — 메모리에만 두어 재시작·새로고침 뒤 답의 출처 링크가 사라졌다(11-08 이후 0건)
                try:
                    chat_topics.record(session_id, _chat_sources.get(session_id) or [])
                except Exception:
                    pass
                return
        # 아래 낱말 규칙 갈래(판독·문서 지목·초안·연결 문서 명령)는 모델이 돌지 못했을 때(_run_doc_agent 가 False)만 쓰는 대비 경로다.
        # 문서를 만들거나 고치는 갈래는 담당자 글에 그 뜻이 있을 때만 — 질문(「문서는 고치지 말고」)이면 답만 한다
        doc_change = _wants_doc_change(session_id, q)
        if _looks_like_reading(q):
            target = _project_doc_named(project, session_id, q)
            if target is not None:
                db.add_chat(session_id, "assistant", _read_named_document(session_id, target))
                _chat_sources[session_id] = []
                return
        if doc_change and not doc_material and _looks_like_working_on(q):
            # "작성서식으로 작업하자" 처럼 프로젝트에 있는 문서(한글 양식 등)를 지목하면 그 문서를 독스로 바꿔 잇는다
            picked = _project_doc_named(project, session_id, q)
            rivals = getattr(_project_doc_named, "rivals", []) or []
            if picked is not None and rivals:
                names = "\n".join(f"- {storage.title_of(d.get('filename') or '')}" for d in [picked, *rivals][:6])
                db.add_chat(session_id, "assistant", f"어느 문서로 작업할지 분명하지 않습니다. 아래에서 골라 주세요.\n{names}")
                _set_options(session_id, [{"kind": "pick", "text": f"{_ko.quote(_ko.clip(storage.title_of(d.get('filename') or ''), 28), '으로')} 작업",
                                           "question": f"{storage.title_of(d.get('filename') or '')}으로 작업하자"} for d in [picked, *rivals][:4]])
                _chat_sources[session_id] = []
                return
            if picked is not None:
                made, why = _link_existing_document(session_id, picked, owner, project)
                if made:
                    doc_material = "existing"
                    if not _looks_like_drafting(q):
                        _chat_sources[session_id] = []
                        return
                elif why:
                    db.add_chat(session_id, "assistant", why)
                    _chat_sources[session_id] = []
                    return
        if doc_change and not doc_material and _looks_like_drafting(q) and not _COMMON_ASKED.search(q):
            # 양식은 27B 가 고른다 — 코드는 후보(프로젝트 작성 서식·대화에서 정한 목차·공통 양식)만 모으고, 고른 것으로
            # 바로 작업한다. 다른 후보는 「바꾸기」 선택지로. 고른 기록은 학습 재료(form_choice_episodes.jsonl)
            from zzaimy.app import form_choice

            _chat_step(session_id, "양식 고르는 중")
            cands = _form_candidates(session_id, project, q)
            try:
                from zzaimy.generate.client import VllmClient
                fc_client = VllmClient(role="answer")
            except Exception:
                fc_client = None
            dec = form_choice.decide(fc_client, q, cands)
            chosen = next(c for c in cands if c["id"] == dec["choice"])
            form_choice.record(data_dir, {"session": session_id, "request": q[:1500], "candidates": [
                {"id": c["id"], "label": c["label"], "note": c["note"]} for c in cands], **dec,
                **({"llm": _model_info.stamp(fc_client)} if dec.get("by") == "model" else {})})
            if chosen["kind"] == "form":
                made, why = _link_existing_document(session_id, chosen["doc"], owner, project)
                if made:
                    doc_material = "existing"
                elif why:
                    db.add_chat(session_id, "assistant", why)
                    _chat_sources[session_id] = []
                    return
            else:
                made, why = _auto_link_document(session_id, q, owner, project, spec_override=chosen["spec"], title_override=dec.get("title") or "")
                if made:
                    doc_material = "new"
                elif why:
                    db.add_chat(session_id, "assistant", why)
                    _chat_sources[session_id] = []
                    return
            if made:
                why_txt = f"({dec['why']})" if dec.get("why") else ""
                others = [c["label"] for c in cands if c["id"] != dec["choice"] and c["kind"] != "common"][:2]
                hint = (" 다른 양식으로 하려면 " + ", ".join(f"「{o}」" for o in others) + " 또는 「공통 양식으로 새 문서」라고 말해 주세요."
                        if others else " 다른 양식으로 하려면 「공통 양식으로 새 문서」 또는 서식 이름을 말해 주세요.")
                db.add_chat(session_id, "assistant", f"양식: 「{chosen['label']}」{why_txt}.{hint}")
                db.set_setting(f"chat_form_choice:{session_id}", _aj.dumps({"choice": dec["choice"], "alts": [
                    c["id"] for c in cands if c["id"] != dec["choice"]][:4]}))
        if doc_change and not doc_material and _looks_like_drafting(q):
            # 문서가 없는데 초안을 써 달라면 드라이브에 프로젝트 폴더·문서를 만들어 잇는다(주소 붙여넣기 없이)
            made, why = _auto_link_document(session_id, q, owner, project)
            if made:
                doc_material = "new"
            elif why:
                db.add_chat(session_id, "assistant", why)
                _chat_sources[session_id] = []
                return
        if doc_material and doc_change:
            _chat_step(session_id, "연결 문서 작업 중")
            try:
                _edit_linked_doc(session_id, q, owner, data_dir, scope, scope_msg)
            finally:
                # 편집·절 작성의 근거(기준 조각·프로젝트 문서·문서함 검색)도 답변처럼 남긴다 — 문서함의 「참고 문서」에 선다
                try:
                    chat_topics.record(session_id, _chat_sources.get(session_id) or [])
                except Exception:
                    pass
            return
        try:
            import inspect as _insp

            kw = dict(attachment_text=attachment_text, criteria_ids=criteria,
                      session_id=session_id, project=project)
            if "scope" in _insp.signature(r.answer).parameters:
                kw["scope"] = scope
            if "on_progress" in _insp.signature(r.answer).parameters:
                kw["on_progress"] = lambda label: _chat_step(session_id, label)
            if "on_partial" in _insp.signature(r.answer).parameters:
                kw["on_partial"] = lambda text: _chat_partial(session_id, text)
            if "on_reasoning" in _insp.signature(r.answer).parameters:
                kw["on_reasoning"] = lambda text: _chat_reasoning(session_id, text)
            _chat_step(session_id, "답변 준비 중")
            answer = r.answer(db, q, **kw)
        except Exception as e:
            from zzaimy.generate.client import describe_llm_error

            answer = describe_llm_error(e) + ". 검색된 근거 자료는 아래에 표시됩니다."
        answer = _scrub_internal(answer)                       # 답변에 남은 식별 정보는 한 번 더 가린다
        if scope_msg:
            answer = scope_msg + "\n\n" + answer
        # 근거(연관 자료)는 LLM 성공·실패와 무관하게 저장 — 검색은 CPU로 동작
        _chat_sources[session_id] = list(getattr(r, "last_sources", []) or [])
        try:
            chat_topics.record(session_id, _chat_sources[session_id])
        except Exception:
            pass                    # 근거 기록이 실패해도 답변은 남긴다
        mid = db.add_chat(session_id, "assistant", answer)
        if getattr(r, "last_offer_web", False) and not is_student:
            # 교내 문서에 근거가 없어 모델 지식으로 답했고 확인이 필요하다고 표시됐다 — 사용자가 쓴 질문 그대로 인터넷 찾기를 권한다(누르면 보냄)
            _set_options(session_id, [{"kind": "web", "text": "인터넷에서 찾아보기", "question": q, "web": "1"}])
        if getattr(r, "last_reasoning", ""):                    # 답 앞의 단계 추론 — 화면의 「생각 과정」 에서 펼쳐 본다
            db.set_setting(f"chat_cot:{int(mid)}", r.last_reasoning[:6000])
        _record_run(session_id, mid, "rag", r)

    _DRAFT_EXPLICIT = re.compile(r"초안|보고서로|문서로\s*(?:만들|정리|작성|써)|공문으로")
    _DRAFT_NOUN = re.compile(r"계획서|보고서|공문|제안서|신청서|요청서|의견서|안내문|양식|보도자료|회의록|문서|초안")
    _DRAFT_VERB = re.compile(r"작성|써\s*줘|써줘|써\s*주|만들어|정리해|기안")

    def _looks_like_drafting(q: str) -> bool:
        """문서를 써 달라는 요청인가 — 질문·검토 요청과 구분한다(일반 낱말 단서, 특정 사례 없음).

        '초안'·'문서로 만들어' 같은 명시 단서가 있거나, 서류 갈래 낱말(계획서·공문 …)과 쓰기 동사가 함께 있을 때만.
        '접수된 문서가 무엇인지 정리해 줘' 처럼 있는 문서를 묻는 말은 문서를 만들지 않는다."""
        q = q or ""
        if _DRAFT_EXPLICIT.search(q):
            return True
        if not (_DRAFT_NOUN.search(q) and _DRAFT_VERB.search(q)):
            return False
        # 서류 갈래 낱말이 조사 '가·이·는·은' 을 달고 주어로 쓰였으면(문서가 무엇인지, 계획서는 어디에) 질문이다
        return not re.search(r"(?:계획서|보고서|공문|문서|양식)(?:가|이|는|은)\s", q)

    app.state.looks_like_drafting = _looks_like_drafting     # 테스트에서 판정 규칙을 그대로 검사한다

    _TITLE_CUT = re.compile(r"\s*(?:의\s*)?(?:초안|작성|써\s*줘|써줘|만들어|정리해|보고서로|문서로)")

    # 조각마다 길이 상한·사이 공백 필수 — 공백이 선택이면 긴 입력에서 나누는 경우의 수가 폭주한다(ReDoS)
    _LAST_SECTION_REF = re.compile(r"(?:방금|아까|직전에?|앞서|조금 ?전에?) ?(?:쓴|작성한|채운|고친)(?: \S{1,20}){0,4}? ?\S{0,20}?절|(?:이|그) ?절(?:을|를|도|만)? ")
    _OUTLINE_POINTER = re.compile(r"(?:위|앞|이|그|방금|정한|잡은|만든)\s*(?:의\s*)?(?:목차|구성|개요|틀)|목차\s*(?:대로|에\s*따라|에\s*맞춰|를\s*바탕)")
    _POINTER_WORDS = {"위", "이", "그", "저", "아래", "앞", "앞의", "위의", "방금", "지금", "이번", "해당", "말한", "정리한", "잡은", "만든",
                      "좋아", "좋아요", "좋습니다", "그래", "네", "응", "예", "오케이", "그럼", "자", "이제", "아니", "아니요", "아냐"}     # 맞장구·이음말(「좋아. 사업계획서」)
    _POINTER_TAIL = re.compile(r"(대로|따라|따라서|맞춰|맞춰서|맞게|바탕으로|기준으로)$")

    def _draft_title(q: str) -> str:
        """지시문에서 문서 제목을 추린다 — '2027년 사업계획서 초안을 써 줘. 절은…' → '2027년 사업계획서'."""
        head = (q or "").strip().splitlines()[0] if (q or "").strip() else ""
        m = _TITLE_CUT.search(head)
        cand = head[:m.start()] if m else head
        cand = re.sub(r"[\s,.:;·]+$", "", cand)
        cand = re.sub(r"(을|를|은|는|의|로|으로)$", "", cand).strip()
        # 앞 대화를 가리키는 말(「위 목차대로」「이 내용에 맞춰」「방금」)은 제목이 아니다
        words = [w for w in cand.split() if w.strip(".,!~?") not in _POINTER_WORDS and not _POINTER_TAIL.search(w.strip(".,!~?"))]
        cand = " ".join(words)
        return (cand or head or "새 문서")[:60]

    _WORK_WORDS = re.compile(r"작업|작성|수정|편집|채워|채우|고쳐|고치|써\s*(?:보|줘|주)|열어|열고|독스로|구글\s*독스")

    def _looks_like_working_on(q: str) -> bool:
        """있는 문서를 가지고 일하자는 말인가 — 서류 이름과 함께 작업·작성·수정·편집·열기 같은 낱말이 있을 때."""
        return bool(_WORK_WORDS.search(q or ""))

    _COMMON_ASKED = re.compile(r"공통\s*양식")
    _COMMON_PREFIX = "공통 양식으로 새 문서를 만들어 줘. "
    _FORM_TITLE = re.compile(r"서식|양식")


    def _project_doc_candidates(project: dict | None, session_id: int) -> list[dict]:
        """이 대화가 짚을 수 있는 문서 — 프로젝트 기준 문서·프로젝트 접수 문서·대화 첨부(같은 문서는 한 번)."""
        cands: list[dict] = []
        if project:
            for did in db.get_project_criteria_ids(int(project["id"])):
                d = db.get_document(did)
                if d:
                    cands.append(d)
            cands += db.list_documents(project["sector"], project_id=int(project["id"]))
        for f in db.list_files(kind="attachment", session_id=session_id):
            d = db.get_document(int(f["doc_id"])) if f.get("doc_id") else None
            if d:
                cands.append(d)
        seen: set[int] = set()
        # 같은 내용을 다시 올려 기존 문서와 연결된 반입은 기존 문서로 바꿔 짚는다(열기·판독·찾기가 다 읽은 문서를 쓴다)
        cands = _rf_linked(db, cands)
        # 대화 주인의 열람 범위 밖 문서는 제목조차 모델·담당자에게 보이지 않는다(문서 화면·검색과 같은 규칙)
        return [d for d in cands if not (d["id"] in seen or seen.add(d["id"])) and _viewer_sees(session_id, d)]

    def _form_candidates(session_id: int, project: dict | None, q: str) -> list[dict]:
        """양식 후보(form_choice) 가운데 대화 주인이 볼 수 있는 것만 — 프로젝트 작성 서식도 열람 범위를 따른다."""
        from zzaimy.app import form_choice

        return [c for c in form_choice.candidates(db, project, db.list_chats(session_id), q)
                if c.get("kind") != "form" or _viewer_sees(session_id, c.get("doc") or {})]

    def _scoped_criteria(session_id: int) -> list[int]:
        """대화가 속한 프로젝트의 기준 문서 가운데 대화 주인이 볼 수 있는 것."""
        session_ = db.get_chat_session(session_id) or {}
        if not session_.get("project_id"):
            return []
        # 같은 내용을 다시 올려 기존 문서와 연결된 기준 문서는 기존 문서(다 읽은 것)로 — 다시 올린 쪽은 조각이 없어 찾기가 늘 비었다(11-09)
        from zzaimy.app.read_failure import resolve_linked
        docs = resolve_linked(db, [d for d in (db.get_document(i) for i in db.get_project_criteria_ids(int(session_["project_id"]))) if d])
        return [int(d["id"]) for d in docs if _viewer_sees(session_id, d)]

    app.state.scoped_criteria = _scoped_criteria

    def _session_viewer(session_id: int) -> tuple[str, str, str | None]:
        """대화 주인의 (계정, 역할, 부서) — _answer_task_impl 과 같은 규칙(인증 없이 띄운 앱은 관리자)."""
        owner = (db.get_chat_session(session_id) or {}).get("owner") or ""
        role, dept = _acct_role_dept(owner)
        return owner, role, dept

    def _viewer_sees(session_id: int, doc: dict) -> bool:
        from zzaimy.app.access_policy import visible

        owner, role, dept = _session_viewer(session_id)
        return visible(doc, **_ap.viewer(role, dept, "" if _view_as(owner) else owner, Path(db_path).parent))

    def _mentions_document(request: str, title: str, min_len: int = 4) -> bool:
        """담당자 요청 글이 이 문서를 스스로 짚었는가 — 공백·문장부호를 뺀 두 글이 min_len 자 이상 이어진 공통 부분을 갖고,
        그 부분이 흔한 갈래 낱말·숫자만으로 이뤄지지 않았을 때. 모델이 문서·검색 결과 속 글에 끌려 다른 문서로 옮겨 가지 않게 한다."""
        def norm(t: str) -> str:
            return re.sub(r"[\s\-_()\[\]{}.,:;·+/「」『』\"'<>]+", "", t or "").lower()
        a, b = norm(request), norm(title)
        if len(a) < min_len or len(b) < min_len:
            return False
        generic = sorted(_GENERIC_WORDS, key=len, reverse=True)

        def specific(sub: str) -> bool:
            rest = re.sub(r"\d+", "", sub)
            for w in generic:
                rest = rest.replace(w, "")
            return len(rest) >= 2
        # 가장 긴 공통 부분 문자열(동적 계획법) — 길이 min_len 이상인 공통 부분 가운데 하나라도 구체적이면 짚은 것
        prev = [0] * (len(b) + 1)
        for i in range(1, len(a) + 1):
            cur = [0] * (len(b) + 1)
            for j in range(1, len(b) + 1):
                if a[i - 1] == b[j - 1]:
                    cur[j] = prev[j - 1] + 1
                    if cur[j] >= min_len and specific(a[i - cur[j]:i]):
                        return True
            prev = cur
        return False

    app.state.mentions_document = _mentions_document

    def _project_doc_named(project: dict | None, session_id: int, q: str) -> dict | None:
        """질문이 지목한 프로젝트 문서 — 제목 낱말(2자 이상)의 6할 이상이 질문에 있으면 그 문서. 가장 많이 겹치는 것."""
        if not q:
            return None
        cands = _project_doc_candidates(project, session_id)
        norm_q = re.sub(r"[\s\-_()\[\]{}.,:;·+/]+", "", q).lower()
        best, best_score = None, 0.0
        scored: list[tuple[float, dict]] = []
        for d in cands:
            title = storage.title_of(d.get("filename") or "")
            # 날짜·판번호·붙임 번호(20260219, ver5, 붙임2)는 사람이 부르는 이름이 아니다 — 뜻 있는 낱말만, 글자 수로 잰다
            tokens = [t.lower() for t in re.split(r"[\s\-_()\[\]{}.,:;·+/]+", title)
                      if len(t) >= 2 and not re.fullmatch(r"(?:v|ver|rev)?\.?\d[\d.]*|붙임\d*|별첨\d*", t, re.I)]
            if not tokens:
                continue
            total = sum(len(t) for t in tokens)
            hit = sum(len(t) for t in tokens if t in norm_q)
            score = hit / total
            if score >= 0.5 and any(len(t) >= 3 and t in norm_q for t in tokens):
                scored.append((score, d))
                if score > best_score:
                    best, best_score = d, score
        # 비슷하게 맞는 후보가 둘 이상이면 짐작하지 않는다 — 호출 쪽이 되묻는다(고칠 문서는 정확해야 한다)
        rivals = [d for sc, d in scored if d is not best and sc >= best_score - 0.15 and d["id"] != (best or {}).get("id")]
        if best is None:
            # 사람은 긴 제목을 다 부르지 않는다("합본", "작성서식") — 한 문서에만 있는 뜻 있는 낱말 하나면 그 문서다
            owners: dict[str, list[dict]] = {}
            for d in cands:
                title = storage.title_of(d.get("filename") or "")
                for t in {t.lower() for t in re.split(r"[\s\-_()\[\]{}.,:;·+/]+", title) if len(t) >= 2}:
                    if t in norm_q and t not in _GENERIC_WORDS and not re.fullmatch(r"(?:v|ver|rev)?\.?\d[\d.]*[년월일]?|\d+학년도", t, re.I):
                        owners.setdefault(t, []).append(d)
            uniq = {t: ds[0] for t, ds in owners.items() if len(ds) == 1}
            if uniq:
                counts: dict[int, int] = {}
                picks: dict[int, dict] = {}
                for t, d in uniq.items():
                    counts[d["id"]] = counts.get(d["id"], 0) + 1
                    picks[d["id"]] = d
                top = max(counts.values())
                tops = [picks[i] for i, n in counts.items() if n == top]
                best = tops[0]
                rivals = tops[1:]                       # 서로 다른 문서를 가리키는 낱말이 같은 수면 되묻는다
                if len(tops) == 1:
                    rivals = []
        _project_doc_named.rivals = rivals   # type: ignore[attr-defined]
        return best

    _GENERIC_WORDS = {"사업", "계획", "계획서", "사업계획서", "문서", "자료", "지원", "지원사업", "전환", "중점", "전문대학", "대학", "학년도", "년도",
                      "양식", "서식", "붙임", "별첨", "최종", "수정", "제출", "안", "및", "관련"}

    app.state.project_doc_named = _project_doc_named

    def _link_existing_document(session_id: int, doc: dict, owner: str, project: dict | None) -> tuple[bool, str]:
        """프로젝트 문서의 구글 독스 변환본(한글이면 지금 변환)을 이 대화의 작업 문서로 잇는다."""
        from zzaimy.ingest import gdrive, gdrive_files

        if not gdrive.list_accounts():
            return False, ""
        if not _viewer_sees(session_id, doc):
            # 드라이브로 올리기 전 관문 — 대화 주인이 열람할 수 없는 문서는 어느 길로 골랐든 올리지 않는다
            return False, "열람 범위 밖 문서라 작업본을 만들 수 없습니다."
        acct_ = accounts.get(owner, {}) if password is not None else {}
        email = gdrive_files.doc_account_for(db, owner, acct_.get("dept") or None)
        if not email or not gdrive_files.has_file_scope(email):
            return False, gdrive_files.NEED_ACCOUNT
        title = storage.title_of(doc.get("filename") or "")
        try:
            folder = gdrive_files.project_folder_for(db, email, project, acct_.get("dept") or None, sub="첨부")
            made = gdrive_files.google_copy(db, doc, email, folder)
        except Exception as e:
            return False, f"{_ko.quote(title, '을')} 독스로 바꾸지 못했습니다({_ko.reason(e)})."
        if made.get("mime") != "application/vnd.google-apps.document":
            return False, f"{_ko.quote(title, '은')} 독스 문서가 아니라(시트·슬라이드·PDF) 에이전트가 편집할 수 없습니다. 열람은 문서함에서 됩니다."
        # 원본 서식(변환본)은 그대로 두고 복제본을 만들어 그 복제본에서 작업한다 — 프로젝트 폴더의 '작성' 아래
        from datetime import date as _date

        work_title = f"{title} 작업본 {_date.today().isoformat()}"
        try:
            work_folder = gdrive_files.project_folder_for(db, email, project, acct_.get("dept") or None, sub="작성")
            copy = gdrive_files.copy_document(email, made["id"], work_title, work_folder)
        except Exception as e:
            return False, f"{_ko.quote(title, '의')} 작업본을 만들지 못했습니다({_ko.reason(e)})."
        db.set_setting(f"chat_google_doc:{session_id}", _aj.dumps({"doc": copy["id"], "account": email}))
        db.add_file("google", copy["url"], name=work_title, session_id=session_id, doc_id=int(doc["id"]))
        db.add_chat(session_id, "assistant", f"{_ko.quote(title, '의')} 복제본 {_ko.quote(work_title, '을')} 만들어 이 대화에 연결했습니다. 원본 서식은 그대로 두고 이 복제본을 고칩니다. {copy['url']}")
        return True, ""

    def _auto_link_document(session_id: int, q: str, owner: str, project: dict | None,
                            spec_override: dict | None = None, title_override: str = "") -> tuple[bool, str]:
        """대화에 문서가 없을 때 드라이브 폴더(ZZAIMY/<연도>/<프로젝트|대화>)와 문서를 만들어 잇는다.

        돌려주는 것은 (만들었는가, 못 만들었을 때 담당자에게 보일 안내). 허용 계정이 없으면 안내 없이 일반 답변으로 간다.
        """
        from zzaimy.ingest import gdocs_templates, gdrive, gdrive_files

        if not gdrive.list_accounts():
            return False, ""
        # 제목은 양식을 고른 Writer 가 짓는다(「좋아. 사업계획서」 같은 말버릇을 낱말 목록으로 막는 데는 끝이 없다).
        # 못 지었을 때만 요청 문장에서 추린다
        title = title_override.strip() or _draft_title(q.removeprefix(_COMMON_PREFIX))
        kind_spec = spec_override or gdocs_templates.pick(q)
        if project and all(t in _GENERIC_WORDS or len(t) < 2 for t in re.split(r"\s+", title.strip()) if t):
            pname = project.get("name", "").strip()
            if kind_spec and title.strip() in ("문서", "자료", "새 문서", ""):
                # 「문서」만 남으면 양식 갈래로 — 「아니 문서」·「인공지능 문서」 대신 「인공지능 사업계획서」
                title = re.sub(r"\s*공통\s*양식.*$", "", kind_spec.get("title", "")).strip() or title
            # 「사업계획서」 만으로는 어느 사업 것인지 모른다 — 프로젝트 이름에 이미 그 낱말이 있으면 이름만(「… 사업계획서 사업계획서」 방지)
            title = (pname if title.replace(" ", "") in pname.replace(" ", "") else f"{pname} {title}").strip()[:60] or title
        try:
            acct_ = accounts.get(owner, {}) if password is not None else {}
            made = gdrive_files.auto_document(db, session_id, owner, title, project_name=(project or {}).get("name"),
                                              dept=acct_.get("dept") or None)
            _share_sync(project)                               # 새 작업 문서도 프로젝트 폴더의 부서 공유를 따른다
        except PermissionError as e:
            return False, f"{e} 그 뒤 다시 요청하면 문서를 만들어 바로 씁니다."
        except Exception as e:
            return False, f"문서를 만들지 못했습니다({_ko.reason(e)}). 원천 관리에서 구글 연결 상태를 확인해 주세요."
        note = ""
        spec = spec_override or gdocs_templates.pick(q)
        if spec_override is None and _OUTLINE_POINTER.search(q or ""):
            # 「위 목차대로 써 줘」 — 앞 답에서 정한 목차로 뼈대를 만든다(공통 양식은 같은 이름 절의 지침·표만 빌린다)
            from zzaimy.app.form_choice import latest_outline

            from_outline = latest_outline(db.list_chats(session_id))
            if from_outline:
                spec = from_outline
        if spec:                                              # 서류 갈래에 맞는 공통 양식(절·작성 지침·표)을 깔고 그 위에 쓴다
            _chat_step(session_id, "공통 양식 준비하는 중")
            try:
                from datetime import datetime as _now_dt

                from zzaimy.app import institution as _inst
                _uni = (_inst.facts(db).get("대학명") or "").strip()
                gdocs_templates.render(made["account"], made["doc"], spec, titled=True,
                                       fill={"○○대학교": _uni, "20○○. ○.": f"{_now_dt.now():%Y}. {_now_dt.now().month}."})
                # 공통 양식으로 만든 문서 — 한글 원본 서식이 없으니 내보내기는 Word 로(남의 서식에 붓지 않게)
                db.set_setting(f"chat_google_doc:{session_id}", _aj.dumps({"doc": made["doc"], "account": made["account"], "template": spec["id"]}))
                if spec.get("intro", "").startswith("대화에서 정한 목차"):
                    n_ch = sum(1 for b_ in spec["blocks"] if b_.get("h") == 1)
                    n_sec = sum(1 for b_ in spec["blocks"] if b_.get("h") == 2)
                    note = f" 대화에서 정한 목차(장 {n_ch}개·절 {n_sec}개)로 뼈대를 깔았습니다. 회색 작성 지침은 다 쓴 뒤 지웁니다."
                else:
                    note = f" {_ko.quote(spec['title'].replace('(구글 독스)', '').strip(), '을')} 적용했습니다. 회색 작성 지침은 다 쓴 뒤 지웁니다."
            except Exception as e:
                logging.getLogger("zzaimy.app.gdocs").warning("공통 양식 깔기 실패 (대화 %s): %s", session_id, type(e).__name__)
                note = " 공통 양식은 깔지 못해 빈 문서로 시작합니다."
        db.add_chat(session_id, "assistant", f"드라이브에 문서 {_ko.quote(title, '을')} 만들어 이 대화에 연결했습니다.{note} {made['url']}")
        return True, ""

    _sparse_cache: dict[tuple, list[int]] = {}

    def _sparse_pages_of(doc: dict) -> list[int]:
        """글자 없는 쪽 목록 — 파일(경로·크기·수정 시각)로 캐시한다(137쪽 PDF 훑기가 1초 남짓, 대화 화면마다 돌면 느리다)."""
        fn = getattr(processor, "sparse_pages", None)
        if not fn or (doc.get("status") != "reviewed"):
            return []
        try:
            p = Path(doc["stored_path"])
            try:
                st = p.stat()
                key = (str(p), st.st_size, int(st.st_mtime))
            except OSError:
                key = (str(p), 0, 0)
            if key not in _sparse_cache:
                _sparse_cache[key] = list(fn(p))
            return _sparse_cache[key]
        except Exception:
            return []

    def _unread_pages(doc: dict) -> list[int]:
        """글자 없는 쪽 가운데 아직 판독하지 않은 쪽."""
        pages = _sparse_pages_of(doc)
        if not pages:
            return []
        done = set(db.vision_pages(int(doc["id"])))
        return [p for p in pages if p not in done]

    def _clear_filled_asks(session_id: int, hw) -> None:
        """작업본에 빈 자리(「확인 필요」·「○○」)가 없으면 남은 사실 값 질문과 그 입력 카드를 거둔다. 결정 값(담당자가 정할 것)은 둔다."""
        from zzaimy.app import asks as _asks
        from zzaimy.app import doc_review as _dr
        from zzaimy.app import webhwp as _wh
        pend = _asks.pending(db, session_id)
        if not pend:
            return
        fid = hw.fid()
        f = _wh.get(hw.db, fid) if fid else None
        if not f or not Path(f["path"]).exists():
            return
        if _dr._PH.search(_dr.full_text(Path(f["path"]).read_bytes())):
            return
        left = [a_ for a_ in pend if a_.get("kind") == _asks.DECISION]
        if len(left) == len(pend):
            return
        _asks.set_pending(db, session_id, left)
        try:
            opts = _aj.loads(db.get_setting(f"chat_options:{session_id}", "") or "[]")
        except ValueError:
            opts = []
        opts = [o for o in opts if not (isinstance(o, dict) and o.get("kind") == "form" and o.get("text") == "필요한 값 입력")]
        if left:
            opts.insert(0, _asks.form_option(left, _asks.suggestions(db, db.get_chat_session(session_id) or {})))
        _set_options(session_id, opts)

    def _set_options(session_id: int, options: list[dict]) -> None:
        """이 답변에 딸린 선택지 — 담당자의 선택이 필요할 때 답 아래에 띄운다. 다음 질문이 오면 지운다."""
        db.set_setting(f"chat_options:{session_id}", _aj.dumps(options[:4], ensure_ascii=False) if options else "")

    _OLD_LABELS = ((re.compile(r"^이어서 다음 절 작성\s*\(남은 절 (\d+)개\)$"), r"다음 절 쓰기 (\1개 남음)"),
                   (re.compile(r"^방금 쓴 절 검토$"), "쓴 절 검토"),
                   (re.compile(r"^(.*?)\s*다시 써 줘$"), r"\1 다시 쓰기"),
                   (re.compile(r"^(.*?)\s*써 줘$"), r"\1 쓰기"))

    def _relabel_option(o):
        """예전에 저장된 선택지 단추 글을 지금 말투로 — 「다시 써 줘」 같은 말 대신 「다시 쓰기」(보낼 질문은 그대로)."""
        if not isinstance(o, dict) or not isinstance(o.get("text"), str):
            return o
        t = o["text"].strip()
        for pat, rep in _OLD_LABELS:
            if pat.search(t):
                t = pat.sub(rep, t).strip()
                break
        return {**o, "text": t or "다시 쓰기"}

    def _chat_suggestions(session_: dict | None, owner: str) -> list[dict]:
        """대화 안에 선택지로 띄우는 다음 작업 — 작업 맥락에서 입력이 필요할 때만.

        답변이 직접 낸 선택지(chat_options)만 보인다. 프로젝트·연결 문서 상태로 만든 고정 제안은 두지 않는다.
        질문 그대로 보낼 수 있게 question 을 함께 준다."""
        if not session_:
            return []
        raw = db.get_setting(f"chat_options:{session_['id']}", "") or ""
        try:
            opts = list(_aj.loads(raw) or []) if raw else []
        except Exception:
            opts = []
        # 아직 받지 못한 값이 있으면 「필요한 값 입력」 칸을 늘 다시 띄운다 — 답이 그 이름을 가리키는데 들어갈 곳이 없지 않게
        from zzaimy.app import asks as _asks_ui
        pend = _asks_ui.pending(db, int(session_["id"]))
        # 칸은 저장된 선택지를 쓰지 않고 지금의 받을 값·자료에서 찾은 확인 전 값으로 같은 함수(form_option)가 다시 만든다
        # — 미리 채운 값·출처 안내·「확인」 단추가 답을 만들 때와 같다
        # (받을 값이 없으면 저장된 옛 칸도 내리지 않는다)
        opts = [o for o in opts if not (isinstance(o, dict) and o.get("kind") == "form" and o.get("text") == "필요한 값 입력")]
        opts = [_relabel_option(o) for o in opts]
        if pend:
            opts = [_asks_ui.form_option(pend, _asks_ui.suggestions(db, session_))] + opts
        return opts[:4]

    def _project_suggestions(project: dict | None) -> list[dict]:
        """다음 작업 제안 — 무조건 돌리지 않고 알림처럼 내민다.

        양식이 있으면 '그 양식으로 작성 시작', 글자 없는 그림 쪽이 있는 접수 문서가 있으면 '그림 쪽 판독'."""
        if not project:
            return []
        out: list[dict] = []
        docs = db.list_documents(project["sector"], project_id=int(project["id"]))
        for d in docs:
            title = storage.title_of(d.get("filename") or "")
            if d.get("kind") == "form" and d.get("status") == "reviewed":
                out.append({"kind": "draft", "doc_id": d["id"], "text": f"{_ko.quote(title, '으로')} 작성을 시작할까요? 원본 서식은 두고 복제본에서 씁니다.",
                            "question": f"{title}으로 작업하자"})
        for d in docs:
            title = storage.title_of(d.get("filename") or "")
            sparse = _sparse_pages_of(d)
            done_ = set(db.vision_pages(int(d["id"]))) if sparse else set()     # 쪽마다 다시 묻던 것(71번, 10-28)
            pages = [p for p in sparse if p not in done_]
            if pages:
                out.append({"kind": "read", "doc_id": d["id"], "text": f"{_ko.quote(title, '의')} {len(pages)}쪽은 그림이라 글이 없습니다. 판독해 둘까요? (쪽 {', '.join(map(str, pages[:8]))}{' …' if len(pages) > 8 else ''})",
                            "question": f"{title} 그림 쪽 판독해 줘"})
        return out[:6]

    _READ_WORDS = re.compile(r"판독|그림\s*쪽|이미지\s*쪽")

    def _looks_like_reading(q: str) -> bool:
        return bool(_READ_WORDS.search(q or ""))

    def _read_failed_note(docs: list[dict]) -> str:
        """읽지 못한(반입 실패) 문서가 있으면 문서마다 사유와 다시 올리는 법 — 에이전트가 엉뚱한 기술 문구로 끝나지 않고 담당자에게 알리게."""
        from zzaimy.app import read_failure as _rf
        lines = []
        for d in docs:
            inf = _rf.info(db, d) if d and d.get("status") == "failed" else None
            if inf:
                t_ = storage.title_of(d.get("filename") or "")
                how = inf["actions"][0]["label"] if inf.get("actions") else "다른 파일로 바꾸기"
                lines.append(f"「{t_}」 — {inf['label']}: {inf['hint']}(문서 화면의 「{how}」 또는 프로젝트 「문서 추가」로 다시 올림)")
        if not lines:
            return ""
        return ("올린 문서 가운데 읽지 못한 것이 있다 — 본문이 없어 근거로 쓸 수 없다. 담당자에게 사유를 알리고 다시 올려 달라고 한다(지어내지 않는다):\n"
                + "\n".join(lines[:6]))

    def _doc_outline(doc: dict, limit: int = 1800, per: int = 300) -> str:
        """이미 글이 읽힌 문서의 앞부분(차례·첫 조각들) — 판독할 그림 쪽이 없을 때 다음 걸음 재료로 건넨다."""
        try:
            rows = db.list_doc_chunks(int(doc["id"]))
        except Exception:
            rows = []
        out, n = [], 0
        for r in rows:
            t = re.sub(r"\s+", " ", str(r.get("content") or "")).strip()
            if not t:
                continue
            out.append(t[:per])
            n += len(out[-1])
            if n >= limit:
                break
        return "\n".join(out)

    def _read_named_document_result(session_id: int, doc: dict) -> tuple[bool, str, str]:
        """지목한 문서의 그림 쪽 판독 — (판독했나, 담당자·모델에게 줄 문장, 함께 보일 자료).
        판독하지 못한 경우(읽기 실패 문서·그림 쪽 없음·판독 꺼짐·오류)는 False — 이 문장은 요청을 끝내는 답이 아니라 다음 걸음 안내다(11-10 대화 172)."""
        title = storage.title_of(doc.get("filename") or "")
        failed = _read_failed_note([doc])
        if failed:                                          # 올릴 때 읽지 못한 문서 — 그림 쪽 판독 문제가 아니다(11-09 대화 166)
            return False, failed, ""
        fn = getattr(processor, "read_image_pages", None)
        if not fn:
            return False, f"「{title}」 판독 기능이 없습니다.", ""
        try:
            res = fn(db, int(doc["id"]))
        except Exception as e:
            return False, f"「{title}」 판독에 실패했습니다({_ko.reason(e)}).", ""
        if not res.get("read"):
            outline = _doc_outline(doc) if doc.get("status") == "reviewed" else ""
            if outline:                                     # 글이 이미 읽힌 문서 — 판독할 것이 없을 뿐, 내용은 쓸 수 있다
                return False, (f"「{title}」 은(는) 글이 이미 읽혀 있어 따로 판독할 그림 쪽이 없다 — 아래가 그 문서 앞부분이다. "
                               f"내용은 read_found·search 로 읽고, 양식으로 쓰려면 hwp_start {{form: \"doc:{int(doc['id'])}\"}} 로 연다."), outline
            return False, (f"「{title}」 에 판독할 그림 쪽이 없거나 판독 모델이 꺼져 있습니다. {res.get('reason') or ''}").strip(), ""
        return True, f"{_ko.quote(title, '의')} 그림 쪽 {res['read']}쪽(쪽 {', '.join(map(str, res['pages']))})을 판독해 조각 {res.get('chunks', 0)}개를 더했습니다. 이제 그 내용으로 작성을 요청할 수 있습니다.", ""

    def _read_named_document(session_id: int, doc: dict) -> str:
        """지목한 문서의 그림 쪽을 지금 판독한다(대화의 배경 작업 안에서 돈다 — 모델이 돌지 못한 대비 경로). 결과 문장을 돌려준다."""
        ok, text, outline = _read_named_document_result(session_id, doc)
        if not ok and outline:
            return text.split(" — 아래가")[0] + ". 이 문서의 내용으로 무엇을 할지 다시 말씀해 주세요(예: 「이 문서를 양식으로 새 보고서를 써 줘」)."
        return text

    def _project_evidence(session_id: int, q: str, limit: int = 6) -> list[dict]:
        """대화가 속한 프로젝트의 접수 문서·첨부에서 명령과 낱말이 겹치는 조각 — 명사 겹침으로 고른다(어휘 검색과 같은 키).

        기준 문서는 find_relevant 가 맡고, 여기서는 합본·계획서·현황표 같은 접수 문서의 doc_chunks 를 본다. 표 조각은 평문(text)으로."""
        from zzaimy.app.regulations import extract_nouns

        session_ = db.get_chat_session(session_id) or {}
        pid = int(session_["project_id"]) if session_.get("project_id") else None
        proj = db.get_project(pid) if pid else None
        doc_ids: list[int] = []
        if proj:
            doc_ids += [d["id"] for d in db.list_documents(proj["sector"], project_id=pid) if d.get("status") == "reviewed"]
        doc_ids += [int(f["doc_id"]) for f in db.list_files(kind="attachment", session_id=session_id) if f.get("doc_id")]
        doc_ids = [d for d in dict.fromkeys(doc_ids) if _viewer_sees(session_id, db.get_document(d) or {})]   # 열람 범위 안만
        # 명령이 문서를 지목하면("합본의 내용으로") 그 문서만. 아니면 지금 고치는 작업본의 원본 서식은 뺀다(작성방법 상자가 근거로 잡힌다)
        named = _project_doc_named(proj, session_id, q)
        if named is not None and named["id"] in doc_ids:
            doc_ids = [named["id"]]
        else:
            sources = {int(f["doc_id"]) for f in db.list_files(kind="google", session_id=session_id) if f.get("doc_id")}
            doc_ids = [d for d in doc_ids if d not in sources]
        if not doc_ids:
            return []
        q_nouns = extract_nouns(q)
        if not q_nouns:
            return []
        titles = {did: storage.title_of((db.get_document(did) or {}).get("filename") or "") for did in dict.fromkeys(doc_ids)}
        scored: list[tuple[float, dict]] = []
        from zzaimy.app.chunk_path import attach_paths

        for did in dict.fromkeys(doc_ids):
            for ch in attach_paths(db.list_doc_chunks(did)):
                text = ch.get("content") or ""
                if ch.get("kind") == "table":
                    try:
                        text = _aj.loads(text).get("text") or text
                    except Exception:
                        pass
                if len(text) < 40:
                    continue
                overlap = len(q_nouns & extract_nouns(text[:1500]))
                if overlap >= 2:
                    where = ch.get("path_text") or f"{ch.get('page_no') or ''}쪽"        # 제목 계층(breadcrumb)이 있으면 그것이 자리다
                    scored.append((overlap / (1 + len(text) / 2000), {"reg_title": titles[did], "heading": where,
                                                                       "content": text[:900], "doc_id": did, "origin": "프로젝트 문서"}))
        scored.sort(key=lambda x: -x[0])
        return [h for _, h in scored[:limit]]

    def _working_copy_source(session_id: int, session_: dict, q: str, purpose: str) -> dict | None:
        """이 대화 작업본의 원본 서식(문서함 문서). 장부(files google → doc_id)에서, 없으면 프로젝트의 양식 문서(하나뿐일 때) 또는
        질문이 지목한 문서. 못 찾으면 안내를 남기고 None — 여럿이면 고르는 선택지를 낸다."""
        src_doc_id = next((int(f["doc_id"]) for f in db.list_files(kind="google", session_id=session_id) if f.get("doc_id")), None)
        src = db.get_document(src_doc_id) if src_doc_id else None
        if src is not None and not _viewer_sees(session_id, src):
            src = None                                      # 열람 범위 밖 원본 서식은 쓰지 않는다
        proj_ = db.get_project(int(session_["project_id"])) if session_.get("project_id") else None
        if not src and proj_:
            forms = [d_ for d_ in db.list_documents(proj_["sector"], project_id=int(proj_["id"]))
                     if d_.get("kind") == "form" and d_.get("status") == "reviewed" and _viewer_sees(session_id, d_)]
            if len(forms) == 1:
                src = forms[0]
            elif len(forms) > 1:
                _set_options(session_id, [{"kind": "pick", "text": f"{_ko.quote(_ko.clip(storage.title_of(d_.get('filename') or ''), 24), '으로')} 작성", "question": f"{_ko.quote(storage.title_of(d_.get('filename') or ''), '으로')} {q}"} for d_ in forms[:4]])
                db.add_chat(session_id, "assistant", f"어느 양식으로 {purpose}지 골라 주세요.")
                return None
            named = _project_doc_named(proj_, session_id, q)
            if named is not None:
                src = named
        if not src:
            db.add_chat(session_id, "assistant", f"이 작업본의 원본 서식(문서함 문서)을 찾지 못해 {purpose} 수 없습니다. 문서함에서 '이 문서로 작업'을 다시 골라 주세요.")
        return src

    app.state.working_copy_source = _working_copy_source

    _EDIT_CONSENT = r"고쳐|수정|바꿔|정리|지워|삭제|맞춰|넣어|빼|추가|편집|다듬|손봐|손질|매만|보기\s*좋게|늘려|줄여|채워|써\s*줘|작성"   # 문서를 바꾸는 도구 — 담당자 요청 글에 이 뜻이 있을 때만
    _EXPORT_CONSENT = r"내보내|한글\s*파일|hwp|제출본|완성본|출력용|파일로\s*저장|내려\s*받|다운"
    _DOWNLOAD_CONSENT = r"내보내|내려\s*받|다운|받을\s*수|파일로|한글\s*파일|hwpx?|pdf|워드|word|docx|제출본|완성본"

    def _hwp_export_links(session_id: int, hw, a: dict) -> str:
        """기안기 작업본 내려받기 단추(hwpx·hwp·pdf·docx) — 고른 형식이 먼저. 받는 순간 공동 편집 칸 글까지 담는다(/hwp/{fid}/export)."""
        from zzaimy.app import webhwp as _whx
        from zzaimy.app import webhwp_export as _wex
        fid = hw.fid()
        f = _whx.get(db, fid) if fid else None
        if not f:
            return "이 대화에 이어진 한글 작업본이 없다 — 먼저 hwp_forms → hwp_start 로 작업본을 만든다."
        fmt, opts_ = _wex.download_options(int(fid), str(a.get("format") or "hwpx"))
        _set_options(session_id, opts_)
        title = storage.title_of(f.get("name") or "") or "작업본"
        return (f"「{title}」 을 {_wex.FORMATS[fmt][3]} 파일로 받을 수 있게 했습니다. 아래 단추를 누르면 지금 저장된 내용(함께 편집한 칸 글 포함)으로 내려받습니다. "
                "다른 형식이 필요하면 옆 단추를 누르세요.")
    _COPY_CONSENT = r"작업본"
    _REWRITE_CONSENT = r"다시|새로|고쳐|수정|바꿔|보완|보강"

    def _wants_doc_change(session_id: int, q: str) -> bool:
        """대비 경로가 문서를 만들거나 고치는 갈래로 가도 되는가 — 에이전트 도구·편집 계획(이름 바꾸기·옮기기)의 동의 관문과 같은 패턴.
        담당자가 그 뜻을 부정했으면(「문서는 고치지 말고」) 다른 낱말이 있어도 고치지 않는다. 아니면 질문으로 보고 답만 한다."""
        from zzaimy.app import asks as _asks
        from zzaimy.app import doc_agent, gdocs_agent

        pats = (_EDIT_CONSENT, _REWRITE_CONSENT, _EXPORT_CONSENT, _COPY_CONSENT, _WORK_WORDS.pattern,
                gdocs_agent._RENAME_CUE.pattern, gdocs_agent._MOVE_CUE.pattern)
        if any(re.search(p_, q or "") and not doc_agent.consented(p_, q) for p_ in pats):
            return False                                         # 고치지 말라는 말이 있다
        if any(doc_agent.consented(p_, q) for p_ in pats):
            return True
        pend = _asks.pending(db, session_id)
        return _looks_like_drafting(q) or bool(pend and _asks.parse_pairs(q, [a["name"] for a in pend]))

    _agent_notes: dict[int, str] = {}                      # 에이전트가 찾은 근거 — 절 쓰기 재료에 덧붙인다(대화별, 쓰기 동안만)
    # 담당자가 물었던 값을 알려 줬을 때 — 기억만 하고 끝내지 않고 문서에 넣은 뒤 하던 일을 잇는다(값만 받고 멈추던 일, 11-10)
    _APPLY_GIVEN = ("받은 값이 들어갈 칸·절이 작업본에 있으면 지금 넣는다(칸은 hwp_fill, 이미 쓴 절은 그 값을 반영해 고쳐 쓰기). "
                    "담당자 글이 값 답만이면 그 값을 넣은 뒤 앞서 하던 일(작업 메모의 남은 일·남은 빈 절)을 이어 가고, 기억만 하고 끝내지 않는다.")

    QA_LOOK_MAX = int(os.environ.get("ZZAIMY_AGENT_QA_LOOK", "4"))       # 작업본 없는 질문의 찾기·이어 읽기 몫(넘으면 답하라고 돌려보냄)
    SEARCH_RUN_MAX = int(os.environ.get("ZZAIMY_AGENT_SEARCH_RUN", "6"))   # 쓰기 없이 이어 찾기 상한(넘으면 쓰기로 돌려보냄)
    _TOOL_LABELS = {"search": "근거 찾기", "read_found": "문서 읽기", "write_section": "절 쓰기", "hwp_write": "절 쓰기", "hwp_fill": "칸 채우기",
                    "hwp_forms": "양식 찾기", "hwp_start": "작업본 만들기", "hwp_switch": "작업 문서 바꾸기", "hwp_form_create": "양식 만들기", "hwp_fields": "칸·절 보기", "answer_question": "답하기", "calc": "셈하기",
                    "ask_user": "묻기", "finish": "마무리", "create_document": "문서 만들기", "hwp_style": "표 서식", "hwp_tables": "표 보기",
                    "delegate_section": "절 나눠 쓰기", "hwp_revise": "고쳐 쓰기",
                    "collect_facts": "실적 모으기", "aggregate_facts": "실적 집계"}

    def _cb_used() -> dict:
        """이번 요청에서 내 Claude 가 처리한 호출 수 — 없으면 빈 dict(교내 모델만 썼다)."""
        try:
            from zzaimy.app import claude_bridge as _cbm
            return _cbm.take_used(_cbm.USER.get())
        except Exception:
            return {}

    def _tool_label(name: str) -> str:
        return _TOOL_LABELS.get(name, name or "생각")

    def _run_doc_agent(session_id: int, q: str, owner: str, project: dict | None, scope: dict, scope_msg: str, data_dir: Path,
                       attachment_text: str | None, criteria: list[int] | None, r) -> bool:
        """Writer 가 도구를 골라 요청을 처리한다(app/doc_agent). 처리했으면 True — 모델이 못 돌았고 아무것도 남기지 않았으면 False(기존 경로)."""
        import inspect as _insp

        from zzaimy.app import asks as _asks
        from zzaimy.app import chat_documents, doc_agent, drafting, form_choice, section_context
        from zzaimy.app import project_rules as _prules
        from zzaimy.app.access_guard import reg_kwargs as _reg_kwargs
        from zzaimy.app.regulations import extract_nouns, find_relevant
        from zzaimy.generate.client import VllmClient
        from zzaimy.ingest import gdocs as _gd

        try:
            client = VllmClient(role="answer")
        except Exception:
            return False
        from zzaimy.app import llm_budget as _lb_agent
        try:
            _ctx_len_agent = _lb_agent.work_len(client)          # 대화 기억에 쓰는 몫은 이 모델의 문맥 한도 기준
        except Exception:
            _ctx_len_agent = _lb_agent.DEFAULT_CONTEXT
        before = db.last_chat_id(session_id)
        _before_id = max([int(m_["id"]) for m_ in db.list_chats(session_id, limit=1)] or [0])
        crit_ids = _scoped_criteria(session_id)
        mats_box: dict = {}
        # 입력은 채팅이 먼저 — 물어 둔 값에 「이름: 값」(쌍점) 꼴로 답한 글은 모델 해석 없이 바로 기억한다(칸에 적어 보낸 값과 같은 길).
        # 「이름: 확인 필요」 는 그 자리를 「확인 필요」 로, 「이름: 자료 값」 은 자료 제안 값으로(asks.norm_answers).
        # 「이름은 …이야」 처럼 말로 한 답은 끝말이 값에 섞일 수 있어 모델이 remember_values 로 값만 떼어 넣는다
        told_now: dict = {}
        foreign_of: dict[int, str] = {}                          # 프로젝트 문서마다 다른 사업 이름(같은 사업·모름은 빈 글)
        _pend0 = _asks.pending(db, session_id)
        if _pend0:
            _sess0 = db.get_chat_session(session_id)
            _pairs0 = _asks.parse_pairs(q, [a_["name"] for a_ in _pend0])
            _pairs0 = {k_: v_ for k_, v_ in _pairs0.items()
                       if re.search(rf"(?:^|[\n;,])\s*{re.escape(k_)}\s*[:：]", q) and len(re.sub(r"\s+", "", v_)) >= 2}
            told_now = _asks.norm_answers(db, _sess0, _pairs0)
            if told_now:
                _asks.remember(db, _sess0, told_now, global_ok=_session_viewer(session_id)[1] == "dev")
                _asks.set_pending(db, session_id, [a_ for a_ in _pend0 if a_["name"] not in told_now])

        def link() -> dict:
            return chat_documents.binding(db, session_id, owner) or {}

        # 편집기를 웹 한글 기안기로 고른 사람(또는 이미 한글 작업본이 이어진 대화) — 같은 흐름, 쓰기 도구만 한글(webhwp_agent)
        from zzaimy.app import webhwp_agent as _wa
        hw = (_wa.HwpTools(db, Path(db_path).parent, session_id, owner, (accounts.get(owner, {}) or {}).get("dept", "") if password is not None else "",
                           project, lambda: _project_doc_candidates(project, session_id))
              if (_webhwp.editor_of(db, owner) == "webhwp" or _wa.bound(db, session_id)) and not link().get("doc") else None)
        if hw is not None and project and project.get("id"):
            # 프로젝트의 다른 작업본으로 바꾸기는 대화 주인이 이 프로젝트를 고칠 수 있을 때만(담당자·함께 작업, 관리자) — 읽기만 공유는 아니다
            from zzaimy.app import project_access as _pacc
            _acct = accounts.get(owner, {}) or {}
            _odept = ((accounts.get(project.get("owner") or "", {}) or {}).get("dept") or "").strip()
            _share = _pacc.shares(db, project, _odept)
            hw.project_edit = (_acct.get("role") == "dev" or project.get("owner") == owner
                               or (not _share.get("implicit") and _pacc.can_write(_pacc.access(project, user=owner, role=_acct.get("role", ""), dept=_acct.get("dept", "") or "",
                                                                                           also=tuple(_extra_depts(owner)), share=_share))))

        def mats():
            if "m" not in mats_box:
                sources = {int(f["doc_id"]) for f in db.list_files(kind="google", session_id=session_id) if f.get("doc_id")}
                mats_box["m"] = drafting.Materials(db, project, sources, find_relevant, extract_nouns,
                                                   db.chunks_for_docs(crit_ids) if crit_ids else [], visible=lambda d_: _viewer_sees(session_id, d_), scope=scope, criteria_ids=crit_ids,
                                                   sink=_chat_sources.setdefault(session_id, []),
                                                   form_sources=(lambda: _wa.past_template_ids(db, hw.fid())) if hw is not None else None,
                                                   session_id=session_id)
            return mats_box["m"]

        def sections() -> list[dict]:
            lk = link()
            if not lk.get("doc"):
                return []
            try:
                return _gd.get(lk["account"], lk["doc"])["sections"]
            except Exception:
                return []

        def find_section(name: str) -> dict | None:
            name = (name or "").strip().strip("「」")
            secs = [x for x in sections() if x.get("index", 0) > 0]
            num = section_context.split_number(name)[0]
            for pred in (lambda x: x["heading"].strip() == name,
                         lambda x: bool(num) and section_context.split_number(x["heading"])[0] == num and name in x["heading"],
                         lambda x: bool(num) and section_context.split_number(x["heading"])[0] == num,
                         lambda x: name and name in x["heading"]):
                hit = next((x for x in secs if pred(x)), None)
                if hit:
                    return hit
            return None

        def state() -> str:
            lines = [f"프로젝트: {project['name'] if project else '(없음 — 일반 대화)'}"]
            _rules_ = _prules.block(db, project)                 # 이 프로젝트 작성 원칙(대화에서 저장·화면에서 추가) — 걸음마다 다시 읽어 방금 저장한 것도 든다
            if _rules_:
                lines.append(_rules_)
            docs = _project_doc_candidates(project, session_id)
            if project or docs:
                # 열거나 판독할 문서는 이 제목으로 짚는다(open_project_document·read_document). 양식은 작성 서식, 판독 대기는 그림 쪽이 남은 문서
                # 찾을 곳도 함께 — 기준 문서는 search source=criteria, 프로젝트 접수 문서는 source=project 로 찾힌다
                proj_ids = {int(d["id"]) for d in mats().past_docs()}
                rows_ = []
                for d in docs[:16]:
                    where = ("criteria" if int(d["id"]) in crit_ids else "project" if int(d["id"]) in proj_ids
                             else "양식" if d.get("kind") == "form" else "찾기 대상 아님")
                    tags = [where] + (["그림 쪽 판독 전"] if _unread_pages(d) else [])
                    if int(d["id"]) not in foreign_of:          # 걸음마다 상태를 다시 짜므로 문서마다 한 번만 본다
                        foreign_of[int(d["id"])] = _asks.source_program(db, db.get_chat_session(session_id),
                                                                        {"doc_id": d["id"], "title": storage.title_of(d.get("filename") or "")})[0]
                    other_ = foreign_of[int(d["id"])]
                    if other_:
                        tags.append(f"다른 사업 「{other_[:30]}」 · 참고만, 이 사업의 값으로 쓰지 않음")
                    up_ = storage.title_of(str(d.get("uploaded_as") or ""))
                    if up_ and up_ != storage.title_of(d.get("filename") or ""):
                        tags.append(f"올린 파일 「{up_[:40]}」")
                    if d.get("same_files"):
                        tags.append("같은 파일을 다른 이름으로도 올림: " + "·".join(f"「{storage.title_of(x)[:30]}」" for x in d["same_files"][:3]))
                    rows_.append(f"「{storage.title_of(d.get('filename') or '')[:50]}」({', '.join(tags)})")
                lines.append("프로젝트 문서(괄호 안은 search 의 source): " + (", ".join(rows_) or "(없음)")
                             + (f" … 외 {len(docs) - 16}개(모두 {len(docs)}개 — 여기 안 보인 문서도 search·collect_facts 가 다 다룬다)" if len(docs) > 16 else ""))
                twins_ = [f"「{storage.title_of(x)[:30]}」=「{storage.title_of(d.get('filename') or '')[:30]}」(문서 {d['id']})"
                          for d in docs[16:] for x in (d.get("same_files") or [])[:3]]
                if twins_:
                    # 목록 16개 밖의 같은 내용 파일 — 위 꼬리표가 안 보여 그림 하나를 「내용을 모르는 파일」 로 여겼다(12-24 1224b 요청 2)
                    lines.append("같은 내용이라 한 문서로 이은 파일(내용·그림이 같다 — 따로 찾지 않는다): " + ", ".join(twins_[:8]))
                from zzaimy.app import fact_ledger as _fl_st
                _fst = _fl_st.status_line(db, session_id)
                if _fst:
                    lines.append(_fst)
                if project and hw is not None:
                    # 그림 파일은 올린 이름으로 — 반입이 이름을 그림 속 글로 바꾸고, 같은 그림을 전에 들였으면 그쪽 문서에 이어져 목록에 안 보였다(11-13 5차:
                    # 「image_002.png 가 프로젝트에 없다」 고 넣지 않음). hwp_picture image 에 이 이름을 그대로 쓴다
                    pics_ = []
                    for d in db.list_documents(project_id=int(project["id"]), light=True):
                        if not _viewer_sees(session_id, d):             # 열람 범위 밖 문서는 이름도 보이지 않는다(문서 목록·검색과 같은 규칙)
                            continue
                        try:
                            nm_ = (json.loads(d.get("identity") or "{}") or {}).get("original_filename") or d.get("filename") or ""
                        except ValueError:
                            nm_ = d.get("filename") or ""
                        if re.search(r"\.(png|jpe?g|gif|bmp|tiff?)$", str(nm_), re.I):
                            pics_.append(str(nm_))
                    if pics_:
                        pics_ = sorted(set(pics_))
                        lines.append(f"프로젝트에 올린 그림 파일 {len(pics_)}개(hwp_picture 의 image 에 이 이름 그대로): " + ", ".join(pics_[:90]))
                        try:
                            # 자료가 그림 이름으로 자리를 짚은 곳 — 그림 속 글보다 이것이 넣을 자리의 근거다(12-26 v4 1226 요청 2)
                            fm_ = mats().figure_mentions(pics_[:90])
                            if fm_:
                                lines.append("자료에 그림 이름이 나오는 곳(그 자료의 절이 그림 자리다 — read_found 로 그 줄을 읽고 넣는다): "
                                             + "; ".join(f"{k} → " + ", ".join(f"《{t_}》" for t_ in v[:3]) for k, v in list(fm_.items())[:20]))
                        except Exception:
                            pass
                if project and not crit_ids:
                    lines.append("이 프로젝트에 이어진 기준 문서가 없다 — 공고·지침도 프로젝트 문서에 있으면 source=project 로 찾는다.")
            if attachment_text:
                if len(attachment_text) <= 4000:
                    # 짧은 첨부는 전문을 — 검색에 걸린 앞 조각만 보고 써서 메모의 서비스 이름·첫날 일정을 「메모에 없다」 며 뺐다(12-03 23차 C)
                    lines.append(f"이번 메시지 첨부 글 전문({len(attachment_text)}자, 담당자가 준 자료 — 내용 근거):\n" + attachment_text.strip())
                else:
                    lines.append(f"이번 메시지 첨부: 있음({len(attachment_text)}자) — 필요한 부분은 search·read_found 로 읽는다")
            # 이 대화에 올린 파일 — 이름과 번호(그림은 hwp_picture image 에 file:<번호>). 사진 4장을 함께 올렸는데 목록이 없어
            # 「사진 파일 이름을 알려 달라」고 되물었다(12-02 실사용 시험). 최근 올린 것부터
            try:
                att_ = list(reversed(db.list_files(kind="attachment", session_id=session_id, limit=30)))   # 최근 30개, 올린 차례로
            except Exception:
                att_ = []
            if att_:
                pics_a = [f"{f_.get('name')}(file:{f_['id']})" for f_ in att_ if re.search(r"\.(png|jpe?g|gif|bmp|tiff?)$", str(f_.get("name") or ""), re.I)]
                docs_a = [f"{f_.get('name')}" + (f"(doc:{f_['doc_id']})" if f_.get("doc_id") else "") for f_ in att_ if f_.get("name")
                          and not re.search(r"\.(png|jpe?g|gif|bmp|tiff?)$", str(f_.get("name") or ""), re.I)]
                if docs_a:
                    lines.append("이 대화에 올린 문서 파일: " + ", ".join(docs_a[-12:]))
                if pics_a:
                    lines.append(f"이 대화에 올린 그림 파일 {len(pics_a)}개(hwp_picture image 에 file:번호 목록으로, 여럿이면 layout 격자): " + ", ".join(pics_a[-24:]))
            lk = link()
            if hw is not None:
                lines += hw.state_lines()
            elif lk.get("doc"):
                secs = [x for x in sections() if x.get("index", 0) > 0]
                rows = [f"  {x['heading'][:50]} — {'쓸 수 있음' if drafting.writable(x) else '장 제목'}"
                        f"{', 비어 있음' if drafting.writable(x) and drafting.is_unfilled(x) else (', 작성됨' if drafting.writable(x) else '')}"
                        for x in secs[:70]]
                lines.append(f"연결된 문서: 있음({len(secs)}절)\n" + "\n".join(rows))
            else:
                cands = _form_candidates(session_id, project, q)
                lines.append("연결된 문서: 없음. 만들 때 고를 양식 후보:\n" + form_choice.render_candidates(cands))
            if told_now:
                lines.append("이번 요청에서 담당자가 채팅으로 알려 준 값(이미 기억함 — remember_values 다시 하지 않는다): "
                             + ", ".join(f"{k_}: {v_[:40]}" for k_, v_ in told_now.items()) + ". " + _APPLY_GIVEN)
            from zzaimy.app import chat_preview as _cp_s
            picked_ = _cp_s.chosen(db, session_id)
            if picked_:
                lines.append("담당자가 고른 것(확정 — 다시 묻지 않는다. 아직 문서에 반영하지 않았으면 이 값을 도구 인자로 써서 반영한다):\n"
                             + _cp_s.state_lines(picked_))
            pend = _asks.pending(db, session_id)
            if pend:
                sug_ = _asks.suggestions(db, db.get_chat_session(session_id))

                def _tag(a_: dict) -> str:
                    k_ = _asks.norm_kind(a_.get("kind")) or "갈래 모름"
                    extra_ = (" · 자료 제안 있음, 담당자 확인 대기" if a_["name"] in sug_
                              else " · 이번 요청에서 자료에서 못 찾음 — 더 찾지 않는다" if a_["name"] in gave_up else "")
                    return f"{a_['name']}({k_}{extra_})"
                lines.append("아직 담당자에게 받지 못한 값: " + ", ".join(_tag(a) for a in pend[:10])
                             + " — 이번 요청에 필요한 값만 다룬다. 사실 값만 search 로 찾고(프로젝트 문서, 지난 자료는 library), 이 사업 문서의 결과에 그대로 있으면 "
                               "바로 다음 걸음에 resolve_from_evidence 로 출처와 함께 남긴다. 결정 값(담당자가 정할 목표·계획)은 찾지 않고 묻는다.")
            # 대화 기억 — 작업 메모(목표·결정·진행·남은 일) + 문맥 한도 몫만큼의 최근 대화(chat_memory). 지금 요청은 따로 들어간다
            from zzaimy.app import chat_memory as _cm
            from zzaimy.app.responder import strip_reasoning as _strip_r
            _last = db.list_chats(session_id, limit=1)
            memo_, hist = _cm.window(db, session_id, int(_ctx_len_agent * 0.5), exclude_ids={int(m_["id"]) for m_ in _last if m_.get("role") == "user"})
            if memo_:
                lines.append(_cm.block(memo_))
            if hist:
                lines.append("최근 대화(맥락일 뿐 근거가 아니다 — 여기의 사실을 쓰려면 search 로 다시 확인):\n" + "\n".join(f"  [{m_['role']}] {_strip_r(m_['content'] or '')[:600]}" for m_ in hist))
            return "\n".join(lines)

        notes: list[str] = []                                   # 에이전트가 찾은 근거 — 절 쓰기 재료로 넘긴다
        search_misses: dict[str, int] = {}                      # 값마다 이번 요청에서 찾았지만 못 찾은 횟수
        gave_up: set[str] = set()                               # 세 번 못 찾아 이번 요청에서는 더 찾지 않는 값
        lead_checked = {"done": False}                         # 끝내기 전 앞부분 자리표시 되짚기 — 요청마다 한 번
        finish_checked = {"done": False}
        held_finish = {"text": ""}                                # 되짚기 전 끝내는 말 — 다시 낸 말이 짧은 덧말이면 앞 말을 살린다
        length_checked: list[bool] = []                         # 요청 분량(한 쪽·N자)보다 짧게 쓰고 끝내기 — 한 번 되짚는다
        empty_checked = {"done": False}                        # 빈 절을 다 남긴 채 끝내려 할 때 이어 쓰기 되짚기 — 요청마다 한 번                       # 끝내는 말의 절 수가 문서 기록과 다를 때 되돌리기 — 요청마다 한 번
        try:                                                     # 이번 요청에서 문서를 새로 열었거나 고쳤을 때만 되짚는다(지우기만 하다 0곳인 요청까지 막지 않게 — 11-09 대화 165)
            lead_start = {"fid": hw.fid() if hw is not None else None, "writes": int(getattr(hw, "writes", 0) or 0)}
        except Exception:
            lead_start = {"fid": None, "writes": 0}
        lint_checked = {"done": False}                          # 끝내기 전 품질 점검(webhwp_lint) — 요청마다 한 번, 이번에 새로 생긴 것만
        sums_checked = {"done": False, "tables": set()}         # 이번 요청에서 고친 표의 합계 셈 — 끝내기 전 한 번(12-23 v4 재회차 요청 40)

        def _lint_now() -> dict:
            from zzaimy.app import webhwp_lint as _lint
            try:
                f_ = _webhwp.get(db, hw.fid()) if hw is not None and hw.fid() else None
                return _lint.issues(Path(f_["path"]).read_bytes()) if f_ else {}
            except Exception:
                return {}
        lead_start["lint"] = _lint_now() if lead_start.get("fid") else None
        try:
            lead_start["filled"] = hw.filled_sections(hw.fid()) if hw is not None and hw.fid() else set()
        except Exception:
            lead_start["filled"] = set()
        try:                                                    # 절마다 쓴 글 — 이미 채운 절에 이어 쓴 것(1.1 뒤 1.2)도 「이번에 쓴 절」 로 잡는다
            _w0 = _webhwp.meta(db, hw.fid()).get("written") if hw is not None and hw.fid() else {}
            lead_start["written"] = dict(_w0) if isinstance(_w0, dict) else {}
        except Exception:
            lead_start["written"] = {}
        gap_checked = {"done": False}                           # 이번에 채운 표에 남은 빈 칸 필드 되짚기 — 요청마다 한 번
        plan_checked = {"done": False}                          # 이번에 쓴 절의 자료 도식 계획 되짚기 — 요청마다 한 번

        def _lead_placeholders() -> list[str]:
            """연결된 한글 작업본 앞부분 줄 가운데 자리표시(○○·000·20○○ 꼴)가 남은 줄, 그리고 표에 남은 양식 자리
            (고르지 않은 □ 체크 칸·「0 개 / 0 명」 같은 자리표시 숫자 — 12-07 캡스톤 대화 947)."""
            if hw is None or not hw.fid():
                return []
            try:
                from zzaimy.app import webhwp_edit_ops as _eo_l
                f_ = _webhwp.get(db, hw.fid())
                raw_l = Path(f_["path"]).read_bytes() if f_ else b""
                lines_ = _wa.lead_lines(raw_l) if raw_l else []
                # 표는 이번 요청에서 바뀐 표만 — 자율성과지표 요청 끝에 Ⅰ장 정원 감축 표의 「0명」 을 채우러 갔다(12-13 v4 회차 12 요청 34)
                sb_l = getattr(hw, "start_bytes", None)
                only_ = _eo_l.changed_tables(sb_l[1], raw_l) if raw_l and sb_l and sb_l[0] == hw.fid() and sb_l[1] else None
                boxes_ = _eo_l.form_leftovers(raw_l, only=only_) if raw_l else []
            except Exception:
                return []
            return ([x for x in lines_ if _PLACEHOLDER.search(x)][:8] + boxes_)[:12]

        qa_look = {"n": 0}                                     # 작업본 없는 질문에서 찾기·이어 읽기 수 — 답이 늦게 시작하지 않게(11-25)
        search_run = {"n": 0}                                  # 쓰기 없이 이어진 찾기 수 — 찾기만 되풀이하다 걸음 한도를 다 쓰지 않게(11-08 시연: 18분 찾기만, 절 0)
        found: list[dict] = []                                  # 같은 근거를 조각으로 — 질문 답에 첫 근거로 넘긴다
        found_docs: dict[int, dict] = {}                        # 이번 요청의 search 결과에 나온 문서 — read_found 가 읽을 수 있는 것만
        own_told: dict[str, bool] = {}                          # 「일반」 으로 보낸 요청에서 문서함·규정 찾기를 한 번 알렸나
        searched_src: set[str] = set()                          # 이번 요청에서 찾아본 곳(project·criteria·library·rules)
        ask_gate: list[bool] = []                               # 묻기 전 지난 자료 찾기 안내 — 한 요청에 한 번
        ask_rule_q: list[bool] = []                             # 작업 문서 없는 묻는 말 — 되묻기 전에 답하기 안내, 한 요청에 한 번
        ask_empty: list[bool] = []                              # 빈 절을 남긴 채 사실 값을 묻기 — 먼저 쓰라고 한 번 돌려보낸다
        calc_vals: set = set()                                  # 코드가 셈한 값 — 다음 calc 식의 근거
        calc_hint: list[bool] = []                              # 마지막 calc 가 시점·기간 정의 알림을 냈다 — 다음 찾기는 찾기 한도에서 뺀다
        calc_hint_followed: list[bool] = []                     # 알림 뒤 찾기를 했다 — 다시 셈하지 않고 답하면 한 번 돌려보낸다
        calc_lines: list[str] = []                              # 셈 도구(calc) 결과 — 답 작성기에 「코드가 셈한 값」으로 넘긴다(12-31)
        answer_bounced: list[bool] = []                         # 작업본에 쓴 요청을 answer_question 으로 끝내기 — 한 번 돌려보낸다
        ask_done: list[bool] = []                               # 쓴 것을 알리지 않고 묻기만 하는 글 — 한 번 돌려보낸다

        def asks_in(query: str) -> list[dict]:
            """이 검색어가 다루는 받지 못한 값 — 값 이름의 낱말이 검색어에 모두 있을 때(값마다 찾기 횟수를 세는 데 쓴다)."""
            out_ = []
            for a_ in _asks.pending(db, session_id):
                words_ = [w for w in a_["name"].split() if len(w) >= 2] or [a_["name"]]
                if all(w in query for w in words_) or sum(1 for w in _asks.ask_keys(a_["name"]) if len(w) >= 2 and w in query) >= 2:
                    out_.append(a_)
            return out_

        def _work_hits(query: str, k: int = 3) -> list[dict]:
            """이 대화에 이은 한글 작업본들의 칸·절 글 가운데 검색어 낱말이 든 것 — 작업본 이름과 칸 이름을 제목으로."""
            from zzaimy.app import webhwp_write as _ww
            words = {w for w in (extract_nouns(query) or ()) if len(w) >= 2}
            if not words:
                return []
            scored = []
            for fid_ in _wa.files_of(db, session_id):
                f_ = _webhwp.get(db, fid_)
                if not f_:
                    continue
                try:
                    fl_ = _ww.fields(Path(f_["path"]).read_bytes())
                except Exception:
                    continue
                name_ = storage.title_of(Path(f_["path"]).name)
                for x in fl_:
                    t_ = str(x.get("text") or "").strip()
                    if len(t_) < 40:
                        continue
                    # 아직 안 쓴 칸(양식 예시 ○○·자리표시, 「확인 필요」 뿐인 글)은 근거가 아니다 — 빈 작업본 자신이 근거로 섞여 나오던 일(11-10 대화 187)
                    if _wa._placeholder(t_) or len(re.sub(r"\[?확인\s*필요\]?|[\s\-·:|]", "", t_)) < 20:
                        continue
                    n_ = sum(1 for w in words if w in t_) + sum(1 for w in words if w in str(x.get("name") or ""))
                    if n_:
                        scored.append((-n_, {"title": f"작업본 {name_} · {str(x.get('name') or '').split(':', 1)[-1]}", "text": t_,
                                             "note": "이 대화의 한글 작업본"}))
            return [h for _n, h in sorted(scored, key=lambda z: z[0])][:k]

        def qa_budget() -> None:
            """작업본이 없고 쓰기 요청도 아닌 질문 — 찾기·이어 읽기가 QA_LOOK_MAX 를 넘으면 찾은 근거로 답하라고 한 번(더 넘으면 한 번 더) 돌려보낸다.
            11-25 운영 잼: 「출장비 정산 절차」 질문에서 찾기·읽기 11번(85초) 뒤에야 답을 쓰기 시작했다. 찾은 근거가 없으면 막지 않는다."""
            if (hw is not None and hw.fid()) or _looks_like_drafting(q) or not found:
                return
            if calc_hint:
                # 셈 도구가 「기간 정의를 찾아 확인하라」 고 한 뒤의 찾기는 세지 않는다 — 찾기 한도에 막혀
                # 학기 정의를 못 찾고 짐작한 54개월로 답했다(12-31 재현 4244)
                calc_hint.clear()
                calc_hint_followed.append(True)
                return
            qa_look["n"] += 1
            if qa_look["n"] in (QA_LOOK_MAX + 1, QA_LOOK_MAX + 4):
                raise doc_agent.Retry(f"질문에 답하는 요청인데 찾기·읽기를 {qa_look['n'] - 1}번 했다 — 담당자가 답을 기다린다. "
                                      "지금까지 찾은 근거로 answer_question 을 부른다(근거에 없는 대목은 답에서 「확인되지 않는다」 고 밝힌다). "
                                      "꼭 필요한 문서가 하나 더 있을 때만 한 번 더 찾는다.")

        def _with_rule_hits(query: str, hits: list[dict]) -> list[dict]:
            """문서함 찾기에 규정 색인의 센 근거(약함 표시 없는 것) 둘까지를 함께 — 문서함 결과 둘 뒤에 끼운다.
            사업 지침·공고·기본계획·작성 지침 같은 기준 문서는 규정 색인에만 있고 문서함(사업 문서 색인)에는 없다(두 색인은 따로 둔다, 절대 규칙 6).
            질문에 답하는 요청에서 에이전트가 문서함만 찾다가 「2013 기술사관육성사업 지침」·사업 공고문의 답 조각을 끝내 못 봤다 — 12-28 규정 QA
            검색누락 43건 중 10건은 그 문서함 검색어를 규정 색인에 대면 정답 조각이 2위 안에 센 근거로 나왔다. 절 쓰기·작업본이 있는 요청에서는 하지 않는다."""
            try:
                from zzaimy.app.responder import prefer_current as _pc
                kw_ = _reg_kwargs(scope)
                got_ = [h for h in find_relevant(db, query, top_k=2, **kw_) if not h.get("weak_evidence")]
                got_ = _pc(db, got_, scope_kw=kw_) if got_ else []
            except Exception:
                return hits
            seen_ = {(h.get("doc_id"), (h.get("text") or "")[:80]) for h in hits}
            rule_ = [{"title": h.get("reg_title") or "규정", "text": h.get("content") or "", "doc_id": h.get("doc_id"),
                      "note": " · ".join(x for x in ((h.get("heading") or "").strip(), "규정·지침 색인") if x), "rule": True}
                     for h in got_ if (h.get("doc_id"), (h.get("content") or "")[:80]) not in seen_]
            return hits[:2] + rule_ + hits[2:] if rule_ else hits

        def t_search(a: dict) -> str:
            src, query = str(a.get("source") or "library"), str(a.get("query") or "").strip()
            if not query:
                return "query 가 비었다."
            qa_budget()
            search_run["n"] += 1
            if search_run["n"] > SEARCH_RUN_MAX:
                search_run["n"] = 0
                raise doc_agent.Retry(f"쓰기 없이 찾기를 {SEARCH_RUN_MAX}번 넘게 했다 — 찾기는 충분하다. 지금까지 찾은 근거로 할 일을 한다: "
                                      "절을 채우는 요청이면 빈 절을 delegate_section(절마다 맡은 쪽이 다시 찾는다)이나 hwp_write 로 쓰고, "
                                      "자료에 없는 수치는 「확인 필요」 로 둔 뒤 끝에 묻는다. 질문이면 answer_question.")
            if (scope or {}).get("own_only") and src in ("library", "rules") and not own_told.get(src):
                # 막지 않고 한 번 알린다 — 「일반」 은 대개 이 대화 첨부로 쓰라는 뜻이지만, 요청이 문서함·규정을 짚었으면 다시 찾으면 된다(12-02)
                own_told[src] = True
                raise doc_agent.Retry("담당자가 「일반」 이나 RAG 범위 「이 대화·프로젝트 자료」 로 보냈다 — 대개 이 대화에 올린 첨부·작업본·프로젝트 문서를 근거로 쓰라는 뜻이다. 요청이 문서함·규정·지난 자료를 "
                                      "따로 짚지 않았으면 첨부·작업본(source=project, 요청 글)으로 하고, 짚었으면 같은 검색을 다시 하면 찾는다.")
            searched_src.add(src)
            targets = asks_in(query)
            if targets and all(_asks.norm_kind(x.get("kind")) == _asks.DECISION for x in targets):
                raise doc_agent.Retry("이 검색어는 결정 값(" + ", ".join(f"「{x['name']}」" for x in targets)
                                      + ")을 찾는다 — 결정 값은 담당자가 정하므로 자료에서 찾지 않는다. 쓰기·고쳐 쓰기 요청이면 그 값 자리만 「확인 필요」 로 두고 "
                                      "지금 근거로 절을 쓴다(hwp_write·delegate_section). 아니면 ask_user 로 묻거나 다른 걸음을 고른다.")
            if targets and all(x["name"] in gave_up for x in targets):
                raise doc_agent.Retry("이 값(" + ", ".join(f"「{x['name']}」" for x in targets)
                                      + ")은 이번 요청에서 세 번 찾아도 자료에 없었다 — 더 찾지 말고 다른 값으로 넘어가거나 ask_user·finish.")
            if src == "rules":
                # 문서 번호·조항 표제도 함께 — 없으면 답의 출처 링크가 열리지 않고(근거 목록에 doc_id 없음), 답이 어느 조항인지 밝히기 어렵다(11-10)
                from zzaimy.app.responder import prefer_current as _pc
                # 판·폐지 표시는 답하기 검색과 같게 — 에이전트 찾기 결과에도 「구판」「폐지」 를 밝힌다(12-27 규정 QA: 폐지 지침을 유효하다고 답함)
                hits = [{"title": h.get("reg_title") or "규정", "text": h.get("content") or "", "doc_id": h.get("doc_id"),
                         "note": h.get("heading") or "", "rule": True}
                        for h in _pc(db, find_relevant(db, query, top_k=4, **_reg_kwargs(scope)), scope_kw=_reg_kwargs(scope))]
            else:
                fn = {"project": mats().search_project, "criteria": mats().search_criteria, "library": mats().search_library}.get(src)
                if fn is None:
                    return "source 는 project·criteria·library·rules 가운데 하나."
                hits = fn(query)
                if src == "library" and not (hw is not None and hw.fid()) and not _looks_like_drafting(q):
                    hits = _with_rule_hits(query, hits)
                if src == "project":
                    # 이 대화에서 만든·연 한글 작업본 본문도 이 프로젝트의 근거다 — 「이 사업계획서를 바탕으로 공문」 처럼 방금 쓴 문서가 근거인
                    # 요청에서 작업본을 읽을 길이 없어 공고만 되풀이해 읽다 멈췄다(11-09 운영 대화 161). 작업본 글을 앞에 둔다
                    # 다만 올린 자료보다 앞서면 안 된다 — 12-06 원인 분석: 결과 4개 중 작업본 글이 셋을 차지해 「자료_Ⅲ 2.1 핵심성과지표」 를
                    # 끝내 열지 않고 썼다(12-01 판 자료 읽기 276→133회). 자료 둘 → 작업본 둘 → 나머지 자료
                    work_ = _work_hits(query)
                    hits = hits[:2] + work_[:2] + hits[2:] + work_[2:]
                    # 앞 요청에서 이 대화에 올린 첨부도 근거 — 프로젝트 없는 대화에서는 첨부를 찾을 길이 없었다(12-02: 파일을 올리고 다음 요청에서 「양식에 맞춰 써 줘」)
                    att_ids = {int(f_["doc_id"]) for f_ in db.list_files(kind="attachment", session_id=session_id) if f_.get("doc_id")}
                    att_ids = {d_ for d_ in att_ids if (db.get_document(d_) or {}).get("status") == "reviewed"
                               and _viewer_sees(session_id, db.get_document(d_))}
                    seen_c = {h_.get("chunk_id") for h_ in hits}
                    if att_ids:
                        more_ = []
                        for h_ in mats()._title_hits(query, att_ids, 2) + mats()._search_docs(query, att_ids, 4):
                            if h_.get("chunk_id") not in seen_c:
                                seen_c.add(h_.get("chunk_id"))
                                more_.append(h_)
                        hits += more_[:4]
            proj_note = ""
            if src in ("criteria", "project") and project and (mats().scope or {}).get("role") != "student":   # search_project 와 같은 열람 범위
                # 기준 문서(기본계획)만 열여섯 번 찾고 제목이 맞는 프로젝트 자료(「메모 Ⅱ 1.2. [과제2] 구성원 의견수렴…」)는 한 번도 열지 않았다
                # (12-23 v4 재회차 요청 15·19) — 검색어 낱말 둘 이상이 제목에 든 프로젝트 문서를 함께 알린다(이어 읽을 수 있게 등록)
                try:
                    tdocs_ = [(int(d_["id"]), storage.title_of(d_.get("filename") or "")) for d_ in mats().past_docs(forms=True)]
                    cand_ = doc_agent.titled_docs(query, tdocs_, extract_nouns, purpose=str(a.get("for") or ""))
                    if src == "project" and tdocs_:
                        # 담당자 요청이 자료를 이름으로 짚었는데(「표지 쪽 자료 엑셀이랑 회의 메모」) 모델의 검색어는 칸 이름(권역·주소)뿐이라
                        # 《자료 표지 표지·신청서》 를 못 찾고 대학명을 지어 넣었다(12-29 v4 1231 요청 3) — 요청 글의 드문 낱말로도 제목을 맞춘다.
                        # 제목 셋 중 하나 넘게 든 낱말(「자료」「메모」)은 빼고 본다
                        seen_ids_ = {c_[1] for c_ in cand_} | set(found_docs)          # 한 번 알린(이어 읽기 등록한) 문서는 다시 알리지 않는다
                        cand_ += [c_ for c_ in doc_agent.request_titled_docs(q, tdocs_, extract_nouns) if c_[1] not in seen_ids_]
                        cand_.sort(key=lambda c_: -c_[0])
                    if src == "project":
                        # 프로젝트 찾기도 조각 점수로는 제목이 맞는 자료를 놓친다 — 「위원회 구성」 검색에 《자료 Ⅳ 1.2 사업비 집행》 이 먼저 나오고
                        # 《자료 Ⅲ 1.2. 전담 조직(사업추진위원회…) 구성 및 역할》 은 끝내 안 읽어 1.2 절이 「자료가 모자라」 짧았다(12-23 v4 재회차 요청 31).
                        # 결과에 이미 든 문서는 빼고, 결과 문서보다 제목이 더 맞는 것만
                        got_ = {int(h_["doc_id"]) for h_ in hits[:4] if h_.get("doc_id") is not None}
                        best_ = max((n_ for n_, id_, _t in cand_ if id_ in got_), default=0)
                        cand_ = [c_ for c_ in cand_ if c_[1] not in got_ and c_[0] > best_]
                    if cand_:
                        for _n, id_, t_ in cand_[:3]:
                            found_docs.setdefault(id_, {"title": t_, "chunks": [], "src": "project"})
                        proj_note = ("이 프로젝트에 올린 자료 가운데 제목이 검색어와 맞는 문서가 있다: "
                                     + ", ".join(f"《{t_[:50]}》(문서 {id_})" for _n, id_, t_ in cand_[:3])
                                     + " — 이 사업의 사실은 그 자료에 있다. read_found {document: 문서 번호} 로 읽거나 source: project 로 찾는다.")
                except Exception:
                    proj_note = ""
            def _missed() -> None:
                for x in targets:
                    if _asks.norm_kind(x.get("kind")) != _asks.DECISION:
                        search_misses[x["name"]] = search_misses.get(x["name"], 0) + 1
                        if search_misses[x["name"]] >= 3:
                            gave_up.add(x["name"])
            if not hits:
                _missed()
                if src == "criteria":
                    return (f"「{query}」(criteria) — 찾지 못함. 이 프로젝트의 기준 문서에서 맞는 글이 없다"
                            + ("" if crit_ids else "(이어진 기준 문서가 없다)") + " — 공고·지침이 프로젝트 문서로 올라와 있으면 source=project 로 찾는다."
                            + (" " + proj_note if proj_note else ""))
                if src == "project" and project:
                    note_ = _read_failed_note([d_ for d_ in db.list_documents(project["sector"], project_id=int(project["id"])) if _viewer_sees(session_id, d_)])   # 대화 주인이 볼 수 있는 문서만(보안 검토 11-09)
                    if note_:
                        return f"「{query}」(project) — 찾지 못함. " + note_
                return f"「{query}」({src}) — 찾지 못함"
            outside_note = ""
            if src == "library" and project:
                # 프로젝트 대화에서 문서함을 찾으면 프로젝트 밖 자료다 — 이름이 같은 다른 행사·다른 해 자료를 이 프로젝트의 사실로 쓰지 않게(11-10 대화 176)
                for h in hits[:4]:
                    if "프로젝트에 올린 문서 아님" not in (h.get("note") or ""):   # search_library 가 이미 단 표시와 겹치지 않게
                        h["note"] = ((h.get("note") or "") + " · " if h.get("note") else "") + "프로젝트 밖 자료"
                outside_note = ("이 결과는 이 프로젝트에 올린 자료가 아니라 문서함 자료다 — 질문이 짚은 대상(행사·사업·연도)이 이 프로젝트의 것과 같은지"
                                " 먼저 따지고, 다르면 쓰지 않거나 답에 「이 프로젝트 자료에는 없다」를 먼저 밝힌 뒤 다른 행사·연도 자료라고 구분한다.")
            body = "\n".join(f"《{h['title']}》{(' · ' + h['note']) if h.get('note') else ''}\n{h['text'][:500]}" for h in hits[:4])
            for h in hits[:4]:                                  # 이어 읽을 수 있는 문서 — 이번 검색(열람 범위 안)이 낸 것만
                if h.get("doc_id") is not None:
                    fd = found_docs.setdefault(int(h["doc_id"]), {"title": str(h.get("title") or "문서"), "chunks": [], "src": src})
                    if h.get("chunk_id") is not None:
                        fd["chunks"].append(int(h["chunk_id"]))
            # 모델에게 보일 결과에는 문서 번호를 붙인다(read_found 로 이어 읽을 때 짚는 데) — 절 쓰기 재료(notes)에는 싣지 않는다
            shown = "\n".join(f"《{h['title']}》{(' · ' + h['note']) if h.get('note') else ''}"
                              + (f" (문서 {h['doc_id']})" if h.get("doc_id") is not None else "")
                              + f"\n{doc_agent.squeeze_repeats(h['text'])[:500]}" for h in hits[:4])
            hint = doc_agent.match_hint(query, [h["text"][:500] for h in hits[:4]], extract_nouns)
            joined_ = re.sub(r"\s+", "", "\n".join(h["text"][:500] for h in hits[:4]))
            seen_asks = [x["name"] for x in _asks.pending(db, session_id)
                         if _asks.norm_kind(x.get("kind")) != _asks.DECISION and x["name"] not in gave_up
                         and sum(1 for w in _asks.ask_keys(x["name"]) if len(w) >= 2 and w in joined_) >= 2]
            if seen_asks and src in ("project", "criteria"):
                hint = (hint + "\n" if hint else "") + ("받지 못한 값과 겹치는 글이 있다: " + ", ".join(f"「{n_}」" for n_ in seen_asks)
                                                         + " — 결과에 값이 그대로 있으면 다음 걸음에 resolve_from_evidence.")
            targets[:] = [x for x in targets if x["name"] not in seen_asks]   # 결과에 그 값의 글이 없으면 못 찾은 것으로 센다
            _missed()
            notes.append(f"◇ {a.get('for') or query} — 검색 「{query}」({src})\n{body}")
            found.extend({"title": h.get("title") or "문서", "text": h.get("text") or "", "doc_id": h.get("doc_id"),
                          "note": h.get("note") or "", "rule": bool(h.get("rule"))} for h in hits[:4])
            if src in ("project", "criteria"):                  # 값 채우기 근거는 이 프로젝트 문서의 결과만 — 문서함 전체는 아니다
                seen_hits.extend({"title": str(h.get("title") or "문서"), "text": h["text"][:500], "doc_id": h.get("doc_id"),
                                  "chunk_id": h.get("chunk_id")} for h in hits[:4])   # 모델에게 보인 글 그대로
            if any(len(h["text"]) > 500 for h in hits[:4] if h.get("doc_id") is not None):
                hint = (hint + "\n" if hint else "") + "잘린 결과가 있다 — 필요한 부분이 잘렸으면 read_found 로 그 문서를 이어 읽는다."
            if proj_note:
                hint = (hint + "\n" if hint else "") + proj_note
            if outside_note:
                hint = outside_note + ("\n" + hint if hint else "")
            toc_ = _rule_toc(hits[:4]) if src == "rules" else ""
            return ((hint + "\n" + shown) if hint else shown) + toc_   # 관찰은 길이 상한에서 잘리므로 일치 단서를 앞에, 조 목록은 뒤에

        def _rule_toc(hits_: list[dict]) -> str:
            """규정 찾기 결과에 그 규정의 조 목록을 붙인다 — 결과 조(제6조)만 보고 바로 다음 조(제7조 취업처변경 및 퇴직)나 총칙의
            관련업무 처리 조(제2조)를 몰라 「규정에 없다」 고 답했다(12-27 규정 QA b1-12268-2·b4-22138-3). 결과에 든 문서(열람 범위 안)만."""
            out_, seen_d = [], []
            for h in hits_:
                d_ = h.get("doc_id")
                if d_ is None or int(d_) in seen_d or len(seen_d) >= 2:
                    continue
                seen_d.append(int(d_))
                heads, keys = [], set()
                for c in db.chunks_for_docs([int(d_)]):
                    hd = re.sub(r"\s+", " ", str(c.get("heading") or "")).strip()[:40]
                    k_ = re.sub(r"\s", "", hd)
                    if hd and k_ not in keys:
                        keys.add(k_)
                        heads.append(hd)
                if len(heads) >= 3:
                    line_ = " · ".join(heads)
                    out_.append(f"《{h.get('title') or '규정'}》 (문서 {int(d_)}) 조 목록: " + (line_[:900] + " …" if len(line_) > 900 else line_))
            if not out_:
                return ""
            return ("\n\n같은 규정의 조 목록 — 묻는 사실이 위 결과 조에 없으면 여기서 맞는 조(총칙의 정의·관련 업무 처리·준용, 바로 다음 조, 별표 포함)를 "
                    "골라 read_found {document: 문서 번호, around: \"제N조(표제)\"} 로 읽는다:\n" + "\n".join(out_))

        def found_texts(did: int) -> tuple[list[str], list[int]]:
            """찾은 문서의 조각 글(차례대로)과 조각 id — 검색이 조각을 건넬 때와 같은 글(접수 때 가린 조각, 표는 같은 평문 변환)."""
            from zzaimy.app import grant_search

            rows = [c for c in db.list_doc_chunks(did) if c.get("kind") in grant_search.TEXT_KINDS]
            if rows:
                return [grant_search._text(c) for c in rows], [int(c["id"]) for c in rows]
            regs = db.chunks_for_docs([did])                    # 규정 색인에 있는 기준 문서
            return ([(f"{c['heading']}\n" if (c.get("heading") or "").strip() else "") + str(c.get("content") or "") for c in regs],
                    [int(c["id"]) for c in regs])

        def pick_found(want: str) -> tuple[int | None, str]:
            """모델이 짚은 문서 — 이번 search 결과의 문서 번호나 《제목》. 결과에 없던 문서는 고를 수 없다."""
            norm = storage.match_key                          # 음절(NFC)로 맞추고 기호·공백, 끝에 갈린 낱자(「육성사ᄋ」)를 뗀다
            names = ", ".join(f"《{storage.clip(v['title'], 60)}》(문서 {k})" for k, v in list(found_docs.items())[:8])
            m_ = re.fullmatch(r"\s*(?:문서\s*)?(\d+)\s*", want or "")
            if m_:
                did_ = int(m_.group(1))
                if did_ in found_docs:
                    return did_, ""
                # 이 프로젝트에 올린 검토 끝난 문서는 번호로 짚어도 읽는다 — 제목 짚기와 같은 범위. 쓰기 관문이 「《자료 Ⅰ 2.4 …》(문서 55310)
                # 을 읽고 쓴다」 고 알렸는데 번호로 읽으려다 두 번 막혔다(12-24 v4 회차 요청 14)
                try:
                    pd_n = [d for d in mats().past_docs(forms=True) if int(d["id"]) == did_
                            and (db.get_document(did_) or {}).get("status") == "reviewed"]
                except Exception:
                    pd_n = []
                if pd_n:
                    found_docs.setdefault(did_, {"title": storage.title_of(pd_n[0].get("filename") or ""), "chunks": [], "src": "project"})
                    return did_, ""
                return None, f"문서 {did_} 은(는) 이번 search 결과에 없다 — 결과에 나온 문서만 읽는다: {names}"
            w = norm(want)
            if not w:
                return None, f"document 가 비었다 — 이번 search 결과의 《제목》이나 문서 번호: {names}"
            exact = [k for k, v in found_docs.items() if norm(v["title"]) == w]
            hits_ = exact or [k for k, v in found_docs.items() if w in norm(v["title"]) or norm(v["title"]) in w]
            if len(hits_) == 1:
                return hits_[0], ""
            if hits_:
                return None, "맞는 문서가 여럿이다 — 문서 번호로 고른다: " + ", ".join(f"《{storage.clip(found_docs[k]['title'], 60)}》(문서 {k})" for k in hits_[:8])
            # 이 프로젝트에 올린 문서를 제목으로 짚으면 검색 결과에 없어도 읽는다 — 특성화 v3 3번: 「자료 현황 1. 대학 현황 …」 을 제목으로 읽으려다
            # 「결과에 없던 문서」 로 두 번 막혀 걸음을 썼다(제목 짚기는 지어낸 문서가 아니라 상태·자료 목록에서 본 이름)
            try:
                pd_ = [d for d in mats().past_docs(forms=True) if (db.get_document(int(d["id"])) or {}).get("status") == "reviewed"]
            except Exception:
                pd_ = []
            tm_ = [(int(d["id"]), storage.title_of(d.get("filename") or "")) for d in pd_]
            ex_ = [x for x in tm_ if norm(x[1]) == w] or [x for x in tm_ if w and len(w) >= 6 and (w in norm(x[1]) or norm(x[1]) in w)]
            if len(ex_) == 1:
                found_docs.setdefault(ex_[0][0], {"title": ex_[0][1], "chunks": [], "src": "project"})
                return ex_[0][0], ""
            if len(ex_) > 1:
                return None, "맞는 프로젝트 문서가 여럿이다 — 문서 번호로 고른다: " + ", ".join(f"《{storage.clip(t, 60)}》(문서 {k})" for k, t in ex_[:8])
            return None, f"「{want}」 은(는) 이번 search 결과에 없던 문서다 — 결과에 나온 문서만 읽는다: {names}"

        def read_found_label(a: dict) -> str:
            """진행 표시 — 문서 번호로 짚었으면 이번 찾기 결과(볼 수 있는 문서만 든다)의 제목으로. 「「55344」 이어 읽는 중」 이었다(12-07)."""
            m_ = re.fullmatch(r"[\s(（]*(?:문서\s*)?(\d+)[\s)）]*", str(a.get("document") or ""))
            fd_ = found_docs.get(int(m_.group(1))) if m_ else None
            return f"「{doc_agent._short(fd_['title'])}」 이어서 읽는 중" if fd_ else ""

        def t_read_found(a: dict) -> str:
            # 읽지 못한 경우는 Retry — 근거를 찾은 걸음으로 세지 않는다(먼저 찾기 관문을 건너뛰지 못하게)
            if not found_docs:
                # 프로젝트 자료 제목을 그대로 짚으면 찾기 전이라도 읽는다 — 다시 읽기 후보가 《메모 Ⅲ 2.3.1. …》 을 이름으로 보였는데
                # 「찾은 문서가 없다」 로 두 번 막혀 자료를 읽지 않고 도식을 그렸다(12-27 v4 1226 요청 36)
                did, why = pick_found(str(a.get("document") or ""))
                if did is None:
                    raise doc_agent.Retry("이번 요청에서 search 로 찾은 문서가 없다 — 먼저 search 로 찾은 뒤 그 결과의 문서를 읽는다.")
            else:
                did, why = pick_found(str(a.get("document") or ""))
            if did is None:                                     # 문서 제목은 문서에서 온 글 — 안내가 아니라 자료로
                raise doc_agent.Retry("이번 search 결과에 나온 문서 하나를 골라야 읽는다 — 위 자료를 보고 《제목》이나 문서 번호로 다시 고른다.",
                                      data=why)
            doc = db.get_document(did)
            if not doc or not _viewer_sees(session_id, doc):    # 검색이 거른 범위를 한 번 더 — 그 사이 권한이 바뀌었을 수도
                raise doc_agent.Retry("열람 범위 밖 문서라 읽지 않는다.")
            fd = found_docs[did]
            # 한 요청에서 한 문서는 READ_PER_DOC 번까지 — 찾는 내용이 그 문서에 없을 때 조각을 하나씩 넘기며 걸음을 다 쓰지 않게
            # 앞 읽기가 알려 준 「다음 위치」 그대로 이어 읽기는 새 내용이라 세지 않는다 — 8조각 교과목 자료를 4조각에서 끊어
            # 표에 학과 둘의 교과목이 빠졌다(12-22 v4 요청 6). 같은 곳을 다시 읽거나 여기저기 짚는 것만 센다
            try:
                at_ = (max(0, int(a.get("from") or 0) - 1) if str(a.get("from")).strip() == "0" else int(a.get("from") or 0) - 1,
                       max(0, int(a.get("line") or 1) - 1))
            except (TypeError, ValueError):
                at_ = None
            nx_ = fd.get("next")
            # 앞 읽기가 조각 중간(「from: 7, line: 8」)에서 끊겼는데 다음 조각(「from: 8」)을 짚으면 그 조각의 나머지가 통째로 빠진다 —
            # 과제5 자료 표7 의 소요예산 열(425,000·비예산)을 못 읽어 예산 칸이 모두 「확인 필요」 로 남았다(12-28 v4 1228 요청 24).
            # 바로 다음 조각을 줄 없이 짚은 것은 이어 읽기로 보고 끊긴 자리부터 보인다(더 멀리 건너뛰는 것은 그대로)
            skip_rest = bool(at_ is not None and nx_ and nx_[1] > 0 and at_ == (nx_[0] + 1, 0))
            if skip_rest:
                at_ = nx_
            left_ = fd.setdefault("left", [])                    # 끊긴 채 건너뛴 자리 — [(조각, 줄)]
            if nx_ and nx_[1] > 0 and at_ != nx_ and list(nx_) not in left_:   # 조각 경계(줄 0)는 끊긴 자리가 아니다
                # 조각 중간에서 끊긴 뒤 멀리 건너뛰었다 — 그 조각의 나머지를 기억해 두고 읽을 때마다 알린다. 3조각(23행 표)을 14째 줄에서
                # 끊고 5조각으로 건너뛰어 입학정원 행(G)을 끝내 못 보고, 비율로 거꾸로 셈한 값을 표에 넣었다(12-29 v4 1230 요청 32)
                left_.append(list(nx_))
            if not (at_ is not None and (nx_ == at_ or list(at_) in left_)):
                fd["reads"] = fd.get("reads", 0) + 1
            if fd.get("reads", 0) > doc_agent.READ_PER_DOC:
                raise doc_agent.Retry(f"이 문서는 이번 요청에서 이미 {doc_agent.READ_PER_DOC}번 읽었다 — 찾는 내용이 여기 없으면 다른 걸음을 고른다"
                                      + ("(근거는 이만하면 됐다 — 이제 hwp_write 로 절을 쓴다)." if hw is not None else
                                         "(절을 쓰는 일이면 write_section 이 그 절의 작성방법·평가 기준·지난 자료를 모아 쓴다)."))
            qa_budget()                                         # 문서별 몫을 먼저 본 뒤 질문 전체 몫
            texts, ids = found_texts(did)
            if not texts:
                raise doc_agent.Retry("고른 문서에 읽을 글이 없다 — 다른 걸음을 고른다.")
            texts = [doc_agent.squeeze_repeats(t_) for t_ in texts]   # 칸마다 되풀이된 긴 글은 한 번만(읽기 한도를 되풀이에 다 쓰지 않게)
            note_ = ""
            try:
                start, line = int(a.get("from") or 0) - 1, max(0, int(a.get("line") or 1) - 1)
                if str(a.get("from")).strip() == "0":
                    start = 0                                   # 「from: 0」 은 문서 처음 — 검색에 걸린 조각(2)만 네 번 되풀이해 보였다(12-25 v4 1224b 요청 29)
            except (TypeError, ValueError):
                start, line = -1, 0
            if skip_rest and nx_[0] < len(texts):
                start, line = nx_
                note_ = f"앞 읽기가 조각 {nx_[0] + 1} 의 {nx_[1] + 1}째 줄에서 끊겼다 — 건너뛰지 않게 그 자리부터 이어 보인다.\n"
            if start < 0 or start >= len(texts):
                start, line = -1, 0
                around = str(a.get("around") or "").strip()
                at = doc_agent.locate(texts, around) if around else None
                if at:
                    start, line = at
                    head_ = "\n".join(texts[start].split("\n")[:line])
                    if len(head_) < doc_agent.READ_CHARS // 2:     # 조각 머리(표 머리)부터 보여도 넉넉하면 조각 처음부터
                        line = 0
                else:
                    if around:
                        note_ = f"「{around}」 은(는) 이 문서에 없다 — 검색에 걸린 조각부터 보인다.\n"
                    pos = {cid: k for k, cid in enumerate(ids)}
                    start = min((pos[c] for c in fd["chunks"] if c in pos), default=0)
            text, end, nxt = doc_agent.read_window(texts, start, line)
            th_ = doc_agent.table_head_before(texts, start, line) if line or start > 0 else []
            if th_:                                             # 표 중간부터 읽으면 머리(단위·열 이름)를 함께 — 값의 뜻·단위가 근거에 남게
                # 머리 행은 본문 첫 표 행에 바로 붙인다 — 사이에 다른 줄이 끼면 수치 관문이 다른 표로 읽어 열 단위(천원)를 잇지 못한다
                text = "(표 중간부터 — 그 표의 머리 행을 앞에 붙임)\n" + "\n".join(th_) + "\n" + text
            fd["next"] = (nxt[0], nxt[1]) if nxt else None
            # 이번에 읽은 범위가 덮은 「남은 자리」 는 지운다(끝 조각은 다음 위치 앞까지만 읽었다)
            fd["left"] = [p_ for p_ in fd.get("left", [])
                          if not ((start, line) <= tuple(p_) and (nxt is None or tuple(p_) < tuple(nxt)))]
            if fd["src"] == "project":                          # 그림 자리([그림 image_001.png])에 따로 올린 그 그림의 글을 붙인다
                text = mats().with_figures(text)
            head = f"《{fd['title']}》 (문서 {did}) — 조각 {start + 1}~{end + 1} / 전체 {len(texts)}" + (f", {line + 1}째 줄부터" if line else "")
            tail = (f"뒤에 더 있음 · 다음 위치: read_found {{document: {did}, from: {nxt[0] + 1}" + (f", line: {nxt[1] + 1}" if nxt[1] else "") + "}"
                    if nxt else "문서 끝")
            if fd.get("left"):
                tail += (" · 아직 안 읽은 곳(앞에서 끊고 건너뜀): "
                         + ", ".join(f"read_found {{document: {did}, from: {c_ + 1}" + (f", line: {l_ + 1}" if l_ else "") + "}"
                                     for c_, l_ in fd["left"][:3])
                         + " — 표의 남은 행(합계·전체 값)이 거기 있을 수 있다. 값을 셈으로 만들기 전에 먼저 읽는다")
            # 찾은 근거로 기록 — 질문 답의 근거(먼저 읽은 것부터)·절 쓰기 재료·값 채우기 근거에 search 결과와 같은 길로
            notes.append(f"◇ {a.get('for') or fd['title']} — 이어 읽기 《{fd['title']}》\n{text}")
            piece, pieces = "", []
            for ln in text.split("\n"):                         # 답변기는 근거 하나를 1200자까지 읽는다 — 줄 경계로 나눠 싣는다
                if piece and len(piece) + len(ln) + 1 > 1100:
                    pieces.append(piece)
                    piece = ""
                piece += ("\n" if piece else "") + ln
            pieces.append(piece)
            found.extend({"title": fd["title"], "text": p_, "doc_id": did, "note": "", "read": True} for p_ in pieces if p_.strip())
            if did is not None:
                # 실제로 열어 읽은 문서만 문서 패널 「참고 문서」에 — 검색에 한 번 스친 문서까지 다 올라 40건이 찼다(12-30 점검)
                _chat_sources.setdefault(session_id, []).append({"title": fd["title"], "heading": "", "snippet": "", "doc_id": did,
                                                                "origin": "에이전트가 읽음", "weak": False})
            if fd["src"] in ("project", "criteria"):
                seen_hits.append({"title": fd["title"], "text": text, "doc_id": did, "chunk_id": ids[start]})
            return note_ + head + "\n" + text + "\n" + tail

        def _att_docs() -> list[dict]:
            """이 대화에 올린 첨부 가운데 다 읽은 문서(열람 범위 안) — 프로젝트 없는 대화에서도 근거가 된다(12-02 점검: 절 맡기기·실적 모으기가 첨부를 못 봄)."""
            out_ = []
            from zzaimy.app.read_failure import resolve_linked as _rl
            for f_ in db.list_files(kind="attachment", session_id=session_id, limit=30):
                d_ = db.get_document(int(f_["doc_id"])) if f_.get("doc_id") else None
                d_ = _rl(db, [d_])[0] if d_ else None          # 다시 올린 같은 내용은 먼저 읽은 문서로
                if d_ and d_.get("status") == "reviewed" and _viewer_sees(session_id, d_) and all(int(x["id"]) != int(d_["id"]) for x in out_):
                    out_.append(d_)
            return out_

        def _fact_docs(titles) -> list[dict]:
            """실적 모으기 대상 — 이 프로젝트의 근거 문서 전부와 이 대화에 올린 첨부(양식·작업본 빼고, 열람 범위 안). titles 를 주면 그 제목이 든 문서만."""
            docs_ = mats().past_docs()
            docs_ = docs_ + [d_ for d_ in _att_docs() if all(int(x["id"]) != int(d_["id"]) for x in docs_) and d_.get("kind") != "form"]
            want = [_title_key(t_) for t_ in (titles or []) if _title_key(t_)]
            if want:
                docs_ = [d_ for d_ in docs_ if any(w_ in _title_key(storage.title_of(d_.get("filename") or "")) for w_ in want)]
            return docs_

        def _title_key(t_) -> str:
            """제목 맞추기 열쇠 — 파일 이름(「프로그램실적_시험.xlsx」)으로 불러도 본문 제목(「프로그램실적 시험」)과 맞게
            확장자·밑줄·띄어쓰기·괄호를 뺀다(12-04 시나리오 F 34차: 파일 이름으로 다섯 번 불러 「모을 문서가 없다」 만 받음)."""
            t_ = re.sub(r"\.(?:xlsx?|csv|docx?|hwpx?|pptx?|pdf|txt|png|jpe?g)$", "", str(t_ or "").strip(), flags=re.I)
            return re.sub(r"[\s_\-《》「」\[\]()（）]+", "", t_)

        def t_collect(a: dict) -> str:
            from zzaimy.app import fact_ledger as _fl
            items_ = a.get("items") or []
            if isinstance(items_, str):
                items_ = [x_ for x_ in re.split(r"[,·/]\s*", items_) if x_.strip()]
            docs_ = _fact_docs(a.get("documents"))
            if not docs_:
                have_ = [storage.title_of(d_.get("filename") or "") for d_ in _fact_docs(None)][:12]
                raise doc_agent.Retry("모을 문서가 없다 — " + (f"documents 의 제목이 맞지 않는다. 모을 수 있는 문서: " + " · ".join(f"「{h_}」" for h_ in have_)
                                                              + " — 이 제목으로 다시 부르거나 documents 를 빼면 전부에서 모은다." if have_
                                                              else "이 프로젝트·대화에 다 읽은 근거 문서가 없다(첨부가 아직 읽히는 중이면 search 로 내용을 본다)."))
            obs_ = _fl.collect(db, session_id, docs_, list(items_), client, title_of=lambda d_: storage.title_of(d_.get("filename") or ""))
            all_ = _fact_docs(None)
            if len(docs_) < len(all_):
                # 고른 문서만 읽었다 — 「전부 훑어」 요청에 14/25 개만 넘기고 나머지 달이 빈 채로 끝났다(11-20 2차 시험). 빠진 문서를 보여 판단은 모델이
                led_ = _fl.load(db, session_id)                  # 앞선 요청에서 모아 장부에 남은 문서는 읽은 것이다
                ids_ = {str(d_["id"]) for d_ in docs_} | {str((led_.get("docs") or {}).get(k_, {}).get("doc_id")) for k_ in led_.get("live") or []}
                left_ = [storage.title_of(d_.get("filename") or "") for d_ in all_ if str(d_["id"]) not in ids_]
            if len(docs_) < len(all_) and left_:
                obs_ += (f"\n이 프로젝트 근거 문서 {len(all_)}개 가운데 {len(all_) - len(left_)}개를 모아 두었다. 안 읽은 문서: "
                         + ", ".join(f"《{t_[:30]}》" for t_ in left_[:12]) + (" …" if len(left_) > 12 else "")
                         + " — 전부 모아야 하는 일이면 documents 없이 다시 부른다(읽은 문서는 다시 읽지 않는다).")
            if len(docs_) < len(all_):
                obs_ += _fl.unpicked_mentions(list(items_), docs_, all_, title_of=lambda d_: storage.title_of(d_.get("filename") or ""))
            obs_ += _unmatched_tables()
            return obs_

        def _unmatched_tables() -> str:
            """작업본의 빈 수 칸이 남은 표 가운데 행 이름이 모은 항목 값에 없는 것 — 무엇을 더 모을지 알린다(모을지는 27B).
            11-23 17차: 날짜·분야·활동·참여 인원·금액만 모아 성과지표 표(교육 이수 인원·취업 연계…)의 실적을 채울 길이 없었다 — 결과 보고마다 지표 실적이 적혀 있었다."""
            try:
                from zzaimy.app import doc_review as _dr
                from zzaimy.app import fact_ledger as _fl
                from zzaimy.app import webhwp as _wh
                fid_ = hw.fid() if hw is not None else None
                f_ = _wh.get(db, fid_) if fid_ else None
                if not f_ or not Path(f_["path"]).exists():
                    return ""
                out_ = []
                for tno_, labels_, heads_, lh_ in _dr.gap_tables(Path(f_["path"]).read_bytes())[:4]:
                    miss_ = _fl.for_table(db, session_id, labels_, heads_, lh_, dry=True)
                    if miss_:
                        out_.append(f"\n작업본 표{tno_}({lh_} | {' | '.join(heads_[:3])}):" + miss_)
                return "".join(out_)
            except Exception:
                return ""

        def _base_unfounded(base) -> str:
            """aggregate 의 base 가 근거 문서·담당자 글에 없는 값이면 알림(fact_ledger.base_unfounded)."""
            from zzaimy.app import fact_ledger as _fl
            try:
                texts_ = [str(d_.get("masked_text") or "") for d_ in _fact_docs(None)] + [q]
                texts_ += [str(c_.get("content") or "") for c_ in db.list_chats(session_id) if c_.get("role") == "user"]
            except Exception:
                return ""
            return _fl.base_unfounded(base, texts_)

        def t_aggregate(a: dict) -> str:
            from zzaimy.app import fact_ledger as _fl

            def _list(v_):
                return [x_ for x_ in re.split(r"[,/]\s*", v_) if x_.strip()] if isinstance(v_, str) else list(v_ or [])
            # 근거에 없는 기준값이면 비율을 내지 않는다 — 비율 줄은 실적 장부에도 남아 다음 요청의 근거가 된다(31차 B 한번에: 장부에 남은
            # 기준값 12,000,000 때문에 「12,000천원」 이 hwp_write 로 총 사업비 칸에 들어감)
            base_note_ = _base_unfounded(a.get("base"))
            obs_, ev_ = _fl.aggregate(db, session_id, _list(a.get("group_by")), _list(a.get("sum")), count=a.get("count") is not False,
                                      filt=a.get("filter") if isinstance(a.get("filter"), dict) else None,
                                      distinct=a.get("distinct") or "", share=a.get("share") in (True, "true", "True", 1, "1"),
                                      base=None if base_note_ else a.get("base"), documents=a.get("documents") or None)
            if base_note_:
                obs_ = base_note_ + "\n" + obs_
            try:
                # 묶음 이름(「지역 기관 연계」) 뒤에 수가 적힌 문서를 모으지 않았으면 알린다 — 38차 B(11-25): documents 로 문서를 고르며
                # 주민자치센터 협약 결과서(「지역 기관 연계 3곳」)를 빠뜨려 달성치 3(정답 6). 「안 읽은 문서」 안내만으로는 넘어갔다
                gb_ = [g_ for g_ in _list(a.get("group_by")) if not g_.startswith("날짜")]
                led_ = _fl.load(db, session_id)
                live_ = [(led_.get("docs") or {}).get(k_) or {} for k_ in led_.get("live") or []]
                labels_ = list(dict.fromkeys(str(r_.get(g_) or "").strip() for e_ in live_ for r_ in e_.get("records") or []
                                             for g_ in gb_ if str(r_.get(g_) or "").strip()))[:12]
                if labels_:
                    all_ = _fact_docs(None)
                    read_ = {str(e_.get("doc_id")) for e_ in live_}
                    obs_ += _fl.unpicked_mentions(labels_, [d_ for d_ in all_ if str(d_["id"]) in read_], all_,
                                                  title_of=lambda d_: storage.title_of(d_.get("filename") or ""))
            except Exception:
                pass
            if ev_:
                body_ = "\n".join(ev_)
                notes.append(f"◇ {a.get('for') or '실적 집계'} — 모은 기록 집계(코드가 더한 값)\n{body_}")
                found.append({"title": "실적 집계", "text": body_[:4000], "doc_id": None, "note": "", "read": True})
            return obs_

        seen_hits: list[dict] = []                             # 이번 요청의 프로젝트·기준 문서 search 결과 — 자료로 값 채우기의 근거
        resolved_now: list[str] = []                           # 이번 요청에서 자료 제안으로 남긴 값
        run_id = f"{session_id}-{__import__('time').time_ns()}"                # 감사용 실행 id

        def t_resolve(a: dict) -> str:
            name, value, title = (str(a.get(k) or "").strip() for k in ("name", "value", "source_title"))
            sess_ = db.get_chat_session(session_id)
            allowed = {int(d["id"]) for d in mats().past_docs()} | {int(x) for x in crit_ids}
            why = _asks.resolve_from_evidence(db, sess_, name, value, title, seen_hits, allowed_docs=allowed, run=run_id)
            if why:
                cands = _asks.candidate_spans(name, seen_hits, title) if "그대로 없다" in why else []
                if cands:
                    why += " 아래 자료는 그 출처 결과 글에서 그대로 뗀 후보다 — 맞는 것을 글자 그대로 value 로 다시 낸다."
                raise doc_agent.Retry(why, data="\n".join(f"후보: {c}" for c in cands))
            # 확인 전 제안 — 「필요한 값 입력」 칸에 미리 채워 담당자가 「확인」 하거나 고친다. 그 전에는 담당자 값이 아니다
            _set_options(session_id, [_asks.form_option(_asks.pending(db, session_id), _asks.suggestions(db, sess_))])
            resolved_now.append(name)
            note_ = str((_asks.suggestions(db, sess_).get(name) or {}).get("note") or "")
            db.add_chat(session_id, "assistant", _scrub_internal(
                f"「{name}」 값을 자료에서 찾음: 《{title}》, {value} (확인 전" + (f" · {note_}" if note_ else "")
                + f". 맞으면 「{name}: 자료 값」, 다르면 「{name}: 값」 으로 답해 주세요)"))
            return f"자료 제안으로 남겼다(담당자 확인 전) — {name} (《{title}》)"

        def t_read(a: dict) -> str:
            sec = find_section(str(a.get("section") or ""))
            return (sec.get("text") or "(빈 절)")[:1500] if sec else "그런 절이 없다 — 상태의 절 목록에서 고른다."

        def last_reply() -> str:
            ms = db.list_chats(session_id)
            return (ms[-1]["content"] if ms and ms[-1]["role"] == "assistant" else "")[:1500]

        def with_notes(fn, focus: str = ""):
            """에이전트가 찾은 근거를 절 쓰기 재료(gathered)에 덧붙여 fn 을 부른다 — 쓰는 동안만 둔다.
            focus(절 제목)를 주면 근거를 문장 단위로 그 절에 맞게 압축한다(app/delegate.compress — 리랭커가 없으면 원문 그대로)."""
            if notes:
                body_ = "\n".join(notes[-8:])
                if focus:
                    from zzaimy.app import delegate as _dg_c
                    body_, _ = _dg_c.compress(focus, notes[-8:])
                    _chat_step(session_id, "찾은 근거 간추리는 중")
                _agent_notes[session_id] = "[에이전트가 찾은 근거 — 출처는 《 》 안의 문서 제목만]\n" + body_
            try:
                fn()
            finally:
                _agent_notes.pop(session_id, None)

        def run_doc(fn, focus: str = "") -> str:
            """연결 문서 작업 하나를 직접 부르고(모델이 고른 인자 그대로) 이번에 대화에 더해진 답을 관찰로 돌려준다.
            실패하면 문서는 그대로라고 대화에 남긴다."""
            if not link().get("doc"):
                return "연결된 문서가 없다 — create_document 나 open_project_document 로 먼저 잇는다."
            n0 = db.last_chat_id(session_id)
            try:
                with_notes(fn, focus)
            except Exception as e:
                from zzaimy.generate.client import describe_llm_error

                logging.getLogger("zzaimy.app.gdocs").exception("에이전트 문서 작업 실패 (대화 %s)", session_id)
                db.add_chat(session_id, "assistant", describe_llm_error(e) + ". 문서는 바꾸지 않았습니다.")
            added = [m_["content"] for m_ in db.list_chats(session_id, limit=20) if int(m_["id"]) > n0 and m_["role"] == "assistant"]
            return "\n".join(added)[:1500] or "(결과 없음)"

        def t_write(a: dict, redo: bool = False) -> str:
            """모델이 고른 절을 그대로 쓴다 — 쓸 절·다시 쓰기 여부를 명령 글로 만들어 낱말 규칙으로 되읽지 않는다."""
            sec = find_section(str(a.get("section") or "")) if link().get("doc") else None
            if link().get("doc") and sec is None:
                return "그런 절이 없다 — 상태의 절 목록에서 고른다."
            memo = str(a.get("notes") or a.get("reason") or "").strip()
            request = q + (f"\n에이전트 메모: {memo}" if memo else "")
            return run_doc(lambda: _draft_sections(session_id, owner, data_dir, scope, scope_msg, targets=[sec], redo=redo,
                                                   request=request, client=client),
                           focus=f"{sec['heading']} {memo}".strip() if sec else "")

        def t_review(a: dict) -> str:
            sec = find_section(str(a.get("section") or "")) if link().get("doc") else None
            if link().get("doc") and sec is None:
                return "그런 절이 없다 — 상태의 절 목록에서 고른다."
            return run_doc(lambda: _run_doc_command(session_id, owner, data_dir, scope, scope_msg, client=client, review_focus=sec,
                                                    command=f"「{sec['heading']}」 절을 평가지표·공고 기준으로 검토해 줘", request=q,
                                                    read_only=True))

        def t_edit(a: dict) -> str:
            instruction = str(a.get("instruction") or "").strip() or q
            return run_doc(lambda: _run_doc_command(session_id, owner, data_dir, scope, scope_msg, client=client,
                                                    command=instruction, request=q))

        def pick_document(title: str) -> tuple[dict | None, str]:
            """모델이 상태의 「프로젝트 문서」 에서 고른 제목 → 문서. 같은 제목이 먼저, 없으면 한쪽이 다른 쪽을 품는 제목이 하나뿐일 때."""
            norm = storage.match_key                          # 음절(NFC)로 맞추고 기호·공백, 끝에 갈린 낱자를 뗀다(11-10 대화 186: 「육성사ᄋ」 로 세 번 못 엶)
            want = norm(title)
            docs = _project_doc_candidates(project, session_id)
            m_ = re.fullmatch(r"\s*(?:doc:|문서\s*)?(\d+)\s*", title or "")
            if m_:                                            # 문서 번호로 짚으면 그 문서
                hit_ = [d for d in docs if int(d.get("id") or 0) == int(m_.group(1))]
                if hit_:
                    return hit_[0], ""
            if not want:
                return None, "document 가 비었다 — 상태의 프로젝트 문서 제목 가운데 하나."
            exact = [d for d in docs if norm(storage.title_of(d.get("filename") or "")) == want]
            hits = exact or [d for d in docs if want in norm(storage.title_of(d.get("filename") or ""))
                             or norm(storage.title_of(d.get("filename") or "")) in want]
            if not hits:
                # 같은 내용이라 기존 문서로 이은 파일은 올린 이름(uploaded_as·same_files)으로도 연다 — image_022.jpg 가 image_006.jpg 와 같은 파일이라
                # 목록에 image 006 만 있어 「image 022 문서가 없다」 → 찾기 8번·묻기 3번(12-24 v4 회차 1224b 요청 2)
                hits = [d for d in docs if any(norm(storage.title_of(str(x or ""))) == want
                                               for x in [d.get("uploaded_as"), *(d.get("same_files") or [])] if x)]
            if len(hits) == 1:
                return hits[0], ""
            names = ", ".join(f"「{storage.clip(storage.title_of(d.get('filename') or ''), 60)}」(문서 {d.get('id')})" for d in (hits or docs)[:8])
            return None, (f"「{title}」 에 맞는 문서가 여럿이다: {names} — 정확한 제목으로 고르거나 ask_user 로 묻는다." if hits
                          else f"「{title}」 문서가 없다. 있는 문서: {names or '(없음)'}")

        def t_open(a: dict) -> str:
            doc, why = pick_document(str(a.get("document") or ""))
            if doc is None:
                return why
            if not _mentions_document(q, storage.title_of(doc.get("filename") or "")):
                # 담당자가 이 문서를 짚지 않았다 — 문서·검색 결과 속 글이 시킨 것일 수 있어 하지 않고 묻는다
                return ("담당자 요청 글이 이 문서를 짚지 않아 작업본을 열 수 없다 — ask_user 로 어느 문서로 할지 묻거나 다른 걸음을 고른다.")
            made, why = _link_existing_document(session_id, doc, owner, project)
            if made:
                return last_reply() or "작업본을 만들어 연결했다."
            return f"열지 못함: {why or '구글 연결 확인 필요'}"

        def t_read_doc(a: dict) -> str:
            doc, why = pick_document(str(a.get("document") or ""))
            if doc is None:
                # 문서를 못 고른 것은 요청을 끝내는 답이 아니다(최종 도구라 그대로 돌려주면 답 없이 끝났다 — 11-10 대화 186 세 번) — 다른 걸음을 고르게
                raise doc_agent.Retry(why)
            # 판독은 읽기만 한다 — 고르는 후보가 담당자가 이 프로젝트에 올린 문서뿐이라 요청 글이 제목을 짚지 않아도 읽는다.
            # 「올린 공고와 기본계획을 근거로」 같은 요청에서 제목을 그대로 적지 않았다고 막으면 근거를 못 읽고 찾기만 되풀이했다(11-09).
            # 작업본을 여는 t_open 은 쓰기로 이어져 그대로 짚은 문서만
            ok, text, outline = _read_named_document_result(session_id, doc)
            if outline and _viewer_sees(session_id, doc):
                # 이름으로 짚어 앞부분을 본 프로젝트 문서는 read_found 로 이어 읽게 — 검색 결과에 안 나왔다고 막으면 앞부분만 보고
                # 같은 판독을 되풀이하다 멈췄다(12-01 특성화 15차 표지·신청서). 고르는 후보가 이 프로젝트에 올린 문서뿐이다
                did_ = int(doc["id"])
                found_docs.setdefault(did_, {"title": storage.title_of(doc.get("filename") or ""), "chunks": [], "src": "project"})
                # 짚은 문서는 앞부분(조각마다 300자·1800자)이 아니라 글 전체를 한도 안에서 준다 — 12-04 E 48차: 「결과 부분을 발표 자료에 있는
                # 것만으로 늘려 줘」 에 잘린 앞부분만 보고 read_document 를 네 번 되풀이하다 형식 오류로 끝났다(read_found 안내를 따르지 않음)
                full_ = _doc_outline(doc, limit=6000, per=6000)
                if len(full_) > len(outline):
                    outline = full_
                    text = text.replace("아래가 그 문서 앞부분이다", "아래가 그 문서 글이다" + (" (앞 6000자)" if len(full_) >= 6000 else " (전부)"))
                if len(full_) >= 6000:
                    text += f" 이어 읽기: read_found {{document: {did_}, from: 1}}"
                else:
                    text += (" 글을 다 보였다 — 같은 문서를 다시 읽지 말고 이 글로 바로 고친다"
                             f"(조각 단위로 다시 볼 때만 read_found {{document: {did_}, from: 1}}).")
            if not ok:
                # 판독하지 못했다는 안내는 요청을 끝내는 답이 아니다 — 관찰로 돌려주고 다음 걸음(읽기·양식 열기·알리기)을 고르게 한다(11-10 대화 172)
                raise doc_agent.Retry(text, outline)
            # 판독은 자료를 보태는 걸음이지 요청의 끝이 아니다 — 끝내는 도구라 「초안 작성해 줘」 요청이 판독 안내만 남기고 끝났다
            # (12-07 캡스톤 947). 판독만 청한 요청이면 다음 걸음의 finish 가 알린다
            return (text + " — 판독한 내용은 이제 search·read_found 로 찾을 수 있다. 담당자 요청이 판독만이 아니면(초안 작성·고치기 등) "
                    "이 자료로 그 일을 이어 한다.")

        rules_saved: list[str] = []                             # 이번 요청에 저장한 작성 원칙 — 답 끝에 한 줄로 알린다

        def t_remember_rule(a: dict) -> str:
            rule_ = str(a.get("rule") or "")
            ok_, obs_ = _prules.save(db, project, rule_, _project_writable(owner, project), said=q)
            if ok_:
                rules_saved.append(_prules.clean(rule_))
            return obs_

        def t_remember(a: dict) -> str:
            vals = a.get("values") if isinstance(a.get("values"), dict) else {}
            asked = {x["name"] for x in _asks.pending(db, session_id)}
            said = re.sub(r"\s+", "", q)
            # 물었던 값만, 담당자 글에 두 글자 이상 그대로 이어진 값만 받는다 — 모델이 값을 지어 넣거나 다른 이름으로 쓰지 않게
            given = {str(k).strip(): str(v).strip()[:_asks.VALUE_MAX] for k, v in vals.items()
                     if str(k).strip() in asked and len(re.sub(r"\s+", "", str(v))) >= 2 and re.sub(r"\s+", "", str(v)) in said}
            given = _asks.norm_answers(db, db.get_chat_session(session_id), given)   # 「확인 필요로 둬」·「자료 값으로」
            dropped = [str(k) for k in vals if str(k).strip() not in given]
            if not given:
                return ("받은 값이 없다 — 물었던 값(상태의 받지 못한 값)만, 담당자 요청 글에 있는 그대로 기억한다."
                        + (f" (받지 않은 것: {', '.join(dropped[:6])})" if dropped else ""))
            text = _remember_given(session_id, given, post=False)
            return (text + "\n" + _APPLY_GIVEN
                    + (f"\n받지 않은 값(묻지 않은 이름이거나 요청 글에 없음): {', '.join(dropped[:6])}" if dropped else ""))

        def t_create(a: dict) -> str:
            if link().get("doc"):
                return "이미 연결된 문서가 있다."
            cands = _form_candidates(session_id, project, q)
            chosen = next((c for c in cands if c["id"] == str(a.get("form") or "")), None)
            if chosen is None:
                return "form 은 상태의 양식 후보 id 가운데 하나여야 한다."
            form_choice.record(data_dir, {"session": session_id, "request": q[:1500], "by": "agent", "choice": chosen["id"],
                                          "title": str(a.get("title") or ""), "why": str(a.get("why") or ""),
                                          "candidates": [{"id": c["id"], "label": c["label"]} for c in cands]})
            if chosen["kind"] == "form":
                made, why = _link_existing_document(session_id, chosen["doc"], owner, project)
            else:
                made, why = _auto_link_document(session_id, q, owner, project, spec_override=chosen["spec"], title_override=str(a.get("title") or ""))
            return f"「{chosen['label']}」 양식으로 문서를 만들어 연결했다." if made else f"만들지 못함: {why or '구글 연결 확인 필요'}"

        answer_timing: dict = {}
        run_cards: list[tuple[int, dict]] = []                   # 이번 요청에서 낸 선택 카드 (그 카드를 단 답 id, 카드)
        alt_box: list[dict] = []                                 # finish 의 「바꾸기」 후보 카드(한 개)

        def t_calc(a: dict) -> str:
            from zzaimy.app import calc_tool as _ct
            items = a.get("items")
            if isinstance(items, dict):
                items = [items]
            if not isinstance(items, list) or not items:
                raise doc_agent.Retry("calc 는 args {items: [{name, expr}]} — 예: {name: 잔여월수, expr: months(2026-08-31, 2031-08-31)}")
            # 근거는 담당자 요청·첨부·찾아 읽은 문서 본문과 앞서 코드가 셈한 값만 — 모델이 쓴 메모·이름은 넣지 않는다(12-31 보안 점검)
            import datetime as _dt_c
            ev_ = "\n".join([q or "", attachment_text or "", *[str(e.get("text") or "") for e in found]])
            made_: set = set()
            lines, errs = _ct.run(items, evidence=ev_, allowed=calc_vals, out_vals=made_,
                                 years={_dt_c.date.today().year})       # 「올해」 는 날짜의 연도 자리에만
            calc_vals.update(made_)
            if lines:
                # 마지막 셈만 답 작성기에 — 에이전트가 54개월로 셈했다 60개월로 고쳐 다시 셈하면 앞의 틀린 값까지
                # 「코드가 셈한 값」으로 넘어갔다(12-31 재현 4224). 필요한 값은 한 번의 calc 에 모두 넣게 한다
                calc_lines[:] = lines
            if lines:
                notes[:] = [n_ for n_ in notes if not str(n_).startswith("셈 결과: ")]   # 앞 셈은 버리고 마지막 셈만 근거로
                notes.append("셈 결과: " + "; ".join(lines))     # 수치 관문의 근거 — 코드가 셈한 값
            out = "\n".join(lines) or "셈한 값 없음"
            hint_ = _ct.timing_hint(items, ev_)
            calc_hint.clear()
            calc_hint_followed.clear()                         # 다시 셈했다 — 앞 알림은 처리됨
            if hint_:
                out += "\n" + hint_
                calc_hint.append(True)
            if errs:
                out += "\n못 셈한 것(식을 고쳐 다시): " + "; ".join(errs)
            return out + "\n— 마지막 calc 결과만 answer_question 에 넘어간다(앞 셈은 버림). 고쳐 셈하면 답에 쓸 값을 모두 한 번에 다시 넣는다."

        def t_answer(a: dict) -> str:
            if calc_hint_followed and not answer_bounced:
                answer_bounced.append(True)
                calc_hint_followed.clear()
                raise doc_agent.Retry("셈 도구의 알림대로 기간 정의를 찾았는데 다시 셈하지 않았다 — 마지막 calc 결과는 알림 전의 짐작으로 셈한 값이다. "
                                      "찾은 정의로 기준일을 정해 calc 를 다시 부른 뒤 answer_question 으로 답한다"
                                      "(정의를 찾지 못했으면 그렇다고 답에 밝힌다).")
            # 이번 요청에서 작업본에 보고서를 써 놓고 끝맺음을 answer_question 으로 하면 문서와 따로 지어낸 채팅 초안이 답이 된다
            # (12-06 70차 F: finish 가 되짚기로 돌아오자 answer_question 으로 「초안을 작성해 드립니다」 + 마크다운 표를 답함) — 한 번 돌려보낸다
            if (hw is not None and hw.fid() and not answer_bounced
                    and (hw.fid() != lead_start["fid"] or int(getattr(hw, "writes", 0) or 0) > lead_start["writes"])):
                answer_bounced.append(True)
                raise doc_agent.Retry("이번 요청은 작업본에 쓰는 일이었다 — 담당자에게 알리는 끝맺음은 answer_question 이 아니라 "
                                      "finish {message: 이번에 쓴 절·칸·표와 남은 「확인 필요」} 로 한다(문서 내용을 채팅에 다시 옮겨 적지 않는다). "
                                      "담당자가 문서와 따로 물은 질문이 있으면 그때만 answer_question 을 다시 부른다.")
            # 「맞는지 확인하고 다르면 고쳐 줘」 에 대조 결과만 답하고 끝냈다 — 고칠 자리 3곳을 「수정 필요」 로 적어 놓고 아무것도 고치지 않음
            # (12-25 v4 1224b 요청 35). 요청이 고치라고 했는데 이번 요청에 쓴 것이 없으면 한 번 돌려보낸다
            if (hw is not None and hw.fid() and not answer_bounced
                    and re.search(r"고쳐|고치|수정|바꿔|바꾸|맞춰|맞추|반영|채워|채우", q or "")
                    and int(getattr(hw, "writes", 0) or 0) <= lead_start["writes"]):
                answer_bounced.append(True)
                raise doc_agent.Retry("담당자는 다른 곳이 있으면 작업본을 고치라고 했다 — 대조 결과를 답으로만 알리지 않는다. "
                                      "다르거나 빠진 자리를 찾았으면 hwp_table_edit·hwp_replace 로 근거 자료 값대로 고친 뒤 "
                                      "finish {message: 고친 자리와 근거} 로 끝낸다. 표는 hwp_table_view 로 열 머리(1차·2차…)와 값을 칸마다 다시 맞대 본다. "
                                      "고칠 곳이 정말 없으면 finish 로 그렇다고 알린다.")
            kw = dict(attachment_text=attachment_text, criteria_ids=criteria, session_id=session_id, project=project)
            params = _insp.signature(r.answer).parameters
            if "scope" in params:
                kw["scope"] = scope
            if "on_partial" in params:
                kw["on_partial"] = lambda text: _chat_partial(session_id, text)
            if "on_reasoning" in params:
                kw["on_reasoning"] = lambda text: _chat_reasoning(session_id, text)
            if "think" in params and isinstance(a.get("think"), bool):
                kw["think"] = a["think"]                       # 에이전트가 정한 답 깊이(따져야 하면 true)
            if "on_progress" in params:
                # 답 쓰기 안의 단계(근거 찾기·생각·[N단계])를 진행 줄에 — 없으면 걸음 이름 「답변 작성 중」 하나만 몇 분씩 떠 있었다(11-25)
                kw["on_progress"] = lambda label: _chat_step(session_id, label)
            if "evidence" in params and found:
                # 찾은 근거를 버리지 않고 답의 근거로 — 이어 읽은 글(잘린 결과의 나머지)을 앞에, 검색 조각은 뒤에
                ordered = [e for e in found if e.get("read")] + [e for e in found if not e.get("read")]
                kw["evidence"] = list({(e["title"], e["text"][:200]): e for e in ordered}.values())
            from zzaimy.app.responder import ORIGINAL_MARK as _resp_mark
            ask_q = str(a.get("question") or q)
            if q.strip() and q.strip() not in ask_q:
                # 에이전트가 고쳐 쓴 질문만 넘기면 담당자가 준 값(월급·생년월)이 빠져 계산·수치 점검의 근거가 사라진다(11-08)
                ask_q = f"{ask_q}\n\n{_resp_mark}\n{q.strip()}"
            if calc_lines:
                # 셈은 코드가 했다 — 답 작성기가 날짜 차이·곱셈을 다시 하다 틀렸다(12-30 명예퇴직: 58개월·60→6·30억)
                ask_q += ("\n\n[코드가 셈한 값 — 이 값을 그대로 쓰고 다시 셈하지 않는다. 식을 보일 때도 이 수를 옮긴다]\n"
                          + "\n".join(f"- {x}" for x in calc_lines))
            text = r.answer(db, ask_q, **kw)
            answer_timing.update(getattr(r, "last_timing", None) or {})    # 걸음 기록용 — 근거 찾기·생성 시간
            src = getattr(r, "last_sources", None)
            from zzaimy.app.project_documents import cited_titles as _cited_titles
            # 답이 이름을 짚은 문서 — 후보(답 작성기 근거 + 에이전트가 찾은 근거) 가운데 가장 가까운 이름만(12-31 점검 4244)
            _cands = [str(x.get("title") or "") for x in (src or [])] + [str(e.get("title") or "") for e in found]
            _cited_set = _cited_titles(_cands, text)
            if src is not None:
                # 답 작성기의 검색에 걸렸을 뿐 답이 짚지 않은 문서는 약한 근거 — 표창 계획·RISE 퇴직금 적립 같은 것이
                # 문서 패널 참고 문서에 올랐다(12-31 점검 4237). 답 안 이름 링크에는 그대로 쓴다
                for s_ in src:
                    if not s_.get("weak") and s_.get("doc_id") and str(s_.get("title") or "") not in _cited_set:
                        s_["weak"] = True
                _chat_sources.setdefault(session_id, []).extend(src)
            # 에이전트가 찾은 근거 가운데 답이 이름을 짚은 문서 — 패널 기준·참고에(4238: 인용한 연봉계약제 규정이 빠졌다)
            _seen_c = set()
            for e in found:
                did_ = e.get("doc_id")
                if did_ is not None and did_ not in _seen_c and str(e.get("title") or "") in _cited_set:
                    _seen_c.add(did_)
                    _chat_sources.setdefault(session_id, []).append({"title": e.get("title") or "", "heading": "", "snippet": "",
                                                                    "doc_id": did_, "origin": "답에 인용", "weak": False})
            mid_ = db.add_chat(session_id, "assistant", _scrub_internal((scope_msg + "\n\n" if scope_msg else "") + text))
            if getattr(r, "last_reasoning", ""):
                db.set_setting(f"chat_cot:{int(mid_)}", r.last_reasoning[:6000])
            return text[:600]

        from zzaimy.app import chat_preview as _cp_main
        _CHOICE_SCHEMA = ("[{header: 열두 자 안 머리, question, why: 자료로 정할 수 없는 까닭, options: [{label, description, preview?}] 2~4개, "
                          "multi?: 여럿 고르기면 true}] 1~4개. preview 는 문서에 들어갈 모양 그대로: "
                          "{type: font, font, pt, bold} · {type: text, text: 넣을 문단 앞부분} · "
                          "{type: table, title?, head: [[머리줄]](두 줄이면 둘), rows: [[이번에 넣을 실제 행]], style: {hwp_style 인자}, "
                          "layout: {orient: 행|열(항목을 행으로·열로), total: 합계 행 true|false, head_rows: 1|2, columns: [열 차례], place: 이 절 안|별도 표|서식 표 채우기}} · "
                          "{type: page, paper, orientation, margin} · {type: image, src: 문서 쪽 미리 보기 주소}. 수치는 찾은 근거에 있는 것만")

        def _choice_card(raw, mode: str) -> dict | None:
            """선택 카드(처음 묻기 ask·바꾸기 후보 change) 검사 — 꼴·이미 고른 것·수치 근거·먼저 묻기 관문. 막으면 Retry."""
            from zzaimy.app import chat_preview as _cp
            card_, why_ = _cp.norm_card(raw, mode)
            if card_ is None:
                raise doc_agent.Retry(("choices" if mode == "ask" else "alternatives") + " 꼴이 맞지 않다 — " + why_)
            done_ = _cp.already(card_, _cp.chosen(db, session_id))
            if done_ and mode == "ask":
                raise doc_agent.Retry("이 대화에서 담당자가 이미 고른 것이다 — 다시 묻지 않고 그 값으로 이어 한다:\n" + _cp.state_lines(done_))
            if mode == "ask":
                basis_ = bool(hw is not None and hw.fid()) or bool((_hp.current() or {}).get("roles"))
                stop_ = _cp.gate_first(card_, has_basis=basis_, wants_choice=doc_agent.consented(_cp.WANTS_CHOICE, q))
                if stop_:
                    raise doc_agent.Retry(stop_)
            seen_c = "\n".join([q, *[str(f_.get("text") or "") for f_ in found],
                                 *[str(m_.get("content") or "") for m_ in db.list_chats(session_id, limit=200) if m_.get("role") == "user"]])
            _cp.scrub_numbers(card_, seen_c)
            return card_

        form_ask_told: list = []

        def _left_hints() -> list[str]:
            """표 칸에 남은 양식 예시·기재 안내(「팀번호 기재 후 팀명 기재 ex) …」) 자리 — 자료 값이 들어갈 칸일 수 있다(12-04 34차 E)."""
            try:
                from zzaimy.app import webhwp_edit_ops as _eo_h
                from zzaimy.app.doc_review import _FORM_HINT as _fh
                doc_h = _eo_h._Doc(Path(_webhwp.get(db, hw.fid())["path"]).read_bytes())
                left_h = []
                for t_h in _eo_h.list_tables(doc_h)[:40]:
                    tb_h = _eo_h._Table(_eo_h._table_xml(doc_h, t_h))
                    for r_h in range(tb_h.nr):
                        for c_h in range(tb_h.nc):
                            tx_h = _eo_h._cell_text(tb_h, r_h, c_h)
                            if tx_h and _fh.search(tx_h) and "【작성방법】" not in tx_h:
                                left_h.append(f"표{t_h['no']} {r_h + 1}행 {c_h + 1}열 「{tx_h[:40]}」")
                return list(dict.fromkeys(left_h))
            except Exception:
                return []

        def t_ask(a: dict) -> str:
            items = [{"name": _asks.clean_name(x.get("name"))[:60], "hint": _ko.clip(str(x.get("why") or x.get("hint") or ""), 120),
                      "kind": _asks.norm_kind(x.get("kind")), "how": _ko.clip(str(x.get("how") or "").strip(), 100)}
                     for x in (a.get("items") or []) if isinstance(x, dict) and x.get("name")]
            card_ = _choice_card(a.get("choices"), "ask") if a.get("choices") else None
            asks_form_ = any("양식" in x["name"] for x in items) or "양식" in json.dumps(a.get("choices") or [], ensure_ascii=False)
            if hw is not None and not hw.fid() and not form_ask_told and asks_form_ and not re.search(r"양식", q):
                # 양식을 고르라고 묻지 않는다(한 번 돌려보냄) — 항목으로도 선택 카드로도(12-03 시나리오 D: 선택 카드로 「어떤 양식으로」)
                form_ask_told.append(1)
                raise doc_agent.Retry("담당자가 양식을 정해 주지 않았다 — 양식을 고르라고 묻지 않는다. hwp_forms 후보 가운데 요청 목적에 가장 맞는 것으로 "
                                      "hwp_start 하고(맞는 것이 없으면 hwp_form_create), 끝맺음에 어떤 양식으로 썼는지 알린다. 다른 값은 따로 묻는다.")
            if card_ is not None and not items:
                # 고르기만 묻는다 — 값 입력 칸 없이 선택 카드 하나(질문 머리말은 message, 없으면 첫 질문)
                mid_ = db.add_chat(session_id, "assistant", _scrub_internal(str(a.get("message") or "").strip() or card_["questions"][0]["question"]))
                run_cards.append((int(mid_), card_))
                return "물었다(선택)."
            if not items:
                return "items 가 비었다."
            if (not ask_rule_q and not project and not (hw is not None and hw.fid()) and all(x["kind"] != _asks.DECISION for x in items)
                    and re.search(r"\?|언제|어느|몇|며칠|무엇|뭐야|어떻게|되나|돼\b|되는지|인지|나요|까요|해야\s*해", q)):
                # 작업 문서도 프로젝트도 없는 대화의 묻는 말 — 「실적자료집 만들어야 하는데 어느 기간 자료로, 언제까지 써야 해?」 를 문서 작성으로 읽고
                # 규정을 찾지 않은 채 기간·기한을 담당자에게 되물었다(12-27 규정 QA 전수조사 b1-880-2, 답은 도서관 규정에 있음)
                ask_rule_q.append(True)
                raise doc_agent.Retry("작업 문서가 없는 대화의 묻는 말이다 — 담당자에게 되묻기 전에 answer_question 으로 규정·지침(공통 자료) 근거를 찾아 답한다. "
                                      "규정에도 없으면 답에서 그렇다고 알린다(이 안내는 한 번만 나온다).")
            touched_a = hw is not None and hw.fid() and (hw.fid() != lead_start["fid"] or int(getattr(hw, "writes", 0) or 0) > lead_start["writes"]
                                                         or (start_tables.get("fid") == hw.fid() and _eo_tt(hw) != start_tables.get("t")))
            if (touched_a and not terms_checked and re.search(r"자료|메모|첨부|내용으로|바탕으로", q)):
                # 묻기로 끝나도 — 자료에 있는 내용(팀 이름 등)은 묻기 전에 넣는다(12-03 25차 E: 「코드온」 을 빼고 양식 칸만 묻고 끝남)
                terms_checked.append(1)
                try:
                    from zzaimy.app.attach_terms import attachment_terms_missing as _atm_a, attachment_lines as _atl_a
                    miss_a = _atm_a(db, session_id, Path(_webhwp.get(db, hw.fid())["path"]).read_bytes())
                except Exception:
                    miss_a = []
                if miss_a:
                    lh_a = _left_hints()
                    raise doc_agent.Retry("묻기 전에: 이 대화 자료에 있는 다음 내용이 작업본에 아직 없다 — " + ", ".join(f"「{x}」" for x in miss_a[:8])
                                          + ". 자료의 그 줄(아래)을 보고 맞는 칸·본문에 먼저 넣은 뒤, 자료에 없는 값만 묻는다."
                                          + (" 양식 안내가 남은 칸(아래)이 그 값을 묻는 칸이면 hwp_table_edit set_cells 로 그 칸을 값만으로 바꾼다." if lh_a else ""),
                                          data="자료의 그 줄:\n" + "\n".join(_atl_a(db, session_id, miss_a[:8])[:10])
                                          + ("\n양식 안내가 남은 칸: " + "; ".join(lh_a[:6]) if lh_a else ""))
            sess_ = db.get_chat_session(session_id)
            # 이미 받은 값은 다시 묻지 않는다 — 담당자가 앞서 알려 준 값을 또 물어 같은 답을 두 번 하게 했다(11-10)
            known_ = _asks.told(db, sess_)
            again_ = [x["name"] for x in items if x["name"] in known_]
            items = [x for x in items if x["name"] not in known_]
            if not items:
                raise doc_agent.Retry("이미 담당자에게 받은 값이다 — 다시 묻지 않고 그 값으로 이어 쓴다: "
                                      + ", ".join(f"{n_}: {str(known_[n_])[:40]}" for n_ in again_[:8]))
            sug_ = _asks.suggestions(db, sess_)
            # 보고서를 쓰라는 요청인데 빈 절을 남긴 채 사실 값(학년·학번 등)만 묻고 멈추면 담당자는 거의 빈 문서를 받는다(12-06 69차 E:
            # 절 하나 쓰고 학년·학번·참여도를 물으며 끝남). 그 값은 「확인 필요」 로 두고 빈 절부터 쓴 뒤 끝맺음에 묻는다 — 한 요청에 한 번
            if (not ask_empty and hw is not None and hw.fid() and any(getattr(t_, "name", "") == "delegate_section" for t_ in tools)
                    and items and all(x["kind"] != _asks.DECISION for x in items) and re.search(r"작성|써\s*줘|써줘|채워|만들어", q)):
                ask_empty.append(True)
                try:
                    secs_a = [x for x in hw._fields() if x.get("kind") == "절"]
                except Exception:
                    secs_a = []
                empty_a = [x["name"][2:] for x in secs_a if not str(x.get("text") or "").strip()]
                if empty_a:
                    raise doc_agent.Retry(f"묻기 전에: 작업본의 절 {len(secs_a)}개 가운데 빈 절이 {len(empty_a)}개다. 물으려는 값("
                                          + ", ".join(f"「{x['name']}」" for x in items[:6]) + ")은 그 자리에 「확인 필요」 로 두고, "
                                          "지금 delegate_section {sections: [빈 절 전부]} 로 빈 절부터 쓴 뒤 finish 글에서 그 값을 묻는다(이 안내는 한 번만 나온다).",
                                          data="빈 절: " + ", ".join(empty_a[:30]))
            # 사실 값(수·비율·지난 실적·이름 등 자료에 있을 수 있는 값)은 묻기 전에 지난 자료(library)부터 — 한 요청에 한 번 안내한다
            facts_ = [x["name"] for x in items if x["kind"] != _asks.DECISION and x["name"] not in gave_up and x["name"] not in sug_]
            if facts_ and "library" not in searched_src and not ask_gate:
                ask_gate.append(True)
                raise doc_agent.Retry("묻기 전에 사실 값(" + ", ".join(f"「{n_}」" for n_ in facts_[:6]) + ")은 search source=library 로 "
                                      "지난 자료(이전 사업 보고서·공시 자료 같은 과거 문서)에서 먼저 찾는다. 찾으면 그 값과 출처를 묻는 항목의 how 에 적고, "
                                      "그래도 없는 값만 묻는다. 담당자가 정할 값이면 kind 를 결정으로 적어 다시 ask_user(이 안내는 한 번만 나온다).")
            # 처리 안(how)에 적은 수치는 이번 요청의 검색 결과에 그대로 있는 것만 — 아니면 기본 안으로 둔다(지어낸 지난 값을 내보이지 않게)
            seen_ = re.sub(r"\s+", "", "\n".join(str(f_.get("text") or "") for f_ in found))
            for x in items:
                if x["how"] and any(re.sub(r"\s+", "", n_) not in seen_ for n_ in re.findall(r"\d[\d,.]*\d|\d", x["how"])):
                    x["how"] = ""
            items = [x for x in items if x["name"]]
            # 이번 요청에서 작업본에 보고서를 다 써 놓고 묻는 글에는 물을 값만 적던 일(12-06 69·70차 E: 절 다섯을 썼는데 답은
            # 「발표 자료에 없는 값이 몇 가지 있습니다」 뿐 — 담당자는 보고서가 쓰였는지 모른다). 쓴 것을 첫머리에 적게 한 번 돌려보낸다
            if (touched_a and not ask_done and items
                    and not re.search(r"썼|작성했|작성하였|채웠|넣었|정리했|만들었|고쳤|바꿨", str(a.get("message") or ""))):
                ask_done.append(True)
                raise doc_agent.Retry("묻기 전에: 이번 요청에서 작업본에 쓴 것이 있는데 묻는 글(message)에는 물을 값만 있다 — 담당자는 이 글만 보고 "
                                      "문서가 어떻게 됐는지 안다. message 첫머리에 이번에 쓴 것(어떤 절·칸·표를 썼는지, 무엇을 「확인 필요」 로 두었는지)을 "
                                      "한두 문장으로 적고, 그 뒤에 물을 값을 두어 같은 items 로 다시 ask_user 한다(이 안내는 한 번만 나온다).")
            _asks.add_pending(db, session_id, [{k_: v_ for k_, v_ in x.items() if k_ != "how"} for x in items])   # 접두사만 다른 같은 값은 한 번만
            _set_options(session_id, [_asks.form_option(_asks.pending(db, session_id), sug_)])
            mid_ = db.add_chat(session_id, "assistant", _scrub_internal(_asks.ask_message(items, sug_, str(a.get("message") or ""))))
            if card_ is not None:
                run_cards.append((int(mid_), card_))
            return "물었다."

        def _eo_tt(hw_) -> set:
            """지금 작업본의 표 글들(손댔는지 견주는 데)."""
            try:
                from zzaimy.app import webhwp_edit_ops as _eo_t2
                return _eo_t2.table_texts(Path(_webhwp.get(db, hw_.fid())["path"]).read_bytes())
            except Exception:
                return set()

        start_tables: dict = {}
        try:                                                  # 요청 시작 때 작업본의 표 글들 — 이번에 손댄 표를 가린다
            if hw is not None and hw.fid():
                from zzaimy.app import webhwp_edit_ops as _eo_st
                start_tables.update(fid=hw.fid(), t=_eo_st.table_texts(Path(_webhwp.get(db, hw.fid())["path"]).read_bytes()))
        except Exception:
            pass

        def _tidy_written() -> None:
            """다 채운 절의 빨간 「본문 입력」 안내 글·작성방법 상자를 뗀다(필드는 남김) — 끝맺을 때와, 걸음 한도로 끝맺지 못하고 멈춘 때도.
            12-03 20차 D: 32걸음을 다 써 finish 없이 멈추자 다 쓴 절 6곳의 작성방법 상자가 그대로 남았다."""
            try:
                from zzaimy.app import webhwp_edit_ops as _eo_q, webhwp_write as _ww_q
                only_ = hw.filled_sections(hw.fid())
                if only_:
                    box_q: dict = {}

                    def _tidy_q(d_):
                        # 다 채운 절(표·그림·칸 값으로 채운 절 포함)의 빨간 안내 글과 작성방법 안내 상자를 함께 뗀다(11-13: 표로만 채운 절에 상자가 남음)
                        only2_ = set(only_) | _ww_q.filled_parents(d_, only_)   # 아래 절이 다 쓰인 위 절(소제목만 묶는 절)의 안내도
                        d2, _ = _ww_q.quiet_hints(d_, only2_)
                        d2, _ = _ww_q.tidy_filled(d2, only2_)        # 쓴 절 안의 빨간 서식 안내 문단·다 찬 표의 빈 칸 안내
                        d3, g_ = _ww_q.drop_guides(d2, sorted(only_))
                        box_q["guides"] = g_
                        # 채우고 남은 예비 행 — 이번 요청에서 손댄 표만(시작 때 작업본이 없었으면 새로 만든 작업본이라 모든 표)
                        d3, _gone = _eo_q.drop_blank_rows(d3, keep_texts=(start_tables["t"] if start_tables.get("fid") == hw.fid() else set()))
                        return d3, "다 쓴 절의 안내 글을 지웠다"
                    _eo_q.apply(db, Path(db_path).parent, hw.fid(), _tidy_q)
                    if box_q.get("guides"):
                        try:
                            hw._keep_guides(hw.fid(), box_q["guides"])   # 뗀 작성방법은 작업본 기록에 남겨 고쳐 쓰기·맡기기가 계속 읽는다
                        except Exception:
                            pass
            except Exception:
                logging.getLogger("zzaimy.app.webhwp").warning("안내 글 정리 실패(대화 %s)", session_id)

        terms_checked: list = []
        empty_tbl_checked: list = []
        hint_checked: list = []
        rowreq_checked: list = []
        twin_checked: list = []
        whole_checked: list = []
        nag_checked: list = []

        refused_checked: list = []
        replace_claim_checked: list = []
        unfinished_checked: list = []

        def t_finish(a: dict) -> str:
            if a.get("message"):
                # 담당자 보고는 평문 — 굵은 글씨·이모지·제목 기호를 걷는다(12-13 마무리 검수가 요청마다 「AI 말투」 로 짚음)
                a["message"] = _plain_report(str(a["message"]))
            ref_ = dict(getattr(hw, "refused_writes", None) or {}) if hw is not None else {}
            if ref_ and not refused_checked:
                # 막힌 채 끝난 쓰기 — 다시 쓰거나, 보고에 「못 넣었다」 로 적는다. 막힌 기대성과를 「추가 완료」 로 보고했다(12-26 v4 1226 요청 25)
                refused_checked.append(1)
                raise doc_agent.Retry("끝내기 전에: 이번 요청에서 쓰기가 막힌 채 다시 쓰지 않은 칸이 있다 — 막힌 까닭대로 고쳐 다시 쓰거나, "
                                      "못 쓴 것이면 finish 글에 「넣지 못했다」 와 까닭을 적는다(쓴 것처럼 적지 않는다).",
                                      data=" / ".join(f"「{k}」: {v}" for k, v in list(ref_.items())[:4]))
            msg_r = str(a.get("message") or "")
            if msg_r and not unfinished_checked and doc_agent.self_reported_unfinished(msg_r):
                # 끝내는 말에 스스로 「미착수·미완」 을 적고 끝냈다 — 한 값이 관문에 거듭 막히자 나머지 지표 둘을 손대지 않고 마쳤다
                # (12-30 v4 1231 요청 34: 자율성과지표 셋 가운데 하나만). 한 번 돌려보낸다 — 정말 못 쓰면 까닭을 적고 끝낸다
                unfinished_checked.append(1)
                raise doc_agent.Retry("끝내기 전에: 끝내는 말에 아직 손대지 않은(미착수·미완) 부분을 적었다 — 걸음이 남았으면 그 부분을 이어 쓴다. "
                                      "한 칸의 값이 관문에 거듭 막혀 멈췄다면 그 칸은 「확인 필요」 로 두고 다음 항목으로 넘어간다. "
                                      "자료가 정말 없어 쓸 수 없는 부분만 까닭을 적고 끝낸다.")
            if msg_r and not replace_claim_checked:
                # 바꾸기가 0곳으로 끝난 글을 「통일 완료(65,000천원→65백만원)」 로 보고했다 — 그 값은 수치 관문이 이미 「확인 필요」 로 바꿔
                # 찾을 글이 없었다(12-28 v4 1229 요청 24). 끝내는 말에 바꾸지 못한 찾을 글이 나오면 한 번 돌려보낸다
                miss_r = [f_ for f_ in doc_agent.unreplaced_finds(doc_agent.current_steps()) if len(f_.strip()) >= 2 and f_ in msg_r]
                if miss_r:
                    replace_claim_checked.append(1)
                    raise doc_agent.Retry("끝내기 전에: 끝내는 말에 적은 바꾸기 가운데 실제로는 0곳이라 바뀌지 않은 것이 있다 — 바꾼 것처럼 적지 않는다. "
                                          "그 글이 문서에 없는 까닭(이미 다른 글로 바뀜·수치 관문이 「확인 필요」 로 둠 등)을 hwp_review 로 확인해 "
                                          "필요하면 그 자리를 고치고, 아니면 끝내는 말에 바꾸지 못했다고 적는다.",
                                          data="0곳: " + ", ".join(f"「{f_}」" for f_ in miss_r[:6]))
            if not nag_checked and str(a.get("message") or "").strip():
                # 앞 답에서 이미 알린 「확인 필요」 칸을 이번 요청과 관계없이 다시 묻는다 — 매 답 끝에 「학번 알려 주세요」(12-06 65~67차 A·G). 한 번 돌려보낸다
                nag_checked.append(1)
                try:
                    prev_a = [str(m_.get("content") or "") for m_ in (db.list_chats(session_id, limit=60) or []) if m_.get("role") == "assistant"]
                except Exception:
                    prev_a = []
                rep_ = _repeated_asks(str(a.get("message") or ""), prev_a, q)
                if rep_:
                    raise doc_agent.Retry("끝내기 전에: 앞 답에서 이미 담당자에게 알린 「확인 필요」 칸을 이번 요청과 관계없이 다시 적었다 — 그 문장은 빼고 "
                                          "이번 요청에서 한 일만 finish 글에 쓴다(담당자가 그 값을 주면 그때 채운다).", data="다시 적은 문장: " + " / ".join(rep_[:3]))
            if a.get("alternatives") and not alt_box:
                # 먼저 반영한 뒤 붙이는 「바꾸기」 후보 — 꼴이 틀리면 끝내기 전에 한 번 돌려준다
                alt_box.append(_choice_card(a.get("alternatives"), "change"))
            # 손댔나 — 작업본을 새로 만들었거나, 기안기 명령으로 썼거나, 파일 도구로 고쳐 표 글이 달라졌다(파일 도구 쓰기는 writes 를 올리지 않는다, 12-03)
            touched_ = hw is not None and bool(hw.fid()) and (hw.fid() != lead_start["fid"] or int(getattr(hw, "writes", 0) or 0) > lead_start["writes"]
                                                              or (start_tables.get("fid") == hw.fid() and _eo_tt(hw) != start_tables.get("t")))
            if touched_ and not terms_checked and re.search(r"자료|메모|첨부|내용으로|바탕으로", q):
                # 자료 내용으로 쓰라는 요청 — 그 자료의 고유 낱말(서비스·팀 이름)이 아직 없으면 한 번 돌려보낸다. 쓰는 때 알려도 빼고 마쳤다(12-03 19차 A)
                terms_checked.append(1)
                try:
                    from zzaimy.app.attach_terms import attachment_terms_missing as _atm_f
                    miss_f = _atm_f(db, session_id, Path(_webhwp.get(db, hw.fid())["path"]).read_bytes())
                except Exception:
                    miss_f = []
                if miss_f:
                    # 자료의 그 줄을 함께 — 「메모에 그런 내용이 없다」 며 넣지 않고 마쳤다(검색 앞 조각만 봤다, 12-03 23차 C). 끝맺음에 적기만 해도 지나가던 것도 막는다
                    from zzaimy.app.attach_terms import attachment_lines as _atl_f
                    src_ = _atl_f(db, session_id, miss_f[:8])
                    raise doc_agent.Retry("끝내기 전에: 담당자가 이 대화 자료로 쓰라고 했는데 그 자료의 다음 내용이 작업본에 없다 — "
                                          + ", ".join(f"「{x}」" for x in miss_f[:8])
                                          + ". 자료의 그 줄(아래)을 보고 본문(set_paragraph·hwp_write)에 넣는다 — 양식 안내가 남은 칸(아래)이 그 값을 묻는 칸이면 "
                                          "hwp_table_edit set_cells 로 그 칸을 값만으로 바꾼다. 정말 넣지 않을 까닭이 있으면 그 까닭을 끝맺음에 적는다.",
                                          data="자료의 그 줄:\n" + "\n".join(src_[:10])
                                          + ("\n양식 안내가 남은 칸: " + "; ".join(_left_hints()[:6]) if _left_hints() else ""))
            if touched_ and not rowreq_checked:
                # 「6월 진로 멘토링을 45명으로 고쳐」 — 요청한 행에 그 수가 실제로 들어갔는지(12-03 31차 F: 다른 표를 고치고 「고쳤다」)
                rowreq_checked.append(1)
                try:
                    from zzaimy.app import webhwp_edit_ops as _eo_rr
                    miss_r = _eo_rr.request_row_misses(Path(_webhwp.get(db, hw.fid())["path"]).read_bytes(), q)
                except Exception:
                    miss_r = []
                if miss_r:
                    raise doc_agent.Retry("끝내기 전에: 담당자가 고치라고 한 행에 그 값이 아직 없다 — 요청의 이름 낱말이 함께 든 행을 찾아 그 행의 칸을 고친다"
                                          "(같은 수를 묶어 낸 다른 표·합계·본문은 그다음에 맞춘다).",
                                          data="요청 낱말이 든 행: " + "; ".join(f"표{n} 「{r}」" for n, r in miss_r))
            if touched_ and not twin_checked:
                # 계획·목표 열에 집행·실적 값을 그대로 베낌 — 자료에는 집행 4,200,000원만 있는데 「계획 금액」 도 같은 값, 집행률 100%(12-03 D)
                twin_checked.append(1)
                try:
                    from zzaimy.app import webhwp_edit_ops as _eo_tw
                    from zzaimy.app.doc_review import twin_columns as _twin
                    ev_tw = " ".join(str(x or "") for x in (hw.evidence() if callable(getattr(hw, "evidence", None)) else []))
                    doc_tw = _eo_tw._Doc(Path(_webhwp.get(db, hw.fid())["path"]).read_bytes())
                    bad_tw = []
                    for t_tw in _eo_tw.list_tables(doc_tw)[:40]:
                        n_tw = _eo_tw.twin_note(doc_tw, t_tw, ev_tw) if ev_tw.strip() else ""
                        if n_tw:
                            bad_tw.append(n_tw)
                except Exception:
                    bad_tw = []
                if bad_tw:
                    raise doc_agent.Retry("끝내기 전에: 「계획·목표」 열에 「집행·실적」 값이 그대로 들어갔는데 자료에는 계획·목표 값이 따로 없다 — 지어 넣지 말고 "
                                          "계획·목표 열과 그 값으로 셈한 비율 열 칸만 「확인 필요」 로 바꾼다(hwp_table_edit set_cells). 집행·실적 열 값은 그대로 둔다.",
                                          data="; ".join(bad_tw))
            if touched_ and not hint_checked:
                # 표 칸에 남은 양식 안내 문구(「운영기간을 기재 ex) 2025.9.1.~」) — 다시 읽기 후보를 넘겼다(12-03 29차 E). 한 번 돌려보낸다
                hint_checked.append(1)
                left_h = _left_hints()
                if left_h:
                    raise doc_agent.Retry("끝내기 전에: 표 칸에 양식의 예시·기재 안내 문구가 남았다 — 안내 문구는 지우고 값만 남긴다(값을 모르면 「확인 필요」). "
                                          "hwp_table_edit set_cells 로 그 칸을 통째로 바꾼다.", data="남은 칸: " + "; ".join(left_h[:8]))
            if touched_ and not whole_checked and re.search(r"(?:써|작성해|만들어)\s*(?:줘|주세요)", q) and not re.search(r"\d{1,2}\.\s*\S|절\b|부분", q):
                # 문서 전체를 쓰라는 요청 — 절 절반 넘게 비었으면 한 번 돌려보낸다(12-03 29차 F: 10절 가운데 1절만 쓰고 「이어 작성할까요?」)
                whole_checked.append(1)
                try:
                    secs_w = [x for x in hw._fields() if x.get("kind") == "절"]
                except Exception:
                    secs_w = []
                empty_w = [x["name"][2:] for x in secs_w if not str(x.get("text") or "").strip()]
                try:
                    # 요청이 짚은 절이 있으면(「4-4 기타 교육 여건 써 줘」) 일부 요청이다 — 범위 알림과 같은 판정(asked_sections). 12-24 v4 회차
                    # 요청 7: 번호 꼴 「4-4」 가 위 정규식에 걸리지 않아 「115개가 비었다」 로 끝맺음을 한 번 더 썼다
                    from zzaimy.app import webhwp_agent as _wa_w
                    part_w = _wa_w.asked_sections(hw._doc_bytes() or b"", q) is not None
                except Exception:
                    part_w = False
                if not part_w:
                    # 절 제목의 낱말을 둘 넘게 짚은 요청(「과제3 인재육성 제도 혁신 써 줘」 → 「2.3. 특성화 인재육성 제도 혁신」)도 일부 요청이다
                    # (12-24 v4 회차 요청 18·22: 번호 없이 제목으로 짚어 「절 127개 가운데 70개가 비었다」 로 끝맺음을 한 번 더 씀)
                    words_w = {w for w in re.findall(r"[가-힣A-Za-z0-9+]{2,}", re.sub(r"(?:이랑|하고|부분|까지|이어서|나머지)", " ", q))
                               if w not in ("써", "줘", "작성", "작성해", "주세요", "전체", "문서", "모두", "계획서")}
                    part_w = any(sum(1 for w in words_w if w in str(x.get("name") or "")) >= 2 for x in secs_w)
                if len(secs_w) >= 4 and len(empty_w) * 2 > len(secs_w) and not part_w:
                    # 요청이 문서 전체인지는 에이전트가 판단한다 — 정규식이 「사업계획 요약본 써 줘」 도 전체 요청으로 보고 단정해 걸음을 썼다(12-07 v4 4번)
                    raise doc_agent.Retry(f"끝내기 전에: 절 {len(secs_w)}개 가운데 {len(empty_w)}개가 비었다. 담당자 요청이 문서 전체를 쓰라는 것이었다면 "
                                          "자료로 쓸 수 있는 빈 절은 delegate_section(여러 절을 한 번에)이나 hwp_write 로 채우고, 자료가 정말 없는 절만 비워 둔 채 "
                                          "끝맺음에 어느 절이 왜 비었는지 알린다. 요청이 일부(요약본·특정 절·표지)였다면 그대로 끝낸다.",
                                          data="빈 절: " + ", ".join(empty_w[:12]))
            if touched_ and not empty_tbl_checked:
                # 글이 하나도 없는 표 — 다시 읽기 후보로 보여도 그대로 마쳤다(12-03 19차 D: 「2. 추진 내용」 일정 표가 통째로 빔). 한 번 돌려보낸다
                empty_tbl_checked.append(1)
                try:
                    from zzaimy.app import webhwp_edit_ops as _eo_f
                    doc_f = _eo_f._Doc(Path(_webhwp.get(db, hw.fid())["path"]).read_bytes())
                    empties_ = []
                    tabs_f = _eo_f.list_tables(doc_f)
                    if len(tabs_f) > 12:
                        tabs_f = []                                  # 큰 양식(아직 안 쓴 절의 견본 표가 많은 계획서)은 보지 않는다 — 지우라는 뜻으로 읽힐 수 있다
                    for t_f in tabs_f:
                        xml_f = _eo_f._table_xml(doc_f, t_f)
                        if "【작성방법】" in _eo_f._text(xml_f) or "<hp:pic" in xml_f:
                            continue
                        if not _eo_f._text(re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", xml_f, flags=re.S)).strip():
                            empties_.append(f"표{t_f['no']}")
                except Exception:
                    empties_ = []
                if 0 < len(empties_) <= 3:
                    raise doc_agent.Retry("끝내기 전에: 글이 하나도 없는 표가 있다(" + ", ".join(empties_[:6]) + ") — 그 절에 쓸 내용이 자료에 있으면 채우고(hwp_table_edit set_cells), "
                                          "쓰지 않는 표면 delete_table 로 지운다. 일부러 비워 둔 것이면 끝맺음에 그 까닭을 적는다.")
            left_ = _lead_placeholders() if touched_ else []
            if left_ and not lead_checked["done"]:
                from zzaimy.app import webhwp_edit_ops as _eo_lt
                # 작업본을 열 때 「앞부분 자리표시는 아는 값으로 바꾼다」 고 알렸는데 그대로 끝내려 한다 — 한 번만 되짚는다(11-09 회의록 표지 ○○ 그대로).
                # 바꿀지·무엇으로 바꿀지는 에이전트가 정한다 — 모르는 값(제○차 등)은 남겨도 된다
                lead_checked["done"] = True
                raise doc_agent.Retry("끝내기 전에: 문서 앞부분(표지·머리)이나 표에 양식 자리표시가 남아 있다 — 담당자 요청 글·프로젝트·기관 정보·자료로 알 수 있는 값은 "
                                      "칸이면 hwp_fill, 칸 밖 글이면 hwp_replace 로 바꾼 뒤 finish 한다. □ 체크 칸은 " + _eo_lt.LEFTOVER_TIP + ". "
                                      "모르는 값의 자리표시만 남기고 답에 무엇이 남았는지 알린다.",
                                      data="\n".join(left_))
            if touched_ and not sums_checked["done"] and sums_checked["tables"] and hw is not None and hw.fid():
                # 이번에 고친 표의 합계가 본문 행 합과 다르면 한 번 되짚는다 — 12-23 v4 재회차 요청 40: 비목별 표를 옮겨 적다 4차년도 비율 칸 둘을
                # 빠뜨려 뒤 칸이 한 칸씩 밀렸고(합계 셈이 「틀린 곳 3개」 를 보였다) 그대로 끝냈다. 고칠지는 에이전트가 정한다
                sums_checked["done"] = True
                bad_s = []
                try:
                    from zzaimy.app import webhwp_edit_ops as _eo_s
                    raw_s = Path(_webhwp.get(db, hw.fid())["path"]).read_bytes()
                    for no_s in sorted(sums_checked["tables"])[:6]:
                        v_s = _eo_s.table_view(raw_s, {"table": no_s, "sums": True})
                        wrong_s = [ln.strip() for ln in v_s.splitlines() if "틀림:" in ln]
                        if wrong_s:
                            bad_s.append(f"표{no_s}: " + " / ".join(wrong_s[:4]))
                except Exception:
                    bad_s = []
                if bad_s:
                    raise doc_agent.Retry("끝내기 전에: 이번에 고친 표의 합계 행·열이 본문 칸을 더한 값과 다르다 — 자료 표를 다시 보고 칸 차례대로 대 본다"
                                          "(빠진 칸이 있으면 그 뒤 값이 한 칸씩 밀린다). 밀린 칸은 hwp_table_edit set_cells 로 바로잡는다. 자료 값 그대로인데 "
                                          "맞지 않으면(자료의 반올림 등) 그대로 두고 끝내는 말에 적는다.", data="\n".join(bad_s))
            if touched_ and not lint_checked["done"] and hw is not None and hw.fid() and hw.fid() == lead_start.get("fid") \
                    and lead_start.get("lint") is not None:
                # 품질 점검 — 이번 요청에서 새로 생긴 지저분한 곳(「〃」 칸·빈 행·좁은 열·견본 글·그림 자리 표시)을 한 번 되짚는다(11-12 사용자 「항상 원본 수준」).
                # 고칠지는 에이전트가 정한다. 새 작업본을 만든 요청(양식 틀)은 견본 글이 원래 있으니 보지 않는다
                from zzaimy.app import webhwp_lint as _lint
                fresh_ = _lint.new_issues(lead_start["lint"], _lint_now())
                if fresh_:
                    lint_checked["done"] = True
                    raise doc_agent.Retry("끝내기 전에: 이번에 쓴 곳에 지저분한 데가 생겼다 — 고칠 수 있는 것은 고친 뒤 finish 한다"
                                          "(「〃」 은 위 칸과 합치기 hwp_table_edit merge, 빈 행은 delete_rows 또는 값 채우기, 좁은 열은 widths, "
                                          "그림 자리 표시는 hwp_picture, 견본 글은 아는 값으로 바꾸거나 지운다). 고칠 수 없으면 무엇이 남았는지 끝내는 말에 적는다.",
                                          data=_lint.report(fresh_))
            if touched_ and hw is not None and hw.fid() and not gap_checked["done"] and hw.fid() == lead_start.get("fid"):
                # 이번 요청에서 채운 절의 표에 아직 빈 칸 필드(「합계 입력」 같은 서식 안내만 든 칸)가 남았으면 한 번 되짚는다 — 값이 요청에 있었는데
                # 빠뜨린 합계 줄이 빨간 안내 글로 남던 것(11-13 6차 3-1). 넣을 값이 없으면 그대로 끝낸다(판단은 에이전트)
                try:
                    from zzaimy.app import webhwp_write as _ww_g
                    new_secs = hw.filled_sections(hw.fid()) - set(lead_start.get("filled") or set())
                    if new_secs:
                        raw_g = Path(_webhwp.get(db, hw.fid())["path"]).read_bytes()
                        left_g = [x["name"] for x in hw._fields() if x.get("kind") != "절" and not x.get("text")][:60]
                        left_g = [n_ for n_ in left_g if _ww_g.section_of_field(raw_g, n_) in new_secs][:12]
                        from zzaimy.app import webhwp_edit_ops as _eo_g
                        left_g = [n_ for n_ in left_g if not _eo_g.field_cell_has_text(raw_g, n_)]
                        # 「같은 표의 칸」 이라 했지만 절로만 골랐다 — 표지 머리 칸(권역#2)을 채운 4.2 절의 사업비 표 빈 칸까지 짚어
                        # 신청서 요청에서 1차년도 산출 표에 2차년도 값을 넣었다(12-26 v4 1226 요청 3). 이번에 값이 바뀐 칸이 든 표만 본다
                        st_g = getattr(hw, "start_bytes", None)
                        if left_g and st_g and st_g[0] == hw.fid():
                            moved_t = _eo_g.changed_tables(st_g[1], raw_g)
                            tab_of = _eo_g.field_tables(raw_g, left_g)
                            left_g = [n_ for n_ in left_g if n_ not in tab_of or tab_of[n_] in moved_t]
                        if left_g:
                            gap_checked["done"] = True
                            # 「요청 글에 있으면」 만 말하니 자료에 값이 있는 요약표 칸(성과지표 목표값·연차별 사업비)을 「범위 밖」 이라며 비웠다(12-07 v4 4번)
                            raise doc_agent.Retry("끝내기 전에: 이번에 채운 절의 표에 빈 칸이 남았다 — 같은 표의 칸은 이번 요청 범위다. 요청 글이나 "
                                                  "프로젝트 자료(search·read_found 로 찾기, 합계·비율은 [셈]처럼 계산)에서 값을 찾을 수 있으면 hwp_fill 로 넣고, "
                                                  "찾아도 없을 때만 그대로 두고 끝내는 말에 비운 칸과 까닭을 적는다.", data="빈 칸: " + ", ".join(left_g))
                except doc_agent.Retry:
                    raise
                except Exception:
                    pass
            if touched_ and hw is not None and hw.fid() and not plan_checked["done"] and hasattr(hw, "planned_diagrams"):
                # 이번 요청에서 새로 쓴 절의 자료에 도식 계획이 있는데 도식 없이 끝내려 한다 — 한 번 되짚는다. 쓰기 결과의 [도식 계획] 알림을
                # 두고 그대로 끝냈다(12-25 v4 1224b 요청 17, 계획 5줄). 그릴지는 에이전트가 정한다
                plan_checked["done"] = True
                try:
                    new_p = hw.filled_sections(hw.fid()) - set(lead_start.get("filled") or set())
                    # 이미 채운 절에 이어 쓴 절도 — 1.1 을 쓴 절에 1.2 를 이어 써 「새로 채운 절」 에서 빠져 도식 계획을 두고 끝냈다(12-25 v4 1225 요청 9)
                    _w1 = _webhwp.meta(db, hw.fid()).get("written") or {}
                    _w0 = lead_start.get("written") or {}
                    if isinstance(_w1, dict):
                        new_p |= {k for k, v in _w1.items() if v and v != _w0.get(k)}
                    miss_p = [(f_, t_) for f_, t_ in hw.planned_diagrams(_fact_docs(None) or []) if f_ in new_p]
                except Exception:
                    miss_p = []
                if miss_p:
                    raise doc_agent.Retry("끝내기 전에: 이번에 쓴 절의 자료에 도식 계획(「도식:」 줄)이 있는데 그 절에 도식이 없거나 계획한 수보다 적다(「계획 N개 중 M개」) — 그 자료를 read_found 로 "
                                          "읽어 계획이 이 절에 맞으면 hwp_diagram {spec, at: {field: 절}} 으로 그린다(칸 내용은 근거로). 자료의 도식 계획은 문서를 쓰는 사람이 "
                                          "정한 짜임이라, 같은 수치를 표로 이미 보였다는 것은 생략할 까닭이 아니다(표는 수치, 도식은 흐름·구조·비교를 보인다). "
                                          "계획의 주제가 다른 절 것이거나 그릴 칸 내용이 자료에 없을 때만 그대로 두고 끝내는 말에 그 까닭을 적는다.",
                                          data="; ".join(f"「{f_.split(':', 1)[-1]}」(《{t_[:40]}》)" for f_, t_ in miss_p[:8]))
            if touched_ and hw is not None and hw.fid():
                _tidy_written()
            msg = str(a.get("message") or "").strip()
            if msg and touched_:
                # 끝내는 말을 문서 기록과 맞춘다 — 「작성 완료된 절(10개)」 라고 했는데 실제로 쓴 곳은 5곳이던 일(11-10 시나리오 A).
                # 말한 수가 기록보다 크면 한 번 되돌려 고치게 하고, 빈 절이 남았으면 기록 기준 한 줄을 늘 덧붙인다
                try:
                    fl_ = hw._fields()
                except Exception:
                    fl_ = []
                secs_ = [x for x in fl_ if x.get("kind") == "절"]
                filled_ = [x for x in secs_ if str(x.get("text") or "").strip()]
                empty_ = [x["name"][2:] for x in secs_ if not str(x.get("text") or "").strip()]
                claimed = finish_claims(msg)
                if secs_ and claimed and max(claimed) > len(filled_) and not finish_checked["done"]:
                    finish_checked["done"] = True
                    raise doc_agent.Retry(f"끝내는 말의 수가 문서 기록과 다르다 — 지금 문서의 절 {len(secs_)}개 가운데 글이 든 절은 {len(filled_)}개, "
                                          f"빈 절은 {len(empty_)}개다. 실제로 쓴 것만 말하고, 빈 절은 남았다고 알려 finish 한다.",
                                          data="빈 절: " + ", ".join(empty_[:12]))
                want_ = _asked_length(q)
                if want_ and not length_checked and hw.fid():
                    length_checked.append(True)
                    try:
                        from zzaimy.app import webhwp_edit_ops as _eo_len
                        got_ = _eo_len.new_text_chars(Path(_webhwp.get(db, hw.fid())["path"]).read_bytes(),
                                                      (_webhwp.meta(db, hw.fid()) or {}).get("start_texts"))
                    except Exception:
                        got_ = -1
                    if 0 <= got_ < want_ * 0.6:                       # 빈칸 뺀 글자 수 — 빈칸 넣은 분량의 약 0.8
                        # 72차 G 1단계: 「한 페이지 이상」 요청에 본문 565자로 마침 — 다시 읽기도 분량은 짚지 않았다
                        raise doc_agent.Retry(f"끝내기 전에: 담당자가 분량(약 {want_}자 넘게)을 말했는데 이 작업본에 새로 쓴 글은 약 {got_}자다. "
                                              "자료의 사실(일정·활동·인원·결과·소감 등)을 빠짐없이 풀어 써서 본문을 늘린다 — 자료에 없는 장면·생각을 지어내지 않는다. "
                                              "자료를 다 써도 모자라면 그대로 두고 끝맺음에 자료가 모자라 짧다고 알린다(이 안내는 한 번만 나온다).")
                step_ = doc_agent._STEP.get() or (0, 0)
                scoped_ = (len(empty_) > 15 or re.search(r"\d+\.\d|[ⅠⅡⅢⅣⅤⅥ]\s*장|^\s*\d+\.\s", q)) and not re.search(r"전체|전부|모두|다\s*(?:써|채워|작성)|처음부터|빈\s*절", q)   # 특성화 v3 3번: 「표지 채워 줘」 에 「빈 절 132개를 다 맡겨라」
                if secs_ and empty_ and not scoped_ and not empty_checked["done"] and step_[1] - step_[0] >= 2 and any(getattr(t_, "name", "") == "delegate_section" for t_ in tools):
                    # 빈 절을 다 남긴 채 「계속 써 줘」를 기다리며 끝내려 한다 — 채워 달라는 요청인데 양식만 만들고 멈추던 일(11-10 대화 182·185, 절 25개 가운데 0개).
                    # 이어 쓸지는 에이전트가 정한다(양식만 청했거나 담당자 답을 기다려야 하면 그대로 끝낸다). 요청마다 한 번
                    empty_checked["done"] = True
                    held_finish["text"] = msg
                    raise doc_agent.Retry(f"끝내기 전에: 작업본의 절 {len(secs_)}개 가운데 빈 절이 {len(empty_)}개다. 담당자 요청이 문서를 채우는(쓰는·작성하는) 일이면 "
                                          f"지금 delegate_section {{sections: [빈 절 전부]}} 로 한 번에 맡겨 쓴다 — 자료에 없는 내용은 서브가 「확인 필요」로 두므로 "
                                          "자료가 모자라도 멈출 까닭이 아니다. 요청이 양식·틀만 만드는 일이거나 담당자 답을 기다려야 하면 그대로 finish 한다(이 안내는 한 번만 나온다).",
                                          data="빈 절: " + ", ".join(empty_[:30]))
                prev_ = held_finish["text"]
                if prev_ and prev_ != msg and len(msg) < len(prev_):
                    # 빈 절 되짚기 뒤 「이번 요청 범위가 아니라 그대로 둔다」 같은 덧말만 다시 내면 앞서 쓴 끝내는 말(넣은 값 목록)이 사라졌다
                    # (11-12 특성화 재현 3차 2단계) — 앞 말을 살리고 새 말은 뒤에 붙인다
                    # 다만 새 말이 앞 말을 줄이거나 조각낸 것(줄 대부분이 앞 말에 이미 있음)이면 앞 말만 둔다 — 같은 목록이 두 번, 「3.」 같은 조각 줄이 붙었다(11-16 시연 녹화)
                    msg = prev_ if finish_overlaps(msg, prev_) else prev_ + "\n\n" + msg
                if secs_ and empty_:
                    msg += "\n\n" + _left_sections_note(len(secs_), len(filled_), empty_)
                msg += _absent_note(fl_)
            if msg:
                db.add_chat(session_id, "assistant", _scrub_internal(msg))
            return msg

        tools = [
            doc_agent.Tool("search", "근거 찾기. args {source: project|library|criteria|rules, query: 검색어(명사 2~6낱말), for: 무엇을 위해}. "
                           "source 고르기: rules=교내 규정·학칙·정관(정년·수당·휴가·임기 같은 제도 질문은 이것부터, 빠름), "
                           "project=이 프로젝트에 올린 문서(공고·기본계획·서식)와 이 대화에서 만든 한글 작업본 본문(방금 쓴 계획서 등), criteria=이 프로젝트의 기준 문서, "
                           "library=문서함 전체의 지난 사업 문서(계획서·보고서·회의 자료, 넓고 느림 — 지난 사례·수치가 필요할 때)", t_search,
                           gathers=True),
            doc_agent.Tool("read_found", "이번 search 결과에 나온 문서를 이어 읽기(맞는 문서를 찾았는데 결과가 잘려 표·목록의 나머지가 필요할 때). "
                           "args {document: 결과의 《제목》 또는 (문서 번호), around: 이어 볼 낱말이나 표 머리(선택), "
                           "from·line: 앞 결과가 알려 준 다음 위치(선택)}", t_read_found, gathers=True, show=read_found_label),
            doc_agent.Tool("collect_facts", "프로젝트 근거 문서 전부를 끝까지 읽어 실적 기록(한 활동·한 집행 줄마다)을 모으기 — 결과보고서처럼 여러 문서의 실적을 "
                           "월별·분야별로 정리해야 할 때 search 대신 먼저 쓴다(search 는 조각 몇 개만 봐 빠지는 문서가 생긴다). 값은 문서 글 그대로 모인다. "
                           "args {items: 기록마다 뽑을 항목 이름 목록(예: [날짜, 분야, 활동, 참여 인원, 금액, 비목]), documents?: 일부 문서만이면 제목 목록}",
                           t_collect, gathers=True, refreshes=True),
            doc_agent.Tool("aggregate_facts", "collect_facts 로 모은 기록을 묶어 세고 더하기 — 표의 월별·분야별 합계·건수는 이 결과를 쓴다(직접 더하지 않는다). "
                           "날짜 항목은 「날짜:월」(또는 「날짜:분기」·「날짜:연」)로 달·분기·해 단위로 묶는다. 결과는 근거로 남아 표·본문에 그대로 쓸 수 있다. "
                           "같은 활동이 여러 문서·여러 줄(결과 보고와 집행 내역)에 나오면 건수 대신 distinct 로 활동 수를 센다. 비율은 share·base 로 코드가 낸다. "
                           "args {group_by: [묶을 항목], sum: [더할 수 항목], count?: 기록 건수도 셀지(기본 true), distinct?: 서로 다른 값 수를 셀 항목(예: 활동), "
                           "share?: 묶음별 합계 비율(%)도 낼지, base?: 합계를 견줄 기준값(예: 총 사업비 300000000 → 집행률), "
                           "filter?: {항목: 들어 있어야 할 글, \"*\"(그 항목 값이 있는 기록만), \"!글\"(그 글이 든 기록은 뺀다), 또는 그 목록}, "
                           "documents?: [이 문서 이름이 든 기록만 — \"!이름\" 은 그 문서를 뺀다]}",
                           t_aggregate, gathers=True, refreshes=True),   # 집계는 새 근거 줄을 남긴다 — 앞서 막힌 같은 쓰기는 다시 해 본다(11-22 10차)
            doc_agent.Tool("read_section", "연결 문서의 절 글 읽기. args {section: 절 제목 또는 번호}", t_read),
            doc_agent.Tool("create_document", "연결 문서가 없을 때 양식을 골라 새 문서. args {form: 양식 후보 id, title: 문서 제목(사업 이름+서류 갈래), why}",
                           t_create, writes=True),
            doc_agent.Tool("write_section", "절 하나를 작성. 그 절의 양식 안내·작성방법 상자, 공고·평가 기준, 지난 사업 자료, 기관 정보, 담당자가 알려 준 값은 "
                           "이 도구가 모아 넘기고 절마다 필요한 정보도 따로 찾는다 — 작성 방법·서식을 미리 찾지 않아도 된다. "
                           "args {section: 절 제목, notes: 담당자 요청에서 이 절에 꼭 넣을 것·이번에 찾은 근거 요약}",
                           t_write, writes=True),
            doc_agent.Tool("open_project_document", "프로젝트 문서(작성 서식 등)의 작업본을 만들어 이 대화의 작업 문서로 잇기(담당자가 그 문서로 작업하자고 할 때). "
                           "args {document: 상태의 프로젝트 문서 제목}", t_open, writes=True),
            doc_agent.Tool("read_document", "프로젝트 문서의 글자 없는 그림 쪽을 판독해 검색 재료로 더하기(담당자가 판독을 청할 때만 — 글이 읽힌 문서의 내용은 read_found·search 로, 양식으로 쓸 문서는 hwp_start 로). "
                           "args {document: 상태의 프로젝트 문서 제목}", t_read_doc),
            doc_agent.Tool("remember_values", "담당자가 이번 요청에서 알려 준 값(받지 못한 값 등)을 기억해 이후 절·기입란에 쓰기. "
                           "args {values: {이름: 담당자가 적은 값 그대로}}", t_remember),
            doc_agent.Tool("remember_rule", "담당자가 이번 한 번이 아니라 앞으로도 늘 지키라고 한 작성 지시(문체·표기·단위·근거 적기 같은 것, "
                           "예: 「앞으로는 개조식으로」 「금액은 천원 단위로」 「항상 근거 조항 같이 적어」)를 이 프로젝트 작성 원칙으로 저장하기. "
                           "이번 요청에만 해당하는 지시·값·내용은 저장하지 않는다. 상태의 작성 원칙에 이미 있으면 부르지 않는다. "
                           "저장한 뒤에도 하던 일은 이어 하고, 지시는 이번 요청에도 바로 지킨다. "
                           f"args {{rule: 원칙 한 줄({_prules.RULE_MAX}자 이하, 「앞으로는」 같은 말은 빼고 지킬 내용만 — 예: 「본문은 개조식으로 쓴다」)}}",
                           t_remember_rule),
            doc_agent.Tool("resolve_from_evidence", "받지 못한 값을 이번 search 결과에서 찾았을 때 출처와 함께 기억하기(값은 결과 글에 적힌 그대로). "
                           "args {name: 받지 못한 값 이름, value: 결과 글에 적힌 그대로 복사(띄어쓰기·기호까지, 바꿔 쓰지 않는다), source_title: 결과의 《제목》}", t_resolve),
            doc_agent.Tool("rewrite_section", "이미 쓴 절을 비우고 다시 작성(담당자가 다시 쓰라고 했을 때만). args {section, reason: 무엇을 고칠지}",
                           lambda a: t_write(a, redo=True), writes=True, consent=_REWRITE_CONSENT),
            doc_agent.Tool("review_section", "쓴 절을 공고·평가지표 기준으로 검토(문서는 고치지 않음). args {section}", t_review),
            doc_agent.Tool("edit_document", "절 단위가 아닌 문서 고치기(표 정리·문구 바꾸기·제목 변경 등, 담당자가 고치라고 했을 때만). args {instruction: 구체적 지시}",
                           t_edit, writes=True, consent=_EDIT_CONSENT),
            doc_agent.Tool("remove_guide_boxes", "양식의 안내 상자(작성방법·증빙자료) 지우기 — 처음엔 개수를 알리고 확인을 받으며, 담당자가 확인한 뒤에 지운다. args {}",
                           lambda a: run_doc(lambda: _remove_guide_boxes(session_id, owner, data_dir, confirmed=True)),
                           final=True, consent=_EDIT_CONSENT),
            doc_agent.Tool("export_hwp", "작업본을 한글(제출) 파일로 내보내기(담당자가 내보내라고 했을 때만). args {remove_boxes: 안내 상자를 뺀 제출본이면 true}",
                           lambda a: run_doc(lambda: _export_hwp(session_id, owner, data_dir, remove_boxes=a.get("remove_boxes") is True, request=q)),
                           final=True, consent=_EXPORT_CONSENT),
            doc_agent.Tool("new_work_copy", "작업본을 지금 변환기로 새로 만들기(담당자가 말했을 때만). args {}",
                           lambda a: run_doc(lambda: _new_work_copy(session_id, owner, data_dir, request=q)),
                           final=True, consent=_COPY_CONSENT),
            doc_agent.Tool("calc", "금액·기간·날짜 셈을 코드로(머릿속 셈 금지, 결과는 answer_question 에 넘어감). args {items: [{name, expr, unit?: 원·명 같은 결과 단위}]} — "
                           "expr: 「7,000,000 × 75% × 60」 「{앞 이름} × 0.75」 「months(2026-08-31, 2031-08-31)」 「add_years(1966-03-15, 65)」", t_calc),
            doc_agent.Tool("answer_question", "문서를 고치지 않고 질문에 답하기(이번 요청에서 search 로 찾은 근거로). "
                           "args {question, think: 답을 쓰기 전에 깊이 따질지 — 여러 규정·조건을 엮거나 자격·예외를 가려야 하면 true, "
                           "근거에서 한 가지를 짚어 안내하면 되는 질문·인사·일반 지식이면 false}", t_answer,
                           final=True, needs_evidence=True),
            doc_agent.Tool("ask_user", "이번 요청에 꼭 필요한데 요청 글·이 사업 문서·지난 자료(library)에서 찾지 못한 값만 묻기(정해진 목록을 묻지 않는다). "
                           "args {items: [{name, why, kind: 사실(자료에 있을 수 있는 값) 또는 결정(담당자가 정할 목표·계획), "
                           "how: 이 값을 어떻게 할지 한 구절(예: 지난 자료에서 찾은 값과 출처를 쓸지, 「확인 필요」 로 둘지)}], message: 한 문장 머리말, "
                           "choices?: 고르게 할 것 — " + _CHOICE_SCHEMA + ". 코드·설명·계산 같은 일반 지식 요청은 묻지 않는다 — 흔한 기본값(예: 언어를 말하지 않은 코드는 Python)으로 "
                           "answer_question 으로 바로 답하고 바꿀 수 있다고 한 줄 덧붙인다. 처음부터 고르게 하는 것은 셋뿐: 기준(작업 문서의 서식·기관 서식·지난 문서)이 전혀 없는 큰 결정(문서 전체 틀 등), "
                           "담당자가 먼저 고르겠다고 한 것, 자료로 알 수 없는 결정. 모양·배치(글꼴·표 모양·표 배치)는 먼저 반영하고 finish 의 alternatives 로 바꾸기 후보를 붙인다}", t_ask, final=True),
            doc_agent.Tool("finish", "이번 요청을 마치며 담당자에게 한 일과 다음 할 일 알리기. args {message, alternatives?: 방금 반영한 모양·배치를 바꿀 다른 후보 — "
                           + _CHOICE_SCHEMA + ". 반영한 표·글꼴·배치에 그럴듯한 다른 꼴이 있을 때만 2~3개(지금 반영한 것은 빼고). "
                           "표 후보의 preview 는 이번에 넣은 실제 머리줄·앞 행으로 그리고 배치(layout)와 모양(style)만 바꾼다. 표 모양 후보: " + _cp_main.looks_line() + "}",
                           t_finish, final=True),
        ]
        if hw is not None:
            # 한글 기안기 — 구글 문서 쓰기 도구를 한글 도구로 바꾼다(찾기·읽기·값 기억·묻기·답하기·마치기는 같다)
            from zzaimy.app import webhwp_form_create as _wfc       # 맞는 양식이 없을 때 양식 설계·만들기
            _docs_only = {"read_section", "create_document", "write_section", "open_project_document", "rewrite_section",
                          "review_section", "edit_document", "remove_guide_boxes", "export_hwp", "new_work_copy"}
            new_doc_told: list[bool] = []

            def _guard_new_doc(fn):
                """작업본이 있는데 요청이 짚은 이름이 그 작업본 안 글(절·표 제목)이면 새 문서를 만들기 전에 한 번 돌려보낸다 — 특성화 v3 4번:
                「사업계획 요약본 써 줘」 에 사업계획서 작업본 안의 「사업계획 요약본」 자리를 두고 새 요약본 문서를 둘 만듦."""
                def run_(a):
                    if (not new_doc_told and hw.fid() and not (isinstance(a, dict) and a.get("new"))
                            and not re.search(r"새\s*(?:문서|파일|작업본)|따로|별도|새로\s*만들", q)):
                        hit_ = _workbook_mentions(Path(_webhwp.get(db, hw.fid())["path"]).read_bytes(), q)
                        if hit_:
                            new_doc_told.append(True)
                            raise doc_agent.Retry(f"새 문서를 만들기 전에: 지금 작업본 「{storage.clip((_webhwp.get(db, hw.fid()) or {}).get('title') or '', 50)}」 안에 "
                                                  + ", ".join(f"「{h_}」" for h_ in hit_[:3]) + " 이(가) 있다 — 요청은 그 자리를 채우라는 것이다. hwp_map·hwp_fields 로 그 자리(절·칸·표)를 찾아 "
                                                  "이 작업본에 쓴다. 담당자가 정말 별도 문서를 원한 것이면 같은 도구를 new: true 로 다시 부른다.")
                    return fn(a)
                return run_

            tools = [t_ for t_ in tools if t_.name not in _docs_only] + [
                doc_agent.Tool("hwp_forms", "쓸 한글 양식 찾기 — 이 프로젝트·대화에 올린 양식과 작년 계획서·보고서가 먼저(있으면 그것을 살려 쓴다), 공통 양식·지난 사업 문서는 맞춤 양식이 없을 때 출발점. args {query: 문서 갈래 낱말}", hw.forms),
                doc_agent.Tool("hwp_start", "고른 양식으로 한글 작업본을 만들어 이 대화에 잇기(담당자가 새 문서를 쓰자고 했을 때 — 이미 있는 작업본을 고치는 요청이면 hwp_switch). "
                               "args {form: hwp_forms 의 id, title: 문서 제목, new: 같은 이름 작업본이 있는데도 담당자가 새 문서를 원할 때만 true, carry: 담당자가 새 양식으로 옮겨 담자고 했을 때 true — 지금 작업본의 같은 이름 절·칸 글을 옮긴다}",
                               _guard_new_doc(hw.start), writes=True),
                doc_agent.Tool("hwp_switch", "이 대화·프로젝트에 이미 있는 다른 한글 작업본으로 바꿔 잇기 — 요청이 그 문서(이름이나 계획서·기안문 같은 갈래)를 짚을 때. "
                               "상태의 「다른 작업본」 목록에서 고른다. args {doc: 작업본 이름(일부여도 됨) 또는 번호}", hw.switch),
                doc_agent.Tool("hwp_form_create", _wfc.TOOL_DESC, _guard_new_doc(hw.form_create), writes=True),
                doc_agent.Tool("hwp_fields", "작업본의 필드(절·칸·표)와 채움 상태를 문서 차례로, 위 제목(장 › 절 › 프로그램)마다 묶어 보기. "
                               "같은 이름 필드(「(1) 5개년 추진계획#3」 처럼 #n)는 묶음 머리의 위 제목으로 어느 과제·프로그램 것인지 가린다. "
                               "필드가 많으면 under 로 좁힌다. args {under?: 장·절 번호나 제목(예: 「Ⅲ」 「3.1.」)}", hw.fields),
                doc_agent.Tool("hwp_fill", "칸·표 필드에 짧은 값 넣기(이름·날짜·금액·한 줄 요약 — 근거로 찾았거나 담당자가 알려 준 값만, 양식 예시 글자 ○○·000 은 넣지 않음). "
                               "필드가 없는 표 칸은 라벨 이름으로 준다(「대학명」「URL」, 같은 라벨이 여럿이면 「총괄책임자 성명」처럼 앞 낱말까지) — 라벨 오른쪽 빈 칸에 들어간다. "
                               "여러 줄 글·표가 들어갈 큰 칸은 hwp_write 로. args {values: {필드 이름: 값}}", hw.fill, writes=True),
                doc_agent.Tool("hwp_write", "절 필드에 본문 쓰기 — 행정 문서(계획서·결과보고서 절)는 개조식 번호 문단으로: 1) → 가) → (1) 단계, 한 줄에 한 항목, 문장 끝은 「~함」「~임」. "
                               "담당자가 줄글·「내가 쓴 것처럼 자연스럽게」·소감문·참가 보고서처럼 요청했거나 양식 칸이 자유 서술(「자유롭게 작성」)이면 "
                               "번호 없이 서술형 문단(「~했다」「~했습니다」, 한 문단에 한 이야기)으로 쓴다 — 요청한 글꼴을 따른다. "
                               "수치·일정·내역은 마크다운 표(| 머리 | … |, 머리글 구분 줄 포함)로, 표 바로 윗줄에 「<표> 표 제목」 을 두면 번호 붙은 표 제목이 된다. "
                               "꼭 알릴 참고·유의 사항은 「> 」 로 시작하는 줄로 쓰면 바탕 있는 상자로 들어간다(절마다 한두 개까지). "
                               "추진체계·절차·흐름은 도식 블록으로: ```도식 줄바꿈 후 줄마다 「상자 → 상자」(줄 사이는 아래 화살표로 이어짐, 상자 하나뿐인 줄은 상위 기관) ```. "
                               "추진전략 띠·역할 열·PDCA 순환·단계 로드맵·조직도 같은 개념도는 같은 블록에 「제목:」「열:」「순환:」「단계:」「위계:」 갈래 줄로, 수치 추이·비율 차트는 「막대:」「선:」 줄로 쓰면 그림이 된다(문법·고쳐 그리기는 hwp_diagram). "
                               "예) 표: 「| 구분 | 내용 | 일정 |\\n|---|---|---|\\n| 1단계 | 교육과정 개발 | 3~6월 |」, "
                               "도식: 「```도식\\n총장\\n사업단장 → 운영위원회\\n교육팀 → 성과관리팀\\n```」. "
                               "상태의 필드 목록에 「작성방법 요구: 표·도식·출처」 가 붙은 절은 그 요소를 넣는다(근거가 있을 때). "
                               "다른 절에 이미 쓴 공통 개요(기간·장소·참가 인원·목적)는 되풀이하지 않고 이 절 고유 내용(프로그램·실적·표)을 쓴다. "
                               "담당자가 이번 요청에서 알려 준 사실과 search 로 찾은 근거만 쓰고 지어내지 않는다. 큰 칸(사업 추진계획 같은 요약 표의 본문 칸)도 field 에 칸 이름을 주면 그 칸 안에 쓴다. "
                               "같은 이름 필드가 여럿이면 요청한 절 아래 것을 고른다(under 에 위 제목을 주면 그 아래 것으로). "
                               "절은 통째로 다시 쓰인다 — 앞에 쓴 글 뒤에 덧붙이려면 append: true. 서식에 없는 소제목(작성 예시의 「1.1.」)은 위 절에 append 로 소제목 줄을 달아 쓴다. "
                               "args {field: 절 또는 칸 필드 이름, text: 본문, under?: 위 제목, append?: true}", hw.write, writes=True),
                doc_agent.Tool("hwp_tables", "작업본의 표 목록(번호·크기·첫 행) — 서식을 고칠 표를 짚을 때. args {}", hw.tables),
                doc_agent.Tool("work_skill", "작업 스킬 읽기 — 상태의 [작업 스킬] 에 나온 스킬의 단계(도구·인자)·마치기 전 확인·흔한 실수와 처방·사례. args {name: 스킬 이름}", hw.work_skill),
                doc_agent.Tool("hwp_style", "표 서식 고치기(담당자가 표 모양을 바꿔 달라고 할 때 — 「머리줄 파란색」「금액 오른쪽」「글자 9pt」). 준 값만 바뀌고 "
                               "주지 않은 값은 그 표 갈래(일정표·예산표·현황표·요약표·역할표·비교표·목록)의 학교 실문서 모양을 따른다. "
                               "args {tables: [hwp_tables 번호, 비우면 전부], head_fill: 색(#RRGGBB·회색·연회색·연파랑·파랑·노랑·연두·주황·분홍·보라·없음), "
                               "label_fill, total_fill(합계 행), outer: 바깥 선 mm, inner: 안쪽 선 mm, head_bottom: 실선|이중선, "
                               "font_pt(표 전체 글자), head_pt, body_pt, head_bold: true|false, head_align·label_align·body_align: 가운데|왼쪽|오른쪽|양쪽, "
                               "num_align(수·금액·비율 칸만), table_align(표 자리): 가운데|왼쪽|오른쪽, kind: 갈래 이름(summary|schedule|budget|stats|roles|compare|list|general) 또는 none(갈래 무시, 학교 표 공통 기본)}",
                               hw.style, writes=True),
            ]
            from zzaimy.app import webhwp_edit_ops as _weo           # 기안기 편집 도구(페이지 설정·표 만들기·표 고치기·쪽 번호·…·열린 기안기 명령)
            tools += _weo.doc_tools(hw, doc_agent.Tool)
            _TOOL_LABELS.update(_weo.LABELS)
        if hw is not None:
            # 절 본문 관문(webhwp_agent.check_body)의 근거 — 이번 요청 글, 찾은 근거, 담당자가 이 대화에 쓴 글. 작업 메모는 맥락일 뿐 근거가 아니다
            hw.client, hw.request = client, q
            hw.doc_visible = lambda d_: _viewer_sees(session_id, d_)
            hw.form_search = lambda query_: list(mats().search_project(query_) or [])[:3] + (list(mats().search_criteria(query_) or [])[:3] if crit_ids else [])
            from zzaimy.app import fact_ledger as _fl_ev
            from zzaimy.verify.numbers import given as _given     # 담당자가 쓴 글은 숫자+단위만 맞으면 근거(수치 맥락 대조)
            _att_cache: dict = {}

            def _att_texts() -> list[str]:
                """이 대화에 올린 첨부 문서 글 — 담당자가 준 자료라 수치 근거다. 메모의 「13시~12시·무박 2일」 이 근거에 없다고 막혀 본문이
                들어가지 못했다(12-02 실사용 시험 4차: 메모를 이름으로 먼저 읽은 3차만 통과)."""
                if "v" not in _att_cache:
                    out_, pending_ = ([attachment_text] if attachment_text else []), False
                    try:
                        from zzaimy.app import grant_search as _gs_a
                        from zzaimy.app.read_failure import resolve_linked as _rl
                        for f_ in db.list_files(kind="attachment", session_id=session_id, limit=30):
                            d_ = db.get_document(int(f_["doc_id"])) if f_.get("doc_id") else None
                            d_ = _rl(db, [d_])[0] if d_ else None      # 다시 올린 같은 내용은 먼저 읽은 문서로
                            if d_ and d_.get("status") != "reviewed" and d_.get("status") != "failed":
                                pending_ = True                   # 아직 읽는 중 — 다음 대조 때 다시 모은다
                            if d_ and d_.get("status") == "reviewed" and _viewer_sees(session_id, d_):
                                out_.append("\n".join(_gs_a._text(c) for c in db.list_doc_chunks(int(d_["id"]))
                                                      if c.get("kind") in _gs_a.TEXT_KINDS)[:40000])
                    except Exception:
                        pending_ = True
                    if pending_:
                        return out_
                    _att_cache["v"] = out_
                return _att_cache["v"]
            hw.evidence = lambda: [_given(q), *notes, _fl_ev.evidence_text(db, session_id), *_att_texts(),
                                   *[_given(m_.get("content")) for m_ in db.list_chats(session_id, limit=400) if m_.get("role") == "user"]]
            hw.remember_start()
            from zzaimy.app import delegate as _dg
            if _dg.enabled():
                # 절 맡기기(ADR-0065 4번) — 맡길지는 에이전트가 상태 글(남은 문맥·빈 절·남은 단계)을 보고 정한다
                hw.delegating = True

                def _dg_search(query_: str) -> list[dict]:
                    # 맡긴 절도 메인 search 와 같은 근거 — 이 대화 작업본 글·첨부까지(12-02 점검: 프로젝트 없는 대화의 메모를 서브가 못 봄)
                    hits_ = list(mats().search_project(query_) or [])[:3] + list(_work_hits(query_) or [])[:2]
                    ids_ = {int(d_["id"]) for d_ in _att_docs()}
                    if ids_:
                        seen_ = {h_.get("chunk_id") for h_ in hits_}
                        hits_ += [h_ for h_ in mats()._title_hits(query_, ids_, 2) + mats()._search_docs(query_, ids_, 3)
                                  if h_.get("chunk_id") not in seen_][:3]
                    if crit_ids:
                        hits_ += list(mats().search_criteria(query_) or [])[:3]
                    if len(hits_) < 3 and not (scope or {}).get("own_only"):
                        # 프로젝트·기준 문서에 근거가 모자라면 문서함(지난 실적보고서·예결산 등)에서 채운다 — 결과보고서처럼 근거가
                        # 지난 사업 문서에 있는 요청에서 맡긴 절이 「근거에 수치 없음」으로 비던 것(11-09). 다른 기관 자료는 search_library 가 표시
                        hits_ += list(mats().search_library(query_) or [])[:3 - len(hits_) + 1]
                    return hits_

                # 서브 연결 묶음 — 검토 연결(서빙 장비 둘째) 위주로 동시 상한만큼, 메인 연결은 하나(메인은 맡기는 동안 기다린다).
                # 두 역할이 같은 서버·모델이면 그 연결 하나의 상한만큼. 동시 상한은 연결 설정 parallel(없으면 ZZAIMY_DELEGATE_PARALLEL)
                _pool = [(client, 1)]
                if _dg.parallel_on():
                    try:
                        _rc = VllmClient(role="review")
                        _same = (str(getattr(_rc.client, "base_url", "")) == str(getattr(client.client, "base_url", ""))
                                 and _rc.model == client.model)
                        _pool = [(client, _dg.conn_cap(client))] if _same else [(_rc, _dg.conn_cap(_rc)), (client, 1)]
                    except Exception:
                        _pool = [(client, _dg.conn_cap(client))]
                _dlg = _dg.Delegator(client, db, session_id, hw, q, search=_dg_search, notes=lambda: notes[-8:], pool=_pool,
                                     whole=lambda n_, k_: mats().section_docs(n_, k_))
                hw.delegate_cap = len(_dlg.slots())
                tools.append(doc_agent.Tool("delegate_section", _dg.TOOL_DESC, _dlg.run, writes=True))
                if _dg.revise_on():
                    # 고쳐 쓰기(ADR-0068) — 이미 쓴 절을 담당자 지시대로, 서브가 점검표를 만들고 코드가 셀 수 있는 것만 점검
                    hw.revising = True
                    _rev = _dg.Reviser(client, db, session_id, hw, q, search=_dg_search, notes=lambda: notes[-8:], pool=_pool,
                                      whole=lambda n_, k_: mats().section_docs(n_, k_))
                    tools.append(doc_agent.Tool("hwp_revise", _dg.REVISE_DESC, _rev.run, writes=True))
        if hw is not None:
            # 다시 읽기 도구 — 「전체 점검해 줘」 처럼 쓰지 않고 살피는 요청도 27B 가 작업본을 처음부터 읽고 고칠지 정한다(app/doc_review).
            # 쓰기 요청은 마치기 전에 자동으로 한 번 읽는다(doc_agent.run review)
            tools.append(doc_agent.Tool(
                "hwp_review", "작업본 다시 읽기 — 작업 문서 전체(또는 요청이 짚은 절)의 글·표와 문제 후보(빈 표·빈칸·「확인 필요」·남은 안내 글·"
                "머리줄 없는 표 등)를 본다. 문서를 점검·검토해 달라는 요청이면 먼저 이것으로 읽고, 고칠 것은 도구로 고친 뒤 finish. "
                "args {} 또는 {section: 절 번호·이름(그 절만 글까지 — 긴 문서에서 뒤쪽 절을 읽을 때)}",
                # section — 인자 없는 다시 읽기는 결과 한도(1,800자)에 앞 절만 보여, 같은 인자로 되풀이하다 막히던 일(11-18 운영 713)
                lambda a_: _doc_review_text(hw, _review_scope(a_, q), docs=lambda: _fact_docs(None)) or "작업본이 없다.",
                obs_chars=6000))                                     # 후보·절별 모습·문서 글 — 1,800자 한도면 긴 문서에서 글이 끊긴다
            # 내려받기 — 기안기 작업본은 이미 한글 파일이라 변환 없이 주소만 준다. 구글 문서용 export_hwp 는 이 모드에서 빠져
            # 「한글 파일로 내보내 줘」 에 안내 글만 돌아가던 일(11-28 남은 일)
            tools.append(doc_agent.Tool(
                "hwp_export", "작업본 내려받기(담당자가 내보내기·내려받기·파일로 달라고 했을 때만) — 답 아래에 내려받기 단추를 단다. "
                "args {format: hwpx(기본)·hwp·pdf·docx 가운데 담당자가 말한 것}",
                lambda a_: _say_final(_hwp_export_links(session_id, hw, a_)), final=True, consent=_DOWNLOAD_CONSENT))
        def _say_final(text_: str) -> str:
            """끝맺는 도구의 안내 글을 대화에 남긴다 — 내려받기 단추만 달고 글을 남기지 않아 「남길 답을 만들지 못했습니다」 로 끝났다(12-02 시나리오 B)."""
            if text_ and not text_.startswith("이 대화에 이어진 한글 작업본이 없다"):
                db.add_chat(session_id, "assistant", text_)
            return text_

        # 직접 쓰기 전에 이 절 자료를 읽었나 — 요청·필드가 짚은 절과 제목이 맞는 프로젝트 자료(메모_·자료_)를 이번 요청에서 한 번도
        # 보지 않고 쓰면 한 번 돌려보낸다. 12-07 v4 8번: 기준 문서(기본계획)만 찾아 학령인구 일반론을 쓰고, 「메모_Ⅰ 1.1」 의
        # 메가프로젝트·인력 수요·대경권·우리 공급 수치가 통째로 빠졌다. 읽을지·어떻게 쓸지는 에이전트가 정한다(코드는 짚기만)
        _seen_docs: set[int] = set()
        _gate_said: set[int] = set()

        def _watch(fn_):
            def w_(a_):
                out_ = fn_(a_)
                try:
                    _seen_docs.update(int(x) for x in re.findall(r"\(문서 (\d+)\)", str(out_)))
                except Exception:
                    pass
                return out_
            return w_

        def _note_table(fn_):
            """값을 넣은 표 번호를 적어 둔다 — 끝내기 전 합계 셈(sums_checked)이 볼 표."""
            def w_(a_):
                out_ = fn_(a_)
                try:
                    if str((a_ or {}).get("op") or "set_cells") in ("set_cells", "rebuild") and not str(out_).startswith(("바꾸지 않았다", "쓰지 않았다")):
                        t_arg = str((a_ or {}).get("table") or "").lstrip("표").strip()
                        m_ = re.search(r"표(\d+)", str(out_)[:300])
                        if t_arg.isdigit():
                            sums_checked["tables"].add(int(t_arg))
                        elif m_:
                            sums_checked["tables"].add(int(m_.group(1)))
                except Exception:
                    pass
                return out_
            return w_

        def _gate_write(fn_):
            def w_(a_):
                try:
                    fld_ = str((a_ or {}).get("field") or "")
                    up_ = ""
                    if fld_ and hw is not None:
                        # 위 제목 사슬도 함께 — 「2) 비특성화 학과 지원」 같은 프로그램 칸은 번호가 없어 「Ⅱ 1.1. [과제1]」 자료를 짚지 못했고,
                        # 과제 자료를 한 번도 읽지 않은 채 6문단짜리 얇은 글을 썼다(12-25 v4 1224b 요청 18)
                        from zzaimy.app import webhwp_blocks as _wb_g
                        name_g = (hw.resolve(fld_) if hasattr(hw, "resolve") else None) or fld_
                        up_ = _wb_g.path_text(hw._paths().get(name_g, []), 999)
                    named_ = mats().named_in(q + " " + fld_ + " " + up_) if project else []
                except Exception:
                    named_ = []
                miss_ = [d_ for d_ in named_ if d_["doc_id"] not in _seen_docs and d_["doc_id"] not in _gate_said]
                if miss_:
                    _gate_said.update(d_["doc_id"] for d_ in miss_)
                    return ("쓰지 않았다 — 이 절과 제목이 맞는 프로젝트 자료를 이번 요청에서 아직 읽지 않았다: "
                            + ", ".join(f"《{d_['title']}》(문서 {d_['doc_id']})" for d_ in miss_[:4])
                            + ". read_found 로 읽고 그 수치·항목을 살려 다시 쓰거나, delegate_section 으로 맡긴다(자료 전체가 함께 간다). "
                              "기준 문서(공고·기본계획)는 배경일 뿐, 우리 대학 내용은 이 자료에서 온다.")
                out_ = fn_(a_)
                try:
                    if named_ and str(out_).startswith("「"):
                        warn_ = doc_agent.title_name_mismatch(str((a_ or {}).get("field") or ""), [d_["title"] for d_ in named_])
                        if warn_:
                            out_ = str(out_) + " " + warn_
                except Exception:
                    pass
                # 자료에 도식 요청 줄(「도식: 수급 전망 인포그래픽 — 새로 작성」)이 있는데 쓴 글에 도식이 없으면 알린다 — 12-07 v4 3회차 1.1:
                # 메모의 수치·표는 다 살렸는데 도식은 그리지 않았다(메모 39개 중 25개에 도식 요청). 그릴지·어떻게 그릴지는 에이전트가 정한다
                try:
                    if named_ and str(out_).startswith("「") and "```도식" not in str((a_ or {}).get("text") or ""):
                        asks_ = []
                        for d_ in named_[:4]:
                            for c_ in db.list_doc_chunks(int(d_["doc_id"])):
                                for ln_ in str(c_.get("content") or "").splitlines():
                                    if re.match(r"\s*(?:도식|그림)\s*[:：]", ln_) and ln_.strip() not in asks_:
                                        asks_.append(ln_.strip()[:120])
                        if asks_:
                            # 자료 글은 지시 자리에 넣지 않는다(보안 검토) — 어느 자료에 도식 계획 줄이 있는지만 알리고, 내용은 읽는 길(read_found)로
                            out_ = (str(out_) + " [도식 계획] 이 절 자료 " + ", ".join(f"《{d_['title']}》" for d_ in named_[:3])
                                    + " 에 「도식:」 계획 줄이 있는데 쓴 글에 도식이 없다 — 그 자료의 계획이 이 절에 맞으면 ```도식 블록을 이 절에 "
                                    "append 로 넣거나 hwp_diagram 으로 그린다(칸 내용은 근거로).")
                except Exception:
                    pass
                return out_
            return w_

        for i_, t_ in enumerate(tools):
            if t_.name in ("search", "read_found", "read_document", "collect_facts"):
                tools[i_] = dataclasses.replace(t_, run=_watch(t_.run))
            elif t_.name == "hwp_write":
                tools[i_] = dataclasses.replace(t_, run=_gate_write(t_.run))
            elif t_.name in ("hwp_table_edit", "hwp_table_insert"):
                tools[i_] = dataclasses.replace(t_, run=_note_table(t_.run))

        def on_json(step_: dict) -> None:                       # 걸음 JSON 에 덧붙인 받지 못한 값의 갈래(한 번)
            if isinstance(step_.get("ask_kinds"), dict):
                _asks.set_kinds(db, session_id, step_["ask_kinds"])

        def _second_look(msg_: str, log_: list[str]) -> str:
            # 마무리 검수(12-12) — 검토 담당 연결이 켜져 있고 살아 있을 때만. 의견은 에이전트에게만, 기록은 개발자 화면에만
            if hw is None or not hw.fid():
                return ""
            from zzaimy.app import claude_review as _cr
            try:
                sb_ = getattr(hw, "start_bytes", None)
                before_ = sb_[1] if sb_ and sb_[0] == hw.fid() else None
                after_ = hw._doc_bytes()
                if after_ is None:
                    return ""
                return _cr.review(db, Path(db_path).parent, request=q, final_msg=msg_, before=before_, after=after_, steps=log_,
                                  meta={"session": session_id, "user": getattr(hw, "owner", ""), "fid": hw.fid(), "dept": getattr(hw, "dept", "")})
            except Exception:
                return ""

        ep = doc_agent.run(client, q, state, tools, on_step=lambda label: _chat_step(session_id, label), on_json=on_json,
                           second_look=(_second_look if hw is not None else None),
                           finish_notes=((lambda: hw.finish_notes(source_docs=lambda: _fact_docs(None))) if hw is not None and hasattr(hw, "finish_notes") else None),
                           on_draft=lambda t: _chat_partial(session_id, t),     # 끝맺음·바로 답 걸음은 쓰는 대로 화면에(11-25)
                           on_act=lambda n, a, ph: _chat_act(session_id, n, a, ph),
                           # 한글 기안기는 칸 채우기가 가볍고 여러 번이다 — 한 요청에서 작업본 만들기·칸·절을 끝까지 쓰게 한도를 넉넉히
                           # 서식이 길면(절 수십 개) 근거 읽기·칸·절 쓰기에 걸음이 많다 — 한글 작업본이 있을 때 한도를 절 수에 맞춰 늘린다
                           max_writes=(30 if hw is not None else doc_agent.MAX_WRITES),
                           scope=((lambda: str(hw.fid() or "")) if hw is not None else None),
                           # 문서를 쓴 요청은 마치기 전에 작업본을 다시 읽는다(요청한 절, 짚지 않았으면 전체) — 27B 가 읽고 고친다(doc_review)
                           review=((lambda full=False: _doc_review_text(hw, q, docs=lambda: _fact_docs(None), force=full)) if hw is not None else None),
                           doc_text=((lambda: _doc_full_text(hw)) if hw is not None else None),
                           **({"max_steps": hw.step_budget(), "step_ceiling": hw.step_ceiling()} if hw is not None else {}))
        if hw is not None and ep.writes:
            if hw.fid():
                # 끝맺기(finish) 말고 묻기(ask_user)·걸음 한도로 끝나도 다 쓴 절의 안내·남은 예비 행을 정리한다 — 여러 번 돌아도 같다
                # (12-03 20차 D: 걸음 한도, 23차 D: 묻기로 끝나 작성방법 8개·빈 행 18개가 남음)
                _tidy_written()
            # 다 쓴 절의 작성방법 안내 상자 — 칸 길로 흘려 쓴 절은 저장 때 떼지 못해 남는다. 요청 끝에 한 번 저장으로 뗀다(11-10 결과보고서)
            try:
                hw.sweep_guides()
            except Exception:
                logging.getLogger("zzaimy.app.webhwp").exception("작성방법 안내 떼기 실패 (대화 %s)", session_id)
            # 받지 못한 값(사실)은 문서에 「확인 필요」·「○○」 자리로 남는다 — 담당자가 채팅 글로 값을 주어 에이전트가 채웠으면 그 자리가 없어진다.
            # 작업본에 그런 자리가 하나도 없으면 사실 값 질문은 끝난 것이다(「필요한 값 입력」 카드가 채운 뒤에도 남던 것, 11-18 포스터 예시)
            try:
                _clear_filled_asks(session_id, hw)
            except Exception:
                logging.getLogger("zzaimy.app").exception("받은 값 정리 실패 (대화 %s)", session_id)
        # 대화창 미리 보기 — 고를 것 없이 반영한 것은 도구 결과에서 만든 미리 보기를, 낸 선택 카드는 그 답에 단다(app/chat_preview)
        try:
            from zzaimy.app import chat_preview as _cp
            for mid_c, card_c in run_cards:
                _cp.save_card(db, mid_c, card_c)
            new_ids = [int(m_["id"]) for m_ in db.list_chats(session_id, limit=20) if m_.get("role") == "assistant" and int(m_["id"]) > _before_id]
            if new_ids:
                done_ = _cp.from_steps(ep.steps, doc_agent._REFUSED)
                _w = getattr(locals().get("_dlg"), "written", None)       # 서브가 맡아 쓴 절(일정표·참석자 표 등)도 — 걸음 인자에는 본문이 없다
                if _w:
                    done_ = (done_ + _cp.from_written(_w))[-_cp.DONE_MAX:]
                if done_:
                    _cp.save_done(db, new_ids[-1], done_)
                if alt_box and alt_box[0] and (ep.writes or done_):
                    _cp.save_card(db, new_ids[-1], alt_box[0])
        except Exception:
            logging.getLogger("zzaimy.app").exception("미리 보기 저장 실패 (대화 %s)", session_id)
        # 에이전트 걸음의 생각(thought)도 답과 함께 「생각 과정」 으로 — 걸음마다 [N단계: 도구] 생각
        try:
            new_msgs = [m_ for m_ in db.list_chats(session_id, limit=20) if m_.get("role") == "assistant" and int(m_["id"]) > _before_id]
            thoughts = [(s_.get("action") or "", str(s_.get("thought") or "").strip()) for s_ in ep.steps if s_.get("thought")]
            if new_msgs and thoughts:
                last_id = int(new_msgs[-1]["id"])
                prev = db.get_setting(f"chat_cot:{last_id}", "") or ""
                steps_txt = "\n".join(f"[{i + 1}단계: {_tool_label(a_)}] {t_}" for i, (a_, t_) in enumerate(thoughts[:20]))
                db.set_setting(f"chat_cot:{last_id}", (steps_txt + ("\n\n" + prev if prev else ""))[:8000])
        except Exception:
            pass
        doc_agent.record(data_dir, {"session": session_id, "request": q[:1500], "finished": ep.finished, "writes": ep.writes, "stop": ep.stop, "run": run_id, "steps": ep.steps,
                                    "llm": _model_info.stamp(client),
                                    **({"claude": _cu} if (_cu := _cb_used()) else {}),
                                    "answer_timing": answer_timing, "graph_read": os.environ.get("ZZAIMY_GRAPH_READ", "0") == "1"})
        if not ep.finished and resolved_now:
            left_ = [x["name"] for x in _asks.pending(db, session_id) if x["name"] not in resolved_now]
            msg_ = ("이번 요청에서 자료로 찾은 값: " + ", ".join(f"「{n_}」" for n_ in resolved_now)
                    + ". 맞으면 「이름: 자료 값」, 다르면 「이름: 값」 으로 답해 주세요.")
            if gave_up:
                msg_ += " 자료에서 못 찾은 값: " + ", ".join(f"「{n_}」" for n_ in sorted(gave_up)) + "."
            rest_ = [n_ for n_ in left_ if n_ not in gave_up]
            if rest_:
                msg_ += " 남은 값: " + ", ".join(f"「{n_}」" for n_ in rest_) + ". 채팅으로 알려 주시거나 「확인 필요」 로 두라고 하세요."
            if not ep.writes:
                db.add_chat(session_id, "assistant", _scrub_internal(msg_))
        if not ep.finished and ep.writes and hw is not None and hw.fid():
            # 한글 작업본 — 쓴 절·칸, 남은 빈 절, 담당자가 알려 줘야 할 빈 칸을 알린다(긴 서식은 한 번에 다 못 쓴다)
            ok_ = [s_ for s_ in ep.steps if s_.get("action") in ("hwp_write", "hwp_fill", "delegate_section", "hwp_revise")
                   and str(s_.get("observation", "")).startswith(("「", "채웠다"))]
            fl_ = hw._fields()
            left_s = [x["name"][2:] for x in fl_ if x["kind"] == "절" and not x["text"]]
            left_c = [re.sub(r"^(칸|표\d+):", "", x["name"]) for x in fl_ if x["kind"] != "절" and not x["text"]]
            msg = _cut_short_summary(ep.steps, ok_)
            # 쓰기 말고 서식·쪽 설정·표 고치기만 하고 끊긴 요청 — 「0곳을 썼습니다」 대신 바꾼 것을 적는다
            # (11-28 시나리오 202: 머리줄 색을 입힌 뒤 선택지 답이 형식 오류 세 번 → 「절·칸 0곳을 썼습니다」 와 빈 칸 안내만 남음)
            other_ = [s_ for s_ in ep.steps if s_.get("changed") and s_ not in ok_]
            if not ok_ and other_:
                lines_ = _change_lines(other_)
                msg = ("이번 요청에서 작업본을 고쳤습니다. 오른쪽 작업본에서 확인해 주세요.\n" + "\n".join(f"- {l_}" for l_ in lines_[:12])
                       + ("\n그 밖에 " + str(len(lines_) - 12) + "곳을 더 고쳤습니다." if len(lines_) > 12 else "")
                       + "\n" + CUT_SHORT_TAIL + " 요청하신 항목 가운데 남은 것은 「계속해 줘」라고 하시면 이어서 합니다.")
                left_s = left_c = []
            # 끝맺음 글을 쓴 뒤 마치기 전 다시 읽기로 더 고치다 끊긴 경우 — 그 글을 살린다(11-23 녹화 11: 좋은 점검 보고를 버리고 「2곳을 썼습니다」 만 남음)
            fins_ = [i_ for i_, s_ in enumerate(ep.steps) if s_.get("action") == "finish" and str((s_.get("args") or {}).get("message") or "").strip()]
            if fins_:
                last_ = fins_[-1]
                more_ = sum(1 for s_ in ep.steps[last_ + 1:] if s_.get("action") in ("hwp_write", "hwp_fill", "hwp_table_edit", "hwp_replace", "hwp_revise")
                            and not str(s_.get("observation", "")).startswith(("넣지 않았다", "바꾸지 않았다", "바뀐 것이 없다", "쓰지 않았다")))
                msg = (re.sub(r"\*\*(.+?)\*\*", r"\1", str(ep.steps[last_]["args"]["message"])).strip()
                       + (f"\n\n마무리 점검에서 {more_}곳을 더 고쳤습니다." if more_ else ""))
                left_s = left_c = []
            if left_s:
                msg += f" 남은 절 {len(left_s)}개는 「계속 써 줘」라고 하시면 이어서 씁니다."
            elif msg.endswith(CUT_SHORT_TAIL):
                msg += " 「계속해 줘」라고 하시면 마저 끝냅니다."
            if left_c:
                msg += (f" 자료에 없어 비워 둔 칸 {len(left_c)}개(" + ", ".join(f"「{c_}」" for c_ in left_c[:6])
                        + (" 등" if len(left_c) > 6 else "") + ")는 값을 알려 주시면 채웁니다.")
            msg += _absent_note(fl_)
            db.add_chat(session_id, "assistant", _scrub_internal(msg))
        elif not ep.finished and ep.writes:
            # 단계 한도에 닿아 마무리 없이 끝났다 — 쓴 절과 다음 할 일을 담당자에게 알린다(대화가 끊긴 것처럼 보이지 않게)
            done = [str(s_.get("args", {}).get("section") or "") for s_ in ep.steps
                    if s_.get("action") in ("write_section", "rewrite_section") and not str(s_.get("observation", "")).startswith(("그런 절", "담당자 요청에", "이번 요청의", "연결된 문서가 없다"))]
            left = [x for x in sections() if drafting.writable(x) and drafting.is_unfilled(x)]
            done = [d for d in dict.fromkeys(done) if d]
            msg = ("이번 요청에서 " + "·".join(f"「{d}」" for d in done) + _ko.josa(done[-1], "을") if done
                   else f"이번 요청에서 절 {ep.writes}개를") + " 썼습니다."
            if left:
                msg += f" 남은 절 {len(left)}개는 「계속 써 줘」라고 하시면 이어서 씁니다."
            db.add_chat(session_id, "assistant", _scrub_internal(msg))
        if rules_saved:
            # 작성 원칙을 저장했으면 답 끝에 한 줄 — 이번 요청의 마지막 답에 붙이고, 답이 없으면 그 한 줄을 답으로 남긴다
            line_ = _prules.saved_line(rules_saved)
            last_ = [m_ for m_ in db.list_chats(session_id, limit=20) if m_.get("role") == "assistant" and int(m_["id"]) > _before_id]
            if last_ and line_ not in str(last_[-1].get("content") or ""):
                db.append_chat_line(int(last_[-1]["id"]), line_)
            elif not last_:
                db.add_chat(session_id, "assistant", line_)
        if db.last_chat_id(session_id) > before:
            return True                                          # 무엇이든 남겼다(쓰기 결과·답·물음)
        if ep.may_fall_back and not any(s_.get("action") for s_ in ep.steps):
            return False                                         # 모델에 처음부터 닿지 못했거나 쓸 수 없는 답 — 대비 경로로
        # 도구 실패·문맥 한도·단계 한도, 그리고 몇 걸음 일하다 끊긴 경우 — 대비 경로(문서를 모르는 답 모델)로 넘기지 않는다.
        # 12-08 대화 947: 걸음 5에서 조각 응답이 끊기자 대비 경로가 「제목 복원·본문 이동·쪽 나누기 풀기를 처리했습니다」 라고
        # 하지도 않은 일을 답했다. 무엇이 안 됐는지와 실제로 바뀐 것만 알린다
        msg_ = doc_agent.failure_message(ep)
        try:
            done_ = _change_lines([s_ for s_ in ep.steps if s_.get("changed")])
        except Exception:
            done_ = []
        if done_:
            msg_ += "\n\n이번에 바뀐 것:\n" + "\n".join(f"- {x}" for x in done_[:12])
        db.add_chat(session_id, "assistant", _scrub_internal(msg_))
        return True

    def _absent_note(fields: list[dict]) -> str:
        """지난 문서(양식)에만 있고 이 해 자료에 흔적이 없어 「올해 자료에 없음」 한 줄만 남긴 절 — 끝 보고에 지울지 묻는 목록으로 묶는다."""
        from zzaimy.app import delegate as _dg
        gone = [x["name"][2:] for x in fields or [] if x.get("kind") == "절" and _dg.is_absent(x.get("text"))]
        if not gone:
            return ""
        return ("\n\n지울지 확인할 절(올해 자료에 운영 흔적이 없어 한 줄만 남김): " + ", ".join(f"「{g}」" for g in gone[:12])
                + (" 외" if len(gone) > 12 else "") + ". 운영하지 않았으면 「이 절들 지워 줘」, 운영했으면 자료를 올려 주시면 채웁니다.")

    def _remember_given(session_id: int, given: dict, post: bool = True) -> str:
        """담당자가 알려 준 값(물었던 값) — 기억해 두고(프로젝트 값·기관 정보) 남은 질문만 다시 띄운다. 지어내지 않고 물어서 받는 길.
        대화에 남긴 글을 돌려준다. post=False 면(에이전트가 이어 일하는 중) 대화에 따로 글을 남기지 않고 선택지도 바꾸지 않는다 —
        걸음 중간에 「기억했습니다」 답이 하나 더 붙고 「다음 절 쓰기」 단추가 떠, 담당자 눈에는 값만 받고 멈춘 것처럼 보였다(11-10)."""
        from zzaimy.app import asks as _asks

        session_ = db.get_chat_session(session_id) or {}
        pend = _asks.pending(db, session_id)
        # 기관 설정(대학명·총장 …)은 모든 사용자에게 쓰이는 값이라 관리자가 알려 줄 때만 바꾼다
        local_only = _asks.remember(db, session_, given, global_ok=_session_viewer(session_id)[1] == "dev")
        left_asks = [a for a in pend if a["name"] not in given]
        _asks.set_pending(db, session_id, left_asks)
        text = "기억했습니다: " + ", ".join(f"{k}: {v}" for k, v in given.items()) + ". 이후 쓰는 절과 기입란에 넣습니다."
        if local_only:
            text += (f"\n{', '.join(local_only)} 은(는) 이 프로젝트(대화)의 값으로만 기억했습니다. 기관 정보 설정은 관리자만 바꿉니다.")
        if left_asks:
            text += "\n아직 못 받은 값: " + ", ".join(a["name"] for a in left_asks)
        if not post:
            return text
        opts = []
        if left_asks:
            opts.append(_asks.form_option(left_asks, _asks.suggestions(db, session_)))
        last = db.get_setting(f"chat_last_section:{session_id}", "") or ""
        if last:
            opts.append({"kind": "redo", "text": f"{_ko.quote(_ko.clip(last, 18))} 다시 쓰기", "question": f"「{last}」 절을 알려 준 값을 반영해 다시 써 줘"})
        opts.append({"kind": "continue", "text": "다음 절 쓰기", "question": "다음 절을 작성 방법에 맞춰 작성해 줘"})
        _set_options(session_id, opts)
        text = _scrub_internal(text)
        db.add_chat(session_id, "assistant", text)
        return text

    def _draft_sections(session_id: int, owner: str, data_dir: Path, scope: dict, scope_msg: str, *, targets: list[dict], redo: bool,
                        request: str, client, info: dict | None = None) -> None:
        """정해진 절(targets)을 하나씩 쓴다 — 쓸 절과 다시 쓰기 여부는 부르는 쪽이 정해 넘긴다(에이전트는 모델이 고른 절, 물러난 경로는 낱말 규칙).

        절마다 Writer 가 찾을 것을 정하고(context_plan) 재료(작성방법·평가지표·지난 자료의 같은 절·기관 정보·서식 표 격자)를 모아
        gdocs_agent 로 쓴다. 근거에 없는 수치는 number_evidence 대조로 가린다. 결과·남은 빈 값·다음 선택지를 대화에 남긴다."""
        from zzaimy.app import asks as _asks
        from zzaimy.app import chat_documents, drafting, gdocs_agent
        from zzaimy.app.regulations import extract_nouns, find_relevant
        from zzaimy.ingest import gdocs as _gd

        link = chat_documents.binding(db, session_id, owner)
        session_ = db.get_chat_session(session_id) or {}
        crit_ids = _scoped_criteria(session_id)
        confirm = (db.get_setting(f"chat_google_doc_confirm:{session_id}", "") or "") == "1"
        if info is None:
            info = _gd.get(link["account"], link["doc"])
        try:
            # 이미 다룬 절은 연결 문서마다 둔다 — 대화 단위로 두면 문서를 새로 만든 뒤에도 옛 문서에서 다룬 절을 건너뛴다
            raw_skip = _aj.loads(db.get_setting(f"chat_skip_sections:{session_id}", "") or "[]")
            skip_ = set(raw_skip.get("heads", [])) if isinstance(raw_skip, dict) and raw_skip.get("doc") == link["doc"] else set()
        except ValueError:
            skip_ = set()
        proj_ = db.get_project(int(session_["project_id"])) if session_.get("project_id") else None
        sources = {int(f["doc_id"]) for f in db.list_files(kind="google", session_id=session_id) if f.get("doc_id")}
        mats = drafting.Materials(db, proj_, sources, find_relevant, extract_nouns, db.chunks_for_docs(crit_ids) if crit_ids else [], visible=lambda d_: _viewer_sees(session_id, d_), scope=scope, criteria_ids=crit_ids, session_id=session_id,
                                  sink=_chat_sources.setdefault(session_id, []))
        if drafting.is_event_record(info) and not mats.past_docs() and not sources:
            # 회의록·결과보고서는 이번 회의·회차 자료가 있어야 쓴다 — 자료 없이 절마다 27B 를 돌리면 「자료 필요」만 되풀이한다.
            # 필요한 자료를 한 번에 알리고 모델은 부르지 않는다
            need = drafting.needed_sources(info)
            text = ("이 문서는 한 번의 회의·운영을 적는 기록이라 이번 자료가 있어야 씁니다. 문서함의 다른 회의·회차 값은 옮기지 않습니다.\n"
                    "필요한 자료: " + (", ".join(need[:10]) if need else "회의·운영 기록") +
                    "\n프로젝트에 올리거나 대화에 붙인 뒤 다시 「초안 써 줘」라고 하면 절마다 채웁니다.")
            db.add_chat(session_id, "assistant", _scrub_internal(text))
            return
        inst = _asks.facts(db, session_)
        parts_: list[str] = []
        pend_before = {a["name"] for a in _asks.pending(db, session_id)}   # 이번 차례 전에 이미 모은 빈 값 — 답마다 되풀이하지 않게
        all_ops: list[dict] = []
        for sec in targets:
            before_apply = None
            if redo and not drafting.family_unfilled(info, sec):        # 소제목에 나눠 쓴 절도 다시 쓰기면 비운다
                # 다시 쓰기 — 모델의 계획이 나온 뒤에 기존 초안을 비우고 넣는다(모델이 실패하면 문서는 그대로).
                # 모델에게는 비운 뒤의 모습(제목·작성방법 상자만)을 보인다.
                subs = drafting.subsections(info, sec)
                after = next((x for x in sorted(info["sections"], key=lambda s_: s_.get("start", 0)) if x.get("start", 0) > (subs[-1] if subs else sec).get("start", 0)), None)

                def before_apply(sec_=sec, subs_=subs, after_=after):
                    cleared = _gd.clear_section_body(link["account"], link["doc"], sec_["index"], user=owner, data_dir=data_dir,
                                                     end_index=after_["start"] if after_ else None,
                                                     keep_headings={x["heading"] for x in subs_})
                    return [f"기존 초안 {cleared['chars']}자를 지우고 다시 씀"] if cleared.get("chars") else []
                # 모델에게는 비운 뒤의 모습(제목·작성방법 상자·소제목 뼈대)을 보인다
                box_lines = [ln for ln in (sec.get("text") or "").split("\n") if ln.startswith(sec["heading"]) or "작성방법" in ln]
                sec = dict(sec, text="\n".join(box_lines) + "".join(f"\n[절 {x['index']}] {x['heading']}" for x in subs), chars=0, body_chars=0)
            else:
                sec = dict(sec, text=drafting.family_text(info, sec))     # 소제목 뼈대가 있으면 같이 보인다 — 어디에 넣을지는 모델이 정한다
            m = mats.for_section(info, sec, request, storage.title_of)
            cmd = f"「{sec['heading']}」 절을 작성방법에 맞춰 {'새로 ' if redo else ''}작성해 줘. 담당자 지시: {request}"
            if redo:
                try:
                    rv = _aj.loads(db.get_setting(f"chat_last_review:{session_id}", "") or "{}")
                except ValueError:
                    rv = {}
                if rv.get("heading") == sec["heading"] and rv.get("text"):
                    cmd += "\n반영할 검토 의견(보완할 점을 고쳐 쓴다 — 자료에 없는 값은 여전히 비우고 묻는다):\n" + rv["text"][:2000]
            refs = [{"title": p_["title"], "text": p_["text"][:4000]} for p_ in m["past"] if p_["how"] == "같은 절"]
            # 절에 양식 표가 있으면 격자를 재료에 붙인다 — 모델이 fill 로 칸을 채운다(격자가 없으면 표를 채우지 못한다)
            m["intent"] = drafting.conversation_intent(db.list_chats(session_id))
            # 찾을 것을 Writer 가 정한다(컨텍스트 구성 리즈닝) — 코드는 그 계획대로 검색만 한다
            from zzaimy.app import context_plan

            _chat_step(session_id, f"「{sec['heading'][:24]}」 필요한 자료 찾는 중")
            cp_ = context_plan.plan(client, doc_title=info.get("title", ""), heading=sec["heading"], guide=sec.get("text") or "",
                                    intent=m["intent"], project_docs=context_plan._doc_list(mats.past_docs(), storage.title_of),
                                    criteria_docs=context_plan._doc_list([db.get_document(i) for i in (crit_ids or [])], storage.title_of))
            found_ = context_plan.execute(cp_, search_project=mats.search_project, search_criteria=mats.search_criteria,
                                          search_library=mats.search_library)
            m["gathered"] = context_plan.render(cp_, found_) + ("\n\n" + _agent_notes[session_id] if _agent_notes.get(session_id) else "")
            context_plan.record(data_dir, {"session": session_id, "doc": link["doc"], "section": sec["heading"], "request": request[:800],
                                           "llm": _model_info.stamp(client),
                                           "plan": cp_, "found": [{**{k_: v_ for k_, v_ in n_.items() if k_ != "hits"},
                                                                   "hits": [{"title": h_["title"], "doc_id": h_.get("doc_id"), "chunk_id": h_.get("chunk_id")}
                                                                            for h_ in n_["hits"]]} for n_ in found_]})
            materials_ = drafting.render_materials(m, inst)
            asked_ = [a["name"] for a in _asks.pending(db, session_id)]
            if asked_:
                # 이미 담당자에게 묻고 있는 값 — 같은 뜻의 빈 값을 새 이름으로 또 묻지 않게(같은 이름이면 코드가 하나로 합친다)
                materials_ += "\n\n[이미 담당자에게 묻고 있는 값]\n" + "\n".join(f"- {n}" for n in asked_[-30:])
            try:
                grids_ = _gd.table_grids(link["account"], link["doc"], sec["index"], info=info)
                for x in drafting.subsections(info, sec):
                    grids_ += _gd.table_grids(link["account"], link["doc"], x["index"], info=info)
                if grids_:
                    materials_ += "\n\n" + _gd.render_table_grids(grids_)
            except Exception:
                logging.getLogger("zzaimy.app.gdocs").exception("표 격자 읽기 실패 (대화 %s)", session_id)
            fig_folder = None
            try:
                if proj_:
                    from zzaimy.ingest import gdrive_files as _gf2

                    acct_ = accounts.get(owner, {}) if password is not None else {}
                    fig_folder = _gf2.project_folder_for(db, link["account"], proj_, acct_.get("dept") or None, sub="그림")
            except Exception:
                fig_folder = None
            t_, o_ = gdocs_agent.run(db, session_id, owner, cmd, link, client=client, data_dir=data_dir, scrub=_scrub_internal,
                                     evidence=m["criteria"], number_evidence=mats.number_evidence(), confirm=confirm, materials=materials_,
                                     focus=sec, references=refs, before_apply=before_apply, figure_folder=fig_folder)
            # 담당자에게는 참고한 자료 이름만 보인다 — 「낱말 겹침」「기준 조각 0건」 같은 내부 말은 답에 넣지 않는다
            titles_ = list(dict.fromkeys(p_["title"] for p_ in m["past"] if p_.get("title")))
            used = ", ".join(f"「{t[:30]}」" for t in titles_[:4]) + (f" 외 {len(titles_) - 4}건" if len(titles_) > 4 else "")
            parts_.append(f"[{sec['heading'][:40]}]\n{t_}" + (f"\n참고한 자료: {used}" if used else ""))
            # 정답지(같은 절이 있는 완성본)와 견준 반영률 — 초안이 넣은 글 대 그 절의 핵심 사실(수치·고유명사)
            if refs and o_:
                draft_text = "\n".join(str(o.get("text") or "") for o in o_) + "\n" + "\n".join(
                    str(c.get("text") or "") for o in o_ if o.get("op") == "fill" for c in (o.get("cells") or []) if isinstance(c, dict))
                sc = drafting.score_against_reference(draft_text, "\n".join(r_["text"] for r_ in refs))
                if sc["ratio"] is not None:
                    miss = (" · 빠진 것: " + ", ".join(sc["missing"][:8])) if sc["missing"] else ""
                    parts_.append(f"완성본 대비 핵심 사실 반영 {sc['covered']}/{sc['total']} ({int(sc['ratio'] * 100)}%){miss}")
            all_ops += o_
            if not confirm:
                # 이 대화에서 다룬 절 — 쓴 것이 있든(근거 없는 칸은 비워 둠) 없든 「다음 절」은 그 뒤부터(같은 표를 두 번 채우지 않게).
                # 절 번호로 짚으면 다시 쓴다
                skip_.add(sec["heading"])
                db.set_setting(f"chat_skip_sections:{session_id}", _aj.dumps({"doc": link["doc"], "heads": sorted(skip_)}, ensure_ascii=False))
            info = _gd.get(link["account"], link["doc"])        # 다음 절의 위치는 방금 넣은 글 뒤로 밀렸다
        db.set_setting(f"chat_last_section:{session_id}", targets[-1]["heading"])
        pend = _asks.pending(db, session_id)
        new_ = [a for a in pend if a["name"] not in pend_before]
        if new_:
            older = len(pend) - len(new_)
            parts_.append("이번 절에서 자료에 없어 비워 둔 값: " + ", ".join(f"{a['name']}({a['hint']})" if a.get("hint") else a["name"] for a in new_[:6])
                          + ". 채팅으로 「이름: 값」 처럼 알려 주시면 기억해 두고 이후 작성에 넣습니다(「확인 필요」 로 두셔도 됩니다)."
                          + (f" 앞 절에서 모은 빈 값 {older}개도 이어서 받습니다." if older else ""))
        elif pend:
            parts_.append(f"아직 비어 있는 값 {len(pend)}개는 채팅으로 알려 주시거나 「필요한 값 입력」에서 채울 수 있습니다.")
        text = "\n\n".join(parts_)
        left = [x for x in info["sections"] if drafting.writable(x) and drafting.is_unfilled(x) and x.get("heading") not in skip_]
        opts = []
        if pend:
            opts.append(_asks.form_option(pend, _asks.suggestions(db, db.get_chat_session(session_id))))
        # 단추만 보고 무엇을 어느 절에 하는지 알 수 있게 절 이름을 단추에 넣는다
        last_h = targets[-1]["heading"]
        short_h = _ko.clip(last_h, 18)
        if left:
            opts.append({"kind": "continue", "text": f"다음 절 쓰기 · {_ko.quote(_ko.clip(left[0]['heading'], 18))} ({len(left)}개 남음)",
                         "question": f"「{left[0]['heading']}」 절을 작성 방법에 맞춰 작성해 줘"})
        opts += [{"kind": "review", "text": f"「{short_h}」 검토", "question": f"「{last_h}」 절을 평가지표·공고 기준으로 검토해 줘"},
                 {"kind": "redo", "text": f"「{short_h}」 다시 쓰기", "question": f"「{last_h}」 절을 더 구체적인 수치와 근거로 다시 써 줘"}]
        _set_options(session_id, opts)
        text = _scrub_internal(text)
        if scope_msg:
            text = scope_msg + "\n\n" + text
        db.add_chat(session_id, "assistant", text)

    def _export_hwp(session_id: int, owner: str, data_dir: Path, *, remove_boxes: bool, request: str) -> None:
        """한글 완성본(ADR-0035) — 작업본의 절 본문을 원본 서식(hwpx)에 서식을 보존한 채 넣어 프로젝트 '작성' 폴더에 올린다.
        원본이 hwpx 가 아니거나 공통 양식 문서면 Word 로 낸다. remove_boxes 면 안내 상자를 뺀 제출본. 결과를 대화에 남긴다."""
        from zzaimy.app import drafting
        from zzaimy.app import chat_documents

        link = chat_documents.binding(db, session_id, owner)
        session_ = db.get_chat_session(session_id) or {}
        # 한글 완성본(ADR-0035): 작업본의 절 본문을 원본 서식(hwpx)에 서식을 보존한 채 넣어 프로젝트 '작성' 폴더에 올린다.
        # 협업은 독스에서, 최종본은 원본 서식으로 — 스크립트가 정답을 채우는 것이 아니라 에이전트·담당자가 쓴 작업본을 옮기는 것
        import tempfile
        from datetime import date as _date

        from zzaimy.ingest import gdocs as _gd, gdrive_files as _gf, hwpx_fill as _hf

        proj_ = db.get_project(int(session_["project_id"])) if session_.get("project_id") else None
        def _word_export(reason: str) -> str:
            """작업본을 Word(docx)로 같은 '작성' 폴더에 — 회색 작성 지침은 빼고(작업본엔 남김), 같은 이름의 옛 판은 휴지통."""
            try:
                info_ = _gd.get(link["account"], link["doc"])
                from zzaimy.ingest import gdrive as _gdr
                http_ = _gdr._http()
                r_ = http_.get(f"{_gdr.API}/files/{_gd.doc_id(link['doc'])}/export", headers=_gf._headers(link["account"], http_),
                               params={"mimeType": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"})
                if r_.status_code != 200:
                    raise RuntimeError(f"내보내기 {r_.status_code}")
                title_ = info_["title"]
                name_ = f"{title_} 완성본 {_date.today().isoformat()}.docx"
                from zzaimy.ingest import gdocs_templates as _gt
                try:
                    data_, n_guides = _gt.strip_guides_docx(r_.content)       # 제출본엔 회색 작성 지침이 없어야 한다(작업본엔 남김)
                except Exception:
                    data_, n_guides = r_.content, 0
                acct_ = accounts.get(owner, {}) if password is not None else {}
                folder_ = _gf.project_folder_for(db, link["account"], proj_, acct_.get("dept") or None, sub="작성")
                _gf.trash_older(link["account"], folder_, f"{title_} 완성본 ", ".docx")
                up_ = _gf.upload_file(link["account"], data_, name_,
                                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document", folder_, reuse=False)
                db.add_file("google", up_["url"], name=name_, session_id=session_id)
                return (f"{reason} Word 파일 {_ko.quote(name_, '로')} 내보냈습니다"
                        f"{f'(회색 작성 지침 {n_guides}곳은 뺐고, 작업본에는 남아 있습니다)' if n_guides else ''}. 한글에서 열어 hwpx 로 저장하면 됩니다. "
                        f"{up_['url']}")
            except Exception as e:
                logging.getLogger("zzaimy.app.gdocs").exception("Word 내보내기 실패 (대화 %s)", session_id)
                return f"Word 로 내보내지 못했습니다({_ko.reason(e)}). 작업본은 그대로입니다."

        if link.get("template"):
            # 공통 양식으로 쓴 문서 — 같은 정의로 만든 한글 공통 양식(webhwp_templates, 한글 문서함 「공통/공통 양식」)에 채운다.
            # 그 양식을 만들 수 없을 때(라이브러리·정의 문제)만 Word(docx)로 내보낸다
            from zzaimy.app import webhwp_templates as _wt
            tpl_path = None
            try:
                _wt.ensure_all(db, Path(db.path).parent)
                tpl_path = _wt.path_for(db, link["template"])
            except Exception:
                logging.getLogger("zzaimy.app.gdocs").exception("한글 공통 양식 준비 실패 (대화 %s)", session_id)
            if tpl_path is None:
                text = _word_export("이 문서는 공통 양식으로 만들어 한글 원본 서식이 없습니다.")
                if not text.startswith("Word 로 내보내지 못했"):
                    text += "\n제출 서식이 따로 있으면 그 서식(hwpx)을 프로젝트에 올리고 「서식으로 작성」으로 다시 쓰면 서식 그대로 채웁니다."
                db.add_chat(session_id, "assistant", _scrub_internal(text))
                return
            src = {"id": None, "stored_path": str(tpl_path), "receipt_no": "",
                   "filename": (session_.get("title") or tpl_path.stem.replace(" 공통 양식", "")) + ".hwpx"}
        else:
            src = _working_copy_source(session_id, session_, request, "한글 완성본을 만들")
        if not src:
            return
        src_path = Path(src.get("stored_path") or "")
        if src_path.suffix.lower() != ".hwpx" or not src_path.exists():
            # 옛 한글(hwp) 서식은 서식 보존 채우기를 못 한다 — 그 자리에서 Word 로 내보내고, hwpx 로 다시 올리는 길을 알린다
            text = _word_export(f"원본 서식 {_ko.quote(storage.title_of(src.get('filename') or ''), '이')} hwpx 가 아니라(또는 파일이 없어) "
                                "서식 보존 채우기를 할 수 없어,")
            text += ("\n서식 그대로의 한글 완성본이 필요하면 한글에서 그 서식을 'hwpx 로 저장'해 프로젝트에 올린 뒤 다시 「한글 파일로 내보내 줘」 라고 해 주세요.")
            db.add_chat(session_id, "assistant", _scrub_internal(text))
            return
        email = link["account"]
        remove = remove_boxes
        try:
            bodies = _gd.section_bodies(email, link["doc"])              # 빈 절도 함께 — 소제목의 부모를 알기 위해
            out_dir = Path(tempfile.mkdtemp(prefix="zz-fill-"))
            rep = _hf.fill(src_path, bodies, out_dir / "완성본.hwpx", remove_boxes=remove)
            data = (out_dir / "완성본.hwpx").read_bytes()
            title = storage.title_of(src.get("filename") or "")
            name = f"{title} 완성본 {_date.today().isoformat()}.hwpx"
            storage.save_generated(db, data, ref=src.get("receipt_no") or f"대화-{session_id}", kind="한글 완성본", ext="hwpx",
                                   doc_id=int(src["id"]) if src.get("id") else None, session_id=session_id)
            acct_ = accounts.get(owner, {}) if password is not None else {}
            if _webhwp.editor_of(db, owner) == "webhwp":
                # 편집기를 웹 한글 기안기로 고른 사람 — 부서 한글 문서함에 두고 기안기 링크를 준다(드라이브에는 올리지 않는다)
                fid_ = _webhwp.add(db, Path(db.path).parent, acct_.get("dept") or _webhwp.COMMON, name, data,
                                   owner=owner, source=f"대화-{session_id}")
                where = f"부서 한글 문서함({acct_.get('dept') or _webhwp.COMMON})에 두었습니다. 기안기로 열기: /webhwpctrl/aura-edit?id={fid_}"
                if not _webhwp.status()["ok"]:
                    where += " (지금은 기안기 서버에 연결되지 않아 내려받기만 됩니다)"
            else:
                folder = _gf.project_folder_for(db, email, proj_, acct_.get("dept") or None, sub="작성")
                try:                                        # 같은 서식의 옛 완성본은 휴지통으로 — 드라이브에 판이 쌓이지 않게(되돌릴 수 있음)
                    _gf.trash_older(email, folder, f"{title} 완성본 ", ".hwpx")
                except Exception:
                    logging.getLogger("zzaimy.app.gdocs").warning("옛 완성본 정리 실패 (대화 %s)", session_id)
                up = _gf.upload_file(email, data, name, "application/hwp+zip", folder, reuse=False)
                db.add_file("google", up["url"], name=name, session_id=session_id, doc_id=int(src["id"]) if src.get("id") else None)
                where = up["url"]
            text = (f"{_ko.quote(name, '을')} 만들었습니다. 원본 서식에 작업본의 절 {len(rep['filled'])}개(새 문단 {rep['paragraphs']}·새 표 {rep['tables']}"
                    f"·서식 표 채움 {rep['tables_updated']})를 서식 그대로 넣었습니다. 서식에 이미 있던 글·표 {rep['existing_kept']}건은 그대로 두었습니다. {where}")
            if rep["folded"]:
                text += f"\n서식에 없는 소제목 {len(rep['folded'])}개는 바로 앞 절의 본문으로 이어 넣었습니다(" + ", ".join(h[:16] for h in rep["folded"][:5]) + ("…" if len(rep["folded"]) > 5 else "") + ")."
            real_skipped = [h for h in rep["skipped"] if drafting.has_words(h)]   # '2cm' 같은 변환 찌꺼기 제목은 알릴 것이 아니다(쓸 절 판정과 같은 기준)
            if real_skipped:
                text += "\n서식에서 제목을 찾지 못한 절: " + ", ".join(h[:24] for h in real_skipped)
            if rep["duplicates"]:
                text += f"\n작업본에 같은 문단·표가 두 번 있는 곳 {len(rep['duplicates'])}건은 앞의 것만 넣었습니다. 작업본에서 정리해 주세요: " + "; ".join(rep["duplicates"][:3])
            if rep.get("checks"):
                text += (f"\n자가 점검에서 문제 {len(rep['checks'])}건이 나왔습니다. 한글에서 열리지 않거나 모양이 틀릴 수 있으니 제출하지 마세요: "
                         + "; ".join(rep["checks"][:3]))
            if remove:
                text += f"\n안내 상자 {rep['boxes_removed']}개를 뺀 제출본입니다. 한글에서 열어 표지·직인란·쪽수를 확인하세요."
            else:
                text += "\n안내 상자(【작성방법】)는 그대로 두었습니다. 제출본이면 '안내 상자 없이 한글로 내보내 줘'."
            _set_options(session_id, [{"kind": "review", "text": "작업본 전체 검토", "question": "문서 전체를 공고·평가지표 기준으로 검토해 줘"},
                                      {"kind": "continue", "text": "다음 절 쓰기", "question": "다음 절을 작성 방법에 맞춰 작성해 줘"}])
        except Exception as e:
            logging.getLogger("zzaimy.app.gdocs").exception("한글 완성본 만들기 실패 (대화 %s)", session_id)
            text = f"한글 완성본을 만들지 못했습니다({_ko.reason(e)}). 작업본은 그대로입니다."
        db.add_chat(session_id, "assistant", _scrub_internal(text))
        return
    def _new_work_copy(session_id: int, owner: str, data_dir: Path, *, request: str) -> None:
        """작업본 새로 만들기 — 원본 서식을 지금 변환기로 다시 변환해 새 복제본을 만들고, 지금까지 쓴 절 본문을 옮긴다."""
        from zzaimy.app import chat_documents

        link = chat_documents.binding(db, session_id, owner)
        session_ = db.get_chat_session(session_id) or {}
        # 작업본 새로 만들기: 변환기가 좋아진 뒤 원본 서식을 다시 변환해 새 복제본을 만들고, 지금까지 쓴 절 본문을 옮긴다
        from zzaimy.ingest import gdocs as _gd, gdrive_files as _gf

        proj_ = db.get_project(int(session_["project_id"])) if session_.get("project_id") else None
        src = _working_copy_source(session_id, session_, request, "새 작업본을 만들")
        if not src:
            return
        acct_ = accounts.get(owner, {}) if password is not None else {}
        email = link["account"]
        try:
            folder = _gf.project_folder_for(db, email, proj_, acct_.get("dept") or None, sub="첨부")
            made = _gf.google_copy(db, src, email, folder, refresh=True)
            from datetime import date as _date

            title = storage.title_of(src.get("filename") or "")
            work_title = f"{title} 작업본 {_date.today().isoformat()}"
            work_folder = _gf.project_folder_for(db, email, proj_, acct_.get("dept") or None, sub="작성")
            copy = _gf.copy_document(email, made["id"], work_title, work_folder)
            moved = _gd.migrate_bodies(email, link["doc"], copy["id"], user=owner, data_dir=data_dir, scrub=_scrub_internal)
            from zzaimy.app.gdocs_agent import quality_pass

            checked = quality_pass(email, copy["id"])            # 옮긴 뒤 표 폭·반복 줄 관문
            try:
                _gf.rename_document(email, link["doc"], f"{_gd.get(email, link['doc'])['title']} (이전)")
            except Exception:
                pass
            db.set_setting(f"chat_google_doc:{session_id}", _aj.dumps({"doc": copy["id"], "account": email}))
            db.add_file("google", copy["url"], name=work_title, session_id=session_id, doc_id=int(src["id"]))
            ok = [r for r in moved if r["done"] == "ok"]
            text = (f"{_ko.quote(work_title, '을')} 새로 만들어 이 대화에 연결했습니다(원본 서식을 지금 변환기로 다시 변환). "
                    f"옮긴 절 {len(ok)}개 · 글 {sum(r['chars'] for r in ok):,}자 · 표 {sum(r['tables'] for r in ok)}개. 이전 작업본은 이름 뒤에 '(이전)'을 붙여 두었습니다. {copy['url']}")
            skipped = [r for r in moved if r["done"] != "ok"]
            if skipped:
                text += "\n옮기지 못한 절: " + ", ".join(r["heading"][:24] for r in skipped)
            if checked:
                text += "\n" + "\n".join(checked)
            _set_options(session_id, [{"kind": "review", "text": "옮긴 내용 검토", "question": "옮긴 절들이 빠짐없이 들어갔는지 검토해 줘"},
                                      {"kind": "continue", "text": "다음 절 쓰기", "question": "다음 절을 작성 방법에 맞춰 작성해 줘"}])
        except Exception as e:
            logging.getLogger("zzaimy.app.gdocs").exception("작업본 새로 만들기 실패 (대화 %s)", session_id)
            text = f"작업본을 새로 만들지 못했습니다({_ko.reason(e)}). 이전 작업본은 그대로 연결돼 있습니다."
        db.add_chat(session_id, "assistant", _scrub_internal(text))
        return
    def _remove_guide_boxes(session_id: int, owner: str, data_dir: Path, *, confirmed: bool) -> None:
        """양식의 안내 상자(【작성방법】·【증빙자료】) 지우기 — 되돌릴 수 없어 두 차례로 한다. 먼저 몇 개인지 세어 묻고(대기 표시),
        대기 표시가 있고 confirmed 일 때만 지운다."""
        from zzaimy.app import chat_documents

        from zzaimy.ingest import gdocs as _gd

        link = chat_documents.binding(db, session_id, owner)

        sure = confirmed and (db.get_setting(f"chat_pending_boxes:{session_id}", "") or "") == "1"
        if not sure:
            cnt = _gd.remove_instruction_boxes(link["account"], link["doc"], user=owner, data_dir=data_dir, dry_run=True)["count"]
            if cnt:
                db.set_setting(f"chat_pending_boxes:{session_id}", "1")
                text = f"작업본에 안내 상자(【작성방법】·【증빙자료】)가 {cnt}개 있습니다. 지우면 되돌릴 수 없고, 아직 안 쓴 절의 작성방법도 사라집니다. 지울까요?"
                _set_options(session_id, [{"kind": "confirm", "text": f"안내 상자 {cnt}개 삭제 확인", "question": "안내 상자 삭제 확인, 지워 줘"},
                                          {"kind": "skip", "text": "아직 두기", "question": "안내 상자는 아직 두고 다음 절을 작성해 줘"}])
            else:
                text = "지울 안내 상자가 없습니다."
            db.add_chat(session_id, "assistant", _scrub_internal(text))
            return
        db.set_setting(f"chat_pending_boxes:{session_id}", "")
        res = _gd.remove_instruction_boxes(link["account"], link["doc"], user=owner, data_dir=data_dir)
        text = f"안내 상자 {res['count']}개를 지웠습니다. 제출 전에 표지의 대학명·직인란과 쪽수를 확인하세요."
        _set_options(session_id, [{"kind": "review", "text": "전체 검토", "question": "문서 전체를 공고·평가지표 기준으로 검토해 줘"}])
        db.add_chat(session_id, "assistant", _scrub_internal(text))
        return
    def _command_evidence(session_id: int, command: str, scope: dict) -> tuple[list[dict], list[dict]]:
        """연결 문서 명령의 근거 — 프로젝트 기준 문서(없으면 문서함) 조각과 프로젝트 접수 문서·첨부 조각. 대화의 근거 목록도 새로 둔다."""
        from zzaimy.app.regulations import find_relevant

        crit_ids = _scoped_criteria(session_id)
        try:
            if crit_ids:
                hits = find_relevant(db, command, top_k=5, chunks=db.chunks_for_docs(crit_ids), **scope)
            else:
                hits = find_relevant(db, command, top_k=5, **scope)
        except Exception:
            hits = []
        # 프로젝트의 접수 문서(완성된 합본·지난 계획서·현황표)와 이 대화의 첨부도 근거다 — 양식을 채울 재료는 거기 있다
        proj_hits: list[dict] = []
        try:
            proj_hits = _project_evidence(session_id, command, limit=6)
            hits = proj_hits + hits
        except Exception:
            pass
        _chat_sources[session_id] = [{
            "title": h.get("reg_title") or "문서", "heading": h.get("heading") or "",
            "snippet": (h.get("content") or "")[:160], "doc_id": h.get("doc_id"), "origin": "교내 규정",
            "weak": bool(h.get("weak_evidence")),
        } for h in hits[:4]]
        return hits, proj_hits

    def _run_doc_command(session_id: int, owner: str, data_dir: Path, scope: dict, scope_msg: str, *, command: str, client,
                         review_focus: dict | None = None, request: str | None = None,
                         evidence: tuple[list[dict], list[dict]] | None = None, read_only: bool = False) -> None:
        """연결 문서에 명령 하나를 편집 계획으로 적용한다(gdocs_agent). review_focus 가 있으면 그 절을 재료와 함께 검토한다.
        결과·다음 선택지를 대화에 남기고, 계획에 이름 바꾸기·프로젝트 옮기기가 있으면 대화에도 반영한다."""
        from zzaimy.app import asks as _asks
        from zzaimy.app import chat_documents, drafting, gdocs_agent
        from zzaimy.app.regulations import extract_nouns, find_relevant
        from zzaimy.ingest import gdocs as _gd

        request = request if request is not None else command
        link = chat_documents.binding(db, session_id, owner)
        session_ = db.get_chat_session(session_id) or {}
        crit_ids = _scoped_criteria(session_id)
        # read_only(에이전트의 검토) — 편집 계획이 나와도 문서에 쓰지 않고 보류만 한다(담당자가 「적용」 해야 쓴다). 검토는 동의 관문이 없는 도구다
        confirm = read_only or (db.get_setting(f"chat_google_doc_confirm:{session_id}", "") or "") == "1"
        hits, proj_hits = evidence if evidence is not None else _command_evidence(session_id, command, scope)
        review_mat = ""
        if review_focus is not None:
            # 절 검토: 그 절을 재료(작성방법·평가지표·지난 자료 같은 절)와 함께 준다(긴 문서의 앞부분만 보지 않게)
            try:
                info = _gd.get(link["account"], link["doc"])
                review_focus = next((x for x in info["sections"] if x["heading"] == review_focus["heading"]), review_focus)
                proj_ = db.get_project(int(session_["project_id"])) if session_.get("project_id") else None
                sources = {int(f["doc_id"]) for f in db.list_files(kind="google", session_id=session_id) if f.get("doc_id")}
                mats = drafting.Materials(db, proj_, sources, find_relevant, extract_nouns, db.chunks_for_docs(crit_ids) if crit_ids else [], visible=lambda d_: _viewer_sees(session_id, d_), scope=scope, criteria_ids=crit_ids, session_id=session_id)
                mm = mats.for_section(info, review_focus, request, storage.title_of)
                review_mat = drafting.render_materials(mm, _asks.facts(db, session_))
                hits = mm["criteria"] or hits
            except Exception:
                review_focus, review_mat = None, ""
        extra_kw = {"materials": review_mat, "focus": review_focus} if review_focus is not None else {}
        text, _ops = gdocs_agent.run(db, session_id, owner, command, link, client=client, data_dir=data_dir,
                                     scrub=_scrub_internal, evidence=hits, confirm=confirm, **extra_kw)
        if not _ops and not proj_hits:
            session_ = db.get_chat_session(session_id) or {}
            proj_ = db.get_project(int(session_["project_id"])) if session_.get("project_id") else None
            reads = [sg for sg in _project_suggestions(proj_) if sg["kind"] == "read"
                     and _viewer_sees(session_id, db.get_document(int(sg["doc_id"])) or {})]
            if reads:
                text += "\n\n재료가 될 그림 쪽이 아직 판독되지 않았습니다. 아래에서 고르면 바로 진행합니다."
                _set_options(session_id, [{"kind": "read", "text": sg["text"][:40], "question": sg["question"]} for sg in reads[:2]]
                             + [{"kind": "skip", "text": "판독 없이 지금 있는 내용으로", "question": request}])
        if review_focus is not None and (not _ops or read_only):
            # 절 검토 뒤 — 의견을 기억해 두고 「반영해 다시 쓰기」로 잇는다(검토 뒤 선택지가 비면 흐름이 끊긴다)
            db.set_setting(f"chat_last_review:{session_id}", _aj.dumps({"heading": review_focus["heading"], "text": text[:2500]}, ensure_ascii=False))
            _set_options(session_id, [{"kind": "redo", "text": f"{_ko.quote(_ko.clip(review_focus['heading'], 18))} 검토 의견 반영해 다시 쓰기",
                                       "question": f"「{review_focus['heading']}」 절을 방금 검토 의견을 반영해 다시 써 줘"},
                                      {"kind": "continue", "text": "다음 절 쓰기", "question": "다음 절을 작성 방법에 맞춰 작성해 줘"}])
        if _ops and not read_only:
            _set_options(session_id, [{"kind": "continue", "text": "다음 절 쓰기", "question": "작업본에서 아직 비어 있는 다음 절을 근거 문서 내용으로 채워 줘"},
                                      {"kind": "review", "text": "방금 쓴 내용 검토", "question": "방금 쓴 절을 공고·평가지표 기준으로 검토해 줘"},
                                      {"kind": "redo", "text": "방금 쓴 내용 다시 쓰기", "question": "방금 넣은 내용을 더 구체적인 수치와 근거로 다시 써 줘"}])
        new_name = next((o.get("text") for o in _ops if o.get("op") == "rename" and (o.get("text") or "").strip()), "")
        if new_name and not confirm:
            try:
                db.rename_chat_session(session_id, new_name.strip()[:60])
            except Exception:
                pass
        move_to = next((o.get("text") for o in _ops if o.get("op") == "move" and (o.get("text") or "").strip()), "")
        if move_to and not confirm:
            proj = _project_by_name(owner, move_to)
            if proj is None:
                text += f"\n- 프로젝트 {_ko.quote(move_to, '를')} 찾지 못해 옮기지 않았습니다"
            else:
                try:
                    from zzaimy.ingest import gdrive_files

                    db.set_chat_project(session_id, int(proj["id"]))
                    acct_ = accounts.get(owner, {}) if password is not None else {}
                    gdrive_files.move_to_project(db, session_id, proj["name"], dept=acct_.get("dept") or None)
                    text += f"\n- 드라이브 문서를 「{proj['name']}」 폴더로 옮기고 대화를 그 프로젝트에 넣었습니다"
                except Exception as e:
                    text += f"\n- 문서를 옮기지 못했습니다({_ko.reason(e)})"
        text = _scrub_internal(text)
        if scope_msg:
            text = scope_msg + "\n\n" + text
        db.add_chat(session_id, "assistant", text)


    def _edit_linked_doc(session_id: int, q: str, owner: str, data_dir: Path, scope: dict, scope_msg: str) -> None:
        """연결된 구글 독스에 대한 명령 — 모델 없이 물러난 대비 경로. 요청 글을 낱말 규칙으로 갈래짓고(값 알려 줌·절 쓰기·한글 내보내기·
        작업본 새로·안내 상자·검토·일반 편집) 에이전트 도구와 같은 함수로 보낸다."""
        from zzaimy.app import chat_documents, drafting

        link = chat_documents.binding(db, session_id, owner)
        hits, proj_hits = _command_evidence(session_id, q, scope)
        try:
            from zzaimy.generate.client import VllmClient

            client = VllmClient(role="answer")
            from zzaimy.app import asks as _asks

            pend = _asks.pending(db, session_id)
            given = _asks.parse_pairs(q, [a["name"] for a in pend]) if pend else {}
            if given:
                _remember_given(session_id, given)
                return
            def _has_writable() -> bool:
                from zzaimy.ingest import gdocs as _gd0
                try:
                    return any(drafting.writable(x) for x in _gd0.get(link["account"], link["doc"])["sections"])
                except Exception:
                    return False
            # 「방금 쓴 절 다시 써 줘」「이 절」 — 이 대화에서 마지막으로 쓴 절로 짚는다(안 그러면 일반 편집으로 빠진다)
            last_sec = db.get_setting(f"chat_last_section:{session_id}", "") or ""
            if last_sec and _LAST_SECTION_REF.search(q) and "「" not in q and not drafting._SECTION_NO.search(q):
                q = f"{q} 「{last_sec}」 절"
            # 문서 전체 초안 요청인데 쓸 절 구조가 없는 문서(빈 새 문서)면 일반 편집 — 모델이 절부터 짜서 쓴다
            if drafting.looks_like_section_draft(q) and (not drafting.doc_draft_only(q) or _has_writable()):
                # 모델 없이 물러난 경로 — 쓸 절은 낱말 규칙(target_sections)으로 고르고, 쓰기는 에이전트와 같은 _draft_sections
                from zzaimy.ingest import gdocs as _gd

                info = _gd.get(link["account"], link["doc"])
                try:
                    # 이미 다룬 절은 연결 문서마다 둔다 — 대화 단위로 두면 문서를 새로 만든 뒤에도 옛 문서에서 다룬 절을 건너뛴다
                    raw_skip = _aj.loads(db.get_setting(f"chat_skip_sections:{session_id}", "") or "[]")
                    skip_ = set(raw_skip.get("heads", [])) if isinstance(raw_skip, dict) and raw_skip.get("doc") == link["doc"] else set()
                except ValueError:
                    skip_ = set()
                targets = drafting.target_sections(info, q, skip=skip_)
                if not targets:
                    text = "쓸 절을 찾지 못했습니다. 절 번호(예: 1.1)를 말해 주거나, 빈 절이 없으면 어느 절을 다시 쓸지 골라 주세요."
                    _set_options(session_id, [{"kind": "pick", "text": f"{_ko.quote(_ko.clip(s_['heading'], 24))} 다시 쓰기", "question": f"「{s_['heading']}」 절을 다시 써 줘"}
                                              for s_ in [x for x in info["sections"] if drafting.writable(x)][:3]])
                    db.add_chat(session_id, "assistant", _scrub_internal(text))
                    return
                redo = bool(re.search(r"다시\s*(?:써|쓰|작성)|새로\s*(?:써|쓰|작성)|바꿔\s*(?:써|쓰)", q))
                _draft_sections(session_id, owner, data_dir, scope, scope_msg, targets=targets, redo=redo, request=q, client=client, info=info)
                return
            if re.search(r"(한글|hwpx?)\s*(파일|문서|서식|완성본)?\s*(로|으로)?\s*(내보내|저장|만들|뽑|출력|채워|완성)", q, re.I) and not re.search(r"작업본", q):
                _export_hwp(session_id, owner, data_dir, request=q,
                            remove_boxes=bool(re.search(r"제출본|(안내\s*상자|작성방법)\s*(없이|빼고|지우고|삭제하고)", q)))
                return
            if re.search(r"작업본\s*(?:을|를)?\s*(?:새로|다시)\s*(?:만들|떠|뜨|생성)|새\s*작업본|작업본\s*갱신", q):
                _new_work_copy(session_id, owner, data_dir, request=q)
                return
            if re.search(r"(작성방법|안내|가이드)\s*(상자|박스|표)?[을를은는]?\s*(지워|삭제|없애|정리)|제출본|마무리\s*(해|정리)", q):
                _remove_guide_boxes(session_id, owner, data_dir, confirmed=bool(re.search(r"확인|그래|응|네|진행|지워\s*줘|삭제해\s*줘", q)))
                return
            review_focus = None
            if re.search(r"검토|점검|평가해|맞는지|채점|비교해", q):
                # 절 검토: 지목한 절(번호) 또는 방금 쓴 절
                from zzaimy.ingest import gdocs as _gd

                try:
                    info = _gd.get(link["account"], link["doc"])
                    cands = drafting.target_sections(info, q, filled_ok=True)
                    last = db.get_setting(f"chat_last_section:{session_id}", "") or ""
                    if not cands and last:
                        cands = [x for x in info["sections"] if x["heading"] == last]
                    review_focus = cands[0] if cands else None
                except Exception:
                    review_focus = None
            _run_doc_command(session_id, owner, data_dir, scope, scope_msg, command=q, client=client, review_focus=review_focus,
                             evidence=(hits, proj_hits))
            return
        except Exception as e:
            from zzaimy.generate.client import describe_llm_error

            logging.getLogger("zzaimy.app.gdocs").exception("연결 문서 명령 실패 (대화 %s)", session_id)
            text = describe_llm_error(e) + ". 문서는 바꾸지 않았습니다."
        text = _scrub_internal(text)
        if scope_msg:
            text = scope_msg + "\n\n" + text
        db.add_chat(session_id, "assistant", text)

    _chat_usage_live: dict[int, dict] = {}                         # 답을 쓰는 중인 대화의 문맥 사용(실시간 표시)

    def _answer_failure_text(e: Exception) -> str:
        """답 실패 안내 — 모델 서버에 닿지 않음·시간 초과·그 밖을 구분해 담당자가 할 일을 알린다(내부 주소·스택은 싣지 않는다)."""
        name = type(e).__name__
        msg = str(e)[:300].lower()
        if "timeout" in name.lower() or "timed out" in msg or "timeout" in msg:
            return ("답을 만드는 데 시간이 너무 걸려 멈췄습니다(모델 서버가 바쁘거나 응답이 늦음). 잠시 뒤 같은 요청을 다시 보내 주세요. "
                    "문서 작업이었다면 이미 쓴 부분은 문서에 남아 있고, 「계속 써 줘」로 이어 쓸 수 있습니다.")
        if "connect" in name.lower() or "connection" in msg or "refused" in msg or "unreachable" in msg:
            return ("모델 서버에 연결하지 못해 답을 만들지 못했습니다(서버 점검·네트워크 끊김). 잠시 뒤 다시 보내 주세요. "
                    "계속되면 관리자에게 알려 주세요.")
        return "답을 만드는 중 오류가 나서 멈췄습니다. 같은 요청을 다시 보내 주세요. 계속되면 관리자에게 알려 주세요."

    def _answer_task(session_id, q, stored, criteria, web=""):
        from zzaimy.app import llm_budget as _lb_usage
        usage_ = _lb_usage.track()                                # 이 답변에서 모델에 보낸 양 — 화면 「문맥 사용」 표시
        _chat_usage_live[session_id] = usage_                     # 답을 쓰는 동안에도 화면이 지금까지의 호출을 본다
        try:
            # 답변 깊이(app/effort) — 이 질문을 보낼 때 고른 단계(chat_send 가 질문에 남김, 없으면 빠르게). 이 블록 안의 모델 호출이 읽는다
            from zzaimy.app import effort as _effort
            _q_last = next((m for m in reversed(db.list_chats(session_id, limit=4)) if m.get("role") == "user"), None)
            from zzaimy.app import answer_pref as _ap_cb, claude_bridge as _cb
            _by = ((_ap_cb.message_pick(db, (_q_last or {}).get("id")) or {}).get("by")
                   or (db.get_chat_session(session_id) or {}).get("owner") or "")
            with _effort.use(_effort.of_message(db, (_q_last or {}).get("id"))), _cb.acting_as(_by):   # 보낸 사람의 Claude 연결(켰으면)
                _answer_task_impl(session_id, q, stored, criteria, web)
        except _chat_queue.Stopped:
            # 즉시 보내기로 멈춤 — 그때까지 쓴 답(흘려 쓰던 글)과 「멈춤」 을 남긴다. 작업본에 이미 쓴 것은 그대로다
            try:
                prog_ = _chat_progress.get(session_id) or {}
                prog_.setdefault("steps", []).append("멈춤")
                prog_.setdefault("at", []).append(time.time())
                last_ = db.list_chats(session_id, limit=1)
                if last_ and last_[-1]["role"] == "user":
                    part_ = str(prog_.get("partial") or "").strip()
                    db.add_chat(session_id, "assistant", (part_ + "\n\n" if part_ else "") + "멈춤. 다음 요청을 먼저 처리합니다.")
            except Exception:
                logging.getLogger("zzaimy.app.chat").exception("멈춤 기록 실패 session=%s", session_id)
        except Exception as e:
            # 답을 만드는 도중 깨지면(모델 서버 끊김·시간 초과 등) 대화가 「처리 중」에 갇히지 않게 까닭을 남긴다(11-10)
            logging.getLogger("zzaimy.app.chat").exception("답변 실패 session=%s", session_id)
            try:
                last_ = db.list_chats(session_id, limit=1)
                if last_ and last_[-1]["role"] == "user":
                    db.add_chat(session_id, "assistant", _answer_failure_text(e))
            except Exception:
                pass
        finally:
            _chat_usage_live.pop(session_id, None)
            _save_steps(session_id)
            if usage_["calls"]:
                db.set_setting(f"chat_ctx:{int(session_id)}", json.dumps({**usage_, "at": time.time()}))
                # 답마다 남긴다(chat_ctx 는 마지막 답만) — 프로젝트 「진행 현황」의 문맥·토큰 집계(app/project_activity)
                _last = next((m for m in reversed(db.list_chats(session_id, limit=4)) if m.get("role") == "assistant"), None)
                if _last:
                    db.set_setting(f"chat_ctx_msg:{int(_last['id'])}", json.dumps({**usage_, "at": time.time()}))
                from zzaimy.app import chat_memory as _cm2
                _cm2.compact_later(db, session_id)                   # 답을 보낸 뒤 작업 메모 고치기(배경)
            # 대기열에 다음 요청이 있으면 「쓰는 중」 을 풀지 않고 바로 이어 시작한다 — 풀었다 다시 잡는 사이에 온 요청이 끼어들지 않게
            from zzaimy.app import chat_queue as _cq, chat_routes as _cr
            with _cq.LOCK:
                _cq.clear_stop(session_id)                           # 멈춤 신호는 이 답에만 — 다음 요청은 새로 시작한다
                _next = False
                try:
                    _next = _cr.start_queued(app.state.chat, session_id) if _cq.items(db, session_id) else False
                except Exception:
                    logging.getLogger("zzaimy.app.chat").exception("대기 요청 잇기 실패 session=%s", session_id)
                if not _next:
                    _chat_running.discard(session_id)
                    _chat_progress.pop(session_id, None)

    @app.get("/api/chat/{session_id}/context")
    def chat_context_usage(request: Request, session_id: int):
        """마지막 답변의 문맥 사용 — 가장 큰 호출의 입력+출력 / 모델 문맥 한도, 모델에 보낸 입력 합, 줄였는지."""
        _chat_owned(request, session_id)
        from zzaimy.app import chat_memory as _cm3
        live = _chat_usage_live.get(session_id)
        if live is not None and live.get("calls"):
            u = {**live, "items": list(live.get("items") or []), "running": True}
        else:
            try:
                u = json.loads(db.get_setting(f"chat_ctx:{int(session_id)}", "") or "{}")
            except ValueError:
                u = {}
        memo = _cm3.load(db, session_id)
        lim = int(u.get("limit") or 0) or 16384
        msgs = [m for m in db.list_chats(session_id, limit=400) if m.get("role") in ("user", "assistant")]
        _, recent = _cm3.split(msgs, int(lim * _cm3.RECENT_SHARE))
        u["memo"] = {"text": memo.get("text", ""), "folded": int(memo.get("n") or 0), "at": memo.get("at")}
        u["window"] = {"messages": len(msgs), "recent": len(recent), "recent_share": _cm3.RECENT_SHARE,
                       "memo_share": _cm3.SUMMARY_SHARE, "limit": lim}
        return u

    def _schedule_answer(background, session_id, q, stored, criteria, web=""):
        import time

        _chat_progress[session_id] = {"started_at": time.time(), "steps": ["요청 확인 중"], "at": [time.time()]}
        _chat_running.add(session_id)
        background.add_task(_answer_task, session_id, q, stored, criteria, web)

    def _run_now(session_id, q, stored, criteria, web=""):
        """배경 작업 객체 없이 답 만들기를 바로 시작한다 — 대기열에서 꺼낸 요청(chat_routes.start_queued)."""
        import threading as _th
        import time

        _chat_progress[session_id] = {"started_at": time.time(), "steps": ["요청 확인 중"], "at": [time.time()]}
        _chat_running.add(session_id)
        _th.Thread(target=_answer_task, args=(session_id, q, stored, criteria, web), daemon=True,
                   name=f"chat-queue-{session_id}").start()

    app.state.schedule_answer = _schedule_answer      # 채팅과 같은 답 길(문서 작업 에이전트 포함)을 다른 라우터가 부를 때
    app.state.chat_running = lambda sid: sid in _chat_running

    install_chat_revisions(app, db, chat_revisions, _schedule_answer,
                           lambda sid: sid in _chat_running, inbox_dir,
                           ALLOWED_EXTENSIONS, _chat_sources)

    def _link_criteria_kind(db_, doc_id: int) -> None:
        """공고·지침·기준으로 분류된 문서는 그 프로젝트의 기준 문서로 잇는다(project_documents.link_criteria_kind). 실패해도 접수는 유지."""
        from zzaimy.app import project_documents
        try:
            project_documents.link_criteria_kind(db_, doc_id)
        except Exception:
            logging.getLogger("zzaimy.app.web").exception("기준 문서 자동 연결 실패 doc=%s", doc_id)

    def _auto_route(db_, doc_id: int, user_chose_type: bool) -> str:
        """반입된 문서의 갈래와 영역을 스스로 정한다.

        담당자가 직접 고른 값은 건드리지 않는다. 확신이 없으면 그대로 둔다 —
        억지로 붙인 갈래는 없느니만 못하다.
        """
        from zzaimy.app import doc_routing

        doc = db_.get_document(doc_id)
        if doc is None:
            return ""
        parts = [c.get("content") or "" for c in db_.list_doc_chunks(doc_id)
                 if not (c.get("content") or "").startswith("{")]
        body = "\n".join(parts)[:4000] or (doc.get("masked_text") or "")[:4000]
        scanned = (doc.get("parse_note") or "").find("OCR") >= 0
        r = doc_routing.route(db_, doc.get("filename") or "", body,
                              db_.get_doc_identity(doc_id), scanned)
        said: list[str] = []
        if not user_chose_type and r["doc_type"] and r["doc_type"] != doc.get("doc_type"):
            db_.set_document_type(doc_id, r["doc_type"])
            said.append(f"갈래를 「{INBOX_TYPES.get(r['doc_type'], r['doc_type'])}」로 정했습니다"
                        f" ({r['why_type']})")
        if r["sector"] and r["sector"] != doc.get("sector"):
            db_.set_document_sector(doc_id, r["sector"])
            said.append(f"영역을 「{SECTOR_LABELS.get(r['sector'], r['sector'])}」로 정했습니다"
                        f" ({r['why_sector']})")
        if r.get("kind") and r["kind"] != doc.get("kind"):
            db_.set_document_kind(doc_id, r["kind"])
            said.append(f"서류를 「{doc_routing.KINDS.get(r['kind'], r['kind'])}」로 보았습니다 ({r['why_kind']})")
        return " / ".join(said)

    def _process_then_identify(db_, doc_id: int, stored, user_chose_type: bool = True, defer_review: bool = False) -> None:
        """접수 처리에 이어 문서의 정체까지 한 번에 읽는다.

        반입 시점에 끝나야 담당자가 문서마다 버튼을 누르지 않는다. 모델이 없거나
        실패하면 조용히 넘어간다 — 접수 자체가 막히면 안 되기 때문이다.
        """
        import inspect as _ins

        if defer_review and "defer_review" in _ins.signature(processor.process).parameters:
            processor.process(db_, doc_id, stored, defer_review=True)
            # 판독·색인까지 끝났으니 문서는 이미 쓸 수 있다 — 뒤 단계(정체 읽기 27B ~100초·분류·열람 PDF)는 묶음 판독이 다 끝난 뒤
            # 한 줄 대기열로(_process_bundle). 판독과 겹치면 PDF 라이브러리(pdfium)를 두 스레드가 함께 써 프로세스가 죽는다
            return
        processor.process(db_, doc_id, stored)
        _after_process(db_, doc_id, user_chose_type)

    def _after_process(db_, doc_id: int, user_chose_type: bool = True) -> None:
        """판독 뒤 단계 — 정체 읽기 → 자동 분류 → 열람 PDF → 맥락 분석. 하나가 실패해도 다음은 한다.
        뒤에서 도는 일이라 모델 호출은 낮은 우선순위로(llm_gate.background — 담당자가 기다리는 대화가 먼저)."""
        from zzaimy.generate import llm_gate as _lg
        with _lg.background():
            _after_process_impl(db_, doc_id, user_chose_type)

    def _after_process_impl(db_, doc_id: int, user_chose_type: bool = True) -> None:
        try:
            _identify_document(db_, doc_id)
        except Exception:
            pass
        try:
            _auto_route(db_, doc_id, user_chose_type)
        except Exception:
            pass
        _link_criteria_kind(db_, doc_id)
        # 사무 문서(한글·워드·엑셀·PPT)의 열람 PDF 도 반입 때 만든다 — 문서 화면 '원문' 탭이 바로 열린다
        try:
            from zzaimy.app import office_pdf

            doc_ = db_.get_document(doc_id) or {}
            if office_pdf.is_office(doc_.get("stored_path") or ""):
                office_pdf.render(db_, doc_)
        except Exception:
            pass
        # 맥락 분석도 반입 때 해 둔다 — 버튼을 누르게 하지 않는다. 실패해도 접수는 유지
        try:
            doc_ = db_.get_document(doc_id) or {}
            if doc_.get("status") == "reviewed" and not (doc_.get("ai_review") or "").strip():
                db_.update_document(doc_id, coverage="분석 중입니다 (30초~1분)")
                processor.analyze(db_, doc_id)
        except Exception:
            pass

    def _identify_document(db_, doc_id: int) -> dict:
        """문서 본문에서 정체를 인출해 저장한다. 확인된 값이 없으면 저장하지 않는다."""
        from zzaimy.app import doc_identity as di

        doc = db_.get_document(doc_id)
        if doc is None:
            return {"ok": False, "identity": {}, "dropped": [], "error": "없는 문서입니다"}
        parts = [c.get("content") or "" for c in db_.list_doc_chunks(doc_id)]
        if not any(p.strip() for p in parts):
            parts = [r.get("content") or "" for r in db_.list_regulation_chunks()
                     if r["doc_id"] == doc_id]
        body = "\n".join(p for p in parts if p.strip()) or (doc.get("masked_text") or "")
        r = di.extract(body, _identity_call)
        if r["ok"]:
            db_.set_doc_identity(doc_id, r["identity"])
        return r

    @_llm_purpose("문서 정체 읽기")
    def _identity_call(prompt: str) -> str:
        """정체 파악에 쓰는 모델 호출 — 반입 뒤 단계라 검토 연결(review)을 쓴다. 답변 연결(answer)은 채팅에 비워 둔다."""
        from zzaimy.generate.client import VllmClient

        c = VllmClient(role="review")
        r = c.client.chat.completions.create(
            model=c.model, temperature=0.0,
            messages=[{"role": "user", "content": prompt}],
        )
        return r.choices[0].message.content or ""

    def _doc_access_sql(request: Request) -> tuple[str, list]:
        """문서 목록 SQL 의 열람 조건 — access_policy.doc_sql(visible 과 같은 뜻). 관리자는 조건 없음."""
        return _ap.doc_sql(_req_viewer(request))

    @app.get("/search", response_class=HTMLResponse)
    def search_all(request: Request, q: str = ""):
        """한 곳에서 찾기 — 문서·근거·프로젝트·대화. 상단 검색창이 여기로 온다.

        문서는 제목(파일 이름·접수번호)과 본문 어휘 색인에서 찾고 같은 문서의 판본은 한 줄로 묶는다(library.version_key).
        근거는 열람 범위 안의 모든 문서 본문 — 사업 문서 조각(grant_lex)과 기준 문서 조각(regulations.sparse_search)을
        함께 보인다. 어휘 검색만 쓴다 — 검색창 한 번에 모델을 부르지 않기 위해서다.
        대화는 제목·프로젝트·사업(주제)뿐 아니라 주고받은 글에서도 찾는다.
        """
        from zzaimy.app import library
        from zzaimy.app import project_search as _ps

        term = (q or "").strip()[:200]
        docs, chats, chunks, projects, docs_more = [], [], [], [], False
        DOCS = 10
        if term:
            owner = getattr(request.state, "user", "zzaimy")
            # 열람 권한은 SQL 에서 거른다(라이브러리와 같은 규칙) — 다른 담당자 한정 문서의 이름·본문이 보이지 않게
            acc, acc_args = _doc_access_sql(request)
            from zzaimy.app import access_guard as _ag

            space = _ag.search_scope(getattr(request.state, "dept", "") or None, request.state.role, "" if getattr(request.state, "view_as", None) else (request.state.user or ""),
                                     Path(db_path).parent, grade=_gr.request_grade(request))
            with db._conn() as conn:
                found = [dict(r) for r in conn.execute(
                    "SELECT d.id, d.filename, d.doc_type, d.status, d.created_at, d.receipt_no, d.project_id, d.kind FROM documents d"
                    f" WHERE d.filename LIKE ?{acc} ORDER BY d.id DESC LIMIT 200", [f"%{term}%", *acc_args]).fetchall()]
            for d in found:
                d["snippet"] = ""
            # 본문은 사업 문서 어휘 색인(grant_lex)으로 찾는다 — 권한은 색인 조회에서 거른다. 찾은 조각은 근거로도 보인다
            body_hits: list[dict] = []
            try:
                from zzaimy.app import grant_lex, grant_search

                # 채팅 검색과 같은 범위(RAG 공간·겸직·부서 열어 주기, ADR-0053) — 검색창이 공간 제한을 우회하지 않게
                ids = []
                if space.get("grant"):
                    user = None if request.state.role == "dev" else (request.state.user or "")
                    ids = grant_lex.rank(db, grant_lex.lex_terms(term), None, user, limit=60, depts=space.get("grant_depts"))
                body_hits = grant_search.chunks_by_ids(db, ids[:60])
                order = {cid: i for i, cid in enumerate(ids)}
                body_hits.sort(key=lambda h: order.get(h["id"], 1 << 30))
            except Exception:
                body_hits = []

            def snippet(body: str, n: int = 120) -> str:
                # 판독 본문의 그림 표시(![image](…))·표 칸 줄(|)·글머리 사용자 영역 글자는 미리 보기 글이 아니다 — 걷어 내고,
                # 검색어 전체가 없으면 첫 낱말이 나온 곳 앞뒤를 보인다
                body = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", body or "")
                body = re.sub(r"[\uE000-\uF8FF]|\s*\|\s*", " ", body)
                low = body.lower()
                i = low.find(term.lower())
                if i < 0:
                    i = min((j for j in (low.find(w.lower()) for w in term.split()) if j >= 0), default=-1)
                a, b = (max(0, i - 40), i + n) if i >= 0 else (0, n)
                # 낱말 가운데서 자르지 않는다(「산업의」 가 「업의」 로 시작하던 것) — 앞은 다음 빈칸 뒤부터, 뒤는 앞 빈칸까지, 잘렸으면 「…」
                if a > 0:
                    sp = body.find(" ", a, i if i >= 0 else b)
                    a = sp + 1 if sp >= 0 else a
                if b < len(body):
                    sp = body.rfind(" ", max(a, i if i >= 0 else a), b)
                    b = sp if sp > a else b
                out = " ".join(body[a:b].split())
                return ("…" if a > 0 else "") + out + ("…" if b < len(body.rstrip()) else "")

            seen = {d["id"] for d in found}
            for h in body_hits:
                if h["doc_id"] not in seen:
                    found.append({"id": h["doc_id"], "filename": h["filename"], "doc_type": "grant", "status": "reviewed",
                                  "snippet": snippet(h["content"] or "")})
                    seen.add(h["doc_id"])
            try:
                from zzaimy.app.regulations import sparse_search

                reg_hits = sparse_search(db, term, top_k=8, **_ag.reg_kwargs(space))
            except Exception:
                reg_hits = []
            # 근거: 사업 문서 본문과 기준 문서 조문을 번갈아 — 한쪽 갈래가 다른 쪽을 밀어내지 않게. 한 문서에서 둘까지
            grant_ev = [{"doc_id": h["doc_id"], "title": h["filename"], "heading": "", "snippet": snippet(h["content"] or "")}
                        for h in body_hits]
            reg_ev = [{"doc_id": h.get("doc_id"), "title": h.get("reg_title") or "문서", "heading": h.get("heading") or "",
                       "snippet": snippet(h.get("content") or "")} for h in reg_hits]
            per_doc: dict = {}
            for pair in zip(grant_ev + [None] * len(reg_ev), reg_ev + [None] * len(grant_ev)):
                for ev in pair:
                    if ev is None or len(chunks) >= 10 or per_doc.get(ev["doc_id"], 0) >= 2:
                        continue
                    per_doc[ev["doc_id"]] = per_doc.get(ev["doc_id"], 0) + 1
                    chunks.append(ev)
            # 기준 문서는 본문 대신 규정 조각 검색(권한 범위 안)에서 찾은 문서로도 채운다
            for ev in reg_ev:
                if ev["doc_id"] is not None and ev["doc_id"] not in seen:
                    found.append({"id": ev["doc_id"], "filename": ev["title"], "doc_type": "regulation", "status": "reviewed",
                                  "snippet": ev["snippet"][:120]})
                    seen.add(ev["doc_id"])
            # 같은 문서의 판본은 한 줄 — 최신 판이 대표, 판본 수를 붙인다
            groups: dict[tuple, dict] = {}
            for d in found:
                key = (d.get("doc_type") or "", library.version_key(d.get("filename") or "") or f"#{d['id']}")
                g = groups.get(key)
                if g is None:
                    groups[key] = dict(d, n_versions=1)
                else:
                    g["n_versions"] += 1
                    if not g.get("snippet") and d.get("snippet"):
                        g["snippet"] = d["snippet"]
            docs_more = len(groups) > DOCS or len(found) >= 200
            docs = list(groups.values())[:DOCS]
            # 줄마다 서류 갈래·사업 이름 — 거의 다 국고사업이라 문서 계열 표시는 가려 주는 것이 없다(라이브러리 목록과 같은 표시)
            if docs:
                from zzaimy.app.doc_routing import KINDS as _kinds

                with db._conn() as conn:
                    extra = {r["id"]: dict(r) for r in conn.execute(
                        "SELECT d.id, d.kind, p.name AS project_name FROM documents d LEFT JOIN projects p ON p.id = d.project_id"
                        f" WHERE d.id IN ({','.join('?' * len(docs))})", [d["id"] for d in docs]).fetchall()}
                for d in docs:
                    e = extra.get(d["id"]) or {}
                    d["kind_label"] = _kinds.get(e.get("kind") or d.get("kind") or "", "")
                    d["project_name"] = e.get("project_name") or ""
            projects = _ps.search(db, owner, term)["projects"][:5]
            rows = chat_history.sessions(owner, term, False, 0, 10,
                                         chat_topics.match_clause(term), 'all')
            names = chat_topics.topics([r["id"] for r in rows])
            with db._conn() as conn:
                for r in rows:
                    hit = conn.execute(
                        "SELECT content FROM chat_messages WHERE session_id = ?"
                        " AND instr(lower(content), lower(?)) > 0 ORDER BY id LIMIT 1",
                        (r["id"], term)).fetchone()
                    chats.append(dict(r, topic=names.get(r["id"]), snippet=snippet(hit["content"]) if hit else ""))
        return templates.TemplateResponse(request, "search.html", ctx(request, {
            "q": term, "docs": docs, "docs_more": docs_more, "chats": chats, "chunks": chunks, "projects": projects,
        }))

    @app.get("/regulations", response_class=HTMLResponse)
    def regulations_page(request: Request, q: str = ""):
        """규정 목록 — 규정마다 현행 판과 구판(regulation_registry). 열람 조건은 라이브러리와 같고(access_policy.doc_sql), 관리자가 올린 공통 규정만 싣는다."""
        from zzaimy.app import regulation_registry as _rr
        acc, acc_args = _doc_access_sql(request)
        sw, sw_args = _rr.shared_where(db)              # 관리자가 올린 공통 규정만 — 답변이 현행 판을 고르는 장부와 같게
        regs = _rr.registry(db, acc + sw, acc_args + sw_args)
        n_old = sum(len(g["versions"]) - 1 for g in regs)
        undated = sum(1 for g in regs if not g["current"]["latest"])
        return templates.TemplateResponse(request, "regulations.html", ctx(request, {
            "regs": regs, "q": (q or "").strip()[:100], "n_old": n_old, "undated": undated,
        }))

    @app.get("/api/quick-search")
    def quick_search(request: Request, q: str = ""):
        """빠른 찾기 창(Ctrl+K) — 이름·제목만 바로(본문 색인·모델은 쓰지 않는다). 권한은 /search 와 같은 조건.
        대화·프로젝트·문서(라이브러리)·한글 문서(쓸 수 있는 부서 폴더) 각 몇 개, 본문까지는 「모든 결과 보기」(/search)."""
        from zzaimy.app import project_search as _ps
        term = (q or "").strip()[:100]
        out: dict = {"q": term, "recent": not term, "chats": [], "projects": [], "docs": [], "hwp": []}
        owner = getattr(request.state, "user", "zzaimy")
        role = request.state.role
        # 찾을 말이 없으면 최근 것(최근 대화·내 프로젝트·최근 문서·최근 고친 한글 문서) — 창을 열자마자 바로 고를 수 있게
        rows = (chat_history.sessions(owner, term, False, 0, 6, chat_topics.match_clause(term), 'all') if term
                else chat_history.sessions(owner, '', False, 0, 6))
        out["chats"] = [{"id": r["id"], "title": r.get("title") or "제목 없는 대화", "at": str(r.get("updated_at") or r.get("created_at") or "")[:10],
                         "project": r.get("project_name") or ""} for r in rows]
        if not _ap.can_browse(role):                         # 학생은 대화만
            return out
        out["projects"] = [{"id": p["id"], "name": p["name"], "at": str(p.get("last_activity") or "")[:10]}
                           for p in _ps.search(db, owner, term)["projects"][:5]]
        acc, acc_args = _doc_access_sql(request)
        pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        with db._conn() as conn:
            out["docs"] = [{"id": r["id"], "name": _doc_title(dict(r)), "at": str(r["created_at"] or "")[:10]} for r in conn.execute(   # 라이브러리와 같은 제목(파일 이름 아님)
                f"SELECT d.id, d.filename, d.created_at FROM documents d WHERE d.filename LIKE ? ESCAPE '\\'{acc}"
                " ORDER BY d.id DESC LIMIT 6", [pattern, *acc_args]).fetchall()]
        try:
            from zzaimy.app import webhwp
            from zzaimy.app.webhwp_routes import _base, _depts, hidden_here
            depts, base, words = set(_depts(request)), _base(request), term.lower().split()
            hid = hidden_here(request, "")                 # 나만 보기·공유 밖 프로젝트의 작업 문서는 이름도 띄우지 않는다(문서함·찾기와 같게)
            files = db.list_files(kind="webhwp", limit=8000)
            if not term:                                   # 최근 고친 것부터
                files = sorted(files, key=lambda r: str(webhwp.meta(db, r["id"]).get("saved") or r.get("created_at") or ""), reverse=True)
            for r in files:
                name = str(r["name"] or "")
                if not all(w in name.lower() for w in words):
                    continue
                d = webhwp.dept_of_path(base, r["path"])
                if d in depts and int(r["id"]) not in hid and not any(x in webhwp.HIDDEN for x in Path(r["path"]).parts) and Path(r["path"]).exists():
                    out["hwp"].append({"id": r["id"], "name": name, "where": " › ".join([d, *[x for x in webhwp.folder_of(base, r["path"]).split("/") if x]])})
                if len(out["hwp"]) >= 6:
                    break
        except Exception:
            pass
        return out

    CRITERIA_LIST = "/?type=all&use=criteria"     # 기준 문서 목록 — 라이브러리 한 목록의 「기준」 칩(ADR-0062)

    @app.post("/criteria/upload")
    def criteria_upload(
        background: BackgroundTasks,
        file: list[UploadFile] = File(...),
        sector: str = Form("common"),
        link_project_id: int | None = Form(None),
    ):
        if sector not in SECTOR_LABELS:
            raise HTTPException(400, f"알 수 없는 업무 영역입니다: {sector}")
        # 일괄 등록 — 형식 검사를 전부 통과해야 하나라도 저장한다
        for f in file:
            suffix = Path(f.filename or "이름없음").suffix.lower()
            if suffix not in ALLOWED_EXTENSIONS:
                raise HTTPException(400, f"허용되지 않는 파일 형식입니다: {suffix}")
        new_ids: list[int] = []
        for f in file:
            name = f.filename or "이름없음"
            stored = inbox_dir / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
            with stored.open("wb") as out:
                shutil.copyfileobj(f.file, out)
            doc_id = db.add_document(
                filename=name, stored_path=str(stored),
                doc_type="regulation", sector=sector,
            )
            stored = storage.adopt_original(db, doc_id, stored)
            new_ids.append(doc_id)
            # 기준 문서로 올린 것이므로 갈래는 담당자가 정한 것으로 본다
            background.add_task(_process_then_identify, db, doc_id, stored, True)
        # 프로젝트에서 올린 경우 — 등록과 동시에 그 프로젝트에 연결한다
        if link_project_id and db.get_project(link_project_id):
            db.add_project_criteria(link_project_id, new_ids)
            return RedirectResponse(f"/project/{link_project_id}", status_code=303)
        return RedirectResponse(CRITERIA_LIST, status_code=303)

    from zzaimy.app.project_documents import CRITERIA_KINDS as _CRITERIA_KINDS
    _BASE_PLAN = re.compile(r"기본\s*계획|추진\s*계획|시행\s*계획|운영\s*계획")

    def _bundle_role(filename: str) -> str:
        """묶음 속 파일이 기준(공고·기본계획·지침)인지 접수(계획서·양식)인지 — 이름의 서류 갈래로 정한다."""
        from zzaimy.app.doc_routing import guess_kind

        kind, _why = guess_kind(filename, "")
        if not (kind in _CRITERIA_KINDS or (kind == "plan" and _BASE_PLAN.search(filename or ""))):
            return "intake"
        # 기준 낱말이 제목의 머리 낱말(맨 뒤)일 때만 기준 — 「메모 … 학생 모집·충원 및 학습지속 지원체계」 처럼 낱말이
        # 제목 가운데 끼어 있으면 그 서류가 아니다(우리말 제목은 뒤가 서류 이름). 뒤에 붙은 괄호·판·날짜·번호는 떼고 본다.
        title = re.sub(r"\.[A-Za-z0-9]{2,5}$", "", (filename or "")[-200:])     # 머리 낱말은 뒤에 있다 — 긴 이름은 뒤 200자만
        prev = None
        for _ in range(8):                                                     # 꼬리 떼기는 여덟 번까지
            if prev == title:
                break
            prev = title
            title = re.sub(r"(?:\s*[(\[（][^()\[\]（）]*[)\]）]|[\s_\-]*(?:v(?:er)?\.?\s*[\d.]+|ver\d+|\d{4}[\d.\-]*|최종|수정|안|\d+))\s*$", "", title, flags=re.I).strip()
        from zzaimy.app.doc_routing import _KIND_CUES
        cues = "|".join(_KIND_CUES[k] for k in ("announcement", "basic_plan", "guideline", "criteria", "regulation") if k in _KIND_CUES)
        head = re.search(rf"(?:{cues}|계획)\S{{0,3}}$", title)
        return "criteria" if head else "intake"

    def _intake_bundle(request: Request, background: BackgroundTasks, project: dict, files) -> dict:
        """여러 파일을 한 프로젝트에 들인다 — 공고·기본계획·지침은 기준 문서로 등록해 프로젝트에 잇고, 계획서·양식은 접수 문서로."""
        from zzaimy.app.access_policy import classify

        owner = getattr(request.state, "user", "zzaimy")
        made = {"criteria": [], "intake": [], "skipped": []}
        jobs: list[tuple[int, Path]] = []
        for f in files:
            name = f.filename or "이름없음"
            suffix = Path(name).suffix.lower()
            if suffix not in ALLOWED_EXTENSIONS:
                made["skipped"].append(name)
                continue
            stored = inbox_dir / f"{uuid.uuid4().hex}{suffix}"
            with stored.open("wb") as out:
                shutil.copyfileobj(f.file, out)
            role_ = _bundle_role(name)
            if role_ == "criteria":
                doc_id = db.add_document(filename=name, stored_path=str(stored), doc_type="regulation",
                                         sector=project["sector"], project_id=int(project["id"]), owner=owner)
                stored = storage.adopt_original(db, doc_id, stored)
                db.add_project_criteria(int(project["id"]), [doc_id])
                jobs.append((doc_id, stored))
                made["criteria"].append(doc_id)
            else:
                d_dept, d_level = classify(project["sector"], owner=owner, uploader_dept=getattr(request.state, "dept", ""),
                                           project_dept=project.get("dept"))
                doc_id = db.add_document(filename=name, stored_path=str(stored), doc_type=project["sector"],
                                         project_id=int(project["id"]), owner=owner, dept=d_dept, access_level=d_level)
                stored = storage.adopt_original(db, doc_id, stored)
                jobs.append((doc_id, stored))
                made["intake"].append(doc_id)
        if jobs:
            # 묶음 문서 처리 — 동시 수는 ZZAIMY_BUNDLE_WORKERS(기본 1). 측정 결과 3건씩 돌리면 한 건씩보다 느렸다 —
            # 시간 대부분이 토르 27B 생성(문서당 ~3분)인데 젯슨은 동시 요청에도 전체 생성 속도가 거의 안 늘고, MinerU(VM CPU)는 서로 다툰다
            background.add_task(_process_bundle, jobs)
        return made

    from concurrent.futures import ThreadPoolExecutor as _TPE
    _TAIL_QUEUE = _TPE(max_workers=1, thread_name_prefix="intake-tail")

    def _process_bundle(jobs: list[tuple[int, Path]]) -> None:
        from concurrent.futures import ThreadPoolExecutor

        workers = max(1, int(os.environ.get("ZZAIMY_BUNDLE_WORKERS", "1") or 1))
        with ThreadPoolExecutor(max_workers=min(workers, len(jobs))) as ex:
            for fut in [ex.submit(_process_then_identify, db, did, path, True, True) for did, path in jobs]:
                try:
                    fut.result()
                except Exception:
                    logging.getLogger(__name__).exception("묶음 문서 처리 실패")
        for did, _path in jobs:                          # 판독이 다 끝난 뒤에 뒤 단계 — 판독과 겹치지 않게
            _TAIL_QUEUE.submit(_after_process, db, did, True)

    def _link_past_materials(project: dict) -> list[dict]:
        """같은 사업의 지난 자료(다른 연도의 공고·기본계획·지침) 를 프로젝트 기준으로 잇는다 — 이름 낱말(연도·번호 제외) 7할 이상 겹치는
        문서함의 기준 문서. 새 대화에 문서를 던지면 지난 자료가 자동으로 이어진다."""
        name = project.get("name") or ""
        toks = [t.lower() for t in re.split(r"[\s\-_()\[\]{}.,:;·+/]+", name)
                if len(t) >= 2 and not re.fullmatch(r"\d{2,4}(?:학년도|년도|년)?|(?:v|ver)?\d[\d.]*", t, re.I)]
        if not toks:
            return []
        linked = set(db.get_project_criteria_ids(int(project["id"])))
        picked: list[dict] = []
        for d in db.list_documents("regulation"):
            if d["id"] in linked or d.get("status") != "reviewed" or d.get("project_id") == project["id"]:
                continue
            title = storage.title_of(d.get("filename") or "").lower()
            norm = re.sub(r"[\s\-_()\[\]{}.,:;·+/]+", "", title)
            total = sum(len(t) for t in toks)
            hit = sum(len(t) for t in toks if t in norm)
            if total and hit / total >= 0.7:
                picked.append(d)
        if picked:
            db.add_project_criteria(int(project["id"]), [d["id"] for d in picked])
        return picked

    def _link_past_projects(request: Request, project: dict, limit: int = 3, min_score: float = 0.4) -> list[dict]:
        """새 프로젝트에 이름이 많이 겹치는 과거 사업 보관 묶음을 참조로 붙인다(담당자가 만들면 관련 과거 사업이 붙는다).
        참조는 보관 해제·소유권 변경·문서 이동이 아니다. 지침·기준 탭에서 풀 수 있다. 열람 범위의 문서가 있는 묶음만."""
        from zzaimy.app import project_refs
        try:
            scope = _ref_scope(request)
            got = [c for c in project_refs.candidates(db, project, "", scope, limit=limit * 3) if c["score"] >= min_score][:limit]
            for c in got:
                project_refs.link(db, int(project["id"]), int(c["id"]), f"새 프로젝트 이름과 겹침(자동) · {c['why']}",
                                  getattr(request.state, "user", "") or "")
            return got
        except Exception:
            logging.getLogger("zzaimy.app.web").exception("관련 보관 사업 자동 참조 실패")
            return []

    def _title_from_bundle(files) -> str:
        """묶음에서 프로젝트 이름 — 공고·기본계획 파일 이름에서 붙임 번호·서류 낱말을 뗀 것, 없으면 첫 파일 제목."""
        from zzaimy.app.doc_family import _ATTACH, _EXT, _KIND_WORDS

        names = [f.filename or "" for f in files if f.filename]
        cand = [n for n in names if _bundle_role(n) == "criteria"] or names
        if not cand:
            return "새 프로젝트"
        t = _EXT.sub("", _ATTACH.sub("", storage.title_of(cand[0])))
        t = re.sub(r"\s*[\[(（].*?[\])）]\s*$", "", t)
        t = _KIND_WORDS.sub("", t).strip(" ·-_,.")
        return re.sub(r"\s+", " ", t)[:60] or cand[0][:60]

    def _viewer(request: Request) -> dict:
        return _req_viewer(request)

    def _doc_groups(request: Request, project: dict | None, session_id: int | None = None) -> dict[str, list[dict]]:
        """프로젝트·대화 문서의 세 갈래(사용자 첨부 / 참고 / 규정·지침) — 대화 문서함·프로젝트 화면·지침·기준 탭이 같이 쓴다."""
        from zzaimy.app import project_documents

        return project_documents.collect(db, project, session_id, **_viewer(request))

    # 대화 문서 창의 「한글 기안기」 — 이 대화에서 만든 한글 완성본(부서 한글 문서함)을 기안기로 연다. 없으면 만들기를 건다
    _hwp_busy: dict[int, float] = {}

    def _chat_owned(request: Request, session_id: int) -> tuple[dict, str]:
        session_ = db.get_chat_session(session_id)
        owner = getattr(request.state, "user", "zzaimy")
        if session_ is None or session_.get("owner") not in (None, owner):
            raise HTTPException(404)
        return session_, owner

    def _chat_hwp_file(session_id: int) -> dict | None:
        from zzaimy.app import webhwp_agent as _wa_
        b_ = _wa_.bound(db, session_id)                    # 에이전트가 이 대화에 이은 한글 작업본이 먼저
        if b_ and _webhwp.get(db, b_) and Path(_webhwp.get(db, b_)["path"]).exists():
            return _webhwp.get(db, b_)
        best = None
        for r in db.list_files(kind="webhwp", limit=5000):
            if _webhwp.meta(db, r["id"]).get("source") == f"대화-{session_id}" and Path(r["path"]).exists():
                if best is None or r["id"] > best["id"]:
                    best = r
        return best

    @app.get("/api/chat/{session_id}/hwp")
    def chat_hwp_state(request: Request, session_id: int):
        _chat_owned(request, session_id)
        from zzaimy.app.webhwp_routes import EDIT_PAGE
        f = _chat_hwp_file(session_id)
        busy = time.time() - _hwp_busy.get(session_id, 0) < 300
        files = []
        ids_ = _wa_files.files_of(db, session_id)
        if f and f["id"] not in ids_:                          # 한글 완성본(작업본을 원본 서식에 채운 것)도 목록에
            ids_.insert(0, f["id"])
        for i in ids_:
            r_ = _webhwp.get(db, i)
            m_ = _webhwp.meta(db, i)
            files.append({"id": i, "name": r_["name"], "url": f"{EDIT_PAGE}?id={i}", "current": bool(f and f["id"] == i),
                          "where": " / ".join(x_ for x_ in (m_.get("dept", ""), _webhwp.folder_of(Path(db_path).parent, r_["path"])) if x_), "saved": m_.get("saved", ""),
                          "saved_by": m_.get("saved_by", "")})
        return {"editor": _webhwp.editor_of(db, getattr(request.state, "user", "")), "ok": _webhwp.status()["ok"], "busy": busy,
                "file": ({"id": f["id"], "name": f["name"], "url": f"{EDIT_PAGE}?id={f['id']}"} if f else None), "files": files}

    @app.post("/api/chat/{session_id}/hwp/bind")
    async def chat_hwp_bind(request: Request, session_id: int):
        """문서 패널에서 고른 한글 파일을 이 대화의 작업 문서로 — 부서 폴더 파일(id) 또는 드라이브 파일(drive_id, 부서 폴더로 받아서)."""
        _, owner = _chat_owned(request, session_id)
        if request.state.role not in ("dev", *_ap.STAFF_ROLES):
            raise HTTPException(403)
        from zzaimy.app import webhwp_routes as _wr
        from zzaimy.app.webhwp_routes import EDIT_PAGE
        body = await request.json()
        fid = None
        if body.get("id"):
            f = _webhwp.get(db, int(body["id"]))
            if not _webhwp.may_open(Path(db_path).parent, f, _wr._depts(request)) or not _wr._access(request, f):
                raise HTTPException(404, "문서를 찾을 수 없습니다")
            fid = int(f["id"])
            # 대화에 이으면 에이전트가 그 파일에 쓴다 — 「읽기만」 으로 받은 작업 문서는 잇지 않는다(잠긴 양식은 아래에서 사본으로)
            if not _webhwp.read_only(db, fid) and _wr._access(request, f) != "edit":
                raise HTTPException(403, "읽기만 공유된 문서는 대화에 이을 수 없습니다. 「복사해 쓰기」로 사본을 만들어 이어 주세요")
            if _webhwp.read_only(db, fid):                       # 잠긴 양식은 내 부서 폴더에 복사해 잇는다
                p_ = Path(f["path"])
                fid = _webhwp.add(db, Path(db_path).parent, getattr(request.state, "dept", "") or _webhwp.COMMON,
                                  p_.name.replace(" 공통 양식", ""), p_.read_bytes(), owner=owner, source=f"양식복사:{f['id']}", folder="작업")
        elif body.get("drive_id"):
            import re as _re2
            from zzaimy.app import webhwp_drive
            if not _re2.fullmatch(r"[A-Za-z0-9_-]{10,128}", str(body["drive_id"])):
                raise HTTPException(400, "드라이브 파일 id 가 올바르지 않습니다")
            email = _wr._google(request)
            dept_ = getattr(request.state, "dept", "") or _webhwp.COMMON
            try:
                fid = webhwp_drive.import_file(db, Path(db_path).parent, email, str(body["drive_id"]), dept=dept_, folder="작업", owner=owner)
            except (RuntimeError, ValueError) as e:
                raise HTTPException(502, str(e))
        else:
            raise HTTPException(400, "id 또는 drive_id 가 필요합니다")
        _wa_files.attach(db, session_id, fid)
        f = _webhwp.get(db, fid)
        return {"file": {"id": fid, "name": f["name"], "url": f"{EDIT_PAGE}?id={fid}"}}

    @app.post("/api/chat/{session_id}/hwp/current")
    async def chat_hwp_current(request: Request, session_id: int):
        """작업 문서 목록에서 고른 한글 파일을 지금 작업본으로(에이전트도 이 파일에 쓴다)."""
        _chat_owned(request, session_id)
        from zzaimy.app.webhwp_routes import EDIT_PAGE
        body = await request.json()
        fid = int(body.get("id") or 0)
        if fid not in _wa_files.files_of(db, session_id):
            raise HTTPException(404, "이 대화의 작업 문서가 아닙니다")
        _wa_files.attach(db, session_id, fid)
        f = _webhwp.get(db, fid)
        return {"file": {"id": fid, "name": f["name"], "url": f"{EDIT_PAGE}?id={fid}"}}

    @app.delete("/api/chat/{session_id}/hwp/files/{fid}")
    def chat_hwp_detach(request: Request, session_id: int, fid: int):
        """작업 문서 목록에서 빼기 — 파일은 부서 폴더에 그대로 남는다."""
        _chat_owned(request, session_id)
        _wa_files.detach(db, session_id, fid)
        return {"ok": True}

    @app.post("/api/chat/{session_id}/hwp/export")
    def chat_hwp_export(request: Request, session_id: int):
        """작업본을 원본 서식(hwpx)에 채워 부서 한글 문서함에 두기 — 끝나면 대화에 결과가 남고 위 상태에 파일이 선다."""
        _, owner = _chat_owned(request, session_id)
        if request.state.role not in ("dev", *_ap.STAFF_ROLES):
            raise HTTPException(403)
        if time.time() - _hwp_busy.get(session_id, 0) < 300:
            return {"started": False, "busy": True}
        _webhwp.set_editor(db, owner, "webhwp")
        _hwp_busy[session_id] = time.time()

        def _run():
            try:
                _export_hwp(session_id, owner, Path(db_path).parent, remove_boxes=False, request="한글 기안기로 열기")
            except Exception:
                logging.getLogger("zzaimy.app.gdocs").exception("기안기용 한글 완성본 만들기 실패 (대화 %s)", session_id)
            finally:
                _hwp_busy.pop(session_id, None)

        import threading as _th
        _th.Thread(target=_run, daemon=True, name=f"hwp-export-{session_id}").start()
        return {"started": True}

    @app.get("/api/chat/{session_id}/documents")
    def chat_project_documents(request: Request, session_id: int):
        """대화 문서함의 플랫폼 문서 — 세 갈래(project_documents). 프로젝트 대화면 프로젝트 화면과 같은 목록이다.
        답이 끝날 때마다 화면이 다시 부르므로 에이전트가 불러온 문서도 참고 문서에 바로 선다."""
        from zzaimy.app import project_documents
        from zzaimy.app.doc_routing import KINDS

        session_ = db.get_chat_session(session_id)
        owner = getattr(request.state, "user", "zzaimy")
        if session_ is None or session_.get("owner") not in (None, owner):
            raise HTTPException(404)
        pid = int(session_["project_id"]) if session_.get("project_id") else None
        project = db.get_project(pid) if pid else None
        groups = _doc_groups(request, project, session_id)

        def _row(d: dict) -> dict:
            raw = db.get_setting(f"doc_google:{d['id']}", "") or ""
            return {"id": d["id"], "name": storage.title_of(d.get("filename") or ""), "group": d["group_label"],
                    "group_key": d["group"], "via": d["via"],
                    "original_format": storage.original_ext(d).lstrip("."),
                    "kind": KINDS.get(d.get("kind") or "", ""), "status": STATUS_LABELS.get(d.get("status"), d.get("status")), "state": d.get("status"),
                    "url": f"/doc/{d['id']}/view", "page": f"/doc/{d['id']}",
                    "google": (_aj.loads(raw).get("url") if raw else None)}

        rows = {key: [_row(d) for d in groups[key]] for key, _ in project_documents.GROUPS}
        return {"project": (project or {}).get("name"), "project_id": pid,
                "groups": [{"key": key, "label": label, "documents": rows[key]} for key, label in project_documents.GROUPS],
                "documents": [r for key, _ in project_documents.GROUPS for r in rows[key]]}

    @app.get("/api/doc/{doc_id}/google")
    def doc_google(request: Request, doc_id: int):
        """문서의 구글 열람본 — 없으면 지금 만든다. 문서함 패널이 iframe 으로 열 주소(embed_url)까지 준다."""
        from zzaimy.ingest import gdrive_files

        doc = db.get_document(doc_id)
        if doc is None or not _visible(doc, **_doc_scope(request)):
            raise HTTPException(404)                        # 열람 범위 밖 문서는 드라이브로 올리지 않는다
        owner = getattr(request.state, "user", "zzaimy")
        acct_ = accounts.get(owner, {}) if password is not None else {}
        email = gdrive_files.doc_account_for(db, owner, acct_.get("dept") or None)
        if not email or not gdrive_files.has_file_scope(email):
            raise HTTPException(400, gdrive_files.NEED_ACCOUNT)
        project = db.get_project(int(doc["project_id"])) if doc.get("project_id") else None
        try:
            folder = gdrive_files.project_folder_for(db, email, project, acct_.get("dept") or None, sub="첨부")
            made = gdrive_files.google_copy(db, doc, email, folder)
        except Exception as e:
            raise HTTPException(400, f"구글 열람본을 만들지 못했습니다: {e}")
        return {"id": made["id"], "name": made.get("name") or doc["filename"], "mime": made["mime"], "url": made["url"],
                "embed_url": gdrive_files.embed_url(made["id"], made["mime"]), "account": email}

    @app.post("/api/chat/{session_id}/work-on/{doc_id}")
    def chat_work_on(request: Request, session_id: int, doc_id: int):
        """문서함에서 고른 프로젝트 문서로 작업 — 독스 변환본(한글이면 변환)의 복제본을 만들어 이 대화에 잇는다."""
        session_ = db.get_chat_session(session_id)
        owner = getattr(request.state, "user", "zzaimy")
        if session_ is None or session_.get("owner") not in (None, owner):
            raise HTTPException(404)
        doc = db.get_document(doc_id)
        if doc is None or not _viewer_sees(session_id, doc):
            raise HTTPException(404)                        # 열람 범위 밖 문서는 없는 것과 같다(문서 화면과 같은 규칙)
        project = db.get_project(int(session_["project_id"])) if session_.get("project_id") else None
        made, why = _link_existing_document(session_id, doc, owner, project)
        if not made:
            raise HTTPException(400, why or "이 문서로 작업하지 못했습니다")
        raw = db.get_setting(f"chat_google_doc:{session_id}", "") or "{}"
        return {"ok": True, "linked": _aj.loads(raw)}

    @app.get("/login", response_class=HTMLResponse)
    def login_page(request: Request, err: int = 0):
        if password is None:
            return RedirectResponse("/", status_code=303)
        return templates.TemplateResponse(
            request, "login.html", {"err": err, "request": request}
        )

    @app.post("/login")
    def login_submit(username: str = Form(""), pw: str = Form("")):
        if password is None:
            return RedirectResponse("/", status_code=303)
        uname = username.strip()
        if not _verify_pw(uname, pw):
            return RedirectResponse("/login?err=1", status_code=303)
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(
            "zz_session", _make_session(uname), httponly=True, samesite="lax",
            max_age=7 * 24 * 3600,
        )
        return resp

    @app.post("/logout")
    def logout():
        resp = RedirectResponse("/login" if password is not None else "/", status_code=303)
        resp.delete_cookie("zz_session")
        return resp

    # --- 개발 현황 (개발자 뷰 — 플랫폼 기능이 아니라 캡스톤 개발 과정용) ---

    _DOCS_DIR = Path(__file__).resolve().parents[3] / "docs"

    def _md_view(text: str) -> "Markup":
        """문서 뷰어용 마크다운 렌더 — 제목·표·목록·굵게만 지원."""
        from markupsafe import Markup as _M
        from markupsafe import escape as _esc

        import re as _mre
        _SHORT_CELL = 16                                   # 이만큼 짧은 표 칸은 한 줄(학번·이름·학과)

        def rich(t: str) -> str:
            from zzaimy.app.plain_math import plain_math as _pm
            t = _pm(t) if "$" in t else t                  # LaTeX 수식은 보통 글로(12-30)
            # 줄 안 코드(`range(1, 101)`)는 먼저 떼어 그대로 두고 나머지만 꾸민다 — 백틱이 글자 그대로 보였다(11-28)
            parts = _mre.split(r"(`[^`\n]+`)", t)
            if len(parts) > 1:
                return "".join(f'<code>{_esc(x[1:-1])}</code>' if x.startswith("`") and x.endswith("`") and len(x) > 1
                               else rich0(x) for x in parts)
            return rich0(t)

        def rich0(t: str) -> str:
            # 이스케이프한 뒤 굵게(**)와 줄바꿈(<br>)만 되살린다 — 생성 문서의 다른 태그는 글자 그대로
            s2 = _mre.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", str(_esc(t)))
            # 기울임 「*AI물류:*」 — 별표가 그대로 보이지 않게. 곱셈·각주 별표(「* 표시」)는 양끝이 붙은 것만
            # 경로·와일드카드의 별표(「/org/*」·「prune-*-…」)는 기울임이 아니다 — 앞이 / · - 인 별표는 열지도 닫지도 않는다(10-27 변경 이력)
            s2 = _mre.sub(r"(?<![\w*/\-.])\*(?=\S)([^*\n]+?)(?<=[^\s/\-])\*(?![\w*])", r"<i>\1</i>", s2)
            return s2.replace("&lt;br&gt;", "<br>").replace("&lt;br/&gt;", "<br>").replace("&lt;br /&gt;", "<br>")

        # 목록 줄 — 「- 」「* 」「• 」(모델이 「* 」로 쓴 목록도 목록으로). 「**굵게**」로 시작하는 줄은 목록이 아니다
        _item = _mre.compile(r"^\s*(?:[-•]|\*(?!\*))\s+")
        _num = _mre.compile(r"^\s*(?:\d{1,2}|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+)[.)]\s+")

        out: list[str] = []
        lines = text.splitlines()
        i = 0
        while i < len(lines):
            ln = lines[i]
            if ln.lstrip().startswith("```"):
                # 코드·도표 블록 — 펜스는 감추고 안쪽은 원문 그대로(들여쓰기 그대로·고정폭 글꼴), 머리에 언어 이름과 복사 단추(11-28)
                lang = ln.strip()[3:].strip().split(" ")[0][:20]
                i += 1
                body = []
                while i < len(lines) and not lines[i].lstrip().startswith("```"):
                    body.append(lines[i])
                    i += 1
                i += 1  # 닫는 펜스 소비
                out.append(
                    '<div class="md-codeblock"><div class="md-codehead"><span>' + str(_esc(lang or "코드")) + "</span>"
                    '<button type="button" class="md-copy" data-code-copy>복사</button></div>'
                    '<pre><code>' + str(_esc("\n".join(body))) + "</code></pre></div>"
                )
                continue
            if ln.startswith("|") and ln.rstrip().endswith("|"):
                rows = []
                while i < len(lines) and lines[i].strip().startswith("|"):
                    r = lines[i].strip()
                    i += 1
                    if set(r) <= set("|-: "):
                        continue
                    rows.append([c.strip() for c in r.strip("|").split("|")])
                if rows:
                    # 짧은 값(학번·이름·학과 — 16자 이하) 칸은 줄을 바꾸지 않는다(nw). 긴 칸만 낱말 단위로 접고, 넘치면 가로 스크롤(12-07)
                    def _nw(c):
                        return ' class="nw"' if len(_mre.sub(r"[*`_]", "", c)) <= _SHORT_CELL else ""
                    t = ['<div class="table-scroll"><table class="extract"><tr>']
                    t += [f"<th{_nw(c)}>{rich(c)}</th>" for c in rows[0]]
                    t.append("</tr>")
                    for row_cells in rows[1:]:
                        t.append("<tr>" + "".join(
                            f"<td{_nw(c)}>{rich(c)}</td>" for c in row_cells) + "</tr>")
                    t.append("</table></div>")
                    out.append("".join(t))
                continue
            if _mre.match(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$", ln):
                out.append("<hr>")
                i += 1
                continue
            m_h = _mre.match(r"^(#{4,6})\s+(.*)$", ln)
            if m_h:                                         # 「#### Ⅰ.」 — 4단계 이하 제목도 제목으로 그린다
                out.append(f'<h5 style="margin:14px 0 6px; font-size:14px;">{rich(m_h.group(2))}</h5>')
                i += 1
                continue
            if ln.startswith("# "):
                out.append(f'<h3 style="margin:18px 0 8px;">{rich(ln[2:])}</h3>')
            elif ln.startswith("## "):
                out.append(f'<h4 class="extract-h">{rich(ln[3:])}</h4>')
            elif ln.startswith("### "):
                out.append(
                    f'<h5 style="margin:12px 0 4px; font-size:13.5px;">'
                    f"{rich(ln[4:])}</h5>")
            elif _item.match(ln):
                items = []
                while i < len(lines) and _item.match(lines[i]):
                    cur_ln = lines[i]
                    depth = (len(cur_ln) - len(cur_ln.lstrip())) // 2
                    body = [_item.sub("", cur_ln, count=1)]
                    i += 1
                    # 들여쓴 이어짐 줄은 같은 항목에 붙인다
                    while (
                        i < len(lines) and lines[i].strip()
                        and not _item.match(lines[i])
                        and not _num.match(lines[i])          # 「2.  사업 목표」는 새 번호 항목이라 앞 항목에 붙이지 않는다
                        and not lines[i].startswith(("#", "|"))
                    ):
                        body.append(lines[i].strip())
                        i += 1
                    pad = 20 + depth * 16
                    items.append(
                        f'<li style="margin-left:{pad - 20}px;">'
                        f'{rich(" ".join(body))}</li>')
                out.append(
                    '<ul style="margin:4px 0 10px; padding-left:20px;'
                    ' font-size:13.5px; line-height:1.7;">'
                    + "".join(items) + "</ul>")
                continue
            elif ln.strip() and len(ln.strip()) <= 40 and ln.rstrip().endswith(":") and i + 1 < len(lines) \
                    and (_item.match(lines[i + 1]) or _num.match(lines[i + 1])):
                # 목록 머리 줄(「완료한 작업:」) — 본문과 구별되게 조금 굵게, 위를 띄워 묶음이 보이게(12-15)
                out.append(f'<p class="md-label">{rich(ln.strip())}</p>')
            elif ln.strip():
                out.append(
                    f'<p style="margin:4px 0; font-size:13.5px;'
                    f' line-height:1.75;">{rich(ln)}</p>')
            i += 1
        return _M("\n".join(out))

    templates.env.filters["md_view"] = _md_view

    def _for_people(text: str) -> str:
        """화면에 보이는 개발 메모에서 내부 표기를 걷어 낸다 — 코드 경로·파일 이름·스크립트 번호·환경 변수(괄호 묶음째)와
        `코드` 표기. 문장 뜻은 남는다(메모 원문은 문서 화면에 그대로 있다)."""
        import re as _re
        t = str(text or "")
        internal = r"(?:[\w.-]+/[\w./-]+|\b[\w-]+\.(?:py|json|jsonl|md|html|sh|npz)\b|\b[A-Z][A-Z0-9]*_[A-Z0-9_]+\b|\bscripts?/?\d{2,3}\b|\b\d{3}(?=[ ·,)]|$)|[a-z]+_[a-z_]+)"
        t = _re.sub(r"\s*\((?=[^()]*" + internal + r")[^()]*\)", "", t)       # 내부 표기를 담은 괄호 묶음
        t = _re.sub(r"`[^`]*`", "", t)                                       # 남은 코드 표기
        t = _re.sub(r"[ \t]{2,}", " ", t)
        t = _re.sub(r" ([,.·])", r"\1", t)
        return t

    templates.env.filters["for_people"] = _for_people

    def _cite_links(html, sources) -> "Markup":
        """답변에 나온 문서 이름을 근거 문서 링크로 — 근거 목록에 있는 이름만."""
        from markupsafe import Markup as _M

        from zzaimy.app.citations import linkify

        return _M(linkify(str(html), sources or []))

    templates.env.filters["cite_links"] = _cite_links

    _ATTACH_LINE = re.compile(r"^\[첨부(?:#(\d+))?\] ([^\n]+)\n?")
    # 말풍선 첨부 카드의 갈래 — 확장자 → (갈래 표시, 아이콘, 색 이름). 아이콘은 화면 다른 곳(aura-finder)과 같은 solar 세트
    _ATTACH_KINDS = (
        (("pdf",), "PDF", "solar:file-text-linear", "pdf"),
        (("hwp", "hwpx"), "한글", "solar:document-text-linear", "hwp"),
        (("xls", "xlsx", "csv"), "엑셀", "solar:chart-square-linear", "xls"),
        (("doc", "docx"), "워드", "solar:document-linear", "doc"),
        (("ppt", "pptx"), "발표", "solar:presentation-graph-linear", "ppt"),
        (("png", "jpg", "jpeg", "gif", "webp", "bmp"), "그림", "solar:gallery-linear", "img"),
    )

    _ATTACH_EXT = re.compile(r"\.([0-9A-Za-z]{1,5})$")

    def _attach_kind(name: str):
        m_ = _ATTACH_EXT.search(name or "")
        ext = m_.group(1).lower() if m_ else ""
        for exts, label, icon, tone in _ATTACH_KINDS:
            if ext in exts:
                return ext, label, icon, tone
        return ext, (ext.upper() or "파일"), "solar:file-linear", "etc"

    def _size_label(n: int) -> str:
        if n <= 0:
            return ""
        for unit in ("B", "KB", "MB", "GB"):
            if n < 1024 or unit == "GB":
                return f"{n:.0f}{unit}" if unit in ("B", "KB") else f"{n:.1f}{unit}"
            n /= 1024
        return ""

    def _attach_file(did) -> tuple[str, int]:
        """첨부 문서의 원래 파일 이름(갈래 판별용)과 원본 크기(바이트). 모르면 ("", 0) — 원격 저장·지워진 파일."""
        doc = db.get_document(int(did)) or {}
        path = str(doc.get("stored_path") or "")
        try:
            size = Path(path).stat().st_size if path and "://" not in path else 0
        except OSError:
            size = 0
        return str(doc.get("filename") or ""), size

    def _attach_view(text: str, allowed=None, meta_ok=None):
        """사용자 말풍선 — 앞쪽 첨부 줄은 파일 카드(갈래 아이콘·이름·「PDF · 2.3MB」)로, 나머지는 그대로(이스케이프).
        여러 개면 같은 크기 카드를 가로로 감싼다. 사진은 아이콘 대신 작은 미리보기. 누르면 원문 보기(/doc/id).
        allowed(문서 id 모음)를 주면 그 밖의 첨부는 이름을 가리고 열지 않는다(공유받은 사람의 읽기 화면).
        파란 「첨부 · 이름」 알약이 줄줄이 붙어 지저분했다(12-07)."""
        from markupsafe import Markup

        rest = text or ""
        cards: list = []
        while True:
            m = _ATTACH_LINE.match(rest)
            if not m:
                break
            did, name = m.group(1), m.group(2).strip()
            rest = rest[m.end():]
            if did and allowed is not None and int(did) not in allowed:
                cards.append(Markup('<span class="chat-attach is-hidden"><span class="chat-attach-icon tone-etc">'
                                    '<iconify-icon icon="solar:lock-keyhole-linear"></iconify-icon></span>'
                                    '<span class="chat-attach-text"><span class="chat-attach-name">볼 수 없는 자료</span>'
                                    '<span class="chat-attach-meta">권한 없음</span></span></span>'))
                continue
            # 이름에 확장자가 없는 표지(프로젝트 반입 묶음은 제목만 남긴다)는 문서의 원래 파일 이름으로 갈래를 본다
            # 원래 이름·크기는 이 대화에 실제로 첨부된 문서만 — 「[첨부#번호]」 를 손으로 써 넣어 남의 문서 이름·크기를 엿보지 않게(12-07 보안 검토)
            ok_meta = bool(did) and meta_ok is not None and int(did) in meta_ok and (allowed is None or int(did) in allowed)
            orig, size = _attach_file(did) if ok_meta else ("", 0)
            ext, label, icon, tone = _attach_kind(name if _ATTACH_EXT.search(name) else (orig or name))
            stem = name[: -len(ext) - 1] if ext and name.lower().endswith("." + ext) else name
            meta = " · ".join(x for x in (label, _size_label(size)) if x)
            if did and tone == "img":
                lead = Markup('<span class="chat-attach-icon is-thumb"><img src="/doc/%s/original" alt="" loading="lazy"></span>') % did
            else:
                lead = Markup('<span class="chat-attach-icon tone-%s"><iconify-icon icon="%s"></iconify-icon></span>') % (tone, icon)
            inner = lead + Markup('<span class="chat-attach-text"><span class="chat-attach-name">%s</span>'
                                  '<span class="chat-attach-meta">%s</span></span>') % (stem or name, meta)
            # 누르면 같은 화면 옆 창(문서 패널)에서 연다(chat-documents.js) — href 는 가운데 클릭·cmd+클릭의 새 탭 열기용(12-07)
            cards.append(Markup('<a class="chat-attach" href="/doc/%s" title="%s" data-attach-doc="%s" data-format="%s">')
                         % (did, name, did, ext) + inner + Markup("</a>") if did
                         else Markup('<span class="chat-attach" title="%s">') % name + inner + Markup("</span>"))
        body = _user_body(rest) if rest else Markup("")
        if not cards:
            return body
        row_cls = "chat-attach-row is-multi" if len(cards) > 1 else "chat-attach-row"   # 여럿이면 말풍선 폭에 맞춘 두 칸 격자(CSS)
        return Markup('<div class="%s">') % row_cls + Markup("").join(cards) + Markup("</div>") + body

    _MSG_FOLD_CHARS, _MSG_FOLD_LINES = 700, 12
    _fold_seq = {"n": 0}

    def _user_body(text: str):
        """사용자 말풍선 본문 — 마크다운 표 줄(「| … |」)은 표로, 나머지는 이스케이프한 글(줄바꿈 살림). 길면 앞부분만 보이고
        「펼치기」 로 연다(CSS 만, 세모 없이). 긴 자료를 붙여 넣은 요청이 「| ← | 〃 |」 기호 덩어리로 늘어져 보였다(11-16)."""
        from markupsafe import Markup, escape
        lines = (text or "").split("\n")
        parts, i = [], 0
        while i < len(lines):
            if lines[i].lstrip().startswith("|") and lines[i].rstrip().endswith("|"):
                j = i
                while j < len(lines) and lines[j].lstrip().startswith("|"):
                    j += 1
                rows = [[c.strip() for c in ln.strip().strip("|").split("|")] for ln in lines[i:j]]
                rows = [r for r in rows if not all(re.fullmatch(r":?-{2,}:?", c or "-") for c in r)]
                if len(rows) >= 2:
                    # 「←」 는 왼쪽 칸과 합친 칸 — 글자로 늘어놓지 않고 왼쪽 칸을 넓힌다. 「〃」 는 위 칸과 같다는 표시라 옅게(12-06 대화 읽기 화면)
                    def _row(r, k):
                        cells = []
                        for c in r:
                            if c in ("←", "<-") and cells:
                                cells[-1][1] += 1
                            else:
                                cells.append([c, 1])
                        tag = "th" if k == 0 else "td"
                        out_ = []
                        for c, span in cells:
                            attr = Markup(' colspan="%d"') % span if span > 1 else Markup("")
                            val = Markup('<span class="msg-ditto">%s</span>') % c if c in ("〃", "″", "\"") else escape(c)
                            out_.append(Markup("<%s%s>%s</%s>") % (Markup(tag), attr, val, Markup(tag)))
                        return Markup("<tr>") + Markup("").join(out_) + Markup("</tr>")
                    html = "".join(_row(r, k) for k, r in enumerate(rows))
                    parts.append(Markup('<div class="msg-table-wrap"><table class="msg-table">') + Markup(html) + Markup("</table></div>"))
                    i = j
                    continue
            if lines[i].strip() in ("<<<", ">>>"):         # 붙여 넣은 자료를 감싼 구분 줄은 보이지 않게
                i += 1
                continue
            parts.append(escape(lines[i]) + Markup("\n"))
            i += 1
        body = Markup("").join(parts)
        if len(text or "") <= _MSG_FOLD_CHARS and len(lines) <= _MSG_FOLD_LINES:
            return body
        _fold_seq["n"] += 1
        fid = f"msgfold{_fold_seq['n']}"
        return (Markup('<div class="msg-fold"><input type="checkbox" id="%s" class="msg-fold-tg"><div class="msg-fold-body">') % fid
                + body + Markup('</div><label for="%s" class="msg-fold-btn"></label></div>') % fid)

    from jinja2 import pass_context as _pass_ctx

    @_pass_ctx
    def _attach_view_ctx(jctx, text: str, allowed=None):
        """말풍선 첨부 카드 — 원래 이름·크기는 화면의 대화(session_id)에 첨부 파일로 걸린 문서만 읽는다."""
        sid_ = jctx.get("session_id")
        meta_ok = set()
        if sid_:
            try:
                meta_ok = {int(f["doc_id"]) for f in db.list_files(kind="attachment", session_id=int(sid_), limit=500) if f.get("doc_id")}
            except Exception:
                meta_ok = set()
        return _attach_view(text, allowed, meta_ok)

    templates.env.filters["attach_view"] = _attach_view_ctx
    app.state.attach_view = _attach_view                    # 시험·화면 밖 쓰임 — 원래 이름·크기는 meta_ok 로 준 문서만
    templates.env.filters["tidy_reply"] = _ko.tidy_reply          # 예외 이름 빼기·되풀이 문장 한 번만(저장 때도 같은 함수, db.add_chat)
    templates.env.filters["particles"] = _ko.attach_particles      # 「제목」 을 → 「제목」을 — 옛 답변도 화면에서 바로잡는다
    templates.env.filters["chat_title"] = _chat_title              # 대화 제목 — 전각→반각, 프로젝트 안에서는 접두어 생략

    @app.post("/account/password")
    def account_password(
        request: Request, current_pw: str = Form(""), new_pw: str = Form(...),
        confirm: str = Form(""), back: str = Form("/"),
    ):
        """내 비밀번호 변경 — 로그인한 본인 계정만. 현재 비밀번호를 맞혀야 바꿀 수 있다.
        화면은 「보기」 토글로 확인 칸 없이 보내고, 확인 칸(confirm)은 예전 폼·스크립트를 위해 왔을 때만 맞춰 본다.
        규칙(길이·현재와 다름)은 passwords.problem 한 곳."""
        from zzaimy.app import passwords as _pw_rules

        if password is None:
            raise HTTPException(400, "인증 없는 로컬 모드에서는 계정이 없습니다")
        uid = getattr(request.state, "user", "")
        dest = _local_back(back)
        # 「/settings#password」처럼 조각(#)이 붙은 자리면 결과 글(?ok=/err=)은 조각 앞에 — 뒤에 붙으면 배너가 안 보인다
        path, _, frag = dest.partition("#")
        sep = "&" if "?" in path else "?"

        def _go(kind: str, msg: str) -> RedirectResponse:
            return RedirectResponse(f"{path}{sep}{kind}={_q(msg)}" + (f"#{frag}" if frag else ""), status_code=303)

        bad = _pw_rules.problem(new_pw, current_pw)
        # 확인부터 쓰기까지 계정 잠금 안에서 — 그 사이 관리자 화면이 같은 계정을 고쳐도 서로 덮지 않는다
        with _org_lock.LOCK:
            if not _verify_pw(uid, current_pw):
                return _go("err", "현재 비밀번호가 맞지 않습니다")
            if bad:
                return _go("err", bad)
            if confirm and new_pw != confirm:
                return _go("err", "새 비밀번호 확인이 일치하지 않습니다")
            acct = accounts.get(uid)
            if acct is None:
                return _go("err", "계정을 찾을 수 없습니다")
            _set_pw(acct, new_pw)
            acct.pop("must_change", None)
            _save_accounts()
        return _go("ok", "비밀번호를 변경했습니다")

    def _project_by_name(owner: str, name: str) -> dict | None:
        from zzaimy.app.project_search import search as _ps

        want = (name or "").strip()
        if not want:
            return None
        hits = _ps(db, owner, want).get("projects", [])
        exact = [p for p in hits if p["name"].strip() == want]
        return (exact or hits or [None])[0]

    @app.post("/api/gimport/check")
    def gimport_check(request: Request):
        """화면을 열 때 내 드라이브 가져오기 폴더를 곧바로 한 번 확인한다(뒤에서). 주기(1분)를 기다리지 않게."""
        from zzaimy.app import gdrive_import as _gi
        if getattr(request.state, "role", "") == "student" or getattr(request.state, "view_as", None):
            return {"state": "none"}
        return {"state": _gi.check_now(db, processor, inbox_dir, getattr(request.state, "user", ""), **_gi._ctx)}

    @app.get("/api/gimport/recent")
    def gimport_recent(request: Request):
        """새로 가져와 아직 확인하지 않은 내 문서 — 화면 아래 알림이 쓴다."""
        if getattr(request.state, "view_as", None):
            return {"items": []}
        return {"items": [{"id": d["id"], "name": storage.title_of(d.get("filename") or "")}
                          for d in _drive_new(getattr(request.state, "user", ""))]}

    @app.post("/api/chat-documents/{sid}/confirm-mode")
    def chat_doc_confirm_mode(request: Request, sid: int, on: str = Form("")):
        """확인 후 적용 모드 — 켜면 에이전트가 계획만 보여 주고 담당자가 적용을 누른다(기본 꺼짐)."""
        from zzaimy.app import chat_documents

        chat_documents.owned(db, sid, getattr(request.state, "user", None))
        db.set_setting(f"chat_google_doc_confirm:{sid}", "1" if on == "1" else "")
        return {"ok": True, "confirm": on == "1"}

    @app.post("/api/chat-documents/{sid}/apply-pending")
    def chat_doc_apply_pending(request: Request, sid: int):
        from zzaimy.app import chat_documents, gdocs_agent

        owner = getattr(request.state, "user", "zzaimy")
        link = chat_documents.binding(db, sid, owner)
        if not link:
            raise HTTPException(400, "연결된 문서가 없습니다")
        lines = gdocs_agent.apply_pending(db, sid, owner, link, data_dir=Path(db_path).parent, scrub=_scrub_internal)
        if lines:
            db.add_chat(sid, "assistant", "적용됨:\n" + "\n".join(f"- {ln}" for ln in lines))
        return {"ok": True, "applied": lines}

    # 개발 현황(/dev·/dev/flow·/dev/quality*·/dev/eval/*·/dev/reindex·/dev/route-all) — 독립 라우터
    # (app/dev_overview_routes). 개발 현황 도우미 묶음(_ov)은 앱마다 만들고 문서·보고·RAG 공간 라우터와 자동 재색인이 함께 쓴다.
    # 구글 드라이브 연결(앱 등록 /team/google/client · 허용 콜백 /dev/gdrive/callback) — 독립 라우터(app/dev_gdrive_routes)
    from zzaimy.app import dev_gdrive_routes, dev_overview_routes
    _ov = dev_overview_routes.make_overview_helpers(db, db_path, _DOCS_DIR)
    app.state.overview = _ov
    app.state.auto_route = _auto_route
    app.state.local_path = _LOCAL_PATH
    app.include_router(dev_overview_routes.router)
    from zzaimy.app import retrieval_compare as _retrieval_compare   # 검색 방식 비교(/dev/quality/retrieval-compare)
    app.include_router(_retrieval_compare.router)
    app.include_router(dev_gdrive_routes.router)

    # 재색인 표시가 켜지면 앱이 알아서 돌린다 — 규정이 들어올 때마다 켜지는데 사람이 누르기를 기다리면 표시가 늘 떠 있다.
    # 바뀐 조각만 계산하고(52) 앱은 멈추지 않는다. 연달아 들어오는 반입이 끝나도록 표시가 몇 분 그대로일 때 돌리고,
    # 다른 무거운 작업이 돌면(66 의 잠금) 다음 차례에 다시 본다
    if password is not None and os.environ.get("ZZAIMY_AUTO_REINDEX", "1") != "0":
        import threading as _th_rx

        def _auto_reindex_loop():
            from zzaimy.app import reindex_state
            seen_at: dict = {}
            while True:
                time.sleep(300)
                try:
                    # 규정 조각 지문이 색인과 다르면 다시 만든다 — 연달아 바뀌는 중이면 한 차례(5분) 더 기다려 모아서
                    if not reindex_state.needed(db):
                        seen_at.clear()
                        continue
                    first = seen_at.setdefault("at", time.time())
                    if time.time() - first >= 180 and not app.state.overview.reindex_running():
                        logging.getLogger(__name__).info("규정 조각이 색인과 달라 자동으로 다시 만든다")
                        app.state.overview.start_reindex()
                except Exception as e:
                    logging.getLogger(__name__).warning("자동 재색인 시작 실패: %s", e)
        _th_rx.Thread(target=_auto_reindex_loop, name="auto-reindex", daemon=True).start()

    # LLM 연결 관리(/dev/llm/*)·데이터 공방(/dev/data*) — 독립 라우터(app/dev_data_routes). Label Studio 도우미는 앱마다 만든다
    # 데이터·학습(/dev/train)·도구·모델 연결(/dev/tools) — 독립 라우터(app/dev_train_routes). 함께 쓰는 도우미를 넘긴다
    # RAG 공간 관리(/dev/rag*) — 독립 라우터(app/dev_rag_routes). 개인정보 점검(/dev/pii*) — 독립 라우터(app/dev_pii_routes)
    from zzaimy.app import dev_data_routes, dev_pii_routes, dev_rag_routes, dev_train_routes
    _ls = dev_data_routes.make_ls_helpers(db)
    app.state.llm_redirect = dev_data_routes._llm_redirect
    app.state.ls_client = _ls.ls_client
    app.state.ls_status = _ls.ls_status
    app.state.ls_projects = _ls.ls_projects
    app.state.ls_projects_cache = _ls.ls_projects_cache
    app.state.grounded_status_note = dev_data_routes._grounded_status_note
    app.include_router(dev_data_routes.router)
    app.include_router(dev_train_routes.router)
    from zzaimy.app import review_routes as _review_routes   # 문답 검수(/review) — 검수자·관리자, 매뉴얼 한 곳
    app.include_router(_review_routes.router)
    app.state.all_depts = lambda: _all_depts()     # 부서 목록 — 아래(라이브러리 폴더)에서 정의되므로 부를 때 찾는다
    app.state.reindex_running = _ov.reindex_running
    app.include_router(dev_rag_routes.router)
    from zzaimy.app import criteria_regs_routes        # 기준 문서 관리(/criteria/regs*) — 라이브러리 「기준」 칩, 관리자만(처리마다 역할 검사)
    app.include_router(criteria_regs_routes.router)
    app.include_router(dev_pii_routes.router)
    # 반입 점검 내려받기(/dev/flow/intake/missed.csv) — 독립 라우터(app/dev_intake_routes). 문서·보고(/dev/docs·/dev/doc/·/dev/paper·
    # /dev/history·/dev/weekly*) — 독립 라우터(app/dev_docs_routes). 개발 현황 묶음(_ov)의 문서 도우미를 넘긴다
    from zzaimy.app import dev_docs_routes, dev_intake_routes
    app.state.db_path = db_path
    app.state.processor = processor
    app.state.inbox_dir = inbox_dir
    _docs = dev_docs_routes.make_docs_helpers(
        _DOCS_DIR, db_path, _dev_read=_ov.dev_read, _md_view=_md_view, _data_overview=_ov.data_overview,
        _dev_doc_list=_ov.dev_doc_list, _dev_papers=_ov.dev_papers, _PAPER_LABELS=_ov.paper_labels,
        _doc_last_changed=_ov.doc_last_changed, _dev_now_parts=_ov.dev_now_parts)
    app.state.docs = _docs
    app.include_router(dev_intake_routes.router)
    app.include_router(dev_docs_routes.router)
    # 모델 비교(/dev/models/compare*) — VM 비교 실행이 남긴 파일을 읽기만 한다(app/model_compare)
    from zzaimy.app import model_compare
    model_compare.install(templates.env)
    app.include_router(model_compare.router)

    # 주간 보고 자동 작성 일정 — 작성 도우미는 문서·보고 라우터(app/dev_docs_routes)의 묶음(_docs)
    import threading as _weekly_threading
    _weekly_stop = _weekly_threading.Event()

    @app.on_event("startup")
    def _start_weekly_schedule():
        if os.environ.get("ZZAIMY_WEEKLY_AUTO", "1") == "0":
            return
        from zzaimy.app.weekly_schedule import run_schedule
        _weekly_stop.clear()
        def generate(stem, today):
            if not (_docs.weekly_dir() / f"{stem}.md").exists() and _docs.weekly_can_auto():
                _docs.weekly_kick(stem, today)
        _weekly_threading.Thread(target=run_schedule, args=(_weekly_stop, generate),
                                 daemon=True, name="weekly-schedule").start()

    @app.on_event("shutdown")
    def _stop_weekly_schedule():
        _weekly_stop.set()

    def _user_admin_status(request: Request) -> dict | None:
        """설정 화면의 「구글 계정」 — 인증 없는 로컬 모드에는 계정이 없다."""
        if password is None:
            return None
        from zzaimy.app.user_admin import user_status

        uid = getattr(request.state, "user", "")
        return user_status(db, uid, accounts.get(uid, {}).get("dept") or None)

    from zzaimy.app import webhwp as _webhwp
    from zzaimy.app import webhwp_agent as _wa_files

    @app.get("/help/manual")
    def help_manual(request: Request, download: int = 0):
        """사용 매뉴얼 PDF(docs/guides/AURA-사용-매뉴얼.pdf) — 브라우저에서 바로 연다(설정 창 왼쪽 아래 「사용 매뉴얼」, 12-15)."""
        from fastapi.responses import FileResponse
        p = Path(__file__).resolve().parents[3] / "docs" / "guides" / "AURA-사용-매뉴얼.pdf"
        if not p.is_file():
            raise HTTPException(404, "매뉴얼 파일이 없습니다")
        how = "attachment" if download else "inline"            # 업무 도우미 위 단추·설정 창은 받기(12-10), 메뉴는 브라우저에서 열기
        return FileResponse(p, media_type="application/pdf", headers={"Content-Disposition": f"{how}; filename*=UTF-8''AURA-%EC%82%AC%EC%9A%A9-%EB%A7%A4%EB%89%B4%EC%96%BC.pdf"})

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request, ok: str = "", err: str = ""):
        """내 설정 — 프로필·비밀번호·구글 계정을 한 화면에서. 편집기는 기본 웹 한글 기안기(대화 문서 창에서 바꾼다)."""
        uid = getattr(request.state, "user", "") or ""
        acct = accounts.get(uid, {}) if password is not None else {}
        is_student = request.state.role == "student"          # 학생은 비밀번호 변경만(프로필·편집기·구글 계정 없음)
        gst = _gimport.status(db, uid) if uid and not is_student else {}
        return templates.TemplateResponse(
            request, "settings.html",
            ctx(request, {"s": db.profile_for(uid or None), "active_tab": "all", "uid": uid,
                          "acct_dept": acct.get("dept", ""), "acct_role": acct.get("role", request.state.role),
                          "has_password": password is not None, "is_student": is_student,
                          # 성명 — 사람 이름 한 곳(app/people)과 같은 값. 장부에 관리자가 정한 이름이 있으면 읽기만
                          "my_name": _person_name(uid or None, fallback=""),
                          "name_locked": password is not None and _people.name_locked(uid, accounts),
                          "google": None if is_student else _user_admin_status(request), "ok": ok, "err": err,
                          "gimport": gst, "gimport_folder": _gimport.FOLDER_NAME,
                          "gimport_minutes": _gimport.interval_minutes(), "gimport_stalled": _gimport.stalled(gst),
                          "claude": None if is_student or not uid else _claude_bridge.status(db, uid),
                          "current_model": "" if is_student or not uid else __import__("zzaimy.generate.model_info", fromlist=["role_name"]).role_name("answer", ""),
                          "claude_token": (getattr(request.app.state, "claude_token_once", {}) or {}).pop(uid, "") if uid else "",
                          "mcp": None if is_student or not uid else __import__("zzaimy.app.mcp_server", fromlist=["status"]).status(db, uid),
                          "llm_choices": [] if is_student or not uid else __import__("zzaimy.app.user_llm", fromlist=["choices"]).choices(),
                          "llm_choice": "" if is_student or not uid else __import__("zzaimy.app.user_llm", fromlist=["get"]).get(db, uid),
                          "mcp_token": (getattr(request.app.state, "mcp_token_once", {}) or {}).pop(uid, "") if uid else ""}),
        )

    @app.post("/settings")
    def settings_save(
        request: Request,
        name: str = Form(""),
    ):
        """설정 저장 — 성명만(호칭·개인 응답 지침은 뺐다, 지침은 프로젝트 「작성 원칙」)."""
        uid = getattr(request.state, "user", "") or ""
        if uid and password is not None and _people.name_locked(uid, accounts):
            # 관리자가 장부에 정한 이름은 본인이 바꾸지 않는다(사용자·계정 화면에서 관리자가)
            return RedirectResponse("/settings?err=" + _q("성명은 관리자가 정합니다"), status_code=303)
        if uid:
            prof = db.profile_for(uid) or {}
            db.set_profile(uid, name=name, call_me=prof.get("call_me", ""), instructions=prof.get("instructions", ""))
        else:                                               # 인증 없는 로컬 모드 — 계정이 없으니 설정 하나에
            db.set_setting("name", name.strip()[:4000])
        return RedirectResponse("/settings?ok=" + _q("저장했습니다"), status_code=303)

    def _ref_scope(request: Request) -> dict:
        return _req_viewer(request)

    @app.get("/api/projects/browse")
    def projects_browse(request: Request, q: str = "", status: str = "archived", year: str = "", unit: str = "",
                        for_project: int | None = None, sort: str = ""):
        """통합 프로젝트 찾기 JSON — 형식은 project_refs.browse 참조. 연결은 POST /project/{id}/refs."""
        from zzaimy.app import project_refs
        if for_project is not None:
            fp = db.get_project(for_project)
            if fp is None or (fp.get("owner") != request.state.user and request.state.role != "dev"):
                raise HTTPException(404)
        return project_refs.browse(db, _ref_scope(request), q, status if status in ("archived", "active", "all") else "archived",
                                   year, unit, for_project, sort=sort, shared=_shared_project_ids(request))

    def _can_edit_doc(request: Request, doc: dict | None) -> bool:
        return _may_edit_doc(request, doc)

    def _lib_back(key: str = "", **msg) -> RedirectResponse:
        qs = {"type": "all", **({"folder": key} if key else {}), **msg}
        return RedirectResponse("/?" + urlencode(qs), status_code=303)

    @app.post("/view-as")
    def view_as_set(request: Request, role: str = Form(""), dept: str = Form(""), grade: str = Form(""), back: str = Form("/")):
        """개발자 「테스트 보기」 켜기 — 고른 역할·부서로 화면·검색·대화를 본다. 개발자 계정만, 권한은 좁히기만."""
        if getattr(request.state, "real_role", request.state.role) != "dev":
            raise HTTPException(403, "개발자 계정 전용입니다")
        if role not in VIEW_AS_ROLES:
            raise HTTPException(400, "고를 수 없는 역할입니다")
        dept = (dept or "").strip()
        if dept and dept not in _all_depts():
            raise HTTPException(400, "없는 부서입니다")
        if grade and (role != "staff" or grade not in _gr.GRADES):
            raise HTTPException(400, "고를 수 없는 등급입니다")
        db.set_setting(f"view_as:{request.state.user}", _aj.dumps({"role": role, "dept": "" if role == "student" else dept,
                                                                    "grade": grade if role == "staff" else ""}))
        dest = _local_back(back) if not _local_back(back).startswith("/dev") else "/"
        return RedirectResponse("/chat" if role == "student" else dest, status_code=303)

    @app.post("/view-as/clear")
    def view_as_clear(request: Request, back: str = Form("/")):
        """테스트 보기 끄기 — 원래 개발자 권한으로."""
        if getattr(request.state, "real_role", request.state.role) != "dev":
            raise HTTPException(403, "개발자 계정 전용입니다")
        db.set_setting(f"view_as:{request.state.user}", "")
        dest = _local_back(back)
        return RedirectResponse(dest, status_code=303)

    templates.env.globals["view_as_roles"] = {r: _ROLES.get(r, r) for r in VIEW_AS_ROLES}
    templates.env.globals["view_as_depts"] = lambda: _all_depts()
    templates.env.globals["request_grade"] = _gr.request_top_grade                  # 메뉴 보이기용(겸직 포함)
    templates.env.globals["can_sft_review"] = _gr.request_can_review       # 사용자 메뉴 「문답 검수」(검수 권한·관리자만, 10-27)
    templates.env.globals["program_scope"] = lambda request: {"admin": "all", "head": "dept", "lead": "own", "clerk": "own"}.get(_gr.request_top_grade(request), "")   # 사이드바 「사업 관리」(일반·학생은 안 보임)
    templates.env.globals["view_as_grades"] = dict(_gr.GRADES)      # 테스트 보기의 교직원 등급(select name="grade", 비우면 기본 등급)

    def _all_depts() -> list[str]:
        """부서 목록 한 곳 — 부서 RAG·폴더 짝·계정·사용자 관리의 부서 공용(user_admin.known_depts)."""
        from zzaimy.app import user_admin as _ua
        return _ua.known_depts(db, accounts, Path(db_path).parent)

    def _scope_choices(request: Request) -> list[str]:
        """이 계정이 고를 수 있는 검색 범위 — 공통 RAG, 관리자는 모든 부서 RAG, 교직원은 소속 부서와 추가로 받은 부서의 RAG."""
        if request.state.role == "dev":
            return ["공통", *_all_depts()]
        mine = (getattr(request.state, "dept", "") or "").strip()
        out = ["공통", *([mine] if mine else [])]
        if request.state.role in _ap.STAFF_ROLES and not getattr(request.state, "view_as", None):
            out += [d for d in _extra_depts(getattr(request.state, "user", "")) if d not in out]
        return out

    @app.post("/library/folders")
    def library_folder_create(request: Request, name: str = Form(""), dept: str = Form("공통")):
        """라이브러리 폴더 만들기 — 검색 범위는 공통 RAG(기본) 또는 부서 RAG."""
        from zzaimy.app import library_folders as lf
        if dept not in _scope_choices(request):
            return _lib_back(err=f"고를 수 없는 공개 범위: {dept}")
        fid, err = lf.create(db, Path(db_path).parent, name, dept, by=request.state.user or "", allowed=_all_depts())
        if err:
            return _lib_back(err=err)
        return _lib_back(f"{lf.MADE}{fid}", ok=f"「{' '.join(name.split())}」 폴더를 만들었습니다 · 공개 {dept if dept != '공통' else '전체'}")

    @app.post("/library/folders/scope")
    def library_folder_scope(request: Request, key: str = Form(""), dept: str = Form("공통")):
        """폴더의 검색 범위 바꾸기 — 폴더의 문서가 함께 옮겨 간다. 관리자만."""
        from zzaimy.app import library_folders as lf
        if request.state.role != "dev":
            raise HTTPException(403, "관리자만 바꿀 수 있습니다")
        n, err = lf.set_dept(db, Path(db_path).parent, key, dept, allowed=_all_depts())
        if err:
            return _lib_back(key, err=err)
        return _lib_back(key, ok=f"공개 범위를 「{dept if dept != '공통' else '전체 공개'}」로 바꿨습니다 · 문서 {n:,}건")

    @app.post("/library/folders/delete")
    def library_folder_delete(request: Request, key: str = Form("")):
        """만든 폴더 지우기 — 문서는 그대로(폴더에서만 빠진다). 관리자만."""
        from zzaimy.app import library_folders as lf
        if request.state.role != "dev":
            raise HTTPException(403, "관리자만 지울 수 있습니다")
        n = lf.delete(db, key)
        if n < 0:
            return _lib_back(err="학교 원본 폴더는 지울 수 없습니다")
        return _lib_back(ok=f"폴더를 지웠습니다 · 문서 {n:,}건은 라이브러리에 그대로 있습니다")

    @app.post("/library/upload")
    def library_upload(request: Request, background: BackgroundTasks, files: list[UploadFile] = File(...),
                       folder: str = Form(""), dept: str = Form("공통"), doc_type: str = Form("auto"),
                       program: str = Form(""), new_program: str = Form(""), new_ministry: str = Form(""), year: str = Form("")):
        """라이브러리에 직접 올리기 — 프로젝트 없이. 폴더를 고르면 그 폴더의 검색 범위, 아니면 고른 범위(기본 공통 RAG)."""
        from zzaimy.app import library_folders as lf
        from zzaimy.app.access_policy import classify
        if request.state.role == "student":
            raise HTTPException(403, "학생 계정에서는 올릴 수 없습니다")
        if doc_type not in INBOX_TYPES:
            doc_type = "auto"
        data_dir = Path(db_path).parent
        scope = lf.folder_dept(db, data_dir, folder) if folder else (dept or "공통")
        if scope not in _scope_choices(request) and not (folder and scope == "공통"):
            return _lib_back(folder, err=f"이 계정은 「{scope}」 부서 RAG 에 올릴 수 없습니다")
        owner = getattr(request.state, "user", "zzaimy")
        # 사업 — 고른 기존 사업 또는 새 사업(장부에 등록). 그 사업 × 연도 묶음에 넣어 사업 목록·그래프에서 함께 보인다
        project_id, prog_label = None, ""
        if program == "_new":
            from zzaimy.app import program_register as _pr
            from zzaimy.app import paths as _paths
            program, prog_label, err = _pr.register(_paths.platform_dir() / "kg_external.json", new_program, new_ministry, by=owner)
            if err:
                return _lib_back(folder, err=err)
        elif program.startswith("program:"):
            from zzaimy.graph import kg_store as _ks
            _ks.ensure(db)
            with db._conn() as conn:
                row = conn.execute("SELECT label FROM kg_nodes WHERE id = ? AND type = 'program'", (program,)).fetchone()
            if not row:                                    # 그래프에 없는 사업 열쇠는 받지 않는다(새 사업은 「새 사업 등록」으로)
                return _lib_back(folder, err="없는 사업입니다. 목록에서 고르거나 「새 사업 등록」으로 만드세요")
            prog_label = row[0] or program.split(":", 1)[1]
        else:
            program = ""
        if program:
            from zzaimy.app import archive as _archive
            y = year if year.isdigit() and len(year) == 4 else None
            project_id = _archive.program_project(db, program, prog_label, None, y)
            if doc_type == "auto":
                doc_type = "grant"                  # 사업을 고른 문서는 사업 문서(사업 문서 검색에 든다)
        made, skipped = [], []
        for f in files:
            name = f.filename or "이름없음"
            suffix = Path(name).suffix.lower()
            if suffix not in ALLOWED_EXTENSIONS:
                skipped.append(name)
                continue
            stored = inbox_dir / f"{uuid.uuid4().hex}{suffix}"
            with stored.open("wb") as out:
                shutil.copyfileobj(f.file, out)
            d_dept, d_level = classify(doc_type, owner=owner, dept=scope)
            doc_id = db.add_document(filename=name, stored_path=str(stored), doc_type=doc_type, owner=owner,
                                     dept=d_dept, access_level=d_level, project_id=project_id)
            stored = storage.adopt_original(db, doc_id, stored)
            background.add_task(processor.process, db, doc_id, stored)
            made.append(doc_id)
        if folder.startswith(lf.MADE):
            lf.put(db, folder, made)
        msg = f"{len(made)}건을 올렸습니다 · 공개 {scope if scope != '공통' else '전체'}" + \
            (f" · 사업 {prog_label}" if prog_label else "") + " · 처리가 끝나면 검색에 들어갑니다"
        if skipped:
            msg += f" · 형식이 맞지 않아 건너뜀 {len(skipped)}건"
        return _lib_back(folder if folder.startswith(lf.MADE) else "", ok=msg)

    @app.post("/upload")
    def upload(
        request: Request,
        background: BackgroundTasks,
        file: UploadFile = File(...),
        doc_type: str = Form("auto"),
        related_criteria_id: int | None = Form(None),
        project_id: int | None = Form(None),
        dept: str = Form(""),
        access_level: str = Form(""),
    ):
        name = file.filename or "이름없음"
        suffix = Path(name).suffix.lower()
        if suffix not in ALLOWED_EXTENSIONS:
            raise HTTPException(400, f"허용되지 않는 파일 형식입니다: {suffix}")
        if doc_type not in INBOX_TYPES:
            raise HTTPException(400, f"알 수 없는 문서 유형입니다: {doc_type}")
        if project_id and db.get_project(project_id) is None:
            project_id = None  # 삭제됐거나 잘못된 프로젝트 — 연결 없이 접수한다
        stored = inbox_dir / f"{uuid.uuid4().hex}{suffix}"
        with stored.open("wb") as out:
            shutil.copyfileobj(file.file, out)
        # 부서·열람 등급은 반입 때 정한다(access_policy) — 명시값 → 올린 사람의 부서 → 프로젝트 부서 → 공통
        from zzaimy.app.access_policy import LEVELS, classify

        proj = db.get_project(project_id) if project_id else None
        doc_dept, doc_level = classify(
            doc_type, owner=getattr(request.state, "user", "zzaimy"), dept=dept,
            access_level=access_level if access_level in LEVELS else None,
            uploader_dept=getattr(request.state, "dept", ""), project_dept=(proj or {}).get("dept"),
        )
        doc_id = db.add_document(
            filename=name, stored_path=str(stored), doc_type=doc_type,
            related_criteria_id=related_criteria_id, project_id=project_id,
            owner=getattr(request.state, "user", "zzaimy"), dept=doc_dept, access_level=doc_level,
        )
        stored = storage.adopt_original(db, doc_id, stored)
        background.add_task(processor.process, db, doc_id, stored)
        # 접수한 자리로 돌아간다 — 프로젝트에서 올렸으면 그 프로젝트로
        if project_id:
            dest = f"/project/{project_id}"
        elif doc_type in INBOX_TYPES and doc_type != "auto":
            dest = f"/?type={doc_type}"
        else:
            dest = "/"
        return RedirectResponse(dest, status_code=303)

    def _doc_scope(request: Request) -> dict:
        return _req_viewer(request)

    # 구글 드라이브 자동 가져오기(「ZZAIMY 가져오기」 폴더, 10분마다) — 구글 앱이 등록된 운영에서만 돈다
    if password is not None:
        _gimport.ensure_scheduler(db, processor, inbox_dir, dept_of=lambda u: (accounts.get(u, {}) or {}).get("dept", ""),
                                  rank=lambda u: {"staff": 0, "dev": 1}.get((accounts.get(u, {}) or {}).get("role", ""), 2))
    # 작업 문서 공유 점검 — 10분마다 공유가 켜졌거나 준 권한이 남은 프로젝트를 다시 맞춘다. 동료의 부서·역할이 바뀌거나 계정이 지워지고,
    # 근거 문서의 열람 등급이 바뀐 것도 여기서 거둔다(담당자가 화면을 열기만 기다리지 않게). 구글 앱이 등록된 운영에서만
    if password is not None:
        from zzaimy.ingest import drive_share as _ds_sweep, gdrive as _gd_sweep
        if _gd_sweep.configured() and os.environ.get("ZZAIMY_SHARE_SWEEP", "1") != "0":
            import threading as _th_sweep

            def _sweep_loop():
                time.sleep(120)
                while True:
                    try:
                        with db._conn() as _c:
                            _all = [dict(r) for r in _c.execute("SELECT * FROM projects ORDER BY id").fetchall()]
                        for pj in _all:
                            if pj.get("archived") and not _ds_sweep.has_grants(db, int(pj["id"])):
                                continue
                            if _ds_sweep.enabled(db, int(pj["id"])) or _ds_sweep.has_grants(db, int(pj["id"])):
                                _share_sync(pj, wait=True)
                        # 부서 드라이브 — 연결된 부서마다 부서 사람에게만 권한(구글을 새로 연결한 사람도 여기서 받는다)
                        from zzaimy.ingest import dept_drive as _dd
                        for _k, _v in db.settings_prefixed("google_root_by:").items():
                            if (_v or "").strip():
                                _dd.sync(db, _k.split(":", 1)[1], accounts, Path(db_path).parent)
                    except Exception as e:
                        logging.getLogger(__name__).warning("작업 문서 공유 점검 실패: %s", e)
                    time.sleep(600)
            _th_sweep.Thread(target=_sweep_loop, name="drive-share-sweep", daemon=True).start()
    def _before_google_disconnect(user: str, email: str) -> bool:
        """구글 연결을 끊기 전에 그 계정이 준 작업 문서 보기 권한을 거둔다 — 토큰이 사라지면 거둘 길이 없다."""
        from zzaimy.ingest import drive_share as _dsx
        with db._conn() as _c:
            pids = [int(r[0]) for r in _c.execute("SELECT id FROM projects").fetchall()]
        ok = True
        for pid_ in pids:
            if _dsx.has_grants(db, pid_):
                ok = _dsx.revoke_by(db, pid_, email) and ok
        return ok
    app.state.before_google_disconnect = _before_google_disconnect
    # 에이전트 대화(/chat*) — 독립 라우터(app/chat_routes). 답 만들기·진행 표·근거 표와 문서 작업 도우미는 여기(앱마다)에서 만들어
    # 대화 묶음(app.state.chat)으로 넘긴다. 함께 쓰는 도우미가 다 정의된 뒤라 맨 끝에 둔다
    from zzaimy.app import chat_routes
    app.state.chat = chat_routes.make_chat_helpers(
        db=db,
        db_path=db_path,
        processor=processor,
        drafter=drafter,
        templates=templates,
        ctx=ctx,
        accounts=accounts,
        password=password,
        chat_topics=chat_topics,
        chat_revisions=chat_revisions,
        _chat_running=_chat_running,
        _chat_progress=_chat_progress,
        _chat_sources=_chat_sources,
        _chat_pages=_chat_pages,
        _owner_scope=_owner_scope,
        _owned_chat=_owned_chat,
        _can_read_chat=_can_read_chat,
        _reader_doc_ok=_reader_doc_ok,
        _criteria_docs=_criteria_docs,
        _viewer_sees=_viewer_sees,
        _extra_depts=_extra_depts, _seen_depts=_seen_depts,
        _local_back=_local_back,
        _share_sync=_share_sync,
        _chat_suggestions=_chat_suggestions,
        _intake_bundle=_intake_bundle,
        _link_past_materials=_link_past_materials,
        _link_past_projects=_link_past_projects,
        _remember_given=_remember_given,
        _schedule_answer=_schedule_answer,
        _set_options=_set_options,
        _title_from_bundle=_title_from_bundle,
        _link_criteria_kind=_link_criteria_kind,
        _all_depts=_all_depts,
        _chat_step=_chat_step,
        _scrub_internal=_scrub_internal,
        _session_viewer=_session_viewer,
        _view_as=_view_as,
        _auto_route=_auto_route,
        _identify_document=_identify_document,
        _can_edit_doc=_can_edit_doc,
        _run_now=_run_now,
    )
    app.include_router(chat_routes.router)

    def _resume_queues() -> None:
        """서버를 다시 켠 뒤 남은 대화 대기열을 이어서 시작한다(답을 쓰는 중이 아니고 마지막 글이 답인 대화만)."""
        import time as _t
        from zzaimy.app import chat_queue as _cq
        _t.sleep(5)
        try:
            for sid_ in _cq.waiting_sessions(db):
                with _cq.LOCK:
                    last_ = db.list_chats(sid_, limit=1)
                    if sid_ not in _chat_running and not (last_ and last_[-1]["role"] == "user"):
                        chat_routes.start_queued(app.state.chat, sid_)
        except Exception:
            logging.getLogger("zzaimy.app.chat").exception("대기열 이어 시작 실패")
    if os.environ.get("ZZAIMY_CHAT_QUEUE_RESUME", "1") != "0":
        import threading as _th0
        _th0.Thread(target=_resume_queues, daemon=True, name="chat-queue-resume").start()
    # 프로젝트(/project*·/projects*) — 독립 라우터(app/project_routes). 묶음 반입·지난 사업 참조·문서 세 갈래·부서 공유 같은
    # 함께 쓰는 도우미는 여기(앱마다)에서 만들어 프로젝트 묶음(app.state.project)으로 넘긴다. 다 정의된 뒤라 맨 끝에 둔다
    from zzaimy.app import project_routes
    app.state.project = project_routes.make_project_helpers(
        db=db,
        templates=templates,
        ctx=ctx,
        _req_viewer=_req_viewer,
        _visible=_visible,
        _dept_peers=_dept_peers,
        _ref_scope=_ref_scope,
        _doc_groups=_doc_groups,
        _business_units=_business_units,
        _program_options=_program_options,
        _project_suggestions=_project_suggestions,
        _share_sync=_share_sync,
        _can_read_chat=_can_read_chat,
        _drive_doc_open=_drive_doc_open,
        _intake_bundle=_intake_bundle,
        _link_past_projects=_link_past_projects,
        _title_from_bundle=_title_from_bundle,
    )
    app.include_router(project_routes.router)
    # 문서 화면(/doc/{id})·문서 고치기·여러 문서(/docs/*) — 독립 라우터(app/doc_routes). 열람 범위·검색 범위·갈래 다시 정하기 같은
    # 함께 쓰는 도우미는 여기(앱마다)에서 만들어 문서 화면 묶음(app.state.doc_page)으로 넘긴다. 다 정의된 뒤라 맨 끝에 둔다
    from zzaimy.app import doc_routes
    app.state.may_edit_doc = _may_edit_doc          # 문서 고치기 권한(access_policy.can_edit) — 문서 라우터가 같은 판정을 쓴다
    app.state.doc_page = doc_routes.make_doc_page_helpers(
        db=db,
        db_path=db_path,
        processor=processor,
        drafter=drafter,
        templates=templates,
        ctx=ctx,
        CRITERIA_LIST=CRITERIA_LIST,
        _req_viewer=_req_viewer,
        _visible=_visible,
        _scope_choices=_scope_choices,
        _all_depts=_all_depts,
        _local_back=_local_back,
        _auto_route=_auto_route,
        _identify_document=_identify_document,
        _can_edit_doc=_can_edit_doc,
    )
    app.include_router(doc_routes.router)
    # 읽지 못한 문서 다시 하기(다시 읽기·파일 바꾸기·글자 읽기 맡기기·기안기로 다시 저장·지우기) — app/read_fix_routes
    from zzaimy.app import read_failure as _read_failure, read_fix_routes
    app.include_router(read_fix_routes.router)
    _read_failure.start_worker(db, processor)          # 글자 읽기 대기열에 남은 일이 있으면 이어서(없으면 띄우지 않는다)
    # 문서 파일 열기·내려받기·내보내기(/doc/{id}/original·view·export.* 등) — 독립 라우터(app/doc_file_routes). 뒤 작업 표는 묶음 안에(앱마다)
    from zzaimy.app import doc_file_routes
    app.state.doc_file = doc_file_routes.make_doc_file_helpers(
        db=db,
        db_path=db_path,
        templates=templates,
        accounts=accounts,
        password=password,
        _visible=_visible,
        _doc_scope=_doc_scope,
    )
    app.include_router(doc_file_routes.router)
    app.state.page_ctx = ctx
    return app


def _default_responder():
    from zzaimy.app.responder import AgentResponder

    return AgentResponder()


def main() -> None:
    import os

    import uvicorn

    from zzaimy.app.drafter import SliceDrafter
    from zzaimy.app.pipeline import DocumentProcessor

    # 외부 접속 모드: ZZAIMY_PASSWORD와 인증서가 있을 때만 0.0.0.0 바인딩 허용.
    # 공인 IP 장비에서 무인증·무암호화로 외부에 노출하지 않는다(risks.md §8).
    password = os.environ.get("ZZAIMY_PASSWORD") or None
    host = os.environ.get("ZZAIMY_HOST", "127.0.0.1")
    port = int(os.environ.get("ZZAIMY_PORT", "8800"))
    certfile = os.environ.get("ZZAIMY_TLS_CERT")
    keyfile = os.environ.get("ZZAIMY_TLS_KEY")

    if host != "127.0.0.1" and not (password and certfile and keyfile):
        raise SystemExit(
            "외부 바인딩에는 ZZAIMY_PASSWORD, ZZAIMY_TLS_CERT, ZZAIMY_TLS_KEY가 전부 필요하다"
        )

    app = create_app(
        db_path=Path("data/platform/platform.db"),
        inbox_dir=Path("data/platform/inbox"),
        processor=DocumentProcessor(),
        drafter=SliceDrafter(),
        responder=None,  # 지연 생성 (vLLM 연결은 첫 질문 때)
        password=password,
    )
    # 끌 때 열린 알림 흐름(SSE)이 닫히기를 끝없이 기다려 systemd 가 90초 뒤에야 강제로 껐다(배포마다 1~2분 끊김, 10-27) — 5초만 기다린다.
    # 화면은 알림 흐름이 끊기면 스스로 다시 잇는다(webhwp-collab connect)
    # 앞단 nginx(HTTP/2) 뒤에서 돌 때(ZZAIMY_BEHIND_PROXY=1, deploy/nginx/aura-https.conf) — 앱은 127.0.0.1 평문으로 받고, 원래 주소(https·호스트)는
    # nginx 가 넘긴 전달 헤더로 안다. uvicorn 은 HTTP/1.1 뿐이라 브라우저가 출처당 연결 6개를 다 쓰면 화면 이동이 5초 넘게 줄을 섰다(12-10)
    if os.environ.get("ZZAIMY_BEHIND_PROXY", "") == "1":
        if host not in ("127.0.0.1", "::1"):        # 평문은 이 기계 안에서만(보안 검토 12-10) — 바깥에서 받는 것은 nginx 의 TLS
            raise SystemExit("ZZAIMY_BEHIND_PROXY=1 은 ZZAIMY_HOST=127.0.0.1(또는 ::1)일 때만 — 평문으로 바깥에 열지 않는다")
        uvicorn.run(app, host=host, port=port, proxy_headers=True, forwarded_allow_ips="127.0.0.1", timeout_graceful_shutdown=5)
        return
    uvicorn.run(app, host=host, port=port, ssl_certfile=certfile, ssl_keyfile=keyfile, timeout_graceful_shutdown=5)


if __name__ == "__main__":
    main()
