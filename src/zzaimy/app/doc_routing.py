"""문서가 들어올 때 갈래와 보관 위치를 스스로 정한다.

왜 필요한가. 담당자가 문서마다 갈래를 고르는 방식은 수백 건에서 성립하지 않는다.
반입할 때 고정값을 넣으면 대부분이 한 갈래로 몰려 갈래로 무엇도 가를 수 없다.

어떻게 정하는가. 두 가지를 쓴다.

1. 갈래는 문서의 생김새로 본다. 조문 머리(제N조)가 줄지어 있으면 규정이고,
   신청 기간·지원 규모 같은 공고의 뼈대가 있으면 공고다. 글자층이 없어 판독을
   거친 것은 추출 문서다. 어느 쪽도 아니면 일반 행정으로 둔다.
2. 영역은 이미 분류된 문서에서 배운다. 낱말을 손으로 나열하지 않고, 지금
   저장소에 있는 문서의 이름과 본문을 보고 어떤 말이 어느 영역에 치우치는지
   센다. 새 문서가 들어오면 그 치우침으로 고른다. 자료가 늘면 판단도 같이 넓어진다.
   이름만 보면 `law01.pdf` 처럼 뜻 없는 이름에서 틀린다. 그래서 본문도 함께 본다.

확신이 없으면 고르지 않는다. 억지로 붙인 갈래는 없느니만 못하다.
"""
from __future__ import annotations

import math
import os
import re
import time
from collections import Counter, defaultdict

_WORD = re.compile(r"[0-9A-Za-z가-힣]{2,}")
_EXT_RE = re.compile(r"\.(hwpx?|pdf|docx?|xlsx?|pptx?|jpe?g|png|txt|md)$", re.I)
_ARTICLE = re.compile(r"제\s*\d+\s*조")

# 경계값 — 낮출수록 더 자주 고른다. 근거는 주석에 남긴다.
ARTICLE_MIN = 3          # 조문 머리가 이만큼 나오면 규정으로 본다
SECTOR_MIN_DOCS = 8      # 이보다 적게 분류돼 있으면 배울 것이 없다
SECTOR_MARGIN = 1.25     # 으뜸이 버금보다 이만큼 앞서야 고른다


def _terms(text: str) -> set[str]:
    return set(_WORD.findall(text or ""))


BODY_CHARS = 1500        # 본문에서 볼 앞부분 — 앞머리에 문서 성격이 드러난다


def _doc_words(db, doc: dict) -> set[str]:
    """이름과 본문 앞부분의 낱말. 이름이 뜻 없어도 본문으로 가려낸다."""
    words = _terms(doc.get("filename") or "")
    body: list[str] = []
    total = 0
    for c in db.list_doc_chunks(doc["id"]):
        t = (c.get("content") or "").strip()
        if not t or t.startswith("{"):        # 표는 JSON 이라 낱말로 쓰지 않는다
            continue
        body.append(t)
        total += len(t)
        if total >= BODY_CHARS:
            break
    return words | _terms(" ".join(body)[:BODY_CHARS])


_LEARNED: dict = {}                     # {db 식별: (문서·영역 지문, 무게)} — 같은 문서 모음이면 다시 배우지 않는다


LEARN_TTL_S = float(os.environ.get("ZZAIMY_SECTOR_LEARN_TTL_S", "600"))


def learn_sectors(db) -> dict[str, dict[str, float]]:
    """이미 분류된 문서에서 낱말별 영역 치우침을 배운다.

    한 영역에만 나오는 말일수록 크게 친다. 모든 영역에 나오는 말은 신호가 아니다.
    분류된 문서(번호·영역)가 그대로면 앞서 배운 무게를 쓴다 — 11-25 운영 측정: 묶음 반입 27건마다 모든 문서 본문을
    다시 읽어 배우느라 반입 동안 서버 전체가 느려졌다(편집기 명령 확인 중앙값 1.8초).
    """
    hit = _LEARNED.get(id(db))
    if hit and len(hit) > 2 and time.monotonic() - hit[2] < LEARN_TTL_S:
        # 12-09 운영 측정: 반입 뒤처리(_auto_route)가 문서마다 전체 문서 목록(3만여 건)을 읽어 지문을 셈 — 20초 표본의 40%.
        # 몇 건 늘어도 무게는 거의 그대로라 LEARN_TTL_S 안에는 목록을 다시 읽지 않는다
        return hit[1]
    docs = list(db.list_documents())
    finger = hash(tuple(sorted((int(d.get("id") or 0), d.get("sector") or "", d.get("filename") or "") for d in docs if d.get("sector"))))
    if hit and hit[0] == finger:
        _LEARNED[id(db)] = (finger, hit[1], time.monotonic())
        return hit[1]
    weights = _learn(db, docs)
    _LEARNED[id(db)] = (finger, weights, time.monotonic())
    return weights


