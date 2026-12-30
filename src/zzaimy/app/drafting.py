"""양식 작업본의 절을 쓰는 에이전트의 재료 모으기 — 검토 → 문서함에서 지난 사업 자료 찾기 → 맥락 → 초안.

실제 작성에는 합본(정답지)이 처음엔 없다. 에이전트는 공고·기본계획·평가편람·양식을 검토하고, 문서함을 뒤져
지난 사업 자료를 찾아 맥락을 만들고, 양식의 작성방법에 맞춰 절마다 초안을 쓴다. 그 뒤 사람과 에이전트가 고도화한다.
여기서는 27B 가 절 하나를 쓰는 데 필요한 재료를 고른다 — 글은 모델이 쓴다. 특정 문서에 맞춘 규칙은 없다.

재료:
  instructions  그 절의 작성방법 상자·안내 문구(양식이 무엇을 요구하는가)
  criteria      평가지표·공고·기본계획에서 그 절과 관련된 조각(기준 문서 검색)
  past          문서함의 지난 사업 자료 — 같은 목차의 문서는 같은 절을 통째로(section_context), 아니면 낱말이 겹치는 조각
  institution   기관 정보(대학명·주소 등, 문서함에서 인출·설정으로 보정)
"""

from __future__ import annotations

import re
from pathlib import Path

from zzaimy.app import section_context

_SECTION_NO = re.compile(r"(?<![\d.])(\d+(?:\.\d+)+)\.?\s*(?:절|항|장)?")
_NEXT = re.compile(r"다음\s*절|이어서|빈\s*절|아직\s*(?:비어|안\s*쓴)")
_ALL = re.compile(r"전체|모든\s*절|전부|처음부터\s*끝까지|다\s*채|다\s*써")
_DRAFT = re.compile(r"작성|채워|채우|써\s*줘|써줘|쓰자|초안|넣어\s*줘|보강|다시\s*써")
_PLACEHOLDER = re.compile(r"[○◯]{2,}|OOO|000|\(\s*\)|_{3,}")
MAX_SECTIONS_PER_TURN = 4
_SUMMARY = re.compile(r"요약")
_QUOTED_HEAD = re.compile(r"「([^」]{2,80})」\s*절")
_REPORT_NAME = re.compile(r"(?:실적|결과|성과)\s*보고서?")
_TOC = re.compile(r"\s*(?:목\s*차|차\s*례|CONTENTS)\b", re.I)
# 문서 전체 초안 요청(「사업계획서 초안 작성해 줘」) — 절을 말하지 않아도 빈 절부터 몇 개씩 쓴다(일반 편집으로 넘기면 아무것도 쓰지 않는다)
_DOC_DRAFT = re.compile(r"(?:계획서|보고서|신청서|제안서|문서|서식|양식).{0,12}(?:초안|작성|써)")
DOC_DRAFT_FIRST = 2


def looks_like_section_draft(command: str) -> bool:
    """절을 쓰라는 지시인가 — 절 번호·'다음 절'·'전체' 중 하나와 쓰기 동사가 함께 있다."""
    c = command or ""
    return bool(_DRAFT.search(c) and (_SECTION_NO.search(c) or _NEXT.search(c) or _ALL.search(c) or _DOC_DRAFT.search(c)
                                      or _QUOTED_HEAD.search(c)))


def doc_draft_only(command: str) -> bool:
    """절을 짚지 않은 문서 전체 초안 요청인가(절 번호·다음 절·전체 없이 「○○계획서 초안 써 줘」)."""
    c = command or ""
    return bool(_DOC_DRAFT.search(c) and not (_SECTION_NO.search(c) or _NEXT.search(c) or _ALL.search(c)))


def is_unfilled(section: dict) -> bool:
    """본문이 없는 절 — 작성방법 상자를 뺀 본문 글자(outline 의 body_chars)가 0. 옛 구조(body_chars 없음)면 '상자로 끝나거나 글이 없음'.
    옛 기준만 쓰면 모델이 절 끝에 표를 넣은 절도 '상자로 끝남'으로 보여 빈 절로 취급되고, 다시 쓰기가 비우지 않고 덧붙인다."""
    if "body_chars" in section:
        if int(section.get("body_chars") or 0) == 0:
            return True
        # 글 문단은 없고 양식 표만 있는데 그 표의 칸이 절반 넘게 비었으면 아직 안 쓴 절이다 — 머리 칸만 있는 총괄표·예산표
        cells, empty = int(section.get("tbl_cells") or 0), int(section.get("tbl_empty") or 0)
        return int(section.get("para_chars") or 0) == 0 and cells > 0 and empty * 2 >= cells
    return int(section.get("table_end") or 0) > int(section.get("end") or 0) - 1 or int(section.get("chars") or 0) == 0


def family_unfilled(info: dict, section: dict) -> bool:
    """절과 그 소제목 절들에 모두 본문이 없는가 — 소제목 뼈대에 나눠 쓴 절(1.1)은 절 자체가 비어 보여도 쓴 절이다."""
    if not is_unfilled(section):
        return False
    return all(is_unfilled(s) for s in subsections(info, section))


def writable(section: dict) -> bool:
    """쓸 수 있는 절 — 번호가 두 마디 이상(1.1, 2.1.1)인 본문 절, 또는 끝 절(소제목이 없는 절 — 「Ⅰ. → 1. → 가.」 체계의 공통 양식,
    「1. → 2.」 한 단계뿐인 단위 프로그램 양식). 소제목을 거느린 장 제목(Ⅰ.)·문서 제목·앞머리는 아니다."""
    num, rest = section_context.split_number(section.get("heading") or "")
    if not has_words(rest):
        return False                                    # 「2cm」 같은 치수·기호만 있는 줄은 절이 아니다(변환본의 여백 표기가 빈 절로 뽑히지 않게)
    if "." in num or (bool(section.get("leaf")) and int(section.get("level") or 0) >= 1):
        return True
    # 장 제목이라도 바로 아래에 제 서식 표·작성 지침이 있으면 채울 자리가 있는 절이다 — 소제목을 거느린 장의
    # 「사업 개요」 표(사업명·기간·사업비) 같은 칸이 아무도 채우지 않은 채 남지 않게
    from zzaimy.ingest.gdocs import GUIDE_PREFIX
    return int(section.get("tbl_cells") or 0) > 0 or GUIDE_PREFIX.strip() in (section.get("text") or "")


def has_words(text: str) -> bool:
    """뜻 있는 낱말이 있는가 — 한글 두 자 이상 또는 단위가 아닌 영문 세 자 이상."""
    t = re.sub(r"\d+(?:\.\d+)?\s*(?:cm|mm|pt|px|%|㎝|㎜)", " ", text or "", flags=re.I)
    return len(re.findall(r"[가-힣]", t)) >= 2 or bool(re.search(r"[A-Za-z]{3,}", t))