def _learn(db, docs: list) -> dict[str, dict[str, float]]:
    by_sector: dict[str, Counter] = defaultdict(Counter)
    doc_freq: Counter = Counter()
    n_docs = 0
    for d in docs:
        sector = d.get("sector") or ""
        if not sector:
            continue
        words = _doc_words(db, d)
        if not words:
            continue
        n_docs += 1
        by_sector[sector].update(words)
        doc_freq.update(words)
    if n_docs < SECTOR_MIN_DOCS:
        return {}
    weights: dict[str, dict[str, float]] = {}
    for sector, counts in by_sector.items():
        total = sum(counts.values()) or 1
        w: dict[str, float] = {}
        for word, n in counts.items():
            idf = math.log(1 + n_docs / max(doc_freq[word], 1))
            w[word] = (n / total) * idf
        weights[sector] = w
    return weights


def guess_sector(db, filename: str, weights: dict | None = None,
                 text: str = "") -> tuple[str, str]:
    """이름과 본문을 보고 영역을 고른다. 확신이 없으면 ("", 사유)."""
    weights = learn_sectors(db) if weights is None else weights
    if not weights:
        return "", "분류된 문서가 적어 배울 것이 없습니다"
    words = _terms(filename) | _terms((text or "")[:BODY_CHARS])
    if not words:
        return "", "이름과 본문에서 쓸 말을 찾지 못했습니다"
    scored = sorted(
        ((sum(w.get(x, 0.0) for x in words), sector) for sector, w in weights.items()),
        reverse=True,
    )
    if not scored or scored[0][0] <= 0:
        return "", "어느 영역과도 겹치지 않습니다"
    best, runner = scored[0], (scored[1] if len(scored) > 1 else (0.0, ""))
    if runner[0] > 0 and best[0] < runner[0] * SECTOR_MARGIN:
        return "", f"「{best[1]}」과 「{runner[1]}」이 비슷해 정하지 못했습니다"
    return best[1], f"이름이 「{best[1]}」 문서들과 닮았습니다"


def guess_doc_type(text: str, identity: dict | None = None,
                   scanned: bool = False) -> tuple[str, str]:
    """생김새로 갈래를 고른다. 돌려주는 것은 (갈래, 이유)."""
    body = text or ""
    if scanned:
        return "ocr", "글자층이 없어 판독을 거친 문서입니다"
    articles = len(_ARTICLE.findall(body))
    if articles >= ARTICLE_MIN:
        return "regulation", f"조문 머리가 {articles}번 나옵니다"
    ident = identity or {}
    marks = [k for k in ("period", "scale", "target") if (ident.get(k) or "").strip()]
    if (ident.get("program") or "").strip() and len(marks) >= 2:
        return "grant", "사업 이름과 신청 조건이 함께 있습니다"
    return "auto", "규정이나 공고의 뼈대가 보이지 않습니다"


# 서류 갈래 — 처리 경로(doc_type)와 별개로 문서가 어떤 서류인지. 화면 표시와 연관(공고↔양식↔계획서)에 쓴다.
KINDS = {
    "announcement": "공고", "form": "양식", "plan": "계획서", "basic_plan": "기본계획", "report": "결과보고서",
    "regulation": "규정", "guideline": "지침·매뉴얼", "criteria": "심사·평가 기준", "notice": "안내문",
    "table": "표·현황", "certificate": "증명·등록증",
    # 갈래 미정 문서 표본에서 드러난 일반 서류 종류
    "evidence": "증빙·회계 서류", "curriculum": "교육과정·교과", "minutes": "회의 자료", "promo": "홍보물",
    "drawing": "도면", "personal": "개인 제출물",
    # 기관 사이 역할·의무를 약속한 문서(산학 협약서·채용 약정서·업무협약) — 돈이 오간 증빙(evidence)과 다르다(검색·그래프에 남는다)
    "agreement": "협약·약정서",
    # 사업 분류(graph/programs.classify)가 제목의 「평가 결과·종합의견」으로 붙이는 갈래 — 원본 관리·라이브러리가 같은 이름을 쓴다
    "evaluation": "평가 결과",
}
# 검색·그래프에서 빼는 갈래 — 지출·계약 증빙은 절대 규칙 11 의 범위 밖 계열(폴더 이름 필터를 빠져나온 것).
# 문서함(라이브러리)에는 남는다. 되돌리려면 ZZAIMY_EXCLUDE_KINDS= (빈 값).
def excluded_kinds() -> tuple[str, ...]:
    import os
    raw = os.environ.get("ZZAIMY_EXCLUDE_KINDS", "evidence")
    return tuple(k.strip() for k in raw.split(",") if k.strip())


# 제목·본문의 낱말 단서 — 특정 문서가 아니라 서류 종류에 붙는 일반 낱말이다(하드코딩 금지 규칙과 충돌하지 않는다)
_KIND_CUES = {
    "regulation": r"학칙|규정|규칙|세칙|규약|내규|정관|조례|회칙|헌장",
    "certificate": r"등록증|증명서|확인서|인증서|허가증|면허증",
    "form": r"신청서|확약서|동의서|서약서|정의서|양식|서식|신고서|원서|위임서|제출서|이력서|추천서|"
            r"(?:복학|휴학|자퇴|퇴학|전과|입학|편입|재입학|사직|휴직|복직|출원)원$",
    "announcement": r"공고|모집|공모|제안요청|입찰",
    "basic_plan": r"기본\s*계획|시행\s*계획|추진\s*계획|운영\s*계획",     # 사업의 틀을 정하는 기준 문서 — 우리가 쓰는 '계획서'와 다르다
    "plan": r"계획",
    "table": r"편성표|현황|내역|목록|일람|명단|시간표|일정표|배정표",
    "report": r"결과보고|성과보고|실적보고|결과 보고|최종보고|보고서|보고$",
    "guideline": r"지침|매뉴얼|안내서|가이드|요령|편람|길라잡이|처리기준|업무기준|운영기준|처리 기준",
    "criteria": r"심사기준|평가기준|평가지표|배점|채점|심사표|평가표",
    # 지출·계약 증빙(절대 규칙 11 의 범위 밖 계열) — 폴더 이름으로 못 거른 것을 서류 이름으로 알아본다
    "evidence": r"견적서|통장\s*사본|사업자\s*(?:등록증)?\s*사본|거래\s*명세|세금\s*계산서|영수증|입금표|송금|청구서|납품서|"
                r"검수\s*조서|지출\s*결의|계약서|구매\s*요청",
    "agreement": r"협약서|약정서|업무\s*협약|협정서|MOU",
    "curriculum": r"교과\s*과정|교육\s*과정|강의\s*계획|교안|커리큘럼|이수\s*체계",
    "minutes": r"회의록|회의\s*자료|회의\s*결과|협의회\s*자료|위원회\s*자료",
    "promo": r"리플[렛릿]|브로[슈셔]어?|포스터|홍보물|카드\s*뉴스|현수막|팸플릿|홍보\s*자료",
    "drawing": r"도면|평면도|입면도|단면도|배치도|설계도",
    "personal": r"수기|소감문|자기\s*소개서|포트폴리오|참가\s*후기|활동\s*일지",
    "notice": r"안내|공지|알림|확인사항|유의사항|이벤트|박람회|축제|체험|캠페인|참여방법|관광|예매|입장권|페스타|페스티벌|공연|마라톤",
}
_KIND_ORDER = ("regulation", "agreement", "evidence", "certificate", "form", "report", "criteria", "announcement", "guideline", "basic_plan", "plan",
               "minutes", "curriculum", "drawing", "promo", "personal", "table", "notice")
# '-원'으로 끝나는 서류 이름은 신청 서식이다(복학원·재입학원·학점취소원). 기관 이름의 '원'은 아니다.
_WON_FORM = re.compile(r"[가-힣()/]{2,}원$")
_WON_NOT = re.compile(r"(대학원|연구원|학원|병원|위원|직원|회원|공무원|기관원|법원|의원)$")
# 양식의 결재란 — '결재 … 담당 … 팀장' 이 앞머리에 있으면 서식이다
_APPROVAL = re.compile(r"결\s*재.{0,60}담\s*당.{0,60}(팀\s*장|과\s*장|처\s*장)", re.S)
_NOTICE_BODY = re.compile(r"신청\s*(?:하세요|안내|기간|접수|방법)|접수\s*(?:기간|기한)|이벤트\s*기간|공모\s*일정|행사\s*(?:일정|기간)|특강|"
                          r"지원\s*(?:방법|시기|대상)|참여\s*방법|선착순|참가\s*(?:신청|접수|비)|신청하기")