def target_sections(info: dict, command: str, filled_ok: bool = False, skip: set[str] | None = None) -> list[dict]:
    """지시가 가리키는 절들 — 번호를 말했으면 그 절, '다음 절'이면 첫 빈 절, '전체'면 빈 절 전부(한 번에 MAX 개).
    skip 은 이 대화에서 이미 다룬 절 제목 — 「다음 절」이 같은 절에서 맴돌지 않게(번호로 짚으면 다시 쓴다)."""
    secs = [s for s in info.get("sections", []) if s.get("index", 0) > 0]
    c = command or ""
    named = [s for q_ in _QUOTED_HEAD.findall(c) for s in secs if (s.get("heading") or "").strip() == q_.strip()]
    if named:                                            # 「절 제목」 절로 짚었으면 그 절(번호가 한 마디인 공통 양식 — 「3.」 만으로는 못 짚는다)
        return named[:MAX_SECTIONS_PER_TURN]
    nums = [m.group(1).rstrip(".") for m in _SECTION_NO.finditer(c)]
    if nums:
        out = []
        for n in nums:
            hit = next((s for s in secs if section_context.split_number(s.get("heading") or "")[0] == n), None)
            if hit is not None and hit not in out:
                out.append(hit)
        return out[:MAX_SECTIONS_PER_TURN]
    empties = [s for s in secs if writable(s) and (filled_ok or family_unfilled(info, s)) and s.get("heading") not in (skip or set())]
    # 요약 절은 본문을 다 쓴 뒤에 옮겨 쓴다 — 빈 절 차례의 맨 뒤로(먼저 고르면 옮길 본문이 없어 비게 된다)
    empties = [s for s in empties if not _SUMMARY.search(s.get("heading") or "")] + [s for s in empties if _SUMMARY.search(s.get("heading") or "")]
    if _ALL.search(c):
        return empties[:MAX_SECTIONS_PER_TURN]
    if _DOC_DRAFT.search(c) and not _NEXT.search(c):
        return empties[:DOC_DRAFT_FIRST]
    if _NEXT.search(c) or _DRAFT.search(c):
        return empties[:1]
    return []


def section_text(info: dict, section: dict) -> str:
    """그 절의 현재 글(작성방법 상자 포함). 독스 구조에서 자른 절 글(outline 의 text)이 있으면 그것 —
    본문에서 제목 글자를 찾으면 앞쪽 목차의 같은 제목에 걸려 작성방법이 모델에 가지 않는다."""
    if (section.get("text") or "").strip():
        return section["text"].strip()
    text = info.get("text") or ""
    heading = (section.get("heading") or "").strip()
    i = text.find(heading)
    if i < 0:
        return ""
    secs = sorted(info.get("sections", []), key=lambda s: s.get("start", 0))
    later = [s for s in secs if s.get("start", 0) > section.get("start", 0)]
    j = -1
    for s in later:
        j = text.find((s.get("heading") or "").strip(), i + len(heading))
        if j >= 0:
            break
    return text[i: j if j >= 0 else len(text)].strip()


def instruction_keywords(instructions: str, limit: int = 12) -> list[str]:
    """작성방법 문장에서 검색에 쓸 낱말 — 2자 이상 한글·영문 낱말(흔한 안내 낱말은 뺀다)."""
    stop = {"작성", "방법", "기재", "제시", "내용", "관련", "경우", "포함", "이내", "분량", "참고", "필요", "대학", "사업", "계획", "작성방법", "증빙자료", "증빙"}
    words = re.findall(r"[가-힣A-Za-z]{2,}", instructions or "")
    out: list[str] = []
    for w in words:
        if w in stop or w in out:
            continue
        out.append(w)
        if len(out) >= limit:
            break
    return out


def useful_chunk(text: str) -> bool:
    """재료로 쓸 만한 조각인가 — 목차(「목차」로 시작하거나 짧은 번호 항목만 늘어선 것)·그림 표시뿐인 조각이 아니다."""
    if _TOC.match(text or ""):
        return False
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", text or "")              # 그림 표시(![image](…))는 글이 아니다
    if len(re.sub(r"\s+", "", body)) < 80:
        return False
    head = re.sub(r"\s+", " ", body).strip()[:300]                     # 검색 조각은 앞뒤로 늘어나 있다 — 앞머리로 목차형인지 본다
    items = re.findall(r"(?:^|\s)[IVⅠ-Ⅹ]*\d{0,2}\.\s*[가-힣A-Za-z][^.]{1,14}?(?=\s\S*\d{1,2}\.|\s[IVⅠ-Ⅹ]|$)", head)
    return not (len(items) >= 4 and sum(len(x) for x in items) > 0.5 * len(head))


_UNIT_CUES = [(r"인원|참여|참가|모집|수료|이수", re.compile(r"\d+\s*명")),
              (r"금액|예산|집행|사업비|비용", re.compile(r"\d[\d,]*\s*(?:원|천원|백만원)")),
              (r"일자|일시|기간|일정", re.compile(r"(?:19|20)\d{2}\s*[.년]\s*\d{1,2}"))]


# 표 계산 파일은 값이 든 자료다 — 이름의 「신청서」 로 양식 갈래가 되어도 근거에서 빼지 않는다. 「자료_표지 표지·신청서.xlsx」 가 근거에서 빠져
# 실무담당자·특성화학과를 「확인 필요」 로 두고 소속을 지어 넣었다(12-01 15차에 제목으로 짚을 때만 넣게 했는데 「표지 쪽 자료 엑셀」 로는 못 짚었다, 12-26 v4 1226 요청 3)
_DATA_SHEET = re.compile(r"\.(?:xlsx|xlsm|xls|csv)$", re.I)