# 홍보물의 뼈대 — 기간·장소·대상이 앞머리에 같이 있으면 안내문이다
_POSTER = re.compile(r"기간.{0,80}장소.{0,80}대상|대상.{0,80}기간", re.S)
# 양식의 몸 — 빈칸 표시가 잦다: '년 월 일', '○○', 'OOO', '☐', '□', '( )'
_BLANK = re.compile(r"년\s*월\s*일|[○◯]{2,}|(?<![A-Za-z])[oO]{3,}(?![A-Za-z])|[☐□■]|\(\s{2,}\)")
_APPLY = re.compile(r"신청\s*(?:기간|기한|접수)|접수\s*(?:기간|기한)|공고합니다|공고함")


def guess_kind(filename: str, text: str, doc_type: str | None = None) -> tuple[str, str]:
    """서류 갈래를 고른다 — (갈래, 이유). 확신이 없으면 ('', 이유).

    제목의 낱말이 먼저다(사람도 제목으로 서류를 안다). 제목에 단서가 없으면 본문 앞머리의
    생김새로 본다: 조문 머리가 줄지어 있으면 규정, 빈칸 표시가 잦으면 양식, 공고 뼈대면 공고.
    """
    title = _EXT_RE.sub("", filename or "").strip()
    # 제목에 단서가 여럿이면 맨 뒤의 것이 서류의 머리 낱말이다(우리말 제목은 뒤가 핵심: '사업계획서 작성서식' 은 서식,
    # '지표정의서 및 평가편람' 은 편람). 같은 자리면 _KIND_ORDER 순.
    found = []
    for rank, kind in enumerate(_KIND_ORDER):
        last = None
        for m in re.finditer(_KIND_CUES[kind], title):
            last = m
        if last is not None:
            found.append((last.end(), -rank, kind))
    if found:
        kind = max(found)[2]
        return kind, f"제목에 「{KINDS[kind]}」 낱말이 있습니다"
    if _WON_FORM.search(title) and not _WON_NOT.search(title):
        return "form", "제목이 '-원'으로 끝나는 신청 서식입니다"
    body = (text or "")[:BODY_CHARS * 2]
    if _APPROVAL.search(body[:600]):
        return "form", "앞머리에 결재란이 있습니다"
    # 글자가 한 칸씩 벌어진 앞머리('제 안 요 청 서')는 붙여서 본다
    tight = re.sub(r"\s+", "", body[:60])
    if re.search(r"제안요청서|입찰공고|공고문", tight):
        return "announcement", "앞머리가 제안요청·공고입니다"
    if doc_type == "regulation" and len(_ARTICLE.findall(body)) >= ARTICLE_MIN:
        return "regulation", "조문 머리가 줄지어 있습니다"
    if len(_ARTICLE.findall(body)) >= ARTICLE_MIN * 2:
        return "regulation", "조문 머리가 줄지어 있습니다"
    blanks = len(_BLANK.findall(body))
    if body and blanks * 1000 / max(len(body), 1) >= 3:
        return "form", "빈칸 표시(년 월 일·○○·☐)가 잦습니다"
    if body[:400].count(" | ") >= 4:
        return "table", "앞머리가 표입니다"
    head = body[:800]
    if _APPLY.search(body) and re.search(r"공고|공모|모집", head):
        return "announcement", "앞머리가 공고이고 신청 기간이 있습니다"
    for kind in ("report", "criteria", "plan", "guideline"):
        if re.search(_KIND_CUES[kind], head):
            return kind, f"앞머리에 「{KINDS[kind]}」 낱말이 있습니다"
    if _NOTICE_BODY.search(head) or _POSTER.search(head[:500]) or re.search(_KIND_CUES["notice"], head[:120]):
        return "notice", "앞머리에 신청·접수 안내가 있습니다"
    if re.search(_KIND_CUES["table"], head[:120]):
        return "table", "앞머리가 표 제목입니다"
    return "", "서류 갈래를 정할 단서가 없습니다"


def route(db, filename: str, text: str, identity: dict | None = None,
          scanned: bool = False) -> dict:
    """반입되는 문서 한 건의 갈래와 영역을 정한다.

    고르지 못한 항목은 빈 문자열로 두고 사유를 함께 돌려준다. 호출부가 기존 값을
    유지할지 담당자에게 물을지 정한다.
    """
    doc_type, why_type = guess_doc_type(text, identity, scanned)
    sector, why_sector = guess_sector(db, filename, text=text)
    kind, why_kind = guess_kind(filename, text, doc_type)
    return {
        "doc_type": doc_type, "why_type": why_type,
        "sector": sector, "why_sector": why_sector,
        "kind": kind, "why_kind": why_kind,
    }