class Materials:
    """프로젝트 하나의 재료 창고 — 지난 자료의 절 정렬은 문서마다 한 번만 계산해 둔다."""

    def __init__(self, db, project: dict | None, form_source_ids: set[int], find_relevant, extract_nouns, criteria_chunks: list[dict] | None,
                 scope: dict | None = None, sink: list | None = None, visible=None, criteria_ids=None, form_sources=None,
                 session_id: int | None = None):
        # 이 대화에 올린 첨부도 재료다 — 프로젝트 없는 대화에서 첨부 메모의 예산 내역을 「찾지 못함」 이라 했다(12-02 시나리오 D)
        self.session_id = session_id
        self.visible = visible                 # 문서마다 열람 범위 판정(대화 주인 기준) — 범위 밖 프로젝트 문서는 재료로 쓰지 않는다
        self.scope = scope                     # 문서함 사업 문서 검색(RAG)의 열람 범위 — 없으면 문서함 검색을 하지 않는다
        # 문서함 검색으로 재료에 넣은 문서를 알릴 곳(대화의 근거 목록) — 문서함 패널의 「참고 문서」에 「에이전트가 불러옴」으로 선다
        self.sink = sink
        self.db = db
        self.project = project
        self._form_base = set(form_source_ids)
        # 그때그때 더할 양식 원본 — 한글 작업본이 지난 문서(작년 보고서)에서 왔으면 그 원본(요청 도중 작업본을 만들어도 따라간다)
        self._form_more = form_sources
        self.find_relevant = find_relevant
        self.extract_nouns = extract_nouns
        self.criteria_chunks = criteria_chunks or []
        # 기준 문서(공고·지침) id — 규정 색인(regulation_chunks)에 없는 기준 문서는 사업 문서 색인(doc_chunks)에서 찾는다
        self.criteria_ids = {int(x) for x in (criteria_ids or [])} | {
            int(c["doc_id"]) for c in self.criteria_chunks if c.get("doc_id") is not None}
        self._plans: dict[int, list[dict]] = {}
        self._lib_seen: set = set()
        self._chunks: dict[int, list[dict]] = {}

    @property
    def form_source_ids(self) -> set[int]:
        """양식으로 쓴 원본 문서 — 근거로 쓰지 않는다(지난 해 값이 새 문서에 옮겨지지 않게, 11-11 결과보고서에 작년 참가 사업단 표가 그대로 든 것)."""
        more = set()
        if self._form_more is not None:
            try:
                more = {int(x) for x in (self._form_more() or ())}
            except Exception:
                more = set()
        return self._form_base | more

    def past_docs(self, forms: bool = False) -> list[dict]:
        """근거로 쓸 프로젝트 문서 — 양식 원본은 빼고, 갈래가 양식(form)인 문서도 뺀다. forms=True 면 갈래가 양식인 문서도 넣는다
        (담당자가 제목으로 짚은 자료 — 「자료_표지 표지·신청서」 엑셀이 이름의 「신청서」로 양식 갈래가 되어 근거에서 빠졌다, 12-01 15차)."""
        docs = self.db.list_documents(self.project["sector"], project_id=int(self.project["id"])) if self.project else []
        if self.session_id is not None:
            have = {int(d["id"]) for d in docs}
            for f in self.db.list_files(kind="attachment", session_id=int(self.session_id), limit=30):
                d = self.db.get_document(int(f["doc_id"])) if f.get("doc_id") else None
                if d and int(d["id"]) not in have:
                    have.add(int(d["id"]))
                    docs.append(d)
        if not docs:
            return []
        # 같은 내용을 다시 올려 기존 문서와 연결된 반입은 기존 문서(다 읽은 것)를 재료로 쓴다(read_failure.resolve_linked)
        from zzaimy.app.read_failure import resolve_linked
        docs = resolve_linked(self.db, docs)
        return [d for d in docs if d.get("status") == "reviewed" and int(d["id"]) not in self.form_source_ids
                and (self.visible is None or self.visible(d))
                and (forms or d.get("kind") != "form" or _DATA_SHEET.search(str(d.get("filename") or "")))]

    # ---- 도구 — Writer 가 정한 검색어로 찾는다(context_plan). 열람 범위(scope)는 그대로 ----
    def _hit(self, h: dict, note: str = "") -> dict:
        path = [str(x) for x in (h.get("path") or [])]
        title = h.get("filename") or (path[-1] if path else "") or h.get("reg_title") or "문서"
        title = re.sub(r"\.(hwpx?|pdf|docx?|xlsx?|pptx?)$", "", str(title), flags=re.I)
        return {"title": title[:80], "doc_id": h.get("doc_id"), "chunk_id": h.get("chunk_id") or h.get("id"),
                "text": str(h.get("content") or ""), "note": note}

    def _sink(self, hits: list[dict], origin: str) -> None:
        if self.sink is None:
            return
        for h in hits:
            if h.get("doc_id") is not None and all(x.get("doc_id") != h["doc_id"] for x in self.sink):
                self.sink.append({"title": h["title"], "heading": "", "snippet": h["text"][:160], "doc_id": h["doc_id"],
                                  # 문서함 검색에 스친 문서는 약한 근거 — 답 안 이름 링크에는 쓰되 문서 패널 「참고 문서」에는 올리지 않는다(12-30 점검)
                                  "origin": origin, "weak": origin == "문서함 검색"})

    def search_project(self, query: str, k: int = 4) -> list[dict]:
        sc = self.scope or {}
        ids = {int(d["id"]) for d in self.past_docs()}
        if not ids or sc.get("role") == "student":
            return []
        # 사업 문서 색인에 없는 프로젝트 문서(공고·기본계획 같은 기준 문서)도 있다 — 색인에서 못 찾으면 그 문서 조각에서 찾는다(_search_docs).
        # 색인만 보던 때는 공고·기본계획을 올린 프로젝트에서도 「찾지 못함」이 나와 에이전트가 「공고가 없다」고 되물었다(11-09)
        # 검색어가 올린 문서의 제목을 짚으면(「메모_표지 표지·신청서」 메모) 그 문서 조각을 앞에 — 본문 색인은 제목을 보지 않아
        # 짧은 자료 표·메모가 다른 문서 조각에 밀려 「찾지 못함」으로 되풀이 찾다 멈췄다(12-01 특성화 15차, 20 요청 중 5번)
        named = self._title_hits(query, {int(d["id"]) for d in self.past_docs(forms=True)}, max(1, k // 2))
        seen = {h["chunk_id"] for h in named}
        out = (named + [h for h in self._search_docs(query, ids, k) if h["chunk_id"] not in seen])[:max(k, len(named))]
        self._sink(out, "프로젝트 문서")
        return out

    def named_in(self, text: str) -> list[dict]:
        """요청 글·필드 이름이 짚은 절(「Ⅰ장 1.1 대외 여건 분석」)과 제목이 맞는 프로젝트 자료 — [{doc_id, title}].
        절 번호(1.1·2.3.1)가 글과 제목에 함께 있고 제목 낱말(갈래 표시 「메모_」 「자료_」 뺀 것) 두 개 넘게가 글에 있을 때.
        직접 쓰기(hwp_write)가 이 자료를 읽지 않고 기준 문서만 보고 일반론을 써서(12-07 v4 8번: 메모의 메가프로젝트·인력 수요가 통째로 빠짐)
        쓰기 전에 짚어 주려고 쓴다."""
        from zzaimy.app import storage as _st
        nums = set(re.findall(r"(?<![\d.])\d+(?:\.\d+)+", text or ""))
        if not nums:
            return []
        words = set(re.findall(r"[가-힣A-Za-z]{2,}", text or ""))
        romans = set(re.findall(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+", text or ""))
        out = []
        for d in self.past_docs(forms=True):
            title = _st.title_of(d.get("filename") or "")
            core = re.sub(r"^[^_\s]{1,6}_", "", title)
            tn = set(re.findall(r"(?<![\d.])\d+(?:\.\d+)+", core))
            if not (tn & nums):
                continue
            tr = set(re.findall(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+", core))
            if romans and tr and not (tr & romans):
                continue                                     # 다른 장의 같은 번호(Ⅲ 1.1 을 쓰는데 「Ⅱ 1.1」 자료를 읽으라 함, 12-25 v4 1224b 요청 31)
            tw = set(re.findall(r"[가-힣A-Za-z]{2,}", core))
            if len(tw & words) >= 2:
                out.append({"doc_id": int(d["id"]), "title": title})
        return out

    def section_docs(self, section: str, max_chars: int = 12000) -> list[dict]:
        """쓰려는 절과 제목이 맞는 프로젝트 자료의 글 전체 — 사람이 그 절 자료 파일을 열어 두고 쓰듯 조각 검색·압축 없이 통째로.
        12-06 특성화 원인 분석: 12-01 판은 절마다 검색 조각(500~1500자)만 보고 써 자료 표의 수치 수십 개가 압축에서 빠졌다(정답 수치 재현 40%→18%).
        제목 맞추기는 _title_hits 와 같은 규칙(절 번호가 둘 다 있으면 겹쳐야 하고, 제목 낱말 절반 넘게)이라 맞는 자료가 없으면 빈 목록."""
        from zzaimy.app import grant_search
        if not self.project or (self.scope or {}).get("role") == "student":
            return []
        from zzaimy.app import storage as _st0
        # 「자료_」「메모_」 같은 갈래 머리는 떼고 견준다 — 절 이름에는 그 낱말이 없어 두 낱말 제목이 늘 못 맞았다
        skey = _st0.match_key(section)
        snums = set(re.findall(r"\d+(?:\.\d+)+", section))
        swords = {_st0.match_key(w) for w in (self.extract_nouns(section) or ()) if len(w) >= 2}
        groups: dict[str, list] = {}
        for doc in self.past_docs(forms=True):
            title = _st0.title_of(doc.get("filename") or "")
            core = re.sub(r"^[^_\s]{1,6}_", "", title)
            tnums = set(re.findall(r"\d+(?:\.\d+)+", core))
            if snums and tnums and not (snums & tnums):
                continue
            twords = {_st0.match_key(w) for w in (self.extract_nouns(core) or ()) if len(w) >= 2}
            if not twords:
                continue
            hit = sum(1 for w in twords if w in skey)                       # 제목 낱말 가운데 절 이름에 든 것
            back = sum(1 for w in swords if w in _st0.match_key(core))      # 절 이름 낱말 가운데 제목에 든 것
            ok_fwd = hit >= 2 and hit * 2 > len(twords)
            ok_back = len(swords) >= 1 and back >= max(1, len(swords) - 1) and back * 3 >= len(swords) * 2 and (back >= 2 or bool(snums & tnums))
            if not (ok_fwd or ok_back):
                continue
            sc = hit / len(twords) + back / max(1, len(swords)) + (0.5 if snums & tnums else 0)
            groups.setdefault(_st0.match_key(core), []).append((sc, int(doc["id"])))
        if not groups:
            return []
        # 갈래 머리만 다른 같은 제목(자료_·메모_)은 한 묶음 — 가장 잘 맞는 묶음의 문서를 다
        best = max(groups.values(), key=lambda g: (max(x[0] for x in g), -min(x[1] for x in g)))
        picks = [{"doc_id": d} for _sc, d in sorted(best, key=lambda x: x[1])][:3]
        out = []
        for p in picks[:3]:
            d = int(p["doc_id"])
            texts = []
            for c in self._chunks_of(d):
                if c.get("kind") not in grant_search.TEXT_KINDS:
                    continue
                t = grant_search._text(c)
                if len(re.sub(r"\s+", "", t)) >= 4:
                    texts.append(self.with_figures(t))
            body = "\n".join(texts).strip()
            if body:
                fname = (self.db.get_document(d) or {}).get("filename") or ""
                from zzaimy.app import storage as _st
                out.append({"doc_id": d, "title": _st.title_of(fname), "text": body[:max_chars], "cut": len(body) > max_chars})
        return out

    def _title_hits(self, query: str, ids: set[int], k: int) -> list[dict]:
        """제목이 검색어와 가장 잘 맞는 프로젝트 문서의 앞 조각들 — 제목 낱말 절반 넘게·두 개 이상이 검색어에 있고,
        검색어와 제목 둘 다 절 번호(2.3 같은)가 있으면 번호가 겹치는 문서만. 가장 잘 맞는 문서 하나 — 동점인 문서들이 같은 낱말로 맞고
        검색어에 없는 낱말이 하나뿐이면(「자료_Ⅱ 사업추진 계획 총괄표」·「메모_Ⅱ …」 처럼 갈래 표시만 다른 같은 제목) 그 문서들을 다 앞에 두고,
        다르게 맞은 동점은 본문 검색에 맡긴다(12-06 913 특성화: 자료·메모 동점이라 둘 다 빠져 그림 OCR 문서가 첫머리, 찾기만 12번)."""
        from zzaimy.app import grant_search, storage
        qkey = storage.match_key(query)
        if len(qkey) < 4:
            return []
        qnums = set(re.findall(r"\d+(?:\.\d+)+", query))
        best: list[tuple[float, int, int]] = []
        for d in ids:
            title = storage.title_of((self.db.get_document(d) or {}).get("filename") or "")
            twords = {w for w in (self.extract_nouns(title) or ()) if len(w) >= 2}
            if len(twords) < 2:
                continue
            tnums = set(re.findall(r"\d+(?:\.\d+)+", title))
            if qnums and tnums and not (qnums & tnums):
                continue
            hit = sum(1 for w in twords if storage.match_key(w) in qkey)
            if hit < 2 or hit * 2 <= len(twords):
                continue
            matched = frozenset(storage.match_key(w) for w in twords if storage.match_key(w) in qkey)
            best.append((hit / len(twords), hit, d, matched, len(twords) - hit))
        if not best:
            return []
        best.sort(key=lambda b: (-b[0], -b[1], b[2]))
        top = [b for b in best if b[:2] == best[0][:2]]
        if len(top) > 1 and (len({b[3] for b in top}) > 1 or any(b[4] > 1 for b in top) or len(top) > 3):
            return []
        if k <= 0:                                           # 고른 문서 번호만(section_docs)
            return [{"doc_id": b[2]} for b in top]
        out, per = [], max(1, k // len(top))                 # 몫 k 를 나눈다 — 본문 검색 자리도 남게
        for b in top:
            d = b[2]
            fname = (self.db.get_document(d) or {}).get("filename") or ""
            n = 0
            for c in self._chunks_of(d):
                if c.get("kind") not in grant_search.TEXT_KINDS:
                    continue
                text = grant_search._text(c)
                if len(re.sub(r"\s+", "", text)) < 4:
                    continue
                out.append(self._hit({**c, "content": self.with_figures(text), "doc_id": d, "chunk_id": c.get("id"), "filename": fname}))
                n += 1
                if n >= per:
                    break
        return out

    _FIG = re.compile(r"\[그림\s+([^\]\n]{1,80}?)\]")

    def with_figures(self, text: str, limit: int = 1200) -> str:
        """글 속 [그림 image_001.png] 자리 뒤에 그 그림 파일(이 프로젝트에 따로 올려 글을 읽은 문서)의 글을 붙인다 —
        메모 내용이 그림에만 있으면 자리 표시만 읽혀 「메모 항목을 확보하지 못함」으로 멈췄다(12-01 15차 사업계획 요약본)."""
        refs = self._FIG.findall(text or "")
        if not refs:
            return text
        from zzaimy.app import grant_search, storage
        if not hasattr(self, "_fig_docs"):
            self._fig_docs = {}
            for d in self.past_docs(forms=True):
                for name in (storage.title_of(d.get("filename") or ""), str(d.get("uploaded_as") or "")):
                    key = storage.match_key(re.sub(r"\.(png|jpe?g|gif|bmp|tiff?|webp)$", "", storage.title_of(name), flags=re.I))
                    if key:
                        self._fig_docs.setdefault(key, int(d["id"]))
        out, used = text, 0
        for ref in dict.fromkeys(refs):
            key = storage.match_key(re.sub(r"\.(png|jpe?g|gif|bmp|tiff?|webp)$", "", ref.replace("\\", "").strip(), flags=re.I))
            did = self._fig_docs.get(key)
            if did is None or used >= limit:
                continue
            body = "\n".join(grant_search._text(c) for c in self._chunks_of(did) if c.get("kind") in grant_search.TEXT_KINDS).strip()
            if not body:
                continue
            body = body[:limit - used]
            used += len(body)
            mark = next(m for m in self._FIG.finditer(out) if m.group(1) == ref)
            out = out[:mark.end()] + f"\n(그림 {ref.replace(chr(92), '')} 의 글)\n{body}\n" + out[mark.end():]
        return out

    def search_criteria(self, query: str, k: int = 3) -> list[dict]:
        """기준 문서에서 찾기 — 기준 문서가 어느 색인에 있든(규정 색인 조각, 사업 문서 색인 조각) 그 문서 id 안에서만."""
        out: list[dict] = []
        if self.criteria_chunks:
            from zzaimy.app.responder import rank_criteria_chunks
            ids = sorted({int(c.get("doc_id")) for c in self.criteria_chunks if c.get("doc_id") is not None})
            out = [self._hit(c) for c in rank_criteria_chunks(self.db, query, self.criteria_chunks, ids, top_k=k)][:k]
        in_reg = {int(c["doc_id"]) for c in self.criteria_chunks if c.get("doc_id") is not None}
        rest = {d for d in self.criteria_ids - in_reg if self._may_see(d)}
        if rest and len(out) < k:
            out += self._search_docs(query, rest, k - len(out))
        return out

    def _may_see(self, doc_id: int) -> bool:
        if self.visible is None:
            return True
        doc = self.db.get_document(doc_id)
        return bool(doc) and bool(self.visible(doc))

    def _search_docs(self, query: str, ids: set[int], k: int) -> list[dict]:
        """사업 문서 색인에서 정한 문서들만 — 하이브리드 검색(열람 범위 그대로) 뒤, 없으면 그 문서 조각의 낱말 겹침으로."""
        sc = self.scope or {}
        if sc.get("role") == "student":
            return []
        hits: list[dict] = []
        try:
            from zzaimy.app import grant_search
            hits = [h for h in grant_search.search(self.db, query, k=k + 10, user=sc.get("user"), prefer_docs=ids,
                                                     depts=sc.get("grant_depts"))["hits"] if int(h.get("doc_id") or 0) in ids]
        except Exception:
            hits = []
        if not hits:
            words = {w for w in (self.extract_nouns(query) or ()) if len(w) >= 2}
            scored = []
            for d in sorted(ids):
                fname = (self.db.get_document(d) or {}).get("filename") or ""
                for c in self._chunks_of(d):
                    text = str(c.get("content") or "")
                    n = sum(1 for w in words if w in text)
                    if n:
                        scored.append((-n, d, {**c, "doc_id": d, "chunk_id": c.get("id"), "filename": fname}))
            hits = [c for _n, _d, c in sorted(scored, key=lambda x: (x[0], x[1]))]
        return [self._hit(h) for h in hits if useful_chunk(h.get("content") or "")][:k]

    def search_library(self, query: str, k: int = 4) -> list[dict]:
        sc = self.scope
        if not sc or sc.get("role") == "student" or sc.get("grant") is False:
            return []
        from zzaimy.app import grant_search
        own = {int(d["id"]) for d in self.past_docs()} | set(self.form_source_ids)
        out = []
        for h in grant_search.search(self.db, query, k=k + 4, user=sc.get("user"), depts=sc.get("grant_depts"))["hits"]:
            if int(h.get("doc_id") or 0) in own or not useful_chunk(h.get("content") or ""):
                continue
            hit = self._hit(h)
            if self._other_institution(f"{hit['title']} {hit['text'][:300]}"):
                hit["note"] = "다른 기관 자료: 짜임새만 참고, 수치·기관명 옮기지 않기"
            elif self.project:
                # 40차 B 한번에: 「향후 계획」 근거가 모자라 다른 사업(반려동물·팻테크)의 교내 계획서 문장과 출처 조각이 그대로 옮겨졌다.
                # 같은 사업의 지난 문서일 수도 있어 막지 않는다 — 문서 이름으로 27B 가 가린다
                hit["note"] = "문서함 자료(이 프로젝트에 올린 문서 아님): 문서 이름이 이 사업과 다르면 짜임새만 참고, 내용·수치·기관명 옮기지 않기"
            out.append(hit)
            if len(out) >= k:
                break
        self._sink(out, "문서함 검색")
        return out

    def number_evidence(self) -> list[dict]:
        """수치 대조용 근거 — 프로젝트 원본 문서의 조각 전체(재료로 건넨 발췌만 보면 원문에 있는 수치도 「근거 없음」으로 가려진다).
        모델에게 건네지 않는다(수치 대조기만 쓴다). 대조에는 글자만 쓰므로 조각 글만 돌려준다."""
        if not hasattr(self, "_num_ev"):
            out: list[dict] = []
            for d in self.past_docs()[:12]:
                out += [{"content": str(c.get("content") or "")} for c in self._chunks_of(int(d["id"]))]
            self._num_ev = out
        return self._num_ev

    def figure_mentions(self, names: list[str]) -> dict[str, list[str]]:
        """그림 파일 이름(확장자 뺀 「image_004」)이 글에 나오는 자료 제목 — 「4-4 사진: 선포식 image_004·image_005」 처럼 자료가 그림 자리를
        짚어 두었는데 search 로 「image_004」 를 찾으면 그림 문서만 걸려 그림 속 글(「총장 영남이공대학교」)로 「1. 대학 현황」 에 넣었다
        (12-26 v4 1226 요청 2). 그림 문서 자신은 빼고, 요청 하나에 한 번만 센다."""
        if getattr(self, "_fig_mentions", None) is not None:
            return self._fig_mentions
        stems = {}
        for n in names:
            st = re.sub(r"\.(png|jpe?g|gif|bmp|tiff?|webp)$", "", str(n), flags=re.I).strip()
            if len(st) >= 4:
                stems[n] = re.compile(r"(?<![0-9A-Za-z])" + re.escape(st).replace("_", "[_ ]?") + r"(?![0-9])", re.I)
        out: dict[str, list[str]] = {}
        from zzaimy.app import storage
        for d in self.past_docs(forms=True)[:200]:
            fn = str(d.get("filename") or "")
            if re.search(r"\.(png|jpe?g|gif|bmp|tiff?|webp)$", fn, re.I):
                continue
            body = "\n".join(str(c.get("content") or "") for c in self._chunks_of(int(d["id"])))
            for n, rx in stems.items():
                if rx.search(body):
                    out.setdefault(n, []).append(storage.title_of(fn))
        self._fig_mentions = out
        return out

    def _chunks_of(self, doc_id: int) -> list[dict]:
        if doc_id not in self._chunks:
            self._chunks[doc_id] = self.db.list_doc_chunks(doc_id)
        return self._chunks[doc_id]

    def aligned(self, doc: dict, info: dict, section: dict, budget: int) -> str:
        did = int(doc["id"])
        if did not in self._plans:
            self._plans[did] = section_context.plan(info["sections"], self._chunks_of(did))
        return section_context.context_for(section, self._plans[did], budget=budget)

    def keyword_hits(self, doc: dict, query: str, limit: int = 3) -> list[str]:
        from zzaimy.app.chunk_path import attach_paths

        nouns = self.extract_nouns(query)
        if not nouns:
            return []
        # 단위 가산 — 표 머리말의 「인원」「금액」「일자」는 원문에서 「101명」「3,000천원」「2024. 10. 29.」 같은 숫자+단위로만 나온다
        units = [rx for key, rx in _UNIT_CUES if re.search(key, query)]
        scored = []
        for ch in attach_paths(self._chunks_of(int(doc["id"]))):
            text = ch.get("content") or ""
            if ch.get("kind") == "table":
                try:
                    import json
                    text = json.loads(text).get("text") or text
                except Exception:
                    pass
            hit = len(nouns & self.extract_nouns(text[:1500]))
            hit += sum(1 for rx in units if rx.search(text[:1500]))
            if hit:
                where = ch.get("path_text") or ""
                scored.append((hit, (f"[{where}] " if where else "") + text))      # 어느 절의 글인지 모델이 알게(제목 계층)
        scored.sort(key=lambda x: -x[0])
        return [t[:560] for _h, t in scored[:limit]]

    def for_section(self, info: dict, section: dict, command: str, title_of, budget: int = 3500) -> dict:
        instructions = section_text(info, section)
        query = f"{section.get('heading', '')} {' '.join(instruction_keywords(instructions))} {command}"
        criteria: list[dict] = []
        try:
            if self.criteria_chunks:
                criteria = self.find_relevant(self.db, query, top_k=5, chunks=self.criteria_chunks)
        except Exception:
            criteria = []
        past: list[dict] = []
        rules = doc_guides(info)
        from zzaimy.ingest.gdocs_templates import EVENT_RECORD_RULE
        event = EVENT_RECORD_RULE[:20] in rules
        for d in self.past_docs():
            title = title_of(d.get("filename") or "")
            text = self.aligned(d, info, section, budget)
            how = "같은 절"
            if not text:
                # 한 번의 기록 문서는 프로젝트 자료가 곧 근거다 — 조각을 더 넓게(문서함 검색 재료는 주지 않으므로)
                hits = self.keyword_hits(d, query, limit=6 if event else 3)
                text = "\n---\n".join(hits)
                how = "낱말 겹침"
            if text.strip():
                past.append({"title": title, "how": how, "text": text})
        if not event:
            past += self.library_hits(section, query)
        # 한 번의 회의·운영 기록이면 문서함 검색 재료를 주지 않는다 — 다른 회의·회차의 값이 새 기록에 옮겨지기 쉽다(프로젝트 문서·규정만)
        gap_hint = ""
        try:                                                    # 지난 작성에서 이 절이 비었던 까닭(fill_gaps) — 재료 맨 앞에
            from zzaimy.app import fill_gaps
            gap_hint = fill_gaps.context_hint(Path(str(getattr(self.db, "path", "") or ".")).parent, section.get("heading", ""))
        except Exception:
            gap_hint = ""
        return {"instructions": instructions, "criteria": criteria, "past": past, "doc_rules": rules,
                "placeholder": placeholder_parent(info, section), "gap_hint": gap_hint}

    def _other_institution(self, text: str) -> bool:
        """글에 우리 대학이 아닌 대학 이름이 나오는가 — 기관 정보의 대학명과 견준다(모르면 판단하지 않는다)."""
        from zzaimy.app import institution

        if not hasattr(self, "_ours"):
            try:
                self._ours = (institution.facts(self.db).get("대학명") or "").replace(" ", "")
            except Exception:
                self._ours = ""
        if not self._ours:
            return False
        names = {m.replace(" ", "") for m in institution._UNI.findall(text or "") if m not in institution._GENERIC}
        return any(n and n != self._ours and n not in self._ours and self._ours not in n for n in names)

    def library_hits(self, section: dict, query: str, k: int = 3) -> list[dict]:
        """문서함 전체의 사업 문서(같은 사업의 지난 계획서·실적보고서 …)에서 이 절에 맞는 조각 — 그래프로 사업·연차를 좁히는 사업 문서 RAG.
        프로젝트에 올린 문서만으로는 지난 자료가 모자랄 때가 많아 문서함 전체로 넓힌다. 열람 범위(scope)를 따른다."""
        sc = self.scope
        if not sc or sc.get("role") == "student" or sc.get("grant") is False:
            return []
        try:
            from zzaimy.app import grant_search
            pname = (self.project or {}).get("name", "")
            q = f"{pname} {section.get('heading', '')} {query}"[:400]
            own = {int(d["id"]) for d in self.past_docs()}
            hits = [dict(h, how="문서함 검색") for h in grant_search.search(self.db, q, k=k + 2, user=sc.get("user"), depts=sc.get("grant_depts"))["hits"]]
            if _REPORT_NAME.search(pname):
                # 실적·결과보고서는 같은 사업·연차 계획서와 견주어 쓴다 — 계획서도 따로 찾아 앞에 둔다(없으면 「계획 대비 실적」 같은 절을 못 쓴다)
                from zzaimy.ingest.gdocs_templates import plan_counterpart
                plan_name = _REPORT_NAME.sub("계획서", pname)
                # 계획서의 짝 절(「추진과제」「성과지표」「사업비」)을 「」로 묶어 그래프 절로 바로 찾는다 — 보고서 절 제목으로는 계획서에서 못 찾는다.
                # 후보를 앞에서부터, 그래프 절이 걸린 첫 이름을 쓴다. 보고서 절 제목은 넣지 않는다(갈래가 보고서로도 넓어진다)
                cps = plan_counterpart(section.get("heading", ""))
                plan_hits, cp = [], ""
                for cand in cps:
                    res = grant_search.search(self.db, f"{plan_name} 「{cand}」"[:400], k=4, user=sc.get("user"), depts=sc.get("grant_depts"))
                    if any(st.startswith("[그래프 절]") for st in res.get("steps", [])):
                        plan_hits, cp = res["hits"], cand
                        break
                if not plan_hits:
                    q2 = f"{plan_name} {section.get('heading', '')} {query}"[:400]
                    plan_hits = grant_search.search(self.db, q2, k=3, user=sc.get("user"), depts=sc.get("grant_depts"))["hits"]
                hits = [dict(h, how="문서함 검색(같은 연차 계획서)") for h in plan_hits[:3 if cp else 2]] + hits
        except Exception:
            return []
        out = []
        for h in hits:
            if int(h["doc_id"]) in own or int(h["doc_id"]) in self.form_source_ids:
                continue
            text = h.get("content") or ""
            cid = h.get("chunk_id")
            if not useful_chunk(text) or (cid is not None and cid in self._lib_seen):
                continue                                  # 목차·그림 표시뿐인 조각, 앞 절에 이미 준 조각은 뺀다(같은 조각이 모든 절 1순위로 오르지 않게)
            if cid is not None:
                self._lib_seen.add(cid)
            path = [str(x) for x in (h.get("path") or [])]
            title = re.sub(r"\.(hwpx?|pdf|docx?|xlsx?|pptx?)$", "", path[-1] if path else "문서", flags=re.I)
            where = " > ".join(path[:-1])[-60:]
            how = (h.get("how") or "문서함 검색") + (f" · {where}" if where else "")
            if self._other_institution(f"{title} {where} {text[:300]}"):
                # 다른 대학의 계획서 — 짜임새만 참고(수치·기관명이 우리 계획서로 옮겨지지 않게)
                how += " · 다른 기관 자료: 구성·표 짜임새만 참고하고 수치·기관명·사업명은 옮기지 않는다"
            out.append({"title": title[:80], "how": how, "text": (h.get("content") or "")[:700]})
            if self.sink is not None and h.get("doc_id") is not None and all(x.get("doc_id") != h["doc_id"] for x in self.sink):
                self.sink.append({"title": title[:80], "heading": where, "snippet": text[:160], "doc_id": h.get("doc_id"),
                                  "origin": "문서함 검색", "weak": False})
            if len(out) >= k + (2 if _REPORT_NAME.search((self.project or {}).get("name", "")) else 0):
                break
        return out


def doc_guides(info: dict) -> str:
    """문서 전체 지침 — 첫 절 앞(앞머리·표지)의 작성 지침 문단(공통 양식의 「작성 지침 — …」: 개조식 기호·문체·지침 지우기).
    절 재료에는 그 절의 지침만 들어가므로 문서 전체 규칙(개조식)을 따로 모아 붙인다(없으면 초안이 서술형 문단이 된다)."""
    from zzaimy.ingest.gdocs import GUIDE_PREFIX

    head = next((s for s in info.get("sections", []) if s.get("level", 9) >= 1), None)
    lines = []
    for s in info.get("sections", []):
        if s is head:
            break
        lines += [ln.strip() for ln in (s.get("text") or "").split("\n") if ln.strip().startswith(GUIDE_PREFIX.strip())]
    return "\n".join(lines)[:800]


def is_event_record(info: dict) -> bool:
    """한 번의 회의·운영을 적는 기록 문서(공통 양식 회의록·결과보고서)인가 — 문서 규칙의 EVENT_RECORD_RULE 로 안다."""
    from zzaimy.ingest.gdocs_templates import EVENT_RECORD_RULE
    return EVENT_RECORD_RULE[:20] in doc_guides(info)


def needed_sources(info: dict) -> list[str]:
    """아직 빈 절들의 작성 지침 「근거 — …」를 모아 자료 이름 목록으로(중복 없이, 나온 순서대로)."""
    from zzaimy.app.fill_gaps import _SRC
    out: list[str] = []
    for s in sorted(info.get("sections", []), key=lambda x: x.get("start", 0)):
        if not (writable(s) and is_unfilled(s)):
            continue
        for m in _SRC.finditer(s.get("text") or ""):
            for piece in re.split(r"[,，、]\s*", m.group(1)):
                # 「회의 소집 공문·참석자 서명부」는 둘, 「위원회 규정의 구성·정족수」는 한 자료의 부분들 — 나눈 조각이 모두 네 글자 이상일 때만 나눈다
                parts = piece.split("·")
                for item in (parts if all(len(x.replace(" ", "")) >= 4 for x in parts) else [piece]):
                    item = item.strip(" .")
                    if len(item) >= 2 and item not in out:
                        out.append(item)
    return out


def placeholder_parent(info: dict, section: dict) -> str:
    """이 절이 딸린 상위 제목 가운데 자리 표시(○○)가 남은 것(「1. (추진 과제 1) ○○○○」) — 없으면 빈 문자열.
    절 작성 에이전트는 지금 쓰는 절만 보아 위 제목의 자리 표시를 그대로 두기 쉬워 재료에 짚어 준다."""
    secs = sorted(info.get("sections", []), key=lambda s: s.get("start", 0))
    lvl = int(section.get("level") or 9)
    last: dict[int, dict] = {}                                 # 단계마다 지금 열려 있는 제목
    for s in secs:
        if int(s.get("start", 0)) >= int(section.get("start", 0)):
            break
        sl = int(s.get("level") or 9)
        last = {k: v for k, v in last.items() if k < sl}
        last[sl] = s
    for sl in sorted((k for k in last if k < lvl), reverse=True):    # 가까운 위 제목부터
        if "○○" in (last[sl].get("heading") or ""):
            return last[sl]["heading"]
    return ""


_COMMAND_ONLY = re.compile(r"^(?:다음|이어서|다시|방금|아까|이)\s.*(?:절|써|작성)|^.{0,25}(?:써\s*줘|작성해\s*줘|만들어\s*줘|해\s*줘)\.?$")


def conversation_intent(history: list[dict], keep: int = 4, each: int = 500) -> str:
    """담당자가 대화에서 밝힌 방향(전략·참여 주체·강조점) — 절 작성 모델은 대화 기록을 받지 않아 첫 요청에서 밝힌 협력 기관·
    참여 학과 같은 방향이 절에 빠지기 쉽다. 짧은 명령·첨부 표시는 빼고 최근 몇 개만. 방향일 뿐 수치·사실의 근거가 아니다."""
    out = []
    for m_ in history or []:
        if m_.get("role") != "user":
            continue
        text = "\n".join(ln for ln in (m_.get("content") or "").splitlines() if not ln.startswith("[첨부")).strip()
        if len(text) < 20 or _COMMAND_ONLY.search(text):
            continue
        out.append(text[:each])
    return "\n---\n".join(out[-keep:])


def render_materials(m: dict, institution: dict | None = None) -> str:
    lines: list[str] = []
    if m.get("intent"):
        lines.append("[담당자가 대화에서 밝힌 방향 — 사업 전략·참여 주체·강조점. 이 방향에 맞춰 쓰되, 수치·사실은 아래 근거 자료에 있는 것만 쓴다]\n"
                     + m["intent"])
    if m.get("gathered"):
        lines.append(m["gathered"])
    if m.get("gap_hint"):
        lines.append("[지난 작성에서 이 절이 빈 까닭]\n" + m["gap_hint"])
    if m.get("placeholder"):
        lines.append(f"[채울 자리 표시 제목] 「{m['placeholder']}」 — 이 절을 쓰면서 그 제목도 replace(old=제목 전체, text=같은 번호·괄호 + "
                     "재료에 있는 실제 과제·안건 이름)로 채운다. 재료에서 이름을 알 수 없으면 그대로 둔다.")
    if m.get("doc_rules"):
        lines.append("[문서 전체 작성 규칙 — 모든 절에 적용(문체·기호)]\n" + m["doc_rules"])
    if m.get("instructions"):
        lines.append("[이 절의 양식 안내·작성방법]\n" + m["instructions"][:2500])
    crit = m.get("criteria") or []
    if crit:
        lines.append("[평가지표·공고·기본계획 근거]\n" + "\n".join(
            f"- ({c.get('reg_title') or ''}) {str(c.get('content') or '')[:400]}" for c in crit[:5]))
    past = m.get("past") or []
    if past:
        blocks = [f"《{p['title']}》 ({p['how']})\n{p['text']}" for p in past]
        lines.append("[문서함의 지난 사업 자료 — 이 절과 관련된 부분. 출처를 달 때는 《 》 안의 문서 제목만 쓴다 — 재료에 없는 문서 이름을 지어내지 않는다]\n"
                     + "\n\n".join(blocks))
    if institution:
        known = [f"{k}: {v}" for k, v in institution.items() if v]
        if known:
            lines.append("[담당자가 알려 준 값·기관 정보]\n" + "\n".join(known))
    return "\n\n".join(lines)


def subsections(info: dict, section: dict) -> list[dict]:
    """절에 딸린 소제목 절들 — 양식이 준 뼈대(1. 대외여건 분석 → 1) 지역 동향 …). 다음 본문 절(번호 두 마디 이상) 앞까지."""
    secs = sorted(info.get("sections", []), key=lambda s: s.get("start", 0))
    out: list[dict] = []
    seen = False
    for s in secs:
        if s is section or (s.get("index") == section.get("index") and s.get("heading") == section.get("heading")):
            seen = True
            continue
        if not seen:
            continue
        if writable(s) or s.get("level", 9) <= 1:
            break
        out.append(s)
    return out


def family_text(info: dict, section: dict) -> str:
    """절 본문 + 소제목 절들의 글(절 번호를 앞에 붙여 모델이 어느 절에 넣을지 고를 수 있게)."""
    parts = [section_text(info, section)]
    for s in subsections(info, section):
        parts.append(f"[절 {s['index']}] " + (section_text(info, s) or s.get("heading", "")))
    return "\n".join(p for p in parts if p)


_NUM_TOKEN = re.compile(r"\d[\d,.]*\s*(?:%|억|만|천|백|명|개|건|년|월|일|점|호|회|시간|학점|과목|원)?")
_TERM_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9+·\-]{2,}|[가-힣]{2,}(?:추진단|대학|센터|위원회|사업단|플랫폼|시스템|아카데미|랩|스쿨|모델|트랙|프로그램)")


_JUNK = re.compile(r"^(?:BIN\d+|IMG\d+|image\d+|0\d{3,}|png|jpg|jpeg|gif|bmp|pdf|hwp|docx?)$", re.I)      # 그림 참조·파일 확장자·0으로 시작하는 번호


def key_facts(text: str) -> tuple[set[str], set[str]]:
    """정답지의 '핵심 사실' — 수치(단위 포함)와 고유명사꼴 낱말(영문 약어·기관·조직 이름). 채점의 기준."""
    nums = {re.sub(r"[^0-9A-Za-z가-힣%]", "", m.group(0)) for m in _NUM_TOKEN.finditer(text or "")}
    # 단위 없는 한두 자리 수(표의 행 번호·쪽수)와 0 만의 수는 사실이 아니다
    nums = {n for n in nums if any(ch.isdigit() for ch in n) and not _JUNK.match(n)
            and not (n.isdigit() and (len(n) <= 2 or set(n) == {"0"}))}
    terms = {t for t in (m.group(0) for m in _TERM_TOKEN.finditer(text or "")) if not _JUNK.match(t)}
    return nums, terms


def score_against_reference(draft: str, reference: str) -> dict:
    """초안이 정답지의 핵심 사실을 얼마나 담았나 — {covered, total, ratio, missing:[...]} (수치·고유명사 기준, 0~1)."""
    nums, terms = key_facts(reference)
    facts = nums | terms
    if not facts:
        return {"covered": 0, "total": 0, "ratio": None, "missing": []}
    body = re.sub(r"[^0-9A-Za-z가-힣%+·\-]", "", draft or "")
    hit = {f for f in facts if f in body}
    missing = sorted(facts - hit, key=lambda x: (x in terms, x))[:12]
    return {"covered": len(hit), "total": len(facts), "ratio": round(len(hit) / len(facts), 2), "missing": missing}
