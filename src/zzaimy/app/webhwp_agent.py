"""채팅 에이전트의 한글 기안기 도구 — 편집기를 「웹 한글 기안기」 로 고른 사람의 대화에서 구글 문서 도구 대신 쓴다(흐름은 같고 편집기만 다르다).

도구(판단은 에이전트, 코드는 실행·관문·기록 — agent-not-pipeline):
- hwp_forms {query}: 쓸 양식 후보 — 이 프로젝트의 한글 양식(사업이 준 서식)이 먼저, 그다음 한글 문서함의 잠긴 양식(공문·국고 사업·학교 양식).
- hwp_form_create {purpose, kind, must, title, cover}: 맞는 양식이 없을 때만 — 같은 모델이 목적에 맞는 양식을 설계하고 코드가 공통 양식과 같은
  빌더로 만들어 작업본으로 연다(app/webhwp_form_create). 이 대화에서 hwp_forms 로 먼저 찾아본 뒤에만 돈다.
- hwp_start {form, title}: 고른 양식으로 작업본을 부서 디렉터리(「작업/<프로젝트>」)에 만들고 이 대화에 잇는다. 이 대화에 이어진 문서가 비어 있으면(칸 글 합 EMPTY_CHARS 미만)
  새로 만들지 않고 그 문서에 양식을 불러온다 — 함께 연 화면 모두에 바로 뜬다(공동 편집 시연의 「빈 문서 → 양식 불러오기」). 한글 원본은 hwpx 로 바꾸고 쓸 자리 필드를 박는다.
  답에 문서 앞부분 글(lead_lines — 표지·머리, 칸 밖 글 포함)을 붙여, 양식의 옛 사업명·연도·날짜를 이 문서에 맞게 고칠지 에이전트가 정하게 한다.
- hwp_fields {}: 작업본의 필드와 채움 상태(빈 필드가 먼저).
- hwp_fill {values: {필드: 값}, from_user}: 칸·표 필드 값 넣기. 사람 칸(「입력:」)은 담당자에게 물어 받은 값만(from_user: true).
- hwp_write {field, text}: 절 필드에 본문 쓰기(번호 문단 + 마크다운 표). 같은 절을 다시 쓰면 앞 내용을 지우고 새로.
- 편집 도구(webhwp_edit_ops.TOOLS — hwp_page_setup·hwp_table_insert·hwp_table_view·hwp_table_edit·hwp_page_number·hwp_header_footer·
  hwp_page_break·hwp_text_style·hwp_footnote·hwp_picture·hwp_diagram·hwp_replace·hwp_undo·hwp_live): 기안기 기능을 파일 직접 고치기·열린 기안기 명령으로.
- delegate_section {section, gist, form, length} 또는 {sections: […]}: 긴 절을 같은 모델의 깨끗한 문맥(서브)에 맡긴다 — 여럿이면 동시에(app/delegate, ADR-0065 4번, ZZAIMY_DELEGATE).
- hwp_revise {field, instruction}: 이미 쓴 절을 담당자 지시대로 고친다 — 서브가 지시를 점검표로 만들고 코드가 셀 수 있는 것만 점검(app/delegate.Reviser, ADR-0068).
절 쓰기는 메인이 직접 쓰든 서브가 쓰든 같은 관문(check_body)을 지난다 — 양식 예시 글자(○○·000), 근거에 없는 수치, 항목 번호 차례, 길이 상한.
남은 문맥이 모자란데 긴 본문을 직접 쓰려 하면 거절하고 절 맡기기를 안내한다(관문만 — 맡길지는 에이전트가 정한다).
쓰기는 공동 편집(webhwp_coedit, ADR-0070)의 한 참여자로 한다 — 칸 값은 사람과 같은 길(임대·판 번호·알림)로 넣고 바로 임대를 놓는다,
절 본문은 서버에서 파일을 고치고 판을 남긴다(webhwp.save, 고친 사람 「AURA」). 사람이 임대를 쥔 칸(지금 그 칸을 쓰는 중)은 쓰지 않고 알린다 —
다른 칸은 사람이 문서를 열어 두었어도 쓴다(열린 화면에 바로 들어간다).
쓰는 동안 「AURA 작성 중 · 필드」 를 남겨 편집 화면이 AURA 표시를 띄운다(webhwp_activity:<id>, 알림 흐름 「aura」, 마지막 쓰기 뒤 aura_ttl 초).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from contextlib import contextmanager
import time
import zipfile
from pathlib import Path

from zzaimy.app import storage, webhwp
from zzaimy.app import webhwp_blocks as _wb
from zzaimy.app import webhwp_write as _ww
from zzaimy.app.step_timing import stage as _stage

_log = logging.getLogger(__name__)

# 합계·비율이 막혔을 때 갈 길 — 11-22 8차: 예산 표 비목 합계를 손으로 더해 열 번 넣다 막히고 「확인 필요」 로 끝났다(집계 도구는 쓰지 않음)
SUM_HINT = ("합계·건수·비율은 aggregate_facts 결과로 나온 값이 근거다 — 손으로 더하거나 나눈 값은 근거가 아니다"
            "(묶을 항목을 아직 모으지 않았으면 collect_facts 로 그 항목을 모은 뒤 aggregate_facts).")



# 「[확인 필요 — 까닭 …]」 「(확인 필요: …)」 처럼 빈 값 표시에 설명을 붙인 작성자 메모 — 설명은 끝맺음 몫
_TBD_NOTE = re.compile(r"[\[(（]\s*확인\s*필요\s*[—–:\-:]\s*[^\])）\n]{8,200}[\])）]")
_UNIT_AFTER_TBD = re.compile(r"확인 필요\s?(?:천원|백만원|만원|억원|원|명|개사|개|건|회|곳|%|퍼센트)"
                             r"(?=$|[^가-힣A-Za-z0-9]|(?:으로|로|이며|이고|이|가|을|를|은|는|의|에|과|와|도|만|씩)(?![가-힣]))"
                             r"(으로|이|을|은|과)?")
_TBD_PARTICLE = {"으로": "로", "이": "가", "을": "를", "은": "는", "과": "와"}   # 「필요」 는 받침이 없다
_DASH_TIGHT = re.compile(r"(?m)^(\s*)-(?=[가-힣A-Za-z\"'「『(])")


_MD_HEAD = re.compile(r"(?m)^[ \t]*#{1,6}[ \t]+")
# 줄머리 항목 부호의 닫는 괄호가 겹침 — 「가)) 기본계획에 따라」(12-28 v4 1228 요청 12, 맡긴 절 글에서 문서까지 남음)
_DOUBLE_CLOSE = re.compile(r"(?m)^([ \t]*\(?(?:\d{1,2}|[가-하]))\){2,}(?=[ \t])")
_MARK_TIGHT = re.compile(r"(?m)^(\s*)((?:\d{1,2}|[가-하])\)|\((?:\d{1,2}|[가-하])\))(?=[가-힣A-Za-z「『\"'(])")
_ANGLE_HEAD = re.compile(r"(?m)^[ \t]*<\s*(\d{1,2}(?:\.\d{1,2})*\.?\s+[^<>\n]{2,60}?)\s*>[ \t]*$")
_DIAG_KW = re.compile(r"^\s*(?:[-·•]\s*)?(열|순환|단계|위계|흐름|막대|선|매트릭스|매핑표?|연계표|대응표|행렬|도넛|원그래프|숫자카드|핵심수치)\s*[:：]\s*\S")
# 매핑·도넛 갈래도(12-27 v4 1227 요청 20: 「매핑: 트랙별 코어기업」 + 「- S 반도체 | 기업…」 줄이 울타리 없이 본문 글로 남음)   # 「- 단계: …」 처럼 머리표를 붙여 쓴 갈래 줄도(12-14 962 흐름도가 글로 남음)
_DIAG_ITEM = re.compile(r"^\s*[-·•]\s+\S")
_TPL_LINE = re.compile(r"^\s*틀\s*[:：]\s*(\S+)\s*$")
_BODY_NO = re.compile(r"^\s*(?:\d{1,2}[.)]\s|[가-하][.)]|\(\d{1,2}\)|\d{1,2}\.\d|<표|&lt;표)")


def _tpl_known(name: str) -> bool:
    try:
        from zzaimy.app import diagram_svg
        return name.strip().lower() in diagram_svg._NAME
    except Exception:
        return False


def _kind_name(name: str) -> str | None:
    try:
        from zzaimy.app import diagram
        return diagram._KW.get(name.strip().lower())
    except Exception:
        return None


def _kind_word(name: str) -> bool:
    """틀 이름 자리에 쓴 말이 도식 갈래 이름(단계·순환·흐름·위계…)인가 — 그림 틀 이름(전후·추진전략)이 아니라."""
    try:
        from zzaimy.app import diagram
        return diagram._KW.get(name.strip().lower()) not in (None, "template", "color", "size", "footer", "title")
    except Exception:
        return False


def _fence_diagrams(lines: list[str]) -> list[str]:
    """``` 울타리 없이 쓴 도식 글(「열: …」「위계: …」 갈래 줄 + 「- 」 항목) → ```도식 블록. 12-10 v4 10회차 2.3 절: 로드맵 도식 글이
    울타리 없이 들어가 그림이 되지 않고 「열: …」「위계: …」 줄이 본문에 남았다. 갈래 줄이 둘 이상이거나, 하나라도 「|」 로 나눈 항목이
    둘 이상일 때만(개조식 본문의 「단계: …」 한 줄을 그림으로 바꾸지 않게)."""
    out, i, inside = [], 0, False
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            kf_ = None if inside else re.match(r"^\s*```\s*([가-힣A-Za-z]{1,6})\s*[:：]\s*(.*)$", ln)
            if kf_ and _kind_word(kf_.group(1)):
                # 울타리 정보 자리에 갈래 낱말을 씀(「```위계:」) — ```도식 으로 못 알아봐 「```위계:」 와 「- 총장」 줄이 본문에 남았다(12-29 v4 1230 Ⅲ 1.1)
                out += ["```도식", f"{kf_.group(1)}: {kf_.group(2).strip()}".rstrip()]
                inside = True
                i += 1
                continue
            if not inside and re.match(r"^\s*```\s*(?:도식|diagram)", ln):
                # 울타리 바로 앞(빈 줄 건너) 「제목: …」「- 제목: …」「도식: …」 줄은 그 도식의 제목 — 울타리 밖에 두면 그림 위에
                # 「- 제목: 성과 공유·확산 대상별 체계」 가 본문 글로 남았다(12-28 v4 1229 요청 37·30 등 8곳)
                k_ = len(out) - 1
                while k_ >= 0 and not out[k_].strip():
                    k_ -= 1
                tm_ = re.match(r"^\s*(?:[-·•]\s*)?(제목|도식|그림)\s*[:：]\s*(\S.*)$", out[k_]) if k_ >= 0 else None
                if tm_:
                    del out[k_:]
                    out.append(ln)
                    out.append(f"제목: {tm_.group(2).strip()}")
                    inside = True
                    i += 1
                    continue
            inside = not inside
            out.append(ln)
            i += 1
            continue
        tpl_ = None if inside else _TPL_LINE.match(ln)
        if tpl_ and _tpl_known(tpl_.group(1)):
            # 「틀: 전후」 로 시작한 도식 글을 울타리 없이 씀 — 갈래 줄(열·위계…) 없이 「비전: …」「목표① | …」 로 이어 _DIAG_KW 에 걸리지 않고
            # 「틀: 전후」 부터 본문 글로 남았다(12-27 v4 1227 요청 12 서브). 「틀:」 줄은 본문 문장이 아니다 — 다음 번호 문단 앞까지 도식으로
            j = i + 1
            while j < len(lines) and lines[j].strip() and not _BODY_NO.match(lines[j]) and not lines[j].strip().startswith("```"):
                j += 1
            kind_ = _kind_word(tpl_.group(1))
            titled_ = j - i >= 3 and not _DIAG_ITEM.match(lines[i + 1])
            body_ = lines[i + 2:j] if titled_ else lines[i + 1:j]
            # 갈래 이름이 위계(조직)면 들여쓰기 없는 항목은 나무가 아니라 한 줄 상자로 그려져 짜임이 사라진다 — 그때는 아래 옛 길(빼고 다시 그리기)로
            flat_tree_ = _kind_name(tpl_.group(1)) == "tree" and not any(re.match(r"^\s{2,}[-·•]", x) for x in body_)
            if kind_ and not flat_tree_ and sum(bool(_DIAG_ITEM.match(x)) for x in body_) >= 2:
                # 「틀: 단계」 (+ 제목 줄) + 「- 1차년도 | …」 — 틀 이름 자리에 갈래 이름(단계·순환·흐름…)을 쓴 도식 글. 갈래 줄로 바꿔 그린다
                # (12-27 v4 1227 요청 21·23: 본문 글로 남음, 「단계: 제목」 으로 고치면 로드맵으로 그려진다)
                out += ["```도식", f"{tpl_.group(1)}: {lines[i + 1].strip() if titled_ else ''}".rstrip(), *body_, "```"]
                i = j
                continue
            if j - i >= 3:
                # 갈래 줄(열·위계·단계·순환…)이 있으면 그림으로, 없으면 틀 문법을 어긴 도식 글이라 그림이 엉뚱해진다(「틀: 전후」 에
                # 비전·방향·목표·전략 위계를 「이름 | 값」 으로 나열 → 왼쪽 「방향②·목표①…」, 오른쪽 값 상자). 본문에 남기지 않고 뺀다 —
                # 다시 읽기의 「도식 계획보다 적다」 알림으로 메인이 hwp_diagram 으로 다시 그린다(같은 요청에서 위계 도식을 그렸다)
                if any(_DIAG_KW.match(x) or re.match(r"^\s*[-·•]?\s*(?:STEP|제목|아래|순환)\b", x) for x in lines[i + 1:j]):
                    out += ["```도식", *lines[i:j], "```"]
                i = j
                continue
        if not inside and re.match(r"^\s*(?:[-·•]\s*)?제목\s*[:：]\s*\S", ln) and not _DIAG_KW.match(ln):
            # 「제목: …」 + 「- 현재: 가 | 나」「- 바뀐 모습: 다 | 라」 — 「틀: 전후」 줄과 울타리를 빼고 쓴 전후 도식. 갈래 말이 없어 아래 길에
            # 걸리지 않고 세 줄이 본문 글로 남았다(12-29 v4 1230 요청 20·26). 「제목:」 줄은 본문 문장이 아니다 — 「|」 항목 둘 이상이 이으면 도식
            j = i + 1
            while j < len(lines) and _DIAG_ITEM.match(lines[j]) and not _DIAG_KW.match(lines[j]):
                j += 1
            items_ = lines[i + 1:j]
            if len(items_) >= 2 and sum("|" in x for x in items_) >= 2:
                heads_ = [re.sub(r"^\s*[-·•]\s*", "", x).split(":")[0].split("：")[0].strip().lower() for x in items_]
                ba_ = (any(h.startswith(("현재", "as-is", "as is")) for h in heads_)
                       and any(h.startswith(("바뀐", "미래", "to-be", "to be")) for h in heads_))
                out += ["```도식", *(["틀: 전후"] if ba_ else []), re.sub(r"^\s*[-·•]\s*", "", ln.strip()), *items_, "```"]
                i = j
                continue
        if inside or not _DIAG_KW.match(ln):
            out.append(ln)
            i += 1
            continue
        j, kws, piped = i, 0, 0
        while j < len(lines) and (_DIAG_KW.match(lines[j]) or _DIAG_ITEM.match(lines[j]) or not lines[j].strip()):
            kws += bool(_DIAG_KW.match(lines[j]))
            piped += bool(_DIAG_ITEM.match(lines[j]) and not _DIAG_KW.match(lines[j]) and "|" in lines[j])
            j += 1
        while j > i and not lines[j - 1].strip():
            j -= 1
        items = sum(1 for x in lines[i:j] if _DIAG_ITEM.match(x) and not _DIAG_KW.match(x))
        # 항목 줄 없이 「열: 제목 | 내용」 갈래 줄만 셋 넘게 이은 도식도(12-23 v4 재회차 2.1 트랙 도식이 글로 남음)
        kw_piped = sum(1 for x in lines[i:j] if _DIAG_KW.match(x) and "|" in x)
        # 위계(조직도) 갈래 줄 하나 + 들여쓴 항목 셋 이상도 도식 — 조직도는 「|」 없이 들여쓰기로 아래 조직을 적어 위 조건에 걸리지 않고
        # 「위계: 특성화사업 전담조직 체계」「- 총장」… 이 본문 글로 남았다(12-28 v4 1229 요청 31 서브)
        tree_ = (kws == 1 and re.match(r"^\s*(?:[-·•]\s*)?위계\s*[:：]", ln) and items >= 3
                 and any(re.match(r"^\s{2,}[-·•]", x) for x in lines[i:j]))
        if (items >= 2 and (kws >= 2 or piped >= 2)) or kw_piped >= 3 or tree_:
            title = []
            if out and re.match(r"^\s*(?:[-·•]\s*)?제목\s*[:：]", out[-1]):
                title = [re.sub(r"^[-·•]\s*", "", out.pop().strip())]   # 이미 「제목: …」 줄 — 그대로 도식 안으로
            elif out and re.match(r"^(?!(?:\d{1,2}|[가-하])[.)]|[-·•|<>])\S.{1,40}[:：]\s*\S.{0,60}$", out[-1].strip()) and not out[-1].rstrip().endswith(("다.", "함", "임", "음")):
                head_, rest_ = re.split(r"[:：]", out.pop().strip(), maxsplit=1)
                # 「로드맵: 3단계 × 3대 축」 → 제목 띠(머리 | 요지). 「도식: 연도별 … 차트」 의 「도식」 은 이름표라 요지만 제목으로(12-23 요청 16)
                title = ([f"제목: {rest_.strip()}"] if head_.strip() in ("도식", "그림", "도표", "차트", "다이어그램")
                         else [f"제목: {head_.strip()} | {rest_.strip()}"])
            body_ = [re.sub(r"^(\s*)[-·•]\s*(?=(?:열|순환|단계|위계|흐름|막대|선)\s*[:：])", r"\1", x) for x in lines[i:j]]
            body_ = [re.sub(r"^(\s*)-\s+-\s+", r"\1  - ", x) for x in body_]          # 「- - 항목」 → 한 단 아래 항목
            out += ["```도식", *title, *body_, "```"]
            i = j
            continue
        out.append(ln)
        i += 1
    return out


# 담당자가 수치를 예시로 정해 준 요청 — 「5억 원(예시)」「예시 값으로」「가상 사업」. 근거 없는 수를 막는 관문 대신 예시 값을 쓰게 한다
# (12-14 사용자: 시연용 가상 사업인데 예산 표가 모두 「확인 필요」 로 남았다)
_EXAMPLE_REQ = re.compile(r"\d[^\n()]{0,12}[(（]\s*예시\s*[)）]|예시\s?(?:값|수치|금액|숫자)|예시로\s?(?:채|넣|정|잡|써|들)|가상(?:의)?\s?사업|가상으로|임의(?:로|의)\s?(?:값|수치)")


def example_values(request: str) -> bool:
    """요청이 수치를 예시·가상 값으로 허락했는가."""
    return bool(_EXAMPLE_REQ.search(request or ""))


EXAMPLE_NOTE = ("[예시 값 허용 — 담당자가 이 문서의 수치를 예시·가상으로 정했다] 근거에 없는 세부 수치(비목별 금액·연차 배분·횟수·목표값)도 "
                "「확인 필요」 로 비우지 말고 그럴듯한 예시 값으로 채운다. 담당자가 준 값(총액·기간·인원)은 그대로 쓰고, 세부 값의 합은 그 총액과 맞춘다. "
                "찾은 근거는 다른 실제 사업의 문서다 — 구성·문장 꼴만 참고하고, 그 사업의 인원·지수·실적·기관 고유 수치를 이 사업의 값처럼 옮겨 쓰지 않는다"
                "(예시 값은 담당자가 준 값에서 셈해 정한다).")


_MD_ESC = re.compile(r"\\([~*_#\-.+!()\[\]>`])")              # 마크다운 탈출 「\~」 — 한글 글꼴에서 「₩~」 로 보였다(12-14)
_MARK_GAP = re.compile(r"(?m)^([ ]*(?:\d{1,2}\)|\(\d{1,2}\)|[가-하]\.|[가-하]\)|\([가-하]\)|[①-⑳]|[-•·▪]))(?:\t+|[ \t]{2,})(?=\S)")
_SUBHEAD = re.compile(r"(?m)^([ ]*)(\d{1,2})([.\-])(\d{1,2})(\.?)[ \t]+(?=[가-힣])(?=[^\n]{1,40}$)")


def subhead_form(text: str) -> str | None:
    """글의 첫 소제목 번호 꼴 — 「2.1 」→ "N.M", 「2.1. 」→ "N.M.", 「2-1. 」→ "N-M."."""
    m = _SUBHEAD.search(text or "")
    if not m:
        return None
    return "N" + m.group(3) + "M" + (m.group(5) or "")


def unify_subheads(text: str, form: str) -> str:
    """소제목 번호를 문서가 정한 꼴로 — 절을 나눠 쓴 작성자마다 「2.1」「4.1.」「5-1.」 로 달랐다(12-14 사용자)."""
    if not form:
        return text
    sep, tail = form[1], "." if form.endswith(".") else ""
    return _SUBHEAD.sub(lambda m: f"{m.group(1)}{m.group(2)}{sep}{m.group(4)}{tail} ", text)


# 본문 괄호 속 검산식 「91명(2,161−2,070=91)」「50%(52÷104×100=50)」 — 결과는 이미 앞에 적었고 계산 과정은 문서 말이 아니다
# (12-27 v4 1227 격차 분석: 문서 전체 여러 곳). 괄호 안이 수·연산 기호·「=」 뿐일 때만 지운다
# 「≈」 와 결과 자리 「[확인 필요]」 도 — 「(127,000÷173,600×100≈[확인 필요])」 가 남아 뒤에 찾아 바꾸기로 식째 채웠다(12-30 v4 1232 요청 8)
_CALC_PAREN = re.compile(r"[ \t]?[(（]\s*\d[\d,.]{0,14}(?:\s*[−\-+×÷*/x]\s*\d[\d,.]{0,14}){1,6}\s*[=≈]\s*"
                         r"(?:\d[\d,.]{0,14}\s*[가-힣%]{0,3}|\[?\s*확인\s*필요\s*\]?)\s*[)）]")


def tidy_lines(text: str) -> str:
    """쓰기 전 글자 손질 — 뜻은 건드리지 않는 것만(12-10 v4 10회차에서 본 것).
    · 「확인 필요명」: 모르는 수를 「확인 필요」 로 바꾸며 단위가 붙어 남은 것 → 단위 떼고 조사 맞춤(1.1 절)
    · 줄머리 「-정부는」·「가)영남이공대학교」 → 부호 뒤 한 칸(1.1·2.3 절)
    · 「### 2.3. …」 마크다운 제목 표시, 바로 겹친 같은 줄, 「<2.4. 사업수행 의지>」 꺾쇠 제목(2.3·2.4 절)
    · 울타리 없이 쓴 도식 글 → ```도식(2.3 절 로드맵)
    · 본문 괄호 속 검산식 「(2,161−2,070=91)」 지움
    · 줄머리 부호 닫는 괄호 겹침 「가)) …」 → 「가) …」"""
    t = _UNIT_AFTER_TBD.sub(lambda m: "확인 필요" + _TBD_PARTICLE.get(m.group(1) or "", ""), text or "")
    t = _MD_ESC.sub(r"\1", t)
    t = _MARK_GAP.sub(r"\1 ", t)
    t = _DASH_TIGHT.sub(r"\1- ", t)
    t = _MARK_TIGHT.sub(r"\1\2 ", t)
    t = _DOUBLE_CLOSE.sub(r"\1)", t)
    t = _MD_HEAD.sub("", t)
    t = _CALC_PAREN.sub("", t)
    t = _ANGLE_HEAD.sub(r"\1", t)
    lines, prev = [], None
    for ln in t.split("\n"):
        key = ln.strip()
        if key and key == prev and not key.startswith("|"):
            continue                                  # 바로 겹친 같은 줄(제목이 두 번) — 표 줄은 그대로
        lines.append(ln)
        prev = key or prev
    return "\n".join(_pipe_list(_fence_diagrams(_nest_numbers(_circled_items(_table_sep(lines))))))


_NUM_PAREN = re.compile(r"^(\s*)(\d{1,2})\)\s+(\S.*)$")
_HAN_PAREN = re.compile(r"^\s*[가-하]\)\s*\S")


def _is_head_line(body: str) -> bool:
    """번호 뒤 글이 소제목인가 — 짧고 문장 끝(함·임·음·다·.)이 없다."""
    b = body.strip()
    return len(b) <= 40 and not re.search(r"(?:함|임|음|됨|다|요)[.。]?$|[.。]$", b)


def _nest_numbers(lines: list[str]) -> list[str]:
    """「1) 소제목 → 가) 소제목 → 1) 문장」 처럼 바깥 번호(1))를 가) 아래 항목에 다시 쓴 글 — 가) 아래 문장 항목을 (1) 로.
    개조식 단계는 1) → 가) → (1) 인데 가) 아래 문장이 1)·2) 로 적혀 차례가 1) 2) 가) 1) 2) 가) … 로 얽혔다(12-27 v4 1227 요청 17).
    1) 이 소제목으로도 쓰인 글에서만, 바깥 1) 아래 가) 묶음 안에서 1 부터 차례로 이어진 항목만 바꾼다(소제목 1) 2) 는 그대로).
    고친 결과의 번호 차례는 쓰기 관문의 차례 검사(webhwp_write.marker_order_slips)가 다시 본다."""
    if not any((m := _NUM_PAREN.match(x)) and _is_head_line(m.group(3)) for x in lines):
        return lines
    out, under_han, inside, want, outer = [], False, False, 1, 0
    for ln in lines:
        if ln.strip().startswith("```"):
            inside = not inside
        if inside or ln.lstrip().startswith("|"):
            out.append(ln)
            continue
        m = _NUM_PAREN.match(ln)
        lv = _ww.marker_level(ln)
        if _HAN_PAREN.match(ln):
            # 가) 위에 바깥 1) 2) 가 있을 때만 — 가) 가 맨 바깥이면(「가) 개요 → 1) 목적 2) 대상」) 그 아래 1) 은 바깥 번호와 겹치지 않는다
            # (12-27 v4 1228 「2) 산업체 공동참여형 …」: 「1) 목적: …」 만 (1) 로 바뀌고 「2) 대상」 은 그대로라 차례가 (1) 2) 3) 으로 꼬임)
            under_han, want = outer > 0, 1
        elif m and under_han and int(m.group(2)) == want and not (_is_head_line(m.group(3)) and int(m.group(2)) == outer + 1):
            # 가) 아래에서 1 부터 차례로 이어지는 것만, 바깥 번호의 다음 소제목(「2) 소제목」)은 빼고 — 「다) …」 뒤 「2) 긴 문장 소제목」 은
            # 바깥 1) 의 다음 항목인데 (2) 로 바꿔 같은 단계 번호가 거듭됐다(12-24 v4 1014 「1. 대내·외 여건 분석」, 12-28 차례 검사로 찾음)
            ln = f"{m.group(1)}({m.group(2)}) {m.group(3)}"
            want += 1
        elif m:
            under_han, outer = False, int(m.group(2))         # 바깥 항목 1) 2) — 그대로, 가) 묶음이 끝남
        elif (lv is not None and lv <= 1) or _ww._ORDER_RESET.match(ln.strip()):
            # 「다.」「2.」 같은 위 단계 항목, 「1.3.」「Ⅱ.」 같은 위 제목 줄 — 바깥 번호도 새로. 소제목 줄이 끊지 않아 「1.3.」 아래 첫 「1)」 이
            # 앞 소제목의 가) 묶음 안 항목으로 보여 「(1)」 로 바뀌었다(12-30 v4 1231 요청 31·37·39: 「(1) … 2) …」)
            under_han, outer = False, 0
        out.append(ln)
    return out



_PIPE_ITEM = re.compile(r"^(\s*)([-•·*]|\d+[.)]|[가-하][.)])\s+([^|｜]+?)\s*[|｜]\s*(.+?)\s*[|｜]?\s*$")


def _pipe_list(lines: list[str]) -> list[str]:
    """「- 1차 | 역량데이터 표준 | 매핑 설계」 처럼 목록 머리표에 세로줄 칸을 이은 줄 — 표도 목록도 아니라 평문이 되므로 「- 1차: 역량데이터 표준 · 매핑 설계」
    목록으로. 서브 글이 이 줄로 관문에서 통째 막혀 메인이 다시 썼다(12-26 v4 1226 요청 28). 도식 블록 안·마크다운 표 줄은 그대로."""
    fence, ms = False, []
    for ln in lines:
        if ln.strip().startswith("```"):
            fence = not fence
        ms.append(None if fence or ln.lstrip().startswith("|") else _PIPE_ITEM.match(ln))
    out = []
    for i, ln in enumerate(lines):
        m = ms[i]
        # 둘 넘게 이어진 목록 줄만 — 홀로 선 「다) 단계 | 내용 | 비고」 는 표 머리만 쓴 것이라 관문이 그대로 막는다
        if m and ((i > 0 and ms[i - 1]) or (i + 1 < len(lines) and ms[i + 1])):
            cells = [c.strip() for c in re.split(r"\s*[|｜]\s*", m.group(4)) if c.strip()]
            out.append(f"{m.group(1)}{m.group(2)} {m.group(3).rstrip(':： ')}: " + " · ".join(cells))
        else:
            out.append(ln)
    return out


_BAR_ROW = re.compile(r"^\s*\|(.*)\|\s*$")
_SEP_ROW = re.compile(r"^\s*\|?\s*:?-{3,}")


def _bar_cells(ln: str) -> int:
    m = _BAR_ROW.match(ln)
    return len(m.group(1).split("|")) if m else 0


def bare_table(block: list[str]) -> bool:
    """구분 줄(|---|)만 빠진 마크다운 표인가 — 두 줄 넘게, 줄마다 「|」 로 열고 닫으며 칸 수(둘 넘게)가 같다."""
    n = {_bar_cells(x) for x in block}
    return len(block) >= 2 and len(n) == 1 and min(n) >= 2 and not any(_SEP_ROW.match(x) for x in block)


def _table_sep(lines: list[str]) -> list[str]:
    """구분 줄이 빠진 마크다운 표에 머리줄 다음 구분 줄을 넣는다(도식 블록 안은 그대로).
    12-23 v4 재회차 요청 37: 서브가 「| 대상 그룹 | 공유 내용 | 주요 수단 | 책임 조직 |」 표를 구분 줄 없이 써 관문에서
    「표로 들어가지 않는다」 로 막혀 절 하나를 다시 맡겼다(260초). 표 모양이 분명하면 고쳐 넣는다."""
    out: list[str] = []
    i, fence = 0, False
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            fence = not fence
        if fence or not _bar_cells(ln):
            out.append(ln)
            i += 1
            continue
        j = i
        while j < len(lines) and (_bar_cells(lines[j]) or _SEP_ROW.match(lines[j])) and not lines[j].strip().startswith("```"):
            j += 1
        blk = lines[i:j]
        out.extend(blk[:1])
        if bare_table(blk):
            out.append("|" + "|".join(["---"] * _bar_cells(blk[0])) + "|")
        out.extend(blk[1:])
        i = j
    return out


_CIRCLED = re.compile(r"^(\s*)([①-⑳])\s*(.*)$")
_SENT_END = re.compile(r"(?:[다함임음됨]|[다함임음됨]\s*[.。])\s*$|[.。]\s*$")


def _circled_items(lines: list[str]) -> list[str]:
    """①②③ 을 짧은 소제목(「① 1단계 목표」)과 문장 항목(「① 세부프로그램은 … 운영함」)에 함께 써 번호가 겹친 것 — 문장 항목은 「·」 로.
    정답 꼴은 ① 을 소제목에만 쓰고 내용은 「·」 로 적는다. 12-23 v4 재회차 과제5: 「① 1단계 목표 / ① 정량 목표 / ② 1단계 추진일정 / ① …함 / ③ …함 / ③ 내·외부 재원」
    처럼 무엇이 무엇 아래인지 읽히지 않았다. 문장 항목만 있거나 소제목만 있으면 그대로 둔다."""
    marks = [(i, m) for i, ln in enumerate(lines) for m in [_CIRCLED.match(ln)] if m and m.group(3)]
    heads = [i for i, m in marks if len(m.group(3)) <= 30 and not _SENT_END.search(m.group(3))]
    sents = [i for i, m in marks if _SENT_END.search(m.group(3)) and len(m.group(3)) > 20]
    if sents and not heads and len(sents) >= 2:
        # 문장 ①②③ 이 (가)·(나) 소제목을 건너 이어 셈 — 「(가) 개요 ① …함 ② …함 (나) 추진단계 ③ …함」(12-27 v4 1227 요청 18).
        # 소제목마다 새로 세지도 않아 ③ 이 (나) 의 첫 항목이 됐다. 그 사이에 소제목 줄이 있으면 문장 항목은 「·」 로
        cut = any(re.match(r"^\s*(?:\(?[가-하]\)|\(?\d{1,2}\))\s*\S", lines[j]) and not _SENT_END.search(lines[j].strip())
                  for j in range(sents[0] + 1, sents[-1]))
        if not cut:
            return lines
        heads = [-1]
    if not heads or not sents:
        return lines
    out = list(lines)
    for i, m in marks:
        if i in sents:
            out[i] = f"{m.group(1)}· {m.group(3)}"
    return out

def unit_column_move(pos: dict | None, value: str) -> dict | None:
    """칸 필드에 넣은 값의 셈 단위(「24명」 의 명)가 들어간 열 머리에 없고, 같은 행의 빈 칸 열 머리 괄호에 그 단위가 있으면(「참여 인원(명)」)
    그 열로 옮기는 set_cells 인자 — 코드가 옮기지 않는다(어느 열이 맞는지는 27B 가 본다). 49차 A 짧게(11-30): 분야별 표의 칸 필드가
    「활동 수」 열에 있어 참여 인원 24명·183명이 활동 수 열에 들어가고 참여 인원 열은 비었다(넣은 자리는 보였으나 고치지 않았다)."""
    if not pos or not pos.get("heads"):
        return None
    m = re.fullmatch(r"\s*[\d,.]+\s*(명|건|곳|회|개|원|천원|%)\s*", value or "")
    if not m:
        return None
    u, heads, row, c = m.group(1), pos["heads"], pos["row"], pos["c"]
    unit_of = lambda h: (re.search(r"[(（]\s*([^()（）]+?)\s*[)）]\s*$", h or "") or [None, ""])[1]
    if unit_of(heads[c]) == u or u in (heads[c] or ""):
        return None
    to = [j for j in range(len(heads)) if j != c and unit_of(heads[j]) == u and not (row[j] or "").strip()]
    if len(to) != 1:
        return None
    j = to[0]
    lo, hi = min(c, j), max(c, j)
    vals = [row[x] if x not in (c, j) else "" for x in range(lo, hi + 1)]
    vals[j - lo] = value.strip()
    return {"from": heads[c], "to": heads[j],
            "args": {"table": pos["no"], "op": "set_cells", "start": [pos["r"] + 1, lo + 1], "values": [vals]}}


def ratio_hint(text: str, bad: list[str], evidence: list[str]) -> str:
    """막힌 비율(42.3% 등)이 같은 줄의 근거 수 ÷ 근거에 있는 총액으로 셈한 값과 같으면, 손셈 대신 부를 aggregate_facts 인자를 알려 준다.
    48차 B 짧게(11-30): 「사업비는 총 50,750천원을 집행하여 집행률은 42.3%임」 이 막히자 집행률을 「확인 필요」 로 남겼다 — 비율은 aggregate_facts
    base 로 내면 근거가 되는데 그 길을 몰랐다. 단위(천원·원·만원)가 달라도 맞춰 본다. 통과시키지는 않는다(셈은 도구가 한다)."""
    from decimal import Decimal, InvalidOperation
    from zzaimy.verify.numbers import canonical_values
    pool: list[Decimal] = []
    for e in evidence or []:
        for v in canonical_values(e or ""):
            try:
                d = Decimal(v)
            except InvalidOperation:
                continue
            if d >= 100:
                pool.append(d)
    pool = sorted(set(pool))[:4000]
    if not pool:
        return ""
    out = []
    for b in dict.fromkeys(bad or []):
        try:
            v = Decimal(str(b).replace(",", "").rstrip("%"))
        except InvalidOperation:
            continue
        if not (0 < v <= 100) or "." not in str(b):
            continue
        nd = len(str(b).split(".")[1].rstrip("%"))
        for ln in (text or "").splitlines():
            if b not in ln:
                continue
            nums = []
            for x in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", ln):
                if x.replace(",", "") == str(b).replace(",", ""):
                    continue
                try:
                    nums.append(Decimal(x.replace(",", "")))
                except InvalidOperation:
                    pass
            hit = None
            for a in nums:
                if a <= 0:
                    continue
                for c in pool:
                    for sc in (Decimal(1), Decimal(1000), Decimal(10000), Decimal("0.001")):
                        if c > a * sc and round(a * sc / c * 100, nd) == v:
                            hit = (a, c)
                            break
                    if hit:
                        break
                if hit:
                    break
            if hit:
                a, c = hit
                out.append(f"「{b}」 는 {a:,} 을 근거의 {c:,} 로 나눈 비율과 같다(손셈) — aggregate_facts 에 그 합계 항목(sum)과 base: {int(c)} 를 주면 "
                           f"「합계 대비 {int(c):,}: …%」 가 근거로 남는다. 그 값으로 다시 쓴다")
                break
    return " / ".join(out[:2])


def split_row_value(v: str, heads) -> list[str] | None:
    """행 라벨 칸에 「/」 로 이은 값(「300 / 209 / 69.7」)이 그 행의 나머지 열 수와 맞으면 열마다 나눈 값, 아니면 None.
    「1/2」 같은 분수·날짜(2026/04/07)는 나누지 않는다 — 앞뒤에 띄어쓰기가 있는 「 / 」 만 가른다.
    값 앞에 그 열 머리(「목표 300」 — 머리 「목표」)를 붙였으면 뗀다. heads: 열 머리 목록(첫 열 포함) 또는 열 수."""
    hs = list(heads) if not isinstance(heads, int) else [""] * heads
    parts = [x.strip() for x in re.split(r"\s+/\s+", str(v or ""))]
    if len(hs) < 3 or len(parts) != len(hs) - 1 or not all(parts):
        return None
    out = []
    for p_, h_ in zip(parts, hs[1:]):
        hk = re.sub(r"\s*\(.*?\)\s*$", "", h_ or "").strip()
        out.append(re.sub(rf"^{re.escape(hk)}\s*[:：]?\s*", "", p_) if hk and p_.startswith(hk) else p_)
    return out


def bound(db, session_id: int) -> int | None:
    v = (db.get_setting(f"chat_hwp:{int(session_id)}", "") or "").strip()
    return int(v) if v.isdigit() else None


def files_of(db, session_id: int) -> list[int]:
    """이 대화로 가져온 한글 파일(가져오기·양식으로 시작·완성본) — 문서 패널 「작업 문서」 에 서는 목록. 지금 이어진 것이 맨 앞."""
    try:
        ids = [int(x) for x in json.loads(db.get_setting(f"chat_hwp_files:{int(session_id)}", "[]") or "[]")]
    except (ValueError, TypeError):
        ids = []
    cur = bound(db, session_id)
    if cur and cur not in ids:
        ids.insert(0, cur)
    return [i for i in ids if webhwp.get(db, i)]


# 새 문서를 분명히 청하는 말 — 「기존(작업본|문서|것) 말고」「새로 만들어」「새 작업본」
# 담당자가 양식을 만들어 진행하라는 뜻 — 「양식부터 잡아」「새로 설계」「알아서」「그냥 써」 (있으면 맞춤 양식이 없어도 묻지 않고 설계한다, 11-10)
_FORM_MAKE_ASK = re.compile(r"양식\S{0,3}.{0,30}?(잡|만들|설계|짜|생성|구성)|(새로|직접)\s*(설계|만들|짜)|알아서|그냥\s*(써|만들|진행|작성)"
                            r"|만들어\s*(서\s*)?(진행|줘|써|작성|주)|양식\s*(없이|없어|없다|없음)|공통\s*양식")
# 양식으로 살려 쓸 수 있는 프로젝트 문서 갈래 — 사업이 준 서식·작년(지난) 계획서·결과보고서·회의 자료. 공고·기본계획·지침은 근거이지 양식이 아니다
_FORM_HAVE_ASK = re.compile(r"양식\S{0,3}\s*(있|올려|올린|올릴|첨부|보낼|드릴)|(작년|지난해|전년|올린|첨부한)\S{0,4}\s*(양식|서식|보고서|계획서|문서)")
_FORM_ASK_LINE = "이 문서의 양식(작년 보고서 등)이 있으면 올려 주세요. 없으면 공고·지침 기준으로 양식을 만들어 바로 이어 쓰겠습니다"
_FORM_LIKE_KINDS = {"form", "plan", "report", "minutes", "evaluation"}
_FORM_LIKE_TITLE = re.compile(r"양식|서식|보고서|계획서|기안문|회의록|신청서")


_NEW_DOC_ASK = re.compile(r"(기존|이전|지금|원래)\s*(작업본|문서|것|파일)?\s*(말고|대신|아니라)|새\s*(작업본|문서|파일)\s*(을|를|으로|로)?\s*(만들|작성|열)|새로\s*(만들|작성|열)")
# 지금 작업본에 이어 쓰라는 말 / 기존 양식 없이 새로 설계하라는 말 / 올린 문서를 짚는 말(11-10 사용자: 「요구사항대로」)
_CONTINUE_ASK = re.compile(r"이어서|이어\s*(써|쓰|작성)|(지금|현재|이)\s*(작업본|문서|파일)\s*에\s*(이어|계속|써|쓰|작성|채워)|계속\s*(써|작성|채워)")
_FRESH_ASK = re.compile(r"양식\s*(을|은|도)?\s*(부터\s*)?새로|새\s*양식|새로\s*설계|처음부터\s*(설계|새로)|양식\s*(없이|쓰지\s*말고)")
_REF_ASK = re.compile(r"(올린|첨부한|첨부된|보낸|올려\s*둔|올려둔)\s*([^\s,.。]{1,20}(?:\s+[^\s,.。]{1,20}){0,3}?)\s*(양식|서식|파일|문서)\s*(으로|로|에|을|를|대로|기준)")
_REF_GENERIC = {"이", "그", "저", "빈", "새", "그것", "이것"}


def _nfc(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", str(s or ""))


def _doc_key(s: str) -> str:
    """문서 이름 맞추기 열쇠 — NFC(맥에서 올린 이름의 자모 분리)·공백·괄호·부호를 뺀 글."""
    return re.sub(r"[\s\[\]【】()（）「」『』<>〈〉\"'·,._\-]+", "", _nfc(s)).lower()


_FORM_WORDS = {"서식", "양식", "작성", "파일", "문서", "작성서식", "별지", "붙임", "첨부"}


def designated_docs(request: str, docs: list[dict]) -> list[dict]:
    """담당자 글이 짚은 문서 — 따옴표로 든 이름이 제목에 들어 있거나, 다른 후보에 없는 제목 낱말이 둘 이상 담당자 글에 있는 문서.
    하나로 맞으면 그 문서, 비기면 비긴 문서들, 없으면 빈 목록(고르는 것은 에이전트, 코드는 지정이 있는데 다른 것으로 시작하는 것만 막는다)."""
    req = _nfc(request)
    R = _doc_key(req)
    if not R or not docs:
        return []
    titles = {int(d["id"]): _nfc(storage.title_of(d.get("filename") or d.get("name") or "")) for d in docs}
    for q in re.findall(r"[「『\"']([^」』\"']{2,60})[」』\"']", req):
        k = _doc_key(q)
        hit = [d for d in docs if k and k in _doc_key(titles[int(d["id"])])]
        if hit:
            return hit
    # 「서식」「양식」「작성」 같은 서류 꼴 낱말은 짚은 문서를 가르지 못한다 — 「…서식으로 …작성해 줘」 가 사업계획서 작성 서식을 짚은 것으로 읽혔다(11-22)
    words = {int(d["id"]): {w for w in re.findall(r"[가-힣A-Za-z]{2,}|\d+(?:-\d+)+", titles[int(d["id"])]) if w not in _FORM_WORDS} for d in docs}
    common = set.intersection(*words.values()) if len(words) > 1 else set()
    # 서식 번호(「2-1」)는 그 하나로 문서를 가른다 — 두 낱말 몫
    score = {i: sum(2 if re.fullmatch(r"\d+(?:-\d+)+", w) else 1 for w in ws - common if _doc_key(w) in R) for i, ws in words.items()}
    best = max(score.values())
    if best < 2:
        return []
    return [d for d in docs if score[int(d["id"])] == best]




def _title_key(name: str) -> str:
    """작업본 이름 견주기 — 확장자·「 (2)」 같은 같은 이름 꼬리·띄어쓰기를 뺀다."""
    t = re.sub(r"\.(hwpx?|docx?)$", "", str(name or "").strip(), flags=re.I)
    t = re.sub(r"\s*\(\d+\)$", "", t)
    return re.sub(r"\s+", "", t).lower()


def attach(db, session_id: int, fid: int) -> None:
    """한글 파일을 이 대화의 작업 문서로 잇는다(지금 작업본으로 두고 목록 맨 앞에)."""
    ids = [i for i in files_of(db, session_id) if i != int(fid)]
    db.set_setting(f"chat_hwp_files:{int(session_id)}", json.dumps([int(fid), *ids][:30]))
    db.set_setting(f"chat_hwp:{int(session_id)}", str(int(fid)))


def detach(db, session_id: int, fid: int) -> None:
    """목록에서 뺀다(파일은 부서 폴더에 그대로). 지금 작업본이었으면 다음 것으로."""
    ids = [i for i in files_of(db, session_id) if i != int(fid)]
    db.set_setting(f"chat_hwp_files:{int(session_id)}", json.dumps(ids))
    if bound(db, session_id) == int(fid):
        db.set_setting(f"chat_hwp:{int(session_id)}", str(ids[0]) if ids else "")


def activity(db, fid: int) -> dict:
    try:
        a = json.loads(db.get_setting(f"webhwp_activity:{int(fid)}", "{}") or "{}")
    except ValueError:
        return {}
    from zzaimy.app import webhwp_coedit as ce
    return a if a and time.time() - float(a.get("at") or 0) < ce.conf(db, "aura_ttl") else {}


_ROW_FIELD = re.compile(r"^표\d+:")


def _many_items(v: str) -> bool:
    """값 하나에 항목 여럿이 이어져 있는가 — 쉼표·「/」·「;」 로 셋 이상, 또는 줄이 둘 이상(반복 행 표의 행마다 넣을 값)."""
    t = str(v or "").strip()
    if "\n" in t.strip("\n"):
        return True
    return len([x for x in re.split(r"\s*[,;/]\s*", t) if x]) >= 3


def _too_long(v: str) -> bool:
    v = v.strip()
    return v.count("\n") >= 2 or bool(re.search(r"^\s*\|.*\|\s*$", v, re.M)) or len(v) > 150


def _placeholder(v: str) -> bool:
    """양식 예시 글자 — ○○·OO·ㅇㅇ·000·□□ 가 든 값(「○○대학교 총장」 같은)."""
    # 영문 OO·XXX 는 낱말 밖에서만 — 「ZOOM」「BOOK」「SCHOOL」 같은 이름을 예시 글자로 막았다(12-02 점검)
    return bool(re.search(r"○○|ㅇㅇ|□□|◯◯|(?<![\d,])000(?![\d,])|(?<![A-Za-z])(?:OO+|XXX+|xxx+)(?![A-Za-z])", v))


BODY_SHARE = 0.25                 # 절 본문 하나의 길이 상한 — 문맥 한도(토큰)의 몫
LONG_SHARE = 0.04                 # 이보다 긴 본문(문맥 한도 몫)은 「긴 본문」 — 남은 문맥이 적으면 직접 쓰지 않고 맡긴다
LOW_HEADROOM = 0.40               # 메인의 남은 문맥 몫이 이 아래면 긴 본문을 직접 쓰지 않는다


def _ph_lines(text: str) -> list[str]:
    """절 본문에서 양식 예시 글자(○○·000 등)가 남은 줄."""
    return [ln.strip()[:60] for ln in (text or "").splitlines() if _placeholder(ln)]


# 점검 메모의 꼴 — 기준표 이름을 단 줄(「(1) 구체성 —」), 근거 번호를 가리키는 지적(「[근거 7]에 명시된」), 「…누락됨」, 머리표 「[본문]」「[고칠 점]」.
# 자기 점검 답의 「고칠 점」 이 [본문] 아래로 들어가 문서에 그대로 쓰인 일(11-08 시연 녹화 「사업 요약」)을 막는다
_CRITIQUE = re.compile(r"\(\d\)\s*(?:구체성|근거|작성방법|개요)\s*[—\-:]|\[근거\s*\d+\]\s*에|누락됨|추상적 표현만|^\s*\[(?:본문|고칠 점|판정|개요)\]", re.M)


def critique_lines(text: str) -> list[str]:
    """본문에 섞인 점검 메모 줄 — 두 줄 이상이거나 머리표가 있으면 섞인 것으로 본다(한 번 쓴 「누락됨」 같은 낱말만으로는 막지 않는다)."""
    hits = [ln.strip()[:70] for ln in (text or "").splitlines() if _CRITIQUE.search(ln)]
    heads = any(re.match(r"^\s*\[(?:본문|고칠 점|판정|개요)\]", ln) for ln in (text or "").splitlines())
    return hits if (len(hits) >= 2 or heads) else []


# 한자·중국어 낱말 — 서브·메인이 「58년의办学 역사」 처럼 중국어 낱말을 섞어 썼다(12-07 v4 7회차 요청 8). 행정 문서 본문에 한자는 드물다 —
# 자료(근거·양식 글·담당자 글)에 그대로 있는 표기만 두고, 나머지는 쓰기 전에 돌려보낸다. 근거를 모르면(evidence None) 두 글자 이상만 본다
# 일본어 가나도 같은 덩이로 — 「교육과정 혁신과 산학협력 강화를により 도약」(12-27 v4 1227 요청 12 서브)
_HAN_RUN = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")


def foreign_han(text: str, evidence: list[str] | None) -> list[tuple[str, str]]:
    """본문에 섞인 한자 낱말 가운데 자료에 없는 것 — [(낱말, 앞뒤 글)]. 표·도식 줄도 본다."""
    given = "\n".join(str(e) for e in (evidence or []) if e)
    out: list[tuple[str, str]] = []
    for m in _HAN_RUN.finditer(text or ""):
        w = m.group(0)
        if (evidence is None and len(w) < 2) or (given and w in given) or any(w == x for x, _ in out):
            continue
        out.append((w, (text[max(0, m.start() - 12):m.end() + 12]).replace("\n", " ").strip()))
    return out[:8]


def han_note(found: list[tuple[str, str]]) -> str:
    return ("본문에 한자·중국어·일본어 글자가 섞였다: " + " / ".join(f"{w}(「…{c}…」)" for w, c in found[:4])
            + " — 그 낱말을 뜻이 같은 한국어로 바꿔 그 줄만 고쳐 다시 쓴다(앞뒤 낱말과 띄어쓰기를 맞춘다). 자료에 그대로 있는 한자 표기만 쓴다.")


GATE_UNREAD = "근거를 읽지 못해 수치를 대 보지 못했다 — 넣지 않았다. 같은 값을 한 번 더 넣는다(근거에 있는 값이면 들어간다)."


def dates_note(text: str, evidence: list[str]) -> str | None:
    """표·칸·찾아 바꾸기로 넣는 날짜의 관문 — 월·일이 근거에 없으면 거절 까닭(verify.numbers.unsupported_dates).
    12-08 대화 947: 운영기간을 자료 어디에도 없는 「2026. 03. 02. ~ 2026. 06. 13.」 으로 바꿨다(낱 숫자 대조는 3·2·13 을 다른 곳에서 찾아 통과)."""
    from zzaimy.verify.numbers import unsupported_dates
    bad = unsupported_dates(text, evidence)
    if not bad:
        return None
    return ("근거에 없는 날짜: " + ", ".join(f"「{b}」" for b in bad[:6])
            + " — 날짜는 담당자 요청 글·대화·자료(운영계획서 등)에 있는 월·일만 쓴다. 해만 바꾸라는 요청(올해 보고서)이면 자료의 월·일에 "
              "연도만 바꾼다(예: 자료 「2025. 09. 01.」 → 「2026. 09. 01.」). 자료에 없으면 「확인 필요」 로 두고 끝맺음에 알린다.")


def mask_numbers(text: str, evidence: list[str]) -> tuple[str, list[str]]:
    """근거에 없는 수치만 「확인 필요」 로 바꾼 글과 바꾼 수치 — 같은 숫자라도 근거가 있는 자리는 그대로(mask_unsupported 가 자리마다 판단)."""
    from zzaimy.verify.numbers import context_check_on, mask_unsupported
    new, bad = mask_unsupported(text, [e for e in evidence if e], context=context_check_on())
    if not bad:
        return text, []
    # 바꾼 자리는 [확인 필요] 로 — 맨 글자로 바꾸면 「약 확인 필요 증가함」「AI데이터센터 +확인 필요 반도체」 처럼 문장이 깨져 보였다
    # (12-12 v4 회차 12 요청 26 마무리 검수). 괄호가 있으면 담당자가 채울 빈칸으로 바로 읽힌다
    out = re.sub(r"○○[가-힣%A-Za-z]*", "[확인 필요]", new)
    if re.search(r"[가-힣A-Za-z]\[확인 필요\]", out) and not re.search(r"[가-힣A-Za-z]\[?확인 필요", text):
        # 낱말에 붙은 번호(「과제2」)를 바꾸면 「과제확인 필요」 처럼 글이 망가진다 — 바꾸지 않고 막힌 대로 둔다(에이전트가 고친다, 12-12)
        return text, []
    return out, list(dict.fromkeys(bad))[:12]


def order_note(text: str) -> str | None:
    """항목 번호 차례가 꼬인 줄을 짚은 거절 까닭 — 없으면 None. 코드는 번호를 고치지 않는다(어느 단계 항목인지는 글 뜻으로 정할 일이라
    모델이 고친다). 12-28 특성화 회차 1229 요청 8: 「1) 가) (1)(2) 나) (1)(2)」 뒤 「2)」 여야 할 줄을 「(2)」 로 쓰고, 「다)」 뒤 문장을
    「가)」 로 다시 시작해 차례가 꼬인 채 들어갔다."""
    slips = _ww.marker_order_slips(text)
    if not slips:
        return None
    parts = []
    for x in slips[:3]:
        line = f"「{x['line'][:40]}」"
        if x["kind"] == "첫 번호":
            parts.append(f"{line}: {x['prev']} 아래 처음 항목인데 {x['line'].split()[0]} 로 시작 — 이 단계는 {x['want']} 부터")
            continue
        what = {"거듭": f"같은 단계 앞 항목도 {x['prev']}", "거꾸로": f"같은 단계 앞 항목이 {x['prev']} 인데 번호가 거꾸로 감",
                "다시 1": f"같은 단계 앞 항목이 {x['prev']} 인데 1 로 다시 시작"}[x["kind"]]
        alt = [f"이어지는 항목이면 {x['want']}"]
        if x["up"]:
            alt.append("위 단계 항목이면 " + " 또는 ".join(x["up"][::-1]))
        if x["down"]:
            alt.append(f"{x['prev']} 의 아래 내용이면 {x['down']}")
        parts.append(f"{line}: {what} — " + ", ".join(alt))
    more = f" 외 {len(slips) - 3}곳" if len(slips) > 3 else ""
    return ("항목 번호 차례가 꼬였다(같은 단계 번호는 하나씩 늘고, 위 단계로 돌아오면 그 단계의 다음 번호, 새로 내려간 단계는 1 부터): "
            + " / ".join(parts) + more
            + " — 각 줄이 어느 단계 항목인지 글 뜻으로 정해 부호를 고친 본문 전체를 다시 쓴다(내용은 그대로).")


def empty_head_note(text: str) -> str | None:
    """같은 단계 형제 항목에는 본문이 있는데 혼자 본문 없이 끝난 소제목을 짚은 거절 까닭 — 없으면 None(webhwp_write.empty_heads).
    코드는 지우지도 채우지도 않는다 — 쓸 내용이 자료에 있으면 본문을, 없으면 소제목을 빼는 것은 모델이 정한다.
    12-28 특성화 회차 1229 요청 17: 「1) 기본계획의 정원 감축 필수 조건 …」 아래 문장이 빠지고 바로 「2) 대학 현황 …」 이 이어졌다."""
    heads = _ww.empty_heads(text)
    if not heads:
        return None
    more = f" 외 {len(heads) - 3}곳" if len(heads) > 3 else ""
    return ("본문 없는 소제목: " + " / ".join(f"「{h[:40]}」" for h in heads[:3]) + more
            + " — 같은 단계의 다른 항목에는 아래 글이 있는데 이 소제목 아래에는 글이 없다. 자료 근거로 그 아래 본문을 쓰거나, "
              "쓸 내용이 없으면 그 소제목 줄을 빼고(뒤 항목 번호는 차례대로 당긴다) 본문 전체를 다시 쓴다.")


_PROBE = re.compile(r"\b(?:PLACEHOLDER\w*|TODO|DUMMY\w*|LOREM\w*|TEST_\w+|[A-Z]{3,}_[A-Z0-9]+(?:_[A-Z0-9]+)*)\b")


def check_body(text: str, evidence: list[str] | None, limit: int, numbers: bool = True) -> str | None:
    """절 본문 품질 관문 — 메인 직접 쓰기와 서브(절 맡기기)가 같은 것을 지난다. 통과면 None, 아니면 거절 까닭.
    - 양식 예시 글자(○○·OO·000·□□)가 남은 줄
    - 자료에 없는 한자·중국어 낱말(foreign_han)
    - 근거(요청·찾은 근거·작업본의 양식 글·담당자 글)에 없는 수치 — evidence 가 None 이면(근거를 모르는 호출부) 보지 않는다
    - 항목 번호 차례가 꼬인 줄(같은 단계 번호 거듭·거꾸로·1 로 다시, 새로 내려간 단계가 1 아닌 수로 시작 — order_note)
    - 형제 항목에는 본문이 있는데 혼자 본문 없이 끝난 소제목(empty_head_note)
    - 길이: 문맥 한도의 BODY_SHARE 를 넘는 본문"""
    from zzaimy.app import llm_budget
    from zzaimy.verify.numbers import mask_unsupported

    crit = critique_lines(text)
    if crit:
        return ("점검·검토 메모(고칠 점)가 본문에 섞였다 — 문서에 들어갈 본문만 쓴다: " + " / ".join(crit[:3]))
    probe = _PROBE.findall(text or "")
    if probe and not any(pr in "\n".join(str(e) for e in (evidence or [])) for pr in probe):
        # 칸이 써지는지 보려고 「PLACEHOLDER_CHECK」 같은 시험 글을 문서에 썼다(12-13 v4 회차 12 요청 30) — 문서에는 본문만
        return ("시험용 글(" + ", ".join(dict.fromkeys(probe[:3])) + ")은 문서에 쓰지 않는다 — 칸 상태는 hwp_fields·hwp_review 로 보고, "
                "쓸 때는 실제 본문만 쓴다.")
    ev_ = "\n".join(str(e) for e in (evidence or []))
    body_ = re.sub(r"```.*?(?:```|$)", "", text or "", flags=re.S)        # 도식·그림 블록의 「|」·영어 열쇠말은 본문이 아니다
    lat = foreign_latin(body_, ev_)
    if lat:
        # 「월간Units」·「타 사업 책임자와 jointly」 — 로컬 모델이 낱말을 영어로 흘렸다(12-13 v4 회차 12 요청 37)
        return ("한국어 문서에 영어 낱말 " + ", ".join(f"「{w}」" for w in lat[:4]) + " 이(가) 섞였다 — 한글 낱말로 바꿔 쓴다. "
                "자료에 그대로 있는 이름(기관·제품·약어)이면 자료 표기대로 쓴다.")
    meta_ = eval_talk_hit(body_, ev_)
    if meta_:
        return (f"평가자에게 하는 말·글 자체를 설명하는 말(「{meta_.group(0)}」)은 계획서 본문에 쓰지 않는다 — 어느 자료로 썼는지·평가 지표에 맞는지는 "
                "적지 않고, 본교가 무엇을 어떻게 하는지만 쓴다.")
    # 「<표> 핵심성과지표 총괄표(표144 참조)」 처럼 이미 있는 표를 가리키는 줄은 제목이 아니다 — 막혀 세 번 고쳐 씀(12-23 v4 재회차 요청 32)
    cap_ = next((m_ for m_ in re.finditer(r"(?m)^\s*[<〈＜]\s*표\s*[\dA-Za-z\-]*\s*[>〉＞][^\n]*", body_)
                 if not re.search(r"표\s*\d+\s*(?:참조|참고)", m_.group(0))), None)
    if cap_ and not re.search(r"(?m)^\s*\|?\s*:?-{3,}", body_):
        # 표 제목만 쓰고 표가 없다(12-13 회차 12 요청 31·38 검수 「<표 105> 제목만 있고 본문이 없다」)
        return (f"표 제목 「{cap_.group(0).strip()[:40]}」 만 있고 표가 없다 — 표를 마크다운 표로 함께 쓰거나, 양식에 표 자리가 있으면 "
                "그 표 칸에 채우고 이 제목 줄은 뺀다.")
    # 쓰기가 고쳐 넣는 꼴(구분 줄·목록 세로줄·울타리 없는 도식)은 막지 않는다 — 쓰기와 같은 손질 뒤 도식 블록을 빼고 본다
    pipes = _pipe_lines(re.sub(r"```.*?(?:```|$)", "", tidy_lines(body_), flags=re.S))
    if pipes:
        return ("세로줄(|)로 이은 줄 " + " / ".join(f"「{x[:40]}」" for x in pipes[:2]) + " 은 표로 들어가지 않고 평문이 된다 — "
                "표면 머리줄 다음에 |---|---| 줄을 넣은 마크다운 표로, 아니면 - 목록으로 쓴다.")
    note_ = _TBD_NOTE.search(text or "")
    if note_:
        # 본문 안 「[확인 필요 — 구체적 추진내용이 자료에 명시되지 않음]」 같은 작성자 메모(12-28 회차 1228 요청 23) — 제출 문서에 남는다
        return (f"본문에 작성자 메모 「{note_.group(0)[:50]}」 가 들어갔다 — 본문 자리는 「[확인 필요]」 만 두고(또는 그 줄을 빼고), "
                "무엇이 왜 없는지는 끝맺음에서 담당자에게 묻는다.")
    ph = _ph_lines(text)
    if ph:
        return ("양식 예시 글자(○○·000 등)가 남았다 — 모르는 값은 그 줄을 빼고 「확인 필요」 로 돌린다: " + " / ".join(ph[:4]))
    han = foreign_han(text, evidence)
    if han:
        return han_note(han)
    order_ = order_note(tidy_lines(body_))
    if order_:
        return order_
    head_ = empty_head_note(tidy_lines(text or ""))
    if head_:
        return head_
    if llm_budget.estimate_tokens(text) > int(limit * BODY_SHARE):
        return f"본문이 너무 길다(문맥 한도의 {int(BODY_SHARE * 100)}% 넘음) — 절을 나눠 쓰거나 줄인다."
    if evidence is not None and numbers:
        from zzaimy.verify.numbers import context_check_on
        _, bad = mask_unsupported(text, [e for e in evidence if e], context=context_check_on())
        if bad:
            # 막힌 수치가 든 줄을 함께 보여 준다 — 같은 본문을 되풀이하지 않고 그 줄만 고치게(일정이면 기간 안의 날짜를 지어내지 않고 단계 이름으로)
            lines = [ln.strip()[:70] for ln in (text or "").splitlines() if any(b in ln for b in bad[:8])][:3]
            from zzaimy.verify.numbers import scale_slips
            slips = scale_slips(list(dict.fromkeys(bad[:8])), [e for e in evidence if e])
            rh = ratio_hint(text, list(dict.fromkeys(bad[:8])), [e for e in evidence if e])
            return ("근거에 없는 수치: " + ", ".join(dict.fromkeys(bad[:8]))
                    + (" (든 줄: " + " / ".join(lines) + ")" if lines else "")
                    + (" [단위 셈 확인: " + "; ".join(slips[:3]) + "]" if slips else "")
                    + (" [비율: " + rh + "]" if rh else "")
                    + " — 찾은 근거·담당자가 알려 준 값에 있는 수치만 쓴다(같은 숫자라도 근거에서 단위·대상이 다르면 근거가 아니다 — "
                      "날짜나 다른 항목의 숫자로 인원·횟수·대상 값을 만들지 않는다). 그 줄만 고쳐 다시 쓴다: 모르는 값은 「확인 필요」 로 바꾸고, "
                      "일정은 담당자가 준 시작·끝만 날짜로 쓰고 그 사이는 단계 이름(준비·운영·평가 등)으로 나눈다. 같은 본문을 그대로 다시 내지 않는다. "
                    + SUM_HINT)
    return None


# 절 사이 되풀이 — 절마다 같은 개요(기간·장소·참가 인원·목적)를 다시 쓰던 것(11-10 결과보고서 25개 절). 문장 비교는 출처 괄호·번호 머리·
# 띄어쓰기·문장 부호를 뗀 글의 세 글자 조각 겹침으로(낱말 순서가 조금 바뀐 같은 문장도)
_SRC_PAREN = re.compile(r"[(（]\s*(?:출처|자료|근거)[^)）]*[)）]")
_LINE_HEAD = re.compile(r"^\s*(?:\d+[.)]|[가-하][.)]|\(\d+\)|\([가-하]\)|[-·•●○◦▪■□※>]+)\s*")
REPEAT_MIN = 15          # 이보다 짧은 문장(정규화 글자 수)은 비교하지 않는다 — 「확인 필요」·짧은 항목 이름은 겹쳐도 된다
REPEAT_SIM = 0.6         # 세 글자 조각 자카드 — 이 이상이면 같은 문장으로 본다
REPEAT_SIM_SHORT = 0.8   # 짧은 문장(30자 아래)은 사업 이름 같은 머리 낱말만으로 비슷해 보이니 더 엄격히
REPEAT_COUNT = 2         # 같은 문장이 이만큼 이상이면 한 번 돌려준다


def _sent_key(s: str) -> str:
    return re.sub(r"[\s\W_]+", "", _LINE_HEAD.sub("", _SRC_PAREN.sub("", s or "")))


def _sentences(text: str) -> list[str]:
    """글 줄(표 줄 빼고)을 문장으로 — 줄마다, 줄 안은 「다./함./임.」 같은 끝 뒤에서 나눈다."""
    out = []
    for ln in (text or "").splitlines():
        if ln.strip().startswith(("|", "<표", "[표", "&lt;표")):     # 표 줄·표 제목은 문장이 아니다
            continue
        out += [x.strip() for x in re.split(r"(?<=[다함음임됨요][.。])\s+", ln) if x.strip()]   # 날짜 「2018. 6.」 에서는 나누지 않는다
    return out


def _grams(k: str) -> set[str]:
    return {k[i:i + 3] for i in range(max(1, len(k) - 2))}


_HEAD_MARK = re.compile(r"^\s*(?:\(\d{1,2}\)|\d{1,2}[.)]|\([가-하]\)|[가-하][.)]|[①-⑳]|[IVX]+\.|[ⅠⅡⅢⅣⅤ]+\.?)\s*")


def _form_head(line: str) -> bool:
    """번호 붙은 짧은 제목 줄(「(다) 1단계 추진일정 및 학과구조 개편 연계」「(2) 추진일정: 2026. 10.~2028. 02.」) — 프로그램마다 같은
    양식 제목이 되풀이되는 것이 맞다. 되풀이 점검이 이 줄들을 같은 문장으로 세어 프로그램2 절 쓰기를 돌려보내다가 잇단 실패로 멈췄다
    (12-26 v4 1225 요청 25). 문장 끝(~다.·~함.)이 있거나 긴 줄은 본문이다."""
    m = _HEAD_MARK.match(line or "")
    if not m:
        return False
    body = line[m.end():].strip()
    return 0 < len(body) <= 40 and not re.search(r"[다함음임됨요]\s*[.。]?\s*$", body)


_LEAD_END = re.compile(r"(?:다음|아래)과\s*같(?:음|다|으며|고)\s*[.:：]?\s*$")
_NUM_HEAD = re.compile(r"\s*(?:\((\d{1,2})\)|(\d{1,2})\)|(\d{1,2})\.(?!\d)|([①-⑳]))\s*\S")
_SEE_REF = re.compile(r"\s*\(\s*[「『][^」』]{1,60}[」』]\s*의?\s*(?:표|그림|도식)\s*참조\s*\)\s*$")


def dangling_leads(text: str) -> list[tuple[str, str]]:
    """「…는 다음과 같음」 으로 표·목록을 예고했는데 바로 뒤가 예고한 것이 아닌 곳 — [(예고 문장 끝 40자, 까닭)].
    뒤가 같은 꼴 번호의 다음 항목(「2)」「(2)」 — 1 이 아닌 번호)이면 표가 빠진 것이고, 「(「…」의 표 참조)」 한 줄이면 다른 절 표로 미룬 것이다.
    v4 1230 작업본에서 19곳 중 11곳(되돌리기로 표가 밀린 곳 4, 다른 절 표 참조 3, 예고만 한 곳 2 …) — 읽는 사람에겐 빈 예고다.
    목록 시작(「1)」·글머리표)·표·그림·도식·빈 줄 뒤 표는 바른 예고로 본다."""
    lines = [ln for ln in (text or "").splitlines()]
    out: list[tuple[str, str]] = []
    for i, ln in enumerate(lines):
        t = ln.strip()
        if not t or t.startswith("|") or not _LEAD_END.search(t):
            continue
        nxt = next((x.strip() for x in lines[i + 1:] if x.strip()), "")
        why = ""
        if _SEE_REF.match(nxt):
            why = "다른 절 표 참조로 미룸"
        else:
            m = _NUM_HEAD.match(nxt)
            if m:
                g = m.group(1) or m.group(2) or m.group(3)
                n = int(g) if g else "①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳".index(m.group(4)) + 1
                if n != 1:
                    why = "바로 뒤가 다음 번호 항목"
        if why:
            tail = re.sub(r"\s+", " ", t)[-40:]
            if (tail, why) not in out:
                out.append((tail, why))
    return out


def repeated_lines(text: str, others: list[str]) -> list[str]:
    """text 의 문장 가운데 others(다른 절 글)에 거의 같은 문장이 있는 것 — 앞 60자씩."""
    pool = []
    for o in others:
        for x in _sentences(o):
            k = _sent_key(x)
            if len(k) >= REPEAT_MIN:
                pool.append((k, _grams(k)))
    if not pool:
        return []
    hits = []
    for x in _sentences(text):
        k = _sent_key(x)
        if len(k) < REPEAT_MIN or _form_head(x):
            continue
        g = _grams(k)
        if any(len(g & pg) / max(1, len(g | pg)) >= (REPEAT_SIM if min(len(k), len(pk)) >= 30 else REPEAT_SIM_SHORT)
               or (min(len(k), len(pk)) >= 0.7 * max(len(k), len(pk)) and (k in pk or pk in k)) for pk, pg in pool):
            hits.append(x.strip()[:60])
    return hits


# 같은 틀 되풀이 — 수·연도·이름만 바꾼 같은 문장이 여러 절에 3번 이상(12-29 v4 1230 요청 28: 5개년 추진계획 연차 문장이 프로그램마다 같은 틀).
# 문장의 수·연도(「'29」)·영문 약어 풀이 괄호(「(Continuous Quality Improvement)」)·꺾쇠 이름(「…」)을 자리표로 바꾼 뼈대가 같으면 한 묶음.
# 약어 풀이를 여러 곳에서 되풀이한 것도 따로 짚는다(처음 한 번만 풀어 쓰면 된다). 표 칸·목차·제목 줄·짧은 문장(30자 미만)·양식에 있던 글은 뺀다
TPL_MIN = 30             # 이보다 짧은 문장은 보지 않는다
TPL_COUNT = 3            # 같은 뼈대가 이만큼 이상이고
TPL_SECTIONS = 2         # 이만큼 이상의 절에 걸칠 때 짚는다
_TPL_ABBR = re.compile(r"([A-Z][A-Za-z0-9]{1,9})[ \t]*[(（]([A-Za-z][A-Za-z ,&\-]{5,80})[)）]")
_TPL_SLOT = re.compile(r"[(（][^()（）\n]{0,80}[A-Za-z][^()（）\n]{0,80}[)）]|[「『][^」』\n]{1,60}[」』]|['’‘]\d{2}(?!\d)|\d[\d,.]*")
_TPL_HEAD = re.compile(r"^\s*(?:[ⅠⅡⅢⅣⅤⅥ]+\.?|\d+(?:\.\d+)+\.?|\d+\.|\d+\)|\(\d+\)|[가-하][.)]|\([가-하]\)|[①-⑳])\s*\S")
_TPL_END = re.compile(r"[다함음임됨요]\s*[.。]?\s*$")
_TPL_TOC = re.compile(r"(?:[·.…]{3,}|\s{2,})\s*\d{1,3}\s*$")


def _tpl_skeleton(s: str) -> str:
    return _sent_key(_TPL_SLOT.sub("#", s))


def template_repeats(text: str, form_keys=None) -> dict:
    """작업본 글에서 같은 틀 되풀이 — {"frames": [(묶음 수, [절 이름…], 한 예)], "abbr": [(약어 풀이, 횟수, [절 이름…])]}.
    절 이름은 번호 붙은 짧은 제목 줄(문장 끝 없음). form_keys(양식에 처음부터 있던 글 열쇠, 공백 뺀 앞 80자)에 든 줄은 뺀다."""
    form_keys = form_keys or set()
    sec = ""
    groups: dict = {}
    abbr: dict = {}
    for ln in (text or "").splitlines():
        st = ln.strip()
        if not st or st.startswith(("|", "<표", "[표", "&lt;표")) or _TPL_TOC.search(st):
            continue
        if _TPL_HEAD.match(st) and len(st) <= 60 and not _TPL_END.search(st):
            sec = st[:40]
            continue
        if re.sub(r"\s+", "", st)[:80] in form_keys:
            continue
        for x in _sentences(st):
            if len(x) < TPL_MIN or not _TPL_END.search(x) or _form_head(x):
                continue
            for a in _TPL_ABBR.finditer(x):
                e_ = abbr.setdefault((a.group(1), re.sub(r"\s+", " ", a.group(2).strip().lower())), [a.group(0), []])
                e_[1].append(sec)
            k = _tpl_skeleton(x)
            if len(k) >= 15:
                groups.setdefault(k, []).append((sec, x.strip()))
    frames = []
    for k, occ in groups.items():
        secs = list(dict.fromkeys(s_ for s_, _x in occ))
        if len(occ) >= TPL_COUNT and len(secs) >= TPL_SECTIONS:
            frames.append((len(occ), secs, occ[0][1]))
    frames.sort(key=lambda z: -z[0])
    ab = []
    for shown, secs in abbr.values():
        if len(secs) >= TPL_COUNT:
            ab.append((shown, len(secs), list(dict.fromkeys(secs))))
    ab.sort(key=lambda z: -z[1])
    return {"frames": frames, "abbr": ab}


def template_issue(text: str, form_keys=None) -> str:
    """다시 읽기 문제 후보 한 줄 — 없으면 빈 글. 고치는 것은 모델(연차 문장은 그 해 산출물·지표로, 약어 풀이는 처음 한 번만)."""
    r = template_repeats(text, form_keys)
    parts = []
    if r["frames"]:
        ex = "; ".join(f"{n}곳 — " + "·".join(f"「{s_ or '(절 이름 없음)'}」" for s_ in secs[:4]) + f" 예: 「{storage_clip(x, 70)}」"
                       for n, secs, x in r["frames"][:3])
        parts.append(f"수·연도·이름만 다르고 나머지가 같은 문장이 여러 절에 되풀이된 묶음 {len(r['frames'])}개({ex})")
    if r["abbr"]:
        ex = "; ".join(f"「{a}」 {n}곳(" + "·".join(f"「{s_ or '(절 이름 없음)'}」" for s_ in secs[:3]) + ")" for a, n, secs in r["abbr"][:3])
        parts.append(f"같은 약어 풀이를 여러 곳에 되풀이 {len(r['abbr'])}개({ex})")
    if not parts:
        return ""
    return (" / ".join(parts) + " — 같은 틀 문장은 그 절에 맞게 다시 쓴다: 연차 문장은 그 해의 산출물·지표·활동으로 바꾸고, 같은 문장은 한 곳에만 둔다. "
            "약어 풀이는 처음 나온 곳에서 한 번만 하고 뒤로는 약어만 쓴다(hwp_replace·hwp_write). 양식이 요구한 같은 꼴이면 그대로 둔다.")


def storage_clip(s: str, n: int) -> str:
    s = re.sub(r"\s+", " ", s or "").strip()
    return s if len(s) <= n else s[:n - 1] + "…"


def length_hint(guide: str) -> str:
    """양식 안내 글의 분량 안내(「2쪽 이내」「500자 내외」) — 없으면 빈 글."""
    m = re.search(r"(\d+(?:\.\d+)?\s*(?:쪽|페이지|매|자|줄))\s*(?:이내|내외|정도|분량|이하)?", guide or "")
    return m.group(0).strip() if m else ""


# 작성방법 글이 요구하는 본문 요소 — 서식 일반의 낱말로 읽는다(특정 양식·사업의 규칙이 아니다)
_GUIDE_MARK = re.compile(r"작성\s*방법|작성\s*요령|작성\s*지침|작성\s*가이드|※\s*작성")
_NEEDS = (("표", re.compile(r"(?<![가-힣])표(?:로|에|를|와|\s|\(|$)|일정표|내역|연차별|월별|분기별|[가-힣]+\s*현황표")),
          ("도식", re.compile(r"도식|체계도|조직도|흐름도|모식도|구성도|그림|추진\s*체계")),
          ("출처", re.compile(r"출처")))


def guide_of(context: str) -> str:
    """필드 앞뒤 양식 글에서 작성방법 상자 글만 — 마지막 작성방법 표시부터 쓸 자리까지. 표시가 없으면 빈 글(앞 절 본문을 안내로 읽지 않게)."""
    head = (context or "").split("[이 자리에 쓴다]")[0]
    marks = list(_GUIDE_MARK.finditer(head))
    return head[marks[-1].start():].strip() if marks else ""


def _with_guide(ctx: str, guide: str) -> str:
    """앞뒤 양식 글에 뗀 안내를 쓸 자리 표시 바로 앞에 되붙인다(guide_of 가 읽는 자리 — 위 단계 제목의 안내보다 이 절의 안내가 뒤에 와 먼저 읽힌다)."""
    if not guide or guide.strip() in ctx:
        return ctx
    mark = "[이 자리에 쓴다]"
    return ctx.replace(mark, guide + "\n" + mark, 1) if mark in ctx else (ctx + "\n" + guide).strip()


_OPTIONAL = re.compile(r"가능|자율|필요\s*시|권장")


def needs_of(guide: str) -> list[str]:
    """작성방법이 요구한 요소(표·도식·출처). 도식은 「그림, 도표 등 활용 가능」「자율적으로 작성 가능」 처럼 고를 수 있게 둔 항목이면
    요구로 보지 않는다 — 그런 절 셋(4-4·2.2·2.)이 요청마다 「도식 없음」 으로 나와 모델이 매번 흘려보냈다(12-24 v4 회차 요청 30~44)."""
    out = []
    for k, pat in _NEEDS:
        if k == "도식":
            items = re.split(r"(?:^|\s)(?=\d+\)\s)|(?<=다)\.\s*|\n|(?=※)|\s-\s|(?<=하고)\s|(?<=하며)\s", guide or "")
            # 「그림, 도표 등 활용 가능」 은 쉼표가 낱말 나열이다 — 쉼표 뒤가 새 지시(「…제시하고, 필요시 표」)일 때만 나눈다
            items = [p_ for it in items for p_ in re.split(r",\s*(?=필요\s*시|가능|자율)", it)]
            if any(pat.search(it) and not _OPTIONAL.search(it) for it in items):
                out.append(k)
        elif pat.search(guide or ""):
            out.append(k)
    return out


def body_shape(text: str) -> dict:
    """쓴 본문의 모양 — 표·도식 블록 수, 번호 체계(1) 가) (1)), 글자 수, 출처 표기."""
    from zzaimy.app import webhwp_write as ww
    items = ww.parse_body(text)
    plain = "\n".join(str(v) for k, v in items if k == "text")
    return {"tables": sum(1 for k, _ in items if k == "table"), "diagrams": sum(1 for k, _ in items if k == "diagram"),
            "numbered": bool(re.search(r"(^|\n)\s*(\d+\)|[가-하]\)|\(\d+\))", plain)),
            "chars": len(re.sub(r"\s+", "", text or "")),
            "sources": bool(re.search(r"출처|자료\s*[:：]|《[^》]+》", text or ""))}


def masked_prose_note(text: str, limit: int = 3) -> str:
    """수치 관문이 「확인 필요」 로 바꾼 자리 가운데 본문 문장(표 줄·도식 밖)에 든 것을 짚는 알림.
    12-29 v4 1230 요청 9·11: 모델이 셈한 값(정원 비중·「약 4주」)이 가려져 「약 [확인 필요] 단계적 절차」「전체 정원의 [확인 필요]」
    처럼 깨진 문장이 그대로 남았다 — 알림이 「근거를 찾으면 그 자리만 고친다」 뿐이라 근거가 없으면 손대지 않았다.
    표 칸은 비워 둘 자리라 짚지 않는다. 고칠지(수를 빼고 다듬을지·근거를 찾을지)는 모델이 정한다."""
    from zzaimy.app import webhwp_write as ww
    hits = []
    for kind, val in ww.parse_body(text or ""):
        if kind != "text":
            continue
        for line in str(val).split("\n"):
            ln = line.strip()
            if "[확인 필요]" in ln and not ln.startswith("|"):
                i = ln.find("[확인 필요]")
                hits.append(ln[max(0, i - 30):i + 40])
    if not hits:
        return ""
    return (f"\n[깨진 문장] 본문 문장 {len(hits)}곳에 「확인 필요」 가 들어가 읽히지 않는다: "
            + " / ".join(f"「…{h}…」" for h in hits[:limit])
            + " — 근거가 없으면 그 수 없이도 뜻이 서게 문장을 다듬고(hwp_replace, 「약」「전체의」 같은 꾸밈도 함께), "
              "꼭 수가 있어야 하는 문장이면 근거를 찾는다(셈한 비율은 근거 수로 결과까지 적은 식 「917÷2,161×100=42.4%」 을 함께 쓰면 통과한다).")


def missing_needs(need: list[str], shape: dict) -> list[str]:
    have = {"표": shape.get("tables", 0) > 0, "도식": shape.get("diagrams", 0) > 0, "출처": shape.get("sources", False)}
    return [n for n in need if not have.get(n, True)]


def lead_lines(data: bytes, limit: int = 20, width: int = 60) -> list[str]:
    """문서 앞부분 글 줄(표지·머리) — 칸 안팎을 가리지 않고 첫 섹션의 글 문단을 차례대로(같은 글은 한 번, 줄마다 width 자까지).
    양식을 불러온 뒤 에이전트가 표지의 사업명·연도·날짜를 이 문서에 맞게 고칠지 판단하는 재료다(칸은 hwp_fill, 칸 밖 글은 hwp_replace)."""
    import io
    import zipfile
    from zzaimy.app import webhwp_edit_ops as eo
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        secs = sorted([n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)],
                      key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        xml = z.read(secs[0]).decode("utf-8", "ignore") if secs else ""
    except (zipfile.BadZipFile, KeyError, OSError):
        return []
    out: list[str] = []
    for s, e, _d in eo._paras(xml):
        seg = xml[s:e]
        if re.search(r"<hp:p\b", seg[1:]):                # 표를 품은 바깥 문단은 건너뛰고 칸 안 문단을 읽는다
            continue
        t = eo._text(seg)
        if t and t not in out:
            out.append(t[:width])
        if len(out) >= limit:
            break
    return out


HU_PER_MM = 283.465               # HWPUNIT(1/7200 인치) — 1mm
CHAR_MM = 3.6                     # 본문 글자 한 자의 가로 폭(10pt 한글 근사) — 칸에 들어갈 글자 수 어림
NARROW_MM = 70                    # 이보다 좁은 표 칸은 「짧은 값 칸」 — 여러 문장짜리 본문 자리가 아니다
NARROW_LINES = 3                  # 짧은 값 칸에 둘 줄 수(넘으면 칸이 세로로 늘어 글자가 한두 자씩 쌓인다)


def field_rooms(data: bytes) -> dict[str, dict]:
    """필드마다 자리 — {이름: {cell_mm: 든 표 칸 폭(mm, 표 밖이면 None), budget: 짧은 값 칸이면 글자 수 예산, guide: 작성방법 안내 상자 안인가}}.
    양식 칸 이름이 아니라 자리의 모양(칸 폭·안내 상자 표시)으로 읽는다 — 쓰는 쪽에 알리고 관문이 쓴다."""
    import io
    import zipfile
    from zzaimy.app import webhwp_fields as wf
    from zzaimy.app import webhwp_write as ww
    out: dict[str, dict] = {}
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        secs = [n for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n)]
    except (zipfile.BadZipFile, OSError):
        return out
    for n in sorted(secs):
        xml = z.read(n).decode("utf-8", "ignore")
        boxes = wf._guide_spans(xml)                        # 작성방법·작성요령·예시 상자(표) — 그 안은 쓸 자리가 아니다
        for m in ww._BEGIN.finditer(xml):
            name = ww._unq(m.group(2))
            if name in out or name.startswith("문단:"):
                continue
            hu = ww._cell_width(xml, m.start())
            mm = round(hu / HU_PER_MM) if hu else None
            title = re.sub(r"^(칸|절|입력|표\d+):", "", name)
            guide = any(a <= m.start() < b for a, b in boxes) or bool(wf._NOTE.search(title))   # 상자 안이거나 이름이 「~기재」 꼴 안내 문장
            if hu and not guide:                                          # 같은 칸 안에서 이 필드 앞 글이 작성방법 안내로 시작하면 안내 상자다
                tc = xml.rfind("<hp:tc", 0, m.start())
                cell_head = re.sub(r"<[^>]+>", "", ww._PARAMS.sub("", xml[tc:m.start()])).strip()
                guide = bool(wf._GUIDE.search(cell_head[:200]))
            budget = int(mm / CHAR_MM) * NARROW_LINES if mm and mm < NARROW_MM else None
            out[name] = {"cell_mm": mm, "budget": budget, "guide": guide}
    return out



def past_doc_form(db, t: dict) -> bool:
    """지난 문서에서 모은 양식인가(값이 채워져 있을 수 있는 완성본) — 문서함 「지난 사업 문서」 아래이거나 출처가 「양식:doc-」.
    플랫폼이 짠 공통 양식·올린 빈 양식은 아니다. 실제로 비울지는 form_blank.looks_filled 가 내용으로 정한다."""
    import unicodedata

    from zzaimy.app import past_forms
    path = unicodedata.normalize("NFC", str((t or {}).get("path") or "")).replace("\\", "/")
    if f"/{past_forms.ROOT}/" in path:
        return True
    try:
        src = str(webhwp.meta(db, int(t["id"])).get("source") or "")
    except Exception:
        src = ""
    return src.startswith("양식:doc-")


def _dg_queue() -> int:
    from zzaimy.app.delegate import QUEUE_MAX
    return QUEUE_MAX


def past_template_ids(db, fid) -> set[int]:
    """작업본이 지난 문서(값을 비운 작년 보고서·큰 원본의 구조 사본)에서 왔으면 그 원본과, 같은 내용으로 다시 올려 원본에 이어진 문서 id.
    근거 찾기에서 뺀다 — 양식으로 쓴 작년 문서의 값(참가 사업단·인원·금액)이 올해 문서에 근거인 척 들어가지 않게(11-11)."""
    if not fid:
        return set()
    try:
        from zzaimy.app import webhwp
        src = str((webhwp.meta(db, int(fid)) or {}).get("source") or "")
    except Exception:
        return set()
    m = re.match(r"doc:(\d+)\b", src)
    if not m or not (":지난문서" in src or ":구조사본" in src):
        return set()
    ids = {int(m.group(1))}
    try:
        with db._conn() as conn:
            ids |= {int(r[0]) for r in conn.execute("SELECT id FROM documents WHERE version_of = ?", (int(m.group(1)),)).fetchall()}
    except Exception:
        pass
    return ids



def drop_guide_echo(text: str, guide: str) -> str:
    """양식의 작성 안내(「※ 반드시 작품 완성 사진 … 첨부해주시기 바랍니다.」)를 그대로 옮긴 줄을 뺀다 — 27B 가 안내를 「> 」 상자로
    본문에 베껴 넣어 결과보고서에 안내가 두 번 남았다(12-07 캡스톤 5절). 줄의 글자(기호·띄어쓰기 뺌)가 안내 안에 통째로 들고 10자 넘을 때만."""
    if not guide or not text:
        return text
    sq = lambda x: re.sub(r"[^0-9A-Za-z가-힣]", "", x or "")
    g = sq(guide)
    keep = [ln for ln in text.split("\n") if not (len(sq(ln)) > 10 and sq(ln) in g)]
    return "\n".join(keep).strip()

def year_mismatch(text: str, title: str) -> str:
    """쓴 글의 기간·일자 연도가 문서 제목의 연도와 다르면 알림 한 줄 — 아니면 빈 글.
    12-07 캡스톤: 「2026 캡스톤디자인 결과보고서」 에 첨부 운영계획서의 「2025. 09. 01. ~ 2025. 12. 15.」 를 그대로 옮겼다(작년 계획서일 수 있다).
    판단은 에이전트 몫 — 코드는 어긋남만 짚는다."""
    ty = set(re.findall(r"(?<!\d)(20\d{2})(?!\d)", title or ""))
    if len(ty) != 1:
        return ""
    want = next(iter(ty))
    dates = re.findall(r"(?<!\d)(20\d{2})\s*[.\-/년]\s*\d{1,2}\s*[.\-/월]", text or "")
    other = sorted({y for y in dates if y != want})
    if not other or want in dates:
        return ""
    return (f"[연도 확인] 글의 일자 연도({', '.join(other)})가 문서 제목의 연도({want})와 다르다 — 근거가 지난해 문서라면 올해 값으로 바꾸거나 "
            "「확인 필요」 로 두고, 끝맺음에서 담당자에게 맞는지 묻는다.")

def _squash(s: str) -> str:
    """띄어쓰기 없이 — 제목 비교용."""
    return re.sub(r"[’‘`´]", "'", re.sub(r"\s+", "", s or ""))


def program_drift(paths: dict, field: str, text: str) -> tuple[str, str] | None:
    """같은 이름 칸(「(2) 1단계 세부 추진계획#10·#16」)에 쓸 글이 이 칸의 위 제목(프로그램 이름)보다 같은 이름의 다른 칸 위 제목과
    훨씬 더 맞는가 — 맞으면 (이 칸 위 제목, 더 맞는 위 제목), 아니면 None.
    12-28 v4 1229 요청 24: 서브가 #10(프로그램 1 아래) 칸에 프로그램 2 글·표를 썼다. 칸 이름(#번호)으로는 어느 프로그램인지 알 수 없어
    모델이 헷갈린다. 위 제목 낱말 가운데 여러 위 제목에 두루 나오는 낱말(운영·구축 등)은 빼고, 뚜렷한 낱말이 글에 얼마나 있는지만 센다."""
    base = lambda n: re.sub(r"#\d+$", "", str(n or ""))
    chain = [str(t) for t in (paths.get(field) or [])]
    if not chain or not text:
        return None
    sibs = [n for n in paths if n != field and base(n) == base(field) and paths.get(n)]
    own = chain[-1]
    others = list(dict.fromkeys(str(paths[n][-1]) for n in sibs if _squash(str(paths[n][-1])) != _squash(own)))
    if not others:
        return None
    words = lambda t: {w for w in re.findall(r"[가-힣A-Za-z]{2,}", str(t or ""))}
    # 흔한 낱말 — 문서의 여러 제목(위 제목 사슬·절 이름)에 두루 나오는 낱말(특성화·분야·운영 등)은 프로그램을 가르지 못한다
    heads = {_squash(re.sub(r"^(?:절|칸|입력):|#\d+$", "", str(t))): str(t) for n, p in paths.items() for t in [n, *(p or [])]}
    freq: dict[str, int] = {}
    for t in heads.values():
        for w in words(t):
            freq[w] = freq.get(w, 0) + 1
    common = {w for w, c in freq.items() if c >= 3}
    flat = re.sub(r"\s+", "", text)

    def score(t: str) -> tuple[int, int]:
        ws = words(t) - common
        return sum(1 for w in ws if w in flat), max(1, len(ws))
    own_hit, _ = score(own)
    ranked = sorted(((score(t), t) for t in others), key=lambda x: -x[0][0])
    (hit, size), other = ranked[0]
    second = ranked[1][0][0] if len(ranked) > 1 else 0
    # 이 칸 위 제목의 뚜렷한 낱말은 하나도 없고, 다른 위 제목의 뚜렷한 낱말이 셋 이상·그 제목의 60% 이상 있고, 다음 후보보다 확실히 많을 때만
    if own_hit == 0 and hit >= 3 and hit >= 0.6 * size and hit - second >= 2:
        return own, other
    return None


def _house_tables(data: bytes, put: list[str]) -> bytes:
    """방금 쓴 절에 새로 넣은 자료 표(첫 행이 모두 글 = 머리줄)를 학교 표 모양으로 — 머리줄 음영·굵게·가운데, 바깥 굵은 선.
    서식 표 모양을 못 찾으면 머리줄도 본문 칸과 같은 모양이라 원본(머리줄 음영 표)과 달리 밋밋하고 지저분해 보였다(11-12 특성화 재현).
    머리줄이 없는 상자·한 칸 표, 방금 쓴 문단 밖의 표(서식 표)는 건드리지 않는다. 실패하면 그대로."""
    if not put:
        return data
    from zzaimy.app import webhwp_style as ws
    from zzaimy.app import webhwp_profile as wp
    pids = set(str(p) for p in put)
    try:
        head_fill = (wp.profile(data).get("table") or {}).get("head_fill")     # 서식 규격의 머리줄 바탕(양식 표 것, 없으면 학교 기본)
    except Exception:
        head_fill = None

    def fn(xml: str, hdr, _n: str) -> str:
        def sub(m: re.Match) -> str:
            p_open = xml.rfind("<hp:p ", 0, m.start())
            pid = re.match(r'<hp:p id="(\d+)"', xml[p_open:p_open + 40]) if p_open >= 0 else None
            if not pid or pid.group(1) not in pids:
                return m.group(0)
            if "<hp:tbl" in m.group(0)[7:]:                  # 안에 표가 든 바깥 표(상자)는 그대로
                return m.group(0)
            cells = ws._cells(m.group(0))
            first = [c for c in cells if c["r"] == 0]
            if not (len(cells) > len(first) >= 2 and all(c["text"].strip() for c in first)):
                return m.group(0)
            ncol = max(c["c"] + c["cs"] for c in cells)
            # 열이 많은 자료 표(교과목·교원 명단)는 9pt — 10pt 로는 긴 설명 열이 서너 줄로 접혔다(원본 서식의 촘촘한 표도 9pt 안팎)
            return ws.style_table(m.group(0), hdr, {"label_fill": "none", **({"head_fill": head_fill} if head_fill else {}),
                                                    **({"font_pt": 9.0} if ncol >= 6 else {})})
        return ws._TBL.sub(sub, xml)
    try:
        return ws._rewrite(data, fn)
    except Exception:
        return data

def _flat_text(text: str) -> str:
    """글 맞대기용 — 표 줄·마크다운 부호·항목 부호·빈칸을 빼고 글자만. AURA 가 쓴 기록(마크다운)과 작업본 글이 같은 내용인지 본다."""
    # 표 줄과 도식 블록은 뺀다 — 작업본 글(section_body)은 넣은 표·도식을 마크다운 표 줄로 돌려주므로, 기록의 도식 블록과 맞대면
    # 늘 어긋나 사람이 고친 것으로 보고 작업본 글로 다시 써, 도식이 표로 바뀌었다(12-11 v4 10회차 요청 37)
    text = re.sub(r"(?ms)^\s*```.*?^\s*```[ \t]*$", "", text or "")
    lines = [ln for ln in text.splitlines() if not ln.lstrip().startswith("|")]
    body = "\n".join(re.sub(r"^\s*(?:\d+[.)]|[가-하]\)|\(\d+\)|[-*•·]|#+)\s*", "", ln) for ln in lines)
    return re.sub(r"[\s*_`>#|]+", "", body)


_ASK_SEC = re.compile(r"(?<![\d.])(\d{1,2}\.\d{1,2})\.?\s*(?:[~∼\-]\s*(\d{1,2}\.\d{1,2})\.?\s*)?절")
_ASK_CH = re.compile(r"([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]{1,3})\s*장")


def missing_numbers(request: str, names: list[str]) -> list[str]:
    """요청이 짚은 장·절 번호(「1.1~1.3절」「Ⅰ장」) 가운데 작업본 필드 이름·위 제목에 없는 것.
    11-26 대화 418: 작업본 절은 「가. 나. 다.」 인데 요청의 「1.1~1.3절」 을 찾아 검색만 일곱 번 되풀이하다 멈췄다."""
    have = re.sub(r"\s+", "", " ".join(names))
    want: list[str] = []
    for m in _ASK_SEC.finditer(request or ""):
        want += [g for g in m.groups() if g]
    want += [m.group(1) for m in _ASK_CH.finditer(request or "")]
    return [w for w in dict.fromkeys(want) if w not in have]


_KO_AMOUNT = re.compile(r"\d[\d,]*(?:\.\d+)?\s*억(?:\s*\d[\d,]*\s*(?:천만|백만|천|백|만))*\s*(?:만\s*)?원"
                        r"|\d[\d,]*(?:\.\d+)?\s*(?:천만|백만|만)\s*원")


def amount_lines(text: str) -> list[str]:
    """담당자 글의 한국어 단위 금액(「1억 2천만 원」)을 원·천원으로 셈한 줄 — 26·31·40차 B: 1억 2천만 원을 12,000,000원으로 읽고
    관문에 걸려도 끝까지 그 값을 믿었다. 셈은 코드가(fact_ledger.number) 하고 보이기만 한다."""
    from zzaimy.app.fact_ledger import number
    out = []
    for m in dict.fromkeys(x.group(0).strip() for x in _KO_AMOUNT.finditer(text or "")):
        d = number(m)
        if d is None or d < 10000 or d != int(d):
            continue
        n = int(d)
        out.append(f"「{m}」 = {n:,}원" + (f" = {n // 1000:,}천원" if n % 1000 == 0 else "") + (f" = {n // 1000000:,}백만원" if n % 1000000 == 0 else ""))
    return out[:6]


def number_hint(data: bytes | None, name: str, request: str = "", chapter: str | None = None) -> str:
    """서식에 없는 절 이름(「2.3.1 사업 성과관리 체계」)의 번호가 가리킬 수 있는 절 필드 — 「그런 절 필드가 없다」 앞에 붙일 글, 없으면 빈 글.
    12-11 v4 10회차 요청 36: 절 맡기기가 「그런 절 필드가 없다」 와 앞 30개 절만 돌려줘, 같은 장 뒤쪽의 「2.3.」 절을 못 보고 「2.」 절에 썼다."""
    base_ = re.sub(r"#\d+\s*$", "", _nfc(name or "").removeprefix("절:")).strip()
    if data and base_:
        # 같은 이름이 여러 번 나오는 절(「(1) 5개년 추진계획(’26~’30년)#21」)은 #번호를 지어내기 쉽다 — 그 이름의 실제 필드를 위 절(프로그램)과
        # 함께 보인다. 12-24 v4 회차 요청 29: 없는 「#22」 를 짚어 「그런 절 필드가 없다」 와 문서 앞 30개 절만 받았다
        try:
            from zzaimy.app import webhwp_blocks as _wb, webhwp_write as _ww2
            names_ = [k for k in _ww2.field_values(data) if k.startswith("절:")
                      and re.sub(r"#\d+\s*$", "", k[2:]).strip() == base_]
            if len(names_) >= 2:
                paths_ = _wb.field_paths(data)
                strip_ = lambda t: re.sub(r"^(?:절|칸|입력):", "", str(t or "")).strip()
                def up_(n):
                    chain = [strip_(t) for t in (paths_.get(n) or paths_.get(n[2:]) or [])]
                    return " › ".join(c[:24] for c in chain[-2:])
                return ("같은 이름의 절이 여럿이다 — 위 절을 보고 그대로 짚는다: "
                        + "; ".join(f"「{n[2:]}」({up_(n)})" for n in names_[:24]) + ". ")
        except Exception:
            pass
    if not data or not re.search(r"\d+\.\d", name or ""):
        return ""
    from zzaimy.app import webhwp_write as ww
    try:
        refs = ww.ref_targets(data, _nfc(name))
    except Exception:
        return ""
    if not refs:
        return ""
    cm = ww._REF_CHAPTER.search(_nfc(request or ""))
    if cm:                                                   # 요청이 짚은 장이 앞 대화의 장보다 먼저
        chapter = cm.group(1)
    near = [r for r in refs if chapter and r["chapter"] == chapter] or refs
    labels = "; ".join(f"「{r['name'][2:]}」" + (f"({r['chapter']}장)" if r.get("chapter") else "")
                       + (" 아래 항목 — 그 절에 소제목을 달아 append" if r.get("how") == "아래 항목" else "") for r in near[:4])
    return f"번호로 보면 이 자리일 수 있다: {labels}. "


def missing_section_note(field: str, names: list[str], hint: str = "") -> str:
    """hwp_write 의 field 가 절 필드가 아닐 때 — 칸 번호(「표2:4,1」)로 짚었으면 그 칸에 바로 쓸 인자를 보인다.
    12-04 G 41차: 절 필드가 없는 양식(본문이 큰 표 칸)에 hwp_write 「표2:4,1」 이 「그런 절 필드가 없다. 절 필드: 」(빈 목록)만 받고,
    기안기 대기 명령(hwp_live)으로 넣어 파일에는 본문이 들어가지 않은 채 끝났다."""
    m = re.search(r"표\s*(\d+)\s*[:：]\s*(\d+)\s*,\s*(\d+)", field or "")
    if m:
        t, r, c = m.groups()
        return (f"쓰지 않았다 — 「{field}」 은 절 필드가 아니라 표 칸이다" + ("(이 작업본에는 절 필드가 없다 — 본문이 표 칸인 양식)" if not names else "")
                + f". 그 칸에는 hwp_table_edit {{table: {t}, op: set_cells, start: [{r}, {c}], values: [[본문 글]], overwrite: true}} 로 바로 쓴다"
                "(문단마다 줄을 바꾼다 — 마크다운 표는 칸 글에 들어가지 않으니 표는 hwp_table_insert {at: {table: " + t + ", where: \"after\"}} 로 따로). "
                "기안기 대기 명령(hwp_live)은 편집기를 열 때까지 파일에 들어가지 않는다.")
    return (f"그런 절 필드가 없다. {hint}절 필드: {', '.join(names[:30])}" if names else
            "이 작업본에는 절 필드가 없다 — hwp_tables 로 본문 칸을 찾아 hwp_table_edit set_cells 로 쓴다.")


def _same_box(data: bytes, section: str, field: str) -> bool:
    """칸 값이 그 절을 채운 것인가 — 절 쓸 자리가 표 칸 안(제목 칸 아래 빈 행 같은 글 상자)이면 그 칸 값은 같은 표 안에 있을 때만.
    12-05 53차 E: 「4. 기대 효과」 절(표7 빈 행)이 비었는데 뒤 표8 의 「결과물명」 칸을 채운 것이 그 절을 채운 것으로 적혀 빈 절 되짚기가 나오지 않았다."""
    import zipfile as _zf
    import io as _io
    from xml.sax.saxutils import escape
    from zzaimy.app.webhwp_fields import _all_tables
    try:
        z = _zf.ZipFile(_io.BytesIO(data))
        for n in z.namelist():
            if not re.match(r"Contents/section\d+\.xml$", n):
                continue
            x = z.read(n).decode("utf-8")
            a = x.find(f'name="{escape(section, {chr(34): "&quot;"})}"')
            if a < 0:
                continue
            b = x.find(f'name="{escape(field, {chr(34): "&quot;"})}"')
            tabs = _all_tables(x)
            inner = [t for t in tabs if t[0] <= a < t[1]]
            if not inner:
                return True                                  # 절 자리가 본문 문단 — 예전대로(절 뒤 서식 표의 칸 값이면 채운 것)
            t = max(inner)
            return b >= 0 and t[0] <= b < t[1]
    except Exception:
        return True
    return True


# ── 요청 범위 — 요청이 짚은 절 밖·점검만 하는 요청에서 고치기·장이 갈리는 번호(12-11) ──
# 12-11 특성화 v4 66요청 맞대기(scripts/242): 범위 밖 수정 15·목차·표지 침범 2. 과제 하나를 쓰라는데 다른 장 표를 채우고,
# 점검만 하라는데 본문을 고치고, 「2.2」 를 Ⅰ장 항목이 아니라 Ⅱ장 2.2.1 에 썼다. 코드는 막지 않고 한 번 알린다 — 같은 호출을
# 다시 내면 한다(에이전트 판단). 요청이 여러 절·문서 전체를 짚었거나 짚은 곳을 못 가리면 알리지 않는다.
# 「맞는 자리에 넣고」 — 자리를 에이전트가 찾으라는 요청(12-24 v4 회차 요청 2: 「사진이나 기구표처럼 원래 있는 그림은 맞는 자리에」 의 예시 낱말
# 「기구표」 로 범위를 「2. 대학 기구표」 하나로 좁혀 다른 절 그림 넣기를 두 번 막았다)
_WHOLE_ASK = re.compile(r"전체|전부|모든\s*(?:절|장|항목|칸|곳|표|부분|내용)|처음부터\s*끝까지|빠짐없이|모두\s*(?:채|써|작성|고|맞)|"
                        r"문서\s*(?:를|을)?\s*다\s|(?:맞는|알맞은|어울리는|제)\s*(?:자리|곳|위치)")
_CHECK_ASK = re.compile(r"점검|확인|검토|살펴|봐\s*줘|봐줘|봐\s*주|맞는지|틀린\s*(?:곳|데)|없는지|있는지")
_CHANGE_ASK = re.compile(r"고쳐|고치|수정|바꿔|바꾸|채워|채우|써\s*줘|써줘|써\s*주|작성|반영|보완|넣어|넣고|넣어|추가|삭제|지워|지우|빼\s*줘|"
                         r"정리|맞춰|맞게|늘려|줄여|다듬|만들|옮겨|붙여|그려|교정|손봐|업데이트|갱신|채울|넣을|고칠")
# 본문·표 글을 바꾸는 도구 — 점검만 하는 요청에서는 한 번 알린다(표 모양·쪽 설정은 본문이 아니다)
TEXT_TOOLS = {"hwp_write", "hwp_fill", "hwp_revise", "delegate_section", "hwp_replace", "hwp_clear", "hwp_table_insert",
              "hwp_picture", "hwp_diagram", "hwp_repeat_block", "hwp_table_clone"}
_TEXT_OPS = {"set_cells", "set_paragraph", "add_rows", "delete_rows", "add_cols", "delete_cols", "delete_table", "merge", "split"}
# 자리를 가릴 수 있는 편집 도구 — 그 자리가 든 절을 요청 범위와 견준다
SCOPED_EDITS = {"hwp_table_edit", "hwp_table_insert", "hwp_picture", "hwp_replace"}


def check_only(request: str) -> bool:
    """점검·확인만 하라는 요청인가(고치라는 말이 없다) — 「합계 맞는지 확인해 줘」「빈 칸 있으면 알려 줘」."""
    r = re.sub(r"\s+", " ", _nfc(request or ""))
    return bool(_CHECK_ASK.search(r)) and not _CHANGE_ASK.search(r)


_CLAUSE_CUT = re.compile(r"(?<=주고|하고|보고|봐고)\s*,?\s*|[,.?!\n]\s*|\s(?:그리고|그다음|다음에)\s")
_TELL_ASK = re.compile(r"알려\s*주|알려\s*줘|알려줘|짚어\s*주|표시해\s*주|목록|있으면\s*말해")


def report_words(request: str) -> list[str]:
    """요청 가운데 알리기만 하라는 마디의 글(공백 뺀) — 「OOO 남은 곳, 빈 칸 있으면 알려 주고, 목차 쪽 번호 맞춰 줘」 의 앞 마디.
    요청 전체에 고치라는 말(「맞춰」)이 있어도 그 마디가 짚은 것(OOO)은 알리기만 한다(12-26 v4 1225 요청 44: OOO 16곳을 지웠다)."""
    r = re.sub(r"[ \t]+", " ", _nfc(request or ""))
    out, buf = [], []
    for part in _CLAUSE_CUT.split(r):
        if not part or not part.strip():
            continue
        buf.append(part)
        if _TELL_ASK.search(part) or _CHECK_ASK.search(part) or _CHANGE_ASK.search(part):
            clause = " ".join(buf)
            buf = []
            if (_TELL_ASK.search(clause) or _CHECK_ASK.search(clause)) and not _CHANGE_ASK.search(clause):
                out.append(re.sub(r"\s", "", clause))
    return out


def _sec_num(name: str) -> str:
    from zzaimy.app import webhwp_write as ww
    return ww._sec_number(name)


def _title_tokens(name: str) -> set[str]:
    t = re.sub(r"#\d+$", "", name.split(":", 1)[-1])
    t = re.sub(r"^\s*(?:\d+(?:[.\-]\d+)*\.?|\(?\d{1,2}\)|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]\s*[.．])\s*", "", t)
    return {w for w in re.findall(r"[가-힣A-Za-z0-9+]{2,}", t) if not re.fullmatch(r"[\d+]+", w)}


def _req_words(request: str) -> list[str]:
    """요청의 낱말과 이웃 두 낱말을 붙인 것 — 제목 낱말은 이것들의 머리와 견준다(「발전 계획」 ↔ 「발전계획」, 「인프라를」 ↔ 「인프라」).
    낱말 가운데에서 맞추지 않는다 — 「지산학협력」 이 「산학협력」 제목에 걸리지 않게."""
    w = re.findall(r"[가-힣A-Za-z0-9+]+", _nfc(request or ""))
    return w + [a + b for a, b in zip(w, w[1:])]


def title_hits(request: str, names: list[str], floor: float = 0.5) -> set[str]:
    """요청 글과 절 제목 낱말이 겹치는 절 — 낱말마다 그 낱말이 든 제목 수로 나눈 무게(여러 제목에 흔한 「계획」「추진」 은 가볍다)를 더해
    가장 높은 절과 그 절의 절반 넘는 절(가장 높은 값이 0.5 이상일 때). 「과제6 교육인프라 구축」 → 「2.6. … 교육인프라 구축」."""
    words = _req_words(request)
    toks = {n: _title_tokens(n) for n in names}
    df: dict[str, int] = {}
    for ts in toks.values():
        for t in ts:
            df[t] = df.get(t, 0) + 1
    # 낱말 머리가 제목 낱말이거나(「교육인프라를」), 세 글자 넘는 낱말이 제목 낱말의 끝이면(「성과지표」 → 「자율성과지표」) 맞다
    score = {n: sum(1.0 / df[t] for t in ts if any(w.startswith(t) or (len(w) >= 4 and t.endswith(w)) for w in words))
             for n, ts in toks.items()}
    best = max(score.values(), default=0.0)
    if best < floor or best <= 0:
        return set()
    return {n for n, v in score.items() if v >= 0.5 * best - 1e-9 and v > 0}


def with_children(hit: set[str], chap: dict[str, str]) -> set[str]:
    """짚은 절과 그 아래 절(문서 차례로 같은 장, 번호가 더 깊거나 번호 없는 절 — 다음 같은 깊이 번호 앞까지)."""
    names = list(chap)
    out = set(hit)
    for i, n in enumerate(names):
        if n not in hit:
            continue
        num = _sec_num(n)
        lv = len(num.split(".")) if num else 0
        for m in names[i + 1:]:
            if chap.get(m) != chap.get(n):
                break
            k = _sec_num(m)
            if k and (lv == 0 or len(k.split(".")) <= lv):
                break
            out.add(m)
    return out


def asked_sections(data: bytes, request: str) -> set[str] | None:
    """이번 요청이 짚은 절과 그 아래 절. None 이면 범위를 정하지 않는다(문서 전체·여러 곳 요청이거나 짚은 절을 못 가림)."""
    from zzaimy.app import webhwp_write as ww
    req = _nfc(request or "")[:2000]
    if not req.strip() or _WHOLE_ASK.search(req):
        return None
    try:
        chap = ww.field_chapters(data)
    except Exception:
        return None
    if not chap:
        return None
    hit = {x["name"] for x in ww.ref_targets(data, req)}
    cms = list(ww._REF_CHAPTER.finditer(req))
    # 장을 여럿 짚은 요청(「Ⅱ장 과제랑 프로그램은 …, Ⅲ장 자율성과지표 칸도 …」)은 장마다 그 뒤 글로 그 장 안의 제목을 맞춘다 — 첫 장만 읽고
    # 제목 맞추기도 가장 높은 무리만 골라, Ⅲ장 지표 표를 고칠 때마다 범위 밖 알림이 떠 걸음이 두 배로 들었다(12-11 v4 11회차 요청 1)
    for i, cm in enumerate(cms):
        ch = cm.group(1)
        seg = req[cm.end():cms[i + 1].start() if i + 1 < len(cms) else len(req)]
        names_c = [n for n, c in chap.items() if c == ch]
        got = title_hits(seg, names_c) if names_c else set()
        if got and not (len(got) == 1 and re.match(rf"절:\s*{ch}\s*[.．]", next(iter(got)))):
            hit |= got
        elif not any(chap.get(n) == ch for n in hit):         # 「Ⅲ장 써 줘」 — 그 장 전부
            hit |= set(names_c)
        hit |= {n for n in chap if re.match(rf"절:\s*{ch}\s*[.．]", n)}   # 장 제목 절(장 머리의 총괄표 자리)도
    if not cms:
        hit |= title_hits(req, list(chap))
    elif _req_words(req[:cms[0].start()]):
        # 첫 장 이름 앞의 글(「성과지표 목표값이 Ⅱ장 총괄표…와 맞는지」 의 「성과지표 목표값」)은 문서 전체 제목과 맞춘다 — 장마다 맞추기만
        # 하면 이 글이 버려져 Ⅲ장 지표 표 고치기가 범위 밖으로 잡혔다(12-11 다시 돌리기, v4 10회차 요청 35)
        hit |= title_hits(req[:cms[0].start()], list(chap), floor=0.15)   # 범위는 넓게 — 여러 제목에 든 낱말(「자율성과지표」 다섯 곳)도
    if not hit:
        return None
    out = with_children(hit, chap)
    if _FRONT_ASK.search(req):
        # 요약본·표지·요약서는 첫 절 앞 자리(None) — 「요약본에 쓴 거랑 맞는지 확인해 고쳐 줘」 에 요약본 표 고치기가 세 번 범위 밖으로 막혔다(12-22 v4 요청 35)
        out = set(out) | {None}
    return out


_FRONT_ASK = re.compile(r"요약\s*본|요약서|요약\s*표|표지|앞\s*부분|첫\s*쪽|사업\s*개요서")


def _ref_label(x: dict, chap_names: dict[str, str]) -> str:
    ch = (x.get("chapter") or "") + "장 " if x.get("chapter") else ""
    title = x["name"].split(":", 1)[-1][:28]
    return f"{ch}「{title}」" + (" 아래 항목" if x.get("how") == "아래 항목" else "")


def _eff_numbers(chap: dict[str, str]) -> dict[str, str]:
    """절 필드마다 번호 — 번호 없는 절(「1) …」「(1) …」)은 문서 차례로 같은 장의 바로 앞 번호 절의 번호."""
    out: dict[str, str] = {}
    last, last_ch = "", None
    for n, ch in chap.items():
        if ch != last_ch:
            last, last_ch = "", ch
        k = _sec_num(n)
        if k:
            last = k
        out[n] = k or last
    return out


def _num_style(name: str) -> str:
    """절 번호를 매긴 꼴 — 「4-1.」 이면 「-」, 「4.1.」「2.」 면 「.」."""
    m = re.match(r"\s*\d+([.\-])\d", name.split(":", 1)[-1])
    return m.group(1) if m else "."


def _parent_title(sec: str, chap: dict[str, str]) -> str:
    """절의 바로 위 번호 절 제목(「2.1.1.」 → 「2.1. …」) — 같은 장에서 문서 차례로 앞에 있는 더 얕은 번호 절. 없으면 빈 글."""
    names = list(chap)
    if sec not in chap:
        return ""
    k = _sec_num(sec)
    if not k or "." not in k:
        return ""
    want = k.rsplit(".", 1)[0]
    for n in reversed(names[:names.index(sec)]):
        if chap.get(n) != chap.get(sec):
            break
        if _sec_num(n) == want:
            return n.split(":", 1)[-1][:28]
    return ""


def _sec_label(sec) -> str:
    """절 이름을 알림 글에 — 절 밖(표지·요약 등 첫 절 앞)이면 「문서 앞부분」. 「표5(「None」)」 로 나왔다(12-22)."""
    return f"「{str(sec).removeprefix('절:')}」" if sec else "문서 앞부분"


def drop_md_table(text: str, rows: list[list[str]], ref: str) -> str:
    """마크다운 글에서 rows 와 머리가 같은 표 덩이(「|」 줄 묶음)를 ref 한 줄로 바꾼다 — 바로 앞 표 제목 줄(「<표 N> …」)도 함께 뺀다."""
    lines = text.split("\n")
    want = [c.strip() for c in (rows[0] if rows else [])]
    out, i = [], 0
    done = False
    while i < len(lines):
        if not done and lines[i].strip().startswith("|"):
            j = i
            while j < len(lines) and lines[j].strip().startswith("|"):
                j += 1
            head = [c.strip() for c in lines[i].strip().strip("|").split("|")]
            if want and head == want:
                # 제목 줄과 표 사이에 빈 줄이 있어도 그 제목까지 뺀다 — 빈 줄 하나에 제목만 남아 「표 제목만 있고 표가 없다」 로
                # 서브 글 전체가 막히고 다시 쓰는 데 10분(12-23 v4 재회차 요청 29). 〈표〉·＜표＞ 꼴도
                k = len(out)
                while k and (not out[k - 1].strip() or re.fullmatch(r"\s*[(（]\s*단위\s*[:：][^)）]*[)）]\s*", out[k - 1])):
                    k -= 1                                     # 빈 줄·「(단위: 명)」 줄은 건너 제목을 본다
                if k and re.match(r"\s*[<〈＜]\s*표", out[k - 1]):
                    del out[k - 1:]
                out.append(ref)
                done = True
                i = j
                continue
            out.extend(lines[i:j])
            i = j
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def _titled_hint(cands: list[dict], titles: list[str] | None) -> str:
    """후보 장(Ⅰ·Ⅱ…)과 번호를 함께 단 프로젝트 자료 제목(「메모 Ⅰ 2.1. 특성화 사업 비전 및 목표」) — 담당자가 자료를 어느 장 번호로 묶었는지가
    요청 번호의 장을 알려 준다. 「2.1 비전이랑 목표」 를 경고 뒤에도 Ⅱ장 2.1.1 에 썼다(12-11·12-22 v4 요청 12) — 판단은 모델이 한다."""
    hits = []
    for c in cands:
        ch = c.get("chapter") or ""
        if not ch:
            continue
        pat = re.compile(rf"(?<![ⅠⅡⅢⅣⅤⅥ가-힣A-Za-z0-9]){re.escape(ch)}(?:장)?\s*[-.]?\s*{re.escape(c['num'])}(?![\d])")   # 「메모_Ⅰ」 밑줄 이름도
        for t in titles or []:
            if pat.search(t) and t not in hits:
                hits.append(t)
    if not hits:
        return ""
    return " 프로젝트 자료 제목이 이 번호를 단 장: " + ", ".join(f"《{t[:50]}》" for t in hits[:3]) + "."


def _titled_subs(cands: list[dict], titles: list[str] | None) -> dict[str, str]:
    """후보마다 장+번호를 단 자료 제목의 소제목 — {소제목: 장}. 「메모 Ⅰ 2.2. 대학 중장기 발전계획과 연계한…」 → 「대학 중장기 발전계획과 연계한…」: Ⅰ."""
    out: dict[str, str] = {}
    for c in cands:
        ch = c.get("chapter") or ""
        if not ch:
            continue
        # 「메모_Ⅰ 2.2. …」 처럼 밑줄로 붙인 파일 이름도 — \w 는 밑줄을 낱자로 봐 장 표시를 놓쳤다(12-23 v4 재회차 요청 13 다시 보기)
        pat = re.compile(rf"(?<![ⅠⅡⅢⅣⅤⅥ가-힣A-Za-z0-9]){re.escape(ch)}(?:장)?\s*[-.]?\s*{re.escape(c['num'])}\.?\s+(.+)$")
        for t in titles or []:
            m = pat.search(t)
            if m:
                out.setdefault(m.group(1).strip(), ch)
    return out


def titled_chapter(cands: list[dict], titles: list[str] | None, request: str) -> str | None:
    """요청 낱말이 맞는 자료 소제목이 한 장에만 있으면 그 장 — 담당자가 자료를 장 번호로 묶어 올렸다.
    「2.2 중장기 발전계획 연계」 가 앞 요청에서 잘못 쓴 Ⅱ장을 맥락으로 삼아 알림 없이 Ⅱ장 2.2.1 에 쓰였다(12-23 v4 재회차 요청 13)
    — 마지막에 쓴 장보다 이 근거를 먼저 본다."""
    subs = _titled_subs(cands, titles)
    if not subs:
        return None
    hit = title_hits(request, list(subs))
    chs = {subs[x] for x in hit}
    return next(iter(chs)) if len(chs) == 1 else None


def ref_note(data: bytes, request: str, field: str, chapter: str | None = None, titles: list[str] | None = None) -> str:
    """요청의 번호(「2.2」)가 가리킬 수 있는 절과 쓰려는 필드가 맞는가 — 맞으면 빈 글, 아니면 후보를 적은 안내.
    후보 고르기: 요청에 장(「Ⅱ장」)이 있으면 그 장, 제목 낱말이 맞는 후보가 있으면 그것, 아니면 chapter(이 대화에서 마지막으로 쓴 절의 장).
    그래도 후보가 여러 장에 걸치면 담당자에게 묻게 한다."""
    from zzaimy.app import webhwp_write as ww
    req = _nfc(request or "")
    try:
        every = ww.ref_targets(data, req)
    except Exception:
        return ""
    if not every:
        return ""
    chap = ww.field_chapters(data)
    explicit = bool(ww._REF_CHAPTER.search(req))
    cands, settled = every, explicit
    if not explicit:
        named = title_hits(req, [c["name"] for c in every])
        by_ch: dict[str, int] = {}
        for c in every:
            if c["name"] in named:
                by_ch[c["chapter"]] = by_ch.get(c["chapter"], 0) + 1
        top = sorted(by_ch.items(), key=lambda kv: -kv[1])
        # 제목이 맞은 절이 한 장에 몰리면(둘째 장의 두 배 넘게) 그 장 — 「현황 1~3번, 대학 현황이랑 기구표, 특성화분야 현황」 에서 낱말
        # 「특성화」 로 Ⅰ장 「2. 특성화 계획 …」 하나가 덤으로 맞아 장이 갈린다고 번호 확인이 일곱 번 막았다(12-11 v4 11회차 요청 5)
        tch = None if top else titled_chapter(every, titles, req)
        if top and (len(top) == 1 or top[0][1] > 2 * top[1][1]):
            cands, settled = [c for c in every if c["name"] in named and c["chapter"] == top[0][0]], True
        elif tch and any(c["chapter"] == tch for c in every):
            cands, settled = [c for c in every if c["chapter"] == tch], True
        elif chapter is not None:                            # 「」 도 맥락이다 — 장 앞 현황 쪽(「4-1」)을 쓰던 대화
            got = [c for c in every if c["chapter"] == chapter]
            if got:
                cands, settled = got, True
    if not settled:
        # 번호 꼴이 요청과 같은 후보 — 「4-1」 은 붙임표로 매긴 절(「4-1.」), 「4.1」 은 점으로 매긴 절
        # 요청의 번호 꼴은 한 번만 정한다 — 「4-1~4-3」 의 4-2 처럼 범위 안 번호는 글에 그대로 없어 후보마다 찾으면 꼴이 갈렸다(12-11 v4 11회차 요청 6)
        dash_ = bool(re.search(r"(?<![\d.\-])\d{1,2}-\d{1,2}(?![\d\-])", req))
        dot_ = bool(re.search(r"(?<![\d.\-])\d{1,2}\.\d{1,2}(?![\d])", req))
        want_ = "-" if dash_ and not dot_ else "." if dot_ and not dash_ else None
        same = [c for c in cands if want_ and _num_style(c["name"]) == want_]
        if same and len({c["chapter"] for c in same}) == 1 and len(same) < len(cands):
            cands, settled = same, True
    sec = field if field.startswith("절:") else (ww.section_of_field(data, field) or "")
    if sec not in chap:
        sec = re.sub(r"#\d+$", "", sec)
    en = _eff_numbers(chap).get(sec, "")

    def ok(c: dict) -> bool:
        if sec == c["name"]:
            return True
        if chap.get(sec) != c["chapter"] or not en:
            return False
        rn = c["num"]
        if en == rn or en.startswith(rn + "."):
            return True
        return c["how"] == "아래 항목" and en == _sec_num(c["name"])
    listing = " / ".join(_ref_label(c, chap) for c in cands[:6])
    nums = "·".join(dict.fromkeys(f"「{c['num']}」" for c in cands))
    if not any(ok(c) for c in cands):
        # 쓰려던 칸이 어느 장의 무엇인지와 바로 부를 인자를 함께 — 「2.1 비전이랑 목표」 에 Ⅰ장 「2.」 아래 항목이라고 네 번 알렸는데도
        # Ⅱ장 과제 2.1 의 「2.1.1. 추진배경 및 목표」 에 같은 호출로 밀어 넣었다(12-11 v4 11회차 요청 12). 소제목을 큰 절에 쓰는 길을 몰랐다
        here = (f"({chap[sec]}장 「{_parent_title(sec, chap)}」 아래 절)" if chap.get(sec) and _parent_title(sec, chap) else
                f"({chap[sec]}장)" if chap.get(sec) else "")
        top = cands[0]
        call = ""
        if top.get("how") == "아래 항목":
            call = (f" 바로 부르기: delegate_section {json.dumps({'section': top['name'][2:], 'part': top['num']}, ensure_ascii=False)} "
                    f"(그 절 안 소제목 「{top['num']}」 만 맡김) 또는 hwp_write field 「{top['name'][2:]}」 · append: true 로 「{top['num']}. 제목」 소제목을 달아 잇기.")
        elif top.get("name", "").startswith("절:"):
            call = f" 바로 부르기: field 를 「{top['name'][2:]}」 로."
        # 「…는 그 가운데 없다」 를 모델이 「필드를 찾지 못했다」 로 읽고 under 만 바꿔 열한 번 다시 냈다(12-23 v4 재회차 요청 12) —
        # 필드는 있고 자리가 요청과 다르다는 것을 앞에 두고, 자료 제목에서 그 번호의 소제목 이름과 요청 낱말이 어디에 맞는지 함께 보인다
        cur = field.split(':', 1)[-1]
        subs = []
        for c in cands:
            for t in titles or []:
                m_ = re.search(rf"{re.escape(c.get('chapter') or '')}\s*{re.escape(c['num'])}\.?\s+(.+)$", t) if c.get("chapter") else None
                if m_ and m_.group(1).strip() not in subs:
                    subs.append(m_.group(1).strip())
        words = [w for w in re.findall(r"[가-힣A-Za-z]{2,}", req) if len(w) >= 2]
        def _hit(text):
            return [w for w in dict.fromkeys(words) if any(w[:k] in text for k in range(len(w), 1, -1))]   # 「비전이랑」 → 「비전」
        sub_line = ""
        if subs:
            in_sub, in_cur = _hit(" ".join(subs)), _hit(cur)
            sub_line = (f" 그 소제목은 자료 제목으로 「{top['num']}. {subs[0][:40]}」 이다"
                        + (f" — 요청 낱말 {'·'.join(f'「{w}」' for w in in_sub[:4])} 이 이 제목에 있다" if in_sub else "")
                        + ((f"(쓰려던 「{cur[:30]}」 에는 {'·'.join(f'「{w}」' for w in in_cur[:4])} 만)" if in_cur else f"(쓰려던 「{cur[:30]}」 에는 하나도 없다)")
                           if in_sub and len(in_cur) < len(in_sub) else "") + ".")
        return (f"쓰지 않았다(자리 확인) — 필드 「{cur[:30]}」 는 있다. 다만 그 자리{here}는 요청의 {nums} 가 아니다. 요청의 {nums} 는 {listing}."
                + sub_line + call + _titled_hint(cands, titles) + " 요청이 정말 지금 고른 자리를 뜻한다고 판단하면 같은 호출을 그대로 다시 낸다.")
    if len({c["chapter"] for c in cands}) > 1 and not settled:
        return (f"번호 확인 — 요청의 {nums} 가 장마다 있다: {listing}." + _titled_hint(cands, titles) + " 요청과 앞 대화로 어느 장인지 정해지지 않으면 "
                "ask_user 로 담당자에게 묻는다. 이 자리가 맞다고 확신하면 같은 호출을 그대로 다시 낸다.")
    return ""


def scope_note(data: bytes, request: str, targets: list[str | None]) -> str:
    """도구가 손대는 자리(절 이름, 표지·첫 절 앞이면 None)가 이번 요청이 짚은 절과 그 아래 절 밖이면 안내 글, 아니면 빈 글."""
    allowed = asked_sections(data, request)
    if allowed is None or not targets:
        return ""
    out = [t for t in targets if t not in allowed and re.sub(r"#\d+$", "", t or "") not in allowed]
    if not out:
        return ""
    from zzaimy.app import webhwp_write as ww
    chap = ww.field_chapters(data)
    named = sorted((n for n in allowed if n in chap), key=list(chap).index)
    shown = ", ".join(f"「{n.split(':', 1)[-1][:28]}」" for n in named[:4]) + (" 외" if len(named) > 4 else "")
    where = ", ".join("표지·첫 절 앞" if t is None else f"「{t.split(':', 1)[-1][:28]}」" for t in out[:3])
    return (f"요청 범위 밖 — 이 걸음이 바꾸는 자리: {where}. 이번 요청이 짚은 곳: {shown}. 하지 않았다. "
            "고칠 만한 것이면 답에 제안으로 적거나 담당자에게 묻는다(ask_user). 담당자 요청이 정말 이 자리를 뜻하면 같은 호출을 그대로 다시 낸다.")


CHECK_NOTE = ("점검 요청이다 — 담당자는 고치라고 하지 않았다. 문서를 바꾸지 않고 찾은 문제와 고칠 안을 답에 적는다(고칠지는 담당자에게 묻는다). "
              "요청이 고치기까지 뜻한다고 판단하면 같은 호출을 그대로 다시 낸다.")




_LATIN_OK = re.compile(r"^(?:https?|www|html|json|hwpx?|pdf|xlsx?|docx?|pptx?)$", re.I)
# 평가자에게 하는 말과 글 자체를 설명하는 말 — 「평가 지표(대내·외 여건 분석의 적절성 …)에도 부합하며」(괄호가 끼면 비켜 갔다),
# 「본 분석은 「…기본계획」 및 「메모 …」 자료를 근거로 작성함」(작업 자료 이름을 본문에, 12-27 v4 1227 요청 8)
_EVAL_TALK = re.compile(r"배점\s*\d+|\d+\s*점\s*배점|평가\s*배점|평가\s*(?:항목|지표|기준)(?:[^.\n]|\.(?=\d)){0,60}?(?:에도|에|을|를)\s*(?:직접\s*|모두\s*|충분히\s*|적극\s*)?(?:부합|충족|맞추|맞도록)"
                        r"|평가\s*(?:항목|지표|기준)(?:이|가)(?:[^.\n]|\.(?=\d)){0,80}?(?:을|를)\s*요구|평가위원(?:에게|이|들)|(?:기본\s*계획|사업\s*공고|공고문|사업\s*안내)[^.\n]{0,40}?평가\s*(?:항목|지표|기준)|평가\s*(?:항목|지표|기준|요소)(?:으로|로|에서|에)\s*(?:명시|제시|포함|요구|반영)|평가\s*(?:항목|지표|기준)\s*(?:대응|충족|부합)|심사위원(?:에게|이|들)"
                        # 지침 문서를 주어로 그 요구를 풀어 씀 — 「기본계획은 … 선정하도록 요구하며 … 명시함」(12-28 v4 1228 요청 8·12·13, 14줄).
                        # 사람이 쓴 계획서에는 「기본계획」 이 한 번도 없다. 「기본계획에 따라 감축함」 처럼 본교 할 일을 쓴 줄은 그대로
                        r"|(?:기본\s*계획|사업\s*공고|공고문|사업\s*안내|편람)(?:은|는|이|가|에서는|에서)\s[^.\n]{0,160}?(?:요구|명시|규정|제시|강조)(?:하|함|한|된|되)"
                        # 사이에 명사구가 낀 꼴 — 「기본계획 선정 지표(안) 평가 영역 2.1 「…」은 … 명시하고 있음」「기본계획 특성화 방향은 … 요구」
                        # (12-28 v4 1229 요청 19). 「기본계획에 따라 본교는 … 제시함」 처럼 본교 할 일을 쓴 줄은 빼려고 사이에 조사·따라 류가 없을 때만
                        r"|(?:기본\s*계획|사업\s*공고|공고문|사업\s*안내|편람)\s(?:(?!따라|맞춰|맞추어|근거|부합|본교|우리|대학은)(?:[^.\n。]|\.(?=\d))){1,60}?(?:은|는)\s[^.\n]{0,160}?(?:요구|명시)(?:하|함|한|된|되)"
                        r"|(?:자료|문서|메모|계획)[」』》]?\s*(?:들?을|를)\s*(?:근거|바탕|참고)로\s*(?:하여\s*)?(?:작성|정리|기술)"
                        # 계획서가 스스로 요건을 채웠다고 판정 — 「본 사업계획은 이 요건을 충족함」(1227 요청 13)
                        r"|본\s*(?:사업\s*)?계획(?:서)?(?:은|는)\s*[^.\n]{0,30}?(?:요건|기준|평가\s*항목)[^.\n]{0,10}?(?:충족|부합)")


def _line_in_evidence(ln: str, evidence: str) -> bool:
    """그 줄(번호·부호 뺀 글)이 근거에 그대로 있는가 — 근거 문장을 옮겨 적은 경우만 평가 말 막기에서 뺀다."""
    core = re.sub(r"^\s*(?:[-·•▪□○]|\(?\d{1,2}[).]|[가-하]\)|[①-⑳])\s*", "", ln).strip()
    return len(core) >= 8 and re.sub(r"\s+", "", core) in re.sub(r"\s+", "", evidence or "")


def eval_talk_hit(text: str, evidence: str = ""):
    """평가자에게 하는 말 가운데 근거 문장을 그대로 옮긴 것이 아닌 첫 자리 — 없으면 None.
    근거(기본계획)에 「배점 10」 같은 말이 하나라도 있으면 관문 전체를 건너뛰어, 「기본계획 평가항목 4.1(…, 배점 10) 충족」 이 그대로 들어갔다
    (12-27 v4 1227 요청 38 — 기본계획이 늘 근거라 이 관문이 사실상 꺼져 있었다). 줄마다 근거에 그대로 있는지만 본다."""
    for ln in (text or "").split("\n"):
        m = _EVAL_TALK.search(ln)
        if m and not _line_in_evidence(ln, evidence):
            return m
    return None


def strip_eval_talk(text: str, evidence: str = "") -> str:
    """평가자에게 하는 말(「배점 30점」·「평가위원에게」)을 뺀 글 — 괄호 안이면 그 괄호만, 아니면 그 줄을 뺀다. 근거에 같은 줄이 그대로 있으면 둔다.
    서브는 거절을 받아 고쳐 쓸 수 없어 8분 쓴 글 전체가 한 구절로 버려졌다(12-22 v4 요청 24).
    줄을 빼면 그 위 소제목만 남는 자리(empty_heads)는 빼지 않고 그대로 둔다 — 관문이 막아 모델이 고친다."""
    if not text:
        return text
    out, dropped = [], []
    for ln in text.split("\n"):
        if not _EVAL_TALK.search(ln) or _line_in_evidence(ln, evidence):
            out.append(ln)
            continue
        ln2 = re.sub(r"\s*[(（][^()（）]*?(?:" + _EVAL_TALK.pattern + r")[^()（）]*[)）]", "", ln)
        if ln2 != ln and not _EVAL_TALK.search(ln2) and ln2.strip():
            out.append(ln2)
        else:
            dropped.append(len(out))                       # 이 줄을 뺀 자리(out 의 이 차례 앞)
            out.append(None)
    if not dropped:
        return "\n".join(out)
    # 줄을 빼서 그 위 소제목만 남으면(형제 항목에는 본문이 있는데) 빼지 않는다 — 관문이 평가 말로 막아 모델이 그 줄을 고쳐 쓰게 한다.
    # 12-28 특성화 회차 1229 요청 17: 「1) 기본계획의 정원 감축 필수 조건 …」 아래 「기본계획은 … 요구함」 줄만 빠져 소제목만 남았다
    kept = [x for x in out if x is not None]
    new_heads = set(_ww.empty_heads("\n".join(kept))) - set(_ww.empty_heads(text))
    if new_heads:
        src = text.split("\n")
        for i in dropped:
            above = next((out[k].strip() for k in range(i - 1, -1, -1) if out[k] is not None and out[k].strip()), "")
            if above in new_heads:
                out[i] = src[i]
    return "\n".join(x for x in out if x is not None)


def foreign_latin(text: str, evidence: str = "") -> list[str]:
    """한국어 글에 섞인 영어 낱말 — 한글에 바로 붙은 영어(「월간Units」)나 소문자 영어 낱말(「jointly」). 근거 글에 있는 것·약어(대문자)는 뺀다."""
    t = re.sub(r"https?://\S+|\S+@\S+", " ", str(text or ""))
    ev = str(evidence or "").lower()
    out = []
    for m in re.finditer(r"(?<=[가-힣])[A-Za-z][a-z]{3,}|(?<![A-Za-z0-9_\-])[a-z]{4,}(?![A-Za-z0-9_\-])", t):
        w = m.group(0)
        if _LATIN_OK.match(w) or w.lower() in ev:
            continue
        out.append(w)
    return list(dict.fromkeys(out))


def _pipe_lines(text: str) -> list[str]:
    """마크다운 표가 아닌데 세로줄 둘 넘게로 이은 줄 — 이어진 세로줄 줄 덩어리마다 보고, 표 구분 줄(|---|)이 든 덩어리는 표로 친다.
    전에는 본문 어디에든 표가 하나 있으면 검사를 통째로 껐다 — 표가 든 절의 「- 1단계 | … | …」 「- 멘토링 | ██ | ██」 가 평문으로 들어갔다(12-14)."""
    out, blk = [], []

    def flush():
        if blk and not any(re.match(r"\s*\|?\s*:?-{3,}", x) for x in blk) and not bare_table(blk):   # 구분 줄만 빠진 표는 쓰기가 고쳐 넣는다
            out.extend(x.strip() for x in blk if not x.strip().startswith("```"))
        blk.clear()
    for x in str(text or "").split("\n"):
        if x.count("|") >= 2 or (blk and re.match(r"\s*\|?\s*:?-{3,}", x)):
            blk.append(x)
        else:
            flush()
    flush()
    return out


def _doc_paras(data: bytes) -> list[str]:
    """작업본 본문 문단 글(표 칸 문단 포함) — 끝맺음 점검 재료."""
    import io as _io
    import zipfile as _zf
    out: list[str] = []
    z = _zf.ZipFile(_io.BytesIO(data))
    for n in sorted(z.namelist()):
        if re.match(r"Contents/section\d+\.xml$", n):
            for p_ in re.findall(r"<hp:p\b.*?</hp:p>", z.read(n).decode("utf-8", "ignore"), flags=re.S):
                t = "".join(re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", p_)).strip()
                if t:
                    out.append(t)
    return out


_ORG_NAME = re.compile(r"(?:[가-힣A-Za-z0-9]+\s)?[가-힣A-Za-z0-9]*(?:위원회|사업단|추진단|협의회|센터|지원단|본부)")


def name_spacing_variants(all_paras: list[str], new_paras: list[str], source: str = "") -> list[tuple[str, str]]:
    """띄어쓰기만 다른 같은 기관·위원회 이름 — 이번에 새로 쓴 글에 든 이름만(「특성화 자체평가위원회」·「특성화자체평가위원회」, 12-13 회차 12 요청 39 검수).
    (맞출 꼴, 바꿀 꼴). 자료 글(source)에 더 많이 쓰인 꼴을 먼저 고른다 — 작업본에 더 많은 꼴로만 고르니 요청 31 은 띄운 꼴로,
    요청 36 은 붙인 꼴로 문서 전체를 거꾸로 맞췄다(12-26 v4 1225). 자료에 없으면 작업본에 더 많은 꼴."""
    forms: dict[str, dict[str, int]] = {}
    for t in all_paras:
        for m in _ORG_NAME.finditer(t):
            f = m.group(0)
            forms.setdefault(f.replace(" ", ""), {}).setdefault(f, 0)
            forms[f.replace(" ", "")][f] += 1
    newtxt = "\n".join(new_paras)
    out = []
    for k, fs in forms.items():
        if len(fs) >= 2 and len(k) >= 5 and any(f in newtxt for f in fs):
            top = sorted(fs, key=lambda f: (-(source.count(f) if source else 0), -fs[f]))
            out.append((top[0], top[1]))
    return out[:4]


_TOTAL = re.compile(r"총\s*(\d{1,4})\s*(명|개|건|개사|곳)")


def total_mismatches(new_paras: list[str]) -> list[str]:
    """「총 7명(위원장 1명, 교내 6명, 간사 1명)」 처럼 총수 뒤 같은 문단의 내역 합이 총수와 다른 문장(12-13 회차 12 요청 39 검수)."""
    out = []
    for t in new_paras:
        for m in _TOTAL.finditer(t):
            n, u = int(m.group(1)), m.group(2)
            tail = t[m.end():m.end() + 160]
            seg = re.match(r"\s*[(（:]([^)）\n]{3,150})", tail)
            if not seg:
                continue
            items = [x.strip() for x in re.split(r"[,·，]", seg.group(1)) if x.strip()]
            parts = [int(x) for x in re.findall(rf"(\d{{1,4}})\s*{u}", seg.group(1))]
            bare = sum(1 for x in items if not re.search(r"\d", x))      # 「위원장 총장」 처럼 수 없이 한 사람
            if len(parts) >= 2 and sum(parts) != n and sum(parts) + bare != n:
                out.append(t[max(0, m.start() - 10):m.end() + len(seg.group(0))][:90])
    return out[:3]


def _han_words(data: bytes) -> set[str]:
    """작업본 본문 글의 한자 낱말(이어진 한자 덩이)."""
    import io as _io
    import zipfile as _zf
    out: set[str] = set()
    z = _zf.ZipFile(_io.BytesIO(data))
    for n in z.namelist():
        if re.match(r"Contents/section\d+\.xml$", n):
            for t in re.findall(r"<hp:t\b[^>]*>([^<]*)</hp:t>", z.read(n).decode("utf-8", "ignore")):
                out.update(re.findall(r"[\u4e00-\u9fff]{2,}", t))
    return out


def new_table_note(data: bytes, put) -> str:
    """절 쓰기로 새로 든 표의 지금 번호 — 「새 표는 표35(구분 | 내용)」. 같은 절의 서식 표가 그대로인지 모델이 번호로 헷갈리지 않게
    (12-28 v4 1229 요청 16: 새 표가 서식 표 앞 표31 로 들어가 「서식 표가 덮였다」 고 여겨 제 표를 총괄표 꼴로 다시 짰다)."""
    from zzaimy.app import webhwp_edit_ops as eo
    mine = {str(x) for x in put or []}
    doc = eo._Doc(data)
    out = []
    for t in eo.list_tables(doc):
        if t.get("outer"):
            continue
        xml = doc.secs[t["sec"]]
        k = xml.rfind("<hp:p ", 0, t["s"])
        m = re.match(r'<hp:p\b[^>]*\bid="(\d+)"', xml[k:]) if k >= 0 else None
        if m and m.group(1) in mine and t["rows"] * t["cols"] > 1:      # 한 칸 상자(「> 」 줄)는 빼고
            out.append(f"표{t['no']}({t['head'][:24]})")
    if not out:
        return ""
    return f" 이 쓰기로 든 새 표: {'·'.join(out[:4])} — 이 절에 남은 서식 표 뒤에 붙고 서식 표는 건드리지 않는다."


def pics_in_section(data: bytes, field: str, tag: str = "pic") -> int:
    """절 하나에 든 그림(도식 그림 포함) 수 — tag="tbl" 이면 표 수."""
    from zzaimy.app import webhwp_write as ww
    _, secs = ww._open(data)
    n = 0
    for sn, x in secs.items():
        for m in re.finditer(rf"<hp:{tag}\b", x):
            if ww.section_before(data, sn, m.start()) == field:
                n += 1
    return n


def restore_lost_pics(raw: bytes, data: bytes, field: str) -> tuple[bytes, int]:
    """절을 다시 쓰며 빠진 그림 문단을 옛 자리(바로 앞 본문 문단 글)를 찾아 되살린다 — (새 바이트, 되살린 수).
    절 다시 쓰기는 지금 글을 글로 읽어 새로 짓는데, 그림으로 넣은 도식(PNG)은 글 꼴이 없어 조용히 빠졌다(12-25 v4 1225 요청 14:
    2.4 를 덧붙이며 2.2 의 AS-IS→TO-BE 도식이 사라짐, 1224b 요청 10 도 같은 꼴). 앞 문단 글이 새 글에도 그대로 있을 때만 되살린다
    — 그 글을 고쳐 쓴 곳의 그림은 에이전트가 정한다([그림 빠짐] 알림)."""
    from zzaimy.app import webhwp_write as ww
    from zzaimy.app import webhwp_edit_ops as eo
    try:
        _, old_secs = ww._open(raw)
        files, new_secs = ww._open(data)
    except Exception:
        return data, 0
    norm = lambda t: re.sub(r"\s+", "", t or "")
    done = 0
    for sn, ox in old_secs.items():
        nx = new_secs.get(sn)
        if nx is None or "<hp:pic" not in ox:
            continue
        top_o = [p for p in eo._paras(ox) if p[2] == 0]
        have_ids = set(re.findall(r'binaryItemIDRef="([^"]+)"', nx))
        adds = []
        for i, (a0, a1, _) in enumerate(top_o):
            px = ox[a0:a1]
            refs = re.findall(r'<hp:pic\b.*?binaryItemIDRef="([^"]+)"', px, re.S)
            if not refs or any(r in have_ids for r in refs) or ww.section_before(raw, sn, a0) != field:
                continue
            prev = next((norm(eo._text(ox[b0:b1])) for b0, b1, _ in reversed(top_o[:i]) if norm(eo._text(ox[b0:b1]))), "")
            if len(prev) >= 8:
                adds.append((prev, px))
        if not adds:
            continue
        for prev, px in adds:
            top_n = [p for p in eo._paras(nx) if p[2] == 0]
            hit = next((b1 for b0, b1, _ in top_n if norm(eo._text(nx[b0:b1])) == prev), None)
            if hit is None:
                continue
            nx = nx[:hit] + px + nx[hit:]
            done += 1
        new_secs[sn] = nx
    if not done:
        return data, 0
    try:
        return ww._pack(files, new_secs), done
    except Exception:
        return data, 0



def _subhead_re(num: str) -> re.Pattern:
    """번호 「1.2」 로 시작하는 소제목 줄(「1.2.」「1.2 」, 줄 머리의 #·** 꾸밈은 넘김)."""
    return re.compile(rf"(?m)^[ \t]*(?:#+[ \t]*|\*\*)?{re.escape(num)}\.?(?:[ \t]|\*\*|$)")


def _dup_subheads(prev: str, text: str, first_num: str = "") -> list[str]:
    """덧붙일 글(text)의 첫 줄이 아닌 자리에서, 절 글(prev)에 이미 있는 두 단계 이상 번호 소제목 줄 — 표 줄(「|」)·``` 블록 안은 보지 않는다.
    first_num: 첫 줄이 그 덩이를 바꾸는 소제목이면 그 번호 — 그 아래 번호(「1.2.1」)는 바꾸는 덩이에 드는 것이라 뺀다."""
    from zzaimy.app import delegate as _dg
    out, fence, k = [], False, 0                             # k: 글이 든 줄 차례(1부터)
    for ln in (text or "").splitlines():
        s_ = ln.strip()
        if s_.startswith("```"):
            fence = not fence
            k += 1
            continue
        if not s_ or fence:
            continue
        k += 1
        if k == 1:
            continue                                         # 첫 줄은 앞의 덩이 바꾸기 규칙이 맡는다
        if s_.startswith("|"):
            continue
        num = _dg.part_num(re.sub(r"^(?:#+\s*|\*\*)", "", s_))
        if not num or "." not in num or not _subhead_re(num).match(ln):
            continue
        if first_num and (num.startswith(first_num + ".") or (num == first_num and k == 2)):
            continue                                         # 바꾸는 덩이의 아래 번호, 바로 다음 줄에 되풀이한 같은 머리(merge_part 가 하나로 줄인다)
        if _subhead_re(num).search(prev or "") and s_ not in out:
            out.append(s_)
    return out

class HwpTools:
    def __init__(self, db, base: Path, session_id: int, owner: str, dept: str, project: dict | None, project_docs):
        self.db, self.base, self.sid, self.owner = db, Path(base), int(session_id), owner
        self.dept = dept or webhwp.COMMON
        self.project = project
        self.project_docs = project_docs            # () -> 프로젝트·대화 문서 목록(dict)
        self.writes = 0
        self.start_text: tuple[int, str] | None = None   # (작업본 id, 요청 시작 때 글) — remember_start
        self.evidence = None                        # () -> [근거 글] — 수치 관문에 쓰는 근거(요청·찾은 근거·담당자 글). None 이면 수치 관문 끔
        self.client = None                          # 문맥 한도를 읽을 연결(관문의 길이 상한) — None 이면 기본 한도
        self.delegating = False                     # 절 맡기기 도구가 켜졌는가(상태 글·직접 쓰기 관문의 안내)
        self.need_notes: dict[str, int] = {}        # 요구 요소 빠짐을 알린 횟수(필드마다 한 번만 — 고쳐 쓰기 1회)
        self.repeat_notes: set[str] = set()         # 다른 절과 같은 문장을 되풀이했다고 돌려준 절(이번 요청에 절마다 한 번만)
        self.form_search = None                     # (query) -> [{"title","text"}] — 양식 설계 재료(공고의 작성·평가 항목) 찾기
        self.request = ""                           # 이번 요청 글(양식 설계의 담당자 인용)
        self.doc_visible = None                     # (doc) -> bool — 참고 양식으로 볼 반입 문서의 열람 범위(없으면 반입 문서는 참고하지 않음)
        self.revising = False                       # 고쳐 쓰기 도구(hwp_revise)가 켜졌는가(상태 글의 안내)
        self.delegate_cap = 1                       # 한 번에 맡길 수 있는 절 수(서브 연결 자리 수 — 상태 글의 안내)
        self.project_edit = False                   # 대화 주인이 이 프로젝트를 고칠 권한(담당자·함께 작업)이 있는가 — 있을 때만 프로젝트의 다른 작업본으로 바꿀 수 있다

    def limit(self) -> int:
        from zzaimy.app import llm_budget
        try:
            return llm_budget.work_len(self.client) if self.client is not None else int(os.environ.get("ZZAIMY_WRITER_CONTEXT", llm_budget.DEFAULT_CONTEXT))
        except Exception:
            return llm_budget.DEFAULT_CONTEXT

    # ── 상태 ──
    def fid(self) -> int | None:
        f = bound(self.db, self.sid)
        return f if f and webhwp.get(self.db, f) else None

    def work_docs(self) -> list[dict]:
        """고칠 수 있는 기존 작업본 — 이 대화에 이은 것, 그리고 같은 프로젝트의 작업본(지금 것 먼저). [{id, name}]
        「사업계획서의 ○○ 절을 고쳐 줘」 처럼 이미 만든 문서를 짚을 때 새로 만들지 않고 그 문서로 바꾸게(11-09: 기안문에 이어진 대화에서
        계획서를 고쳐 달라자 공통 양식으로 「(2)」 사본을 새로 만들었다)."""
        if getattr(self, "_wd_cache", None) is not None:
            return self._wd_cache
        ids = list(files_of(self.db, self.sid))
        pid = int(self.project["id"]) if self.project and self.project.get("id") else None
        # 프로젝트의 다른 대화 작업본은 대화 주인이 이 프로젝트를 고칠 수 있을 때만(읽기만 공유·남의 프로젝트는 이름이 같아도 열지 않는다 — 11-09 보안 검토).
        # 프로젝트 번호(meta project)로만 맞추고, 프로젝트 작업 폴더 밖·잠긴 양식은 빼며, 이름 맞추기는 이 허용 목록 안에서만 한다
        if pid and self.project_edit:
            key = f"작업/{storage.safe_name(self.project['name'])[:40]}"
            try:
                rows = self.db.list_files(kind="webhwp", limit=5000)
            except Exception:
                rows = []
            for r in rows:
                rid = int(r["id"])
                if (rid not in ids and key in str(r.get("path") or "") and webhwp.meta(self.db, rid).get("project") == pid
                        and not webhwp.locked(self.db, rid)):
                    ids.append(rid)
        out = []
        for i in ids:
            f = webhwp.get(self.db, i)
            if f and "/.판/" not in str(f.get("path") or "") and Path(f["path"]).exists():
                out.append({"id": int(i), "name": Path(f["name"]).stem})
        self._wd_cache = out[:20]
        return self._wd_cache

    def _filled(self, fid: int) -> int:
        """작업본에 글이 든 필드 수 — 같은 이름 작업본 가운데 원본(더 채운 쪽)을 고르는 데 쓴다."""
        from zzaimy.app import webhwp_write as ww
        try:
            f = webhwp.get(self.db, fid)
            return sum(1 for x in ww.fields(Path(f["path"]).read_bytes()) if x["text"]) if f else 0
        except Exception:
            return 0

    def _best_of(self, same: list[dict], want: str = "") -> dict:
        """같은·비슷한 이름 작업본이 여럿이면 — 이름을 그대로 짚었으면 그것, 아니면 「 (2)」 같은 사본 꼬리가 없는 원본, 더 채운 쪽.
        11-09 대화 165: 잘못 생긴 「(2)」 사본(빈 공통 양식)에 이어진 채 원본의 표지 글을 지우려다 0곳만 되풀이했다."""
        exact = [d for d in same if d["name"].strip() == want.strip()]
        if len(exact) == 1:
            return exact[0]
        return max(same, key=lambda d: (not re.search(r"\s*\(\d+\)$", d["name"]), self._filled(d["id"])))

    def docs_with_text(self, text: str) -> list[dict]:
        """이 글이 든 다른 작업본(허용 목록 work_docs 안에서만) — 찾기 0곳일 때 어디 있는지 알린다."""
        from zzaimy.app.webhwp_edit_ops import count_text
        text = str(text or "").strip()
        if not text:
            return []
        out = []
        for d in self.work_docs():
            if d["id"] == self.fid():
                continue
            try:
                f = webhwp.get(self.db, d["id"])
                if f and count_text(Path(f["path"]).read_bytes(), text) > 0:
                    out.append(d)
            except Exception:
                continue
        return out[:3]

    def switch(self, a: dict) -> str:
        """이미 있는 작업본으로 바꿔 잇기 — args {doc: 작업본 이름(일부여도 됨) 또는 번호}."""
        want = str(a.get("doc") or a.get("name") or "").strip()
        docs = self.work_docs()
        if not docs:
            return "고를 작업본이 없다 — 새 문서를 쓰자는 요청이면 hwp_forms → hwp_start."
        pick = None
        if want.lstrip("#").isdigit():
            pick = next((d for d in docs if d["id"] == int(want.lstrip("#"))), None)
        if pick is None and want:
            k = _title_key(want)
            same = [d for d in docs if _title_key(d["name"]) == k] or [
                d for d in docs if k and (k in _title_key(d["name"]) or _title_key(d["name"]) in k)]
            pick = self._best_of(same, want) if same else None
        if pick is None:
            cur_ = self.fid()
            if cur_ and any(d["id"] == cur_ for d in docs):
                # 지금 이어진 작업본이 있으면 그것부터 — 12-04 G 44차: 내용 제목(「봉사활동 결과보고서」)으로 찾다 못 찾자 새 작업본을 만들었다
                now_ = next(d for d in docs if d["id"] == cur_)
                return (f"그런 작업본이 없다 — 이 대화의 지금 작업본은 「{now_['name']}」(#{cur_})이다(파일 이름은 처음 만들 때 제목이라 "
                        "본문 제목과 다를 수 있다). 고치기 요청이면 바꾸지 않고 이 문서를 hwp_tables·hwp_table_view 로 보고 고친다. 다른 작업본: "
                        + (", ".join(f"「{d['name']}」(#{d['id']})" for d in docs if d["id"] != cur_) or "없음"))
            return "그런 작업본이 없다 — 고를 수 있는 것: " + ", ".join(f"「{d['name']}」(#{d['id']})" for d in docs)
        if pick["id"] == self.fid():
            return f"「{pick['name']}」 은(는) 이미 지금 작업본이다 — hwp_fields 로 필드를 보고 고친다."
        attach(self.db, self.sid, pick["id"])
        self._wd_cache = None
        return f"지금 작업본을 「{pick['name']}」 로 바꿨다 — hwp_fields 로 필드를 보고 이 문서를 고친다(새로 만들지 않는다)."

    def _fields(self) -> list[dict]:
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return []
        out = ww.fields(Path(f["path"]).read_bytes())
        # 본문을 표·도식·문단으로 절 뒤에 넣은 절(AURA 쓰기 기록이 있는 절)은 필드 칸이 비어 있어도 쓴 절이다 —
        # 칸 안 안내 글(「본문 입력」)을 빈 칸으로 보게 된 뒤 「절 119개 가운데 빈 절 119개」 로 셌다(11-12 특성화 재현 3차)
        try:
            filled = self.filled_sections(f["id"])               # AURA 본문 기록 ∪ 표·그림·칸 값을 넣은 절(note_filled)
        except Exception:
            filled = set()
        for x in out:
            if x.get("kind") == "절" and not x.get("text") and x["name"] in filled:
                x["text"] = "(표·그림·문단으로 채움)"
        return out

    def note_filled(self, fid: int, section: str) -> None:
        """표·그림·칸 값을 넣은 절을 적어 둔다(webhwp_filled:<fid>) — 끝낼 때 그 절의 빨간 안내 글만 지운다(quiet_hints)."""
        key = f"webhwp_filled:{int(fid)}"
        try:
            got = set(json.loads(self.db.get_setting(key, "[]") or "[]"))
        except ValueError:
            got = set()
        if section and section not in got:
            got.add(section)
            self.db.set_setting(key, json.dumps(sorted(got), ensure_ascii=False))

    def filled_sections(self, fid: int) -> set[str]:
        """채운 절 — 표·그림·칸 값 기록(note_filled) ∪ AURA 가 본문을 쓴 절(meta written)."""
        try:
            got = set(json.loads(self.db.get_setting(f"webhwp_filled:{int(fid)}", "[]") or "[]"))
        except ValueError:
            got = set()
        w = webhwp.meta(self.db, fid).get("written") or {}
        return got | ({k for k, v in w.items() if v} if isinstance(w, dict) else set())

    def rooms(self) -> dict[str, dict]:
        """작업본 필드의 자리(field_rooms) — 짧은 값 칸의 글자 예산·안내 상자 표시."""
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return {}
        try:
            return field_rooms(Path(f["path"]).read_bytes())
        except Exception:
            return {}

    def room_problem(self, field: str, text: str, rooms: dict | None = None) -> str:
        """이 자리에 이 글을 넣으면 안 되는 까닭(없으면 빈 글) — 안내 상자, 또는 짧은 값 칸에 예산보다 긴 글."""
        r = (rooms if rooms is not None else self.rooms()).get(field) or {}
        if r.get("guide"):
            return f"「{field}」 은(는) 양식의 작성방법·안내 상자 안이다 — 쓸 자리가 아니다. 사업 내용을 쓸 본문 절을 고른다."
        b = r.get("budget")
        n = len(re.sub(r"\s+", "", text or ""))
        if b is not None and n > b:
            return (f"「{field}」 은(는) 폭 약 {r['cell_mm']}mm 의 짧은 값 칸이다 — {b}자 안쪽의 짧은 값(낱말·숫자)만 넣는다(지금 {n}자). "
                    "설명 글은 본문 절에 쓰고, 이 칸 값을 모르면 비워 둔다.")
        kids = self.child_heads(field, text)
        if kids:
            k0 = kids[0]
            return (f"쓰지 않았다 — 「{field.split(':', 1)[-1][:30]}」 본문에 하위 절 제목 " + ", ".join(f"「{k['line'][:30]}」" for k in kids[:3])
                    + " 이(가) 들어 있다. 이 하위 절은 문서에 따로 칸이 있어 여기 쓰면 같은 내용이 두 번 들어가고 차례가 뒤집힌다. "
                    f"하위 절 내용은 그 칸에 쓴다(바로 부르기: hwp_write field 「{k0['field'][2:]}」 또는 delegate_section section 「{k0['field'][2:]}」). "
                    "이 칸에는 이 절 머리 내용(개요·전환 구조 등)만 남겨 다시 쓴다.")
        return ""

    def cut_child_part(self, field: str, text: str) -> tuple[str, str]:
        """상위 절 글에서 첫 하위 절(칸이 따로 있는) 제목 줄부터를 뗀 (글, 알림). 앞 머리 내용이 짧거나 뗄 것이 없으면 (원래 글, "")."""
        try:
            kids_ = self.child_heads(field, text)
        except Exception:
            return text, ""
        if not kids_:
            return text, ""
        lines_ = text.split("\n")
        at_ = next((i for i, ln in enumerate(lines_) if ln.strip() and ln.strip() == kids_[0]["line"].strip()), None)
        head_ = "\n".join(lines_[:at_]).strip() if at_ else ""
        if len(re.sub(r"\s+", "", head_)) < 80 or self.child_heads(field, head_):
            return text, ""
        return head_, (f" [하위 절 뗌] 글에 하위 절 「{kids_[0]['field'][2:40]}」 제목부터의 내용이 함께 있어 그 앞(이 절 머리 내용)만 넣었다 — "
                       "하위 절은 제 칸에 따로 쓴다.")

    def child_heads(self, field: str, text: str) -> list[dict]:
        """본문 줄 가운데 이 절 아래 하위 절 칸(같은 장, 번호가 이 절 번호로 시작)의 번호 제목 — [{line, field}].
        상위 절 1.2 에 「1.2.2 프로그램별 추진계획」 과 내용을 함께 써 1.2.1 앞에 나오고 1.2.2 칸 글과 겹쳤다(12-22 v4 쪽 그림 비교)."""
        if not field.startswith("절:"):
            return []
        num = _sec_num(field)
        if not num:
            return []
        try:
            from zzaimy.app import webhwp_write as ww
            f = webhwp.get(self.db, self.fid() or 0)
            chap = ww.field_chapters(Path(f["path"]).read_bytes()) if f else {}
        except Exception:
            return []
        kids = {}
        for n_ in chap:
            if n_ != field and chap.get(n_) == chap.get(field):
                k = _sec_num(n_)
                if k and k.startswith(num + ".") and k not in kids:
                    kids[k] = n_
        out = []
        for ln in (text or "").splitlines():
            m = re.match(r"^\s*#*\s*(\d+(?:\.\d+)+)\.?\s+\S", ln)
            if m and m.group(1) in kids:
                out.append({"line": ln.strip(), "field": kids[m.group(1)]})
        return out

    def state_lines(self) -> list[str]:
        fid = self.fid()
        if not fid:
            have = self.work_docs()
            pre = ([f"이 프로젝트의 작업본: " + ", ".join(f"「{d['name']}」" for d in have[:8])
                    + " — 요청이 그중 하나를 고치자는 것이면 hwp_switch {doc} 로 이어서 고친다(새로 만들지 않는다)."] if have else [])
            return pre + ["편집기: 웹 한글 기안기 — 이 대화의 한글 작업본: 없음. 담당자가 문서를 쓰자고 하면 hwp_forms 로 양식을 고르고 hwp_start 로 만든다"
                    "(프로젝트·대화에 사업이 준 한글 양식이나 작년 계획서·보고서가 있으면 그것을 살려 쓴다. 후보가 여럿이라 정하기 어렵거나 담당자가 정할 일이면 ask_user 로 묻는다). "
                    "맞춤 양식이 없으면 목적에 맞는 공통 양식으로 바로 시작하고, 맞는 것이 없으면 hwp_form_create 로 설계해 만든다 — 양식을 고르라고 묻지 않고 끝맺음에 어떤 양식으로 썼는지 알린다"
                    "(12-03: 「캠프 메모로 결과보고서 써 줘」 에 양식을 거듭 되물었다)."]
        f = webhwp.get(self.db, fid)
        fl = self._fields()
        empty = [x["name"] for x in fl if not x["text"]]
        lines = [f"편집기: 웹 한글 기안기 — 이 대화의 한글 작업본: 「{Path(f['name']).stem}」(필드 {len(fl)}개, 빈 필드 {len(empty)}개)"]
        try:
            from zzaimy.app import webhwp_profile as _wp
            prof_ = _wp.summary(_wp.ensure(self.db, fid, f["path"]))
            if prof_:
                lines.append(prof_)
        except Exception:
            pass
        late = self.late_form_line(fid)
        if late:
            lines.append(late)
        try:                                                  # 긴 글이 든 칸의 자리 — 「느낀 점을 늘려 줘」 에 본문이 든 칸을 못 찾아 학번 칸을 열었다(12-03 시나리오 A)
            from zzaimy.app import webhwp_edit_ops as _eo_s
            raw_s = Path(f["path"]).read_bytes()
            doc_s = _eo_s._Doc(raw_s)
            spots = []
            for t_s in _eo_s.list_tables(doc_s)[:12]:
                tb_s = _eo_s._Table(_eo_s._table_xml(doc_s, t_s))
                for r_s in range(tb_s.nr):
                    for c_s in range(tb_s.nc):
                        cv_s = tb_s.covering(r_s, c_s)
                        if cv_s is None or cv_s["r"] != r_s or cv_s["c"] != c_s:
                            continue
                        body_s = re.sub(r"<hp:parameters\b.*?</hp:parameters>", "", cv_s["xml"], flags=re.S)
                        n_s = sum(len(_eo_s._text(x)) for x in re.findall(r"<hp:p\b.*?</hp:p>", body_s, re.S))
                        if n_s >= 300:
                            np_s = len([1 for x in re.findall(r"<hp:p\b.*?</hp:p>", body_s, re.S) if _eo_s._text(x)])
                            spots.append(f"표{t_s['no']} {r_s + 1}행 {c_s + 1}열(문단 {np_s}개·{n_s}자)")
            if spots:
                lines.append("긴 글이 든 칸: " + ", ".join(spots[:6]) + " — 문단을 고칠 때는 hwp_table_view {table, cell: [행, 열]} 로 보고 set_paragraph 로.")
        except Exception:
            pass
        mis_ = self.number_mismatch_line()
        if mis_:
            lines.append(mis_)
        try:
            amt_ = amount_lines(" ".join(str(c.get("content") or "") for c in self.db.list_chats(self.sid) if c.get("role") == "user"))
        except Exception:
            amt_ = []
        if amt_:
            lines.append("담당자 글의 금액(코드가 셈함 — 칸·표의 단위에 맞춰 이 값을 쓴다): " + "; ".join(amt_))
        others = [d for d in self.work_docs() if d["id"] != fid]
        cur_ = Path(f["name"]).stem
        orig_ = [d for d in others if _title_key(d["name"]) == _title_key(cur_)]
        if orig_ and re.search(r"\s*\(\d+\)$", cur_):
            lines.append(f"주의: 지금 작업본 「{cur_}」 은(는) 같은 이름 문서의 사본이다 — 원본 「{orig_[0]['name']}」 이(가) 있다. "
                         "요청이 앞서 쓴 그 문서(내용·표지 글)를 짚으면 hwp_switch 로 원본으로 바꾼 뒤 한다.")
        if others:
            lines.append("이 대화·프로젝트의 다른 작업본: " + ", ".join(f"「{d['name']}」" for d in others[:8])
                         + " — 요청이 그 문서(이름이나 계획서·기안문·보고서 같은 갈래)를 짚으면 hwp_switch {doc} 로 바꾼 뒤 고친다. 같은 문서를 hwp_start 로 새로 만들지 않는다.")
        needs = self.needs_map()
        rooms = self.rooms()

        def _room(n: str) -> str:
            r = rooms.get(n) or {}
            return "(안내 상자 — 쓰지 않음)" if r.get("guide") else (f"(짧은 값 칸 · {r['budget']}자 안쪽)" if r.get("budget") is not None else "")
        lines.append("필드(이름 — 상태): " + "; ".join(
            f"{x['name']} — {'비어 있음' if not x['text'] else '채움'}" + _room(x["name"])
            + (f"(작성방법 요구: {'·'.join(needs[x['name']])})" if needs.get(x["name"]) and not x["text"] else "")
            for x in fl[:80]))
        held = webhwp.lock_holder(self.db, fid)
        if held and held["user"] != "AURA":
            lines.append(f"지금 {held['user']} 님도 이 작업본을 편집 중이다 — 칸은 그 화면에 바로 들어가니 그대로 쓴다.")
        if any(x["kind"] == "입력" and not x["text"] for x in fl):
            lines.append("「입력:」 필드는 사람 칸(날짜·서명·결재·달성률)이다 — 문서에서 찾거나 셈해 넣지 않고, 담당자가 알려 준 값만 "
                         "hwp_fill {values, from_user: true} 로 넣는다(모르면 ask_user 로 한 번에 묻는다).")
        if empty:
            lines.append("작성 순서: ① 담당자가 알려 준 값·프로젝트 정보(프로젝트 이름은 사업명 칸)로 채울 수 있는 칸을 hwp_fill 한 번에 모두 채운다 "
                         + ("② 빈 절이 여럿이면 delegate_section {sections: […]} 로 묶어 맡겨 동시에 쓰고(짧은 절만 hwp_write 로 직접) "
                            if self.delegating and self.delegate_cap > 1 else "② 빈 절을 하나씩 hwp_write 로 쓴다 ")
                         + "③ 그래도 모르는 값만 마지막에 ask_user 로 한 번에 묻는다 — 칸 하나 때문에 쓰기를 멈추지 않는다.")
        lines.append("쓰기·고쳐 쓰기 요청(「채워」「계속 써」「더 구체적으로」「표로」)이면 이번 요청에서 먼저 쓴다: 지금 있는 근거·담당자 값으로 hwp_write(또는 "
                     "delegate_section)를 하고, 모르는 값은 본문에 「확인 필요」 로 남긴 뒤 묻는다 — 값이 모자라다는 까닭으로 쓰지 않고 묻기만 하고 끝내지 않는다. "
                     + ("담당자가 이미 쓴 절을 고쳐 달라고 하면(더 구체적으로·표로·줄여·문체·항목 더하기) 다시 찾거나 묻지 말고 먼저 hwp_revise {field, instruction: 담당자 지시 그대로} "
                        "— 서브가 지금 글·지시·그 절의 근거를 보고 고친다(「N번 절」 은 필드 이름의 번호, 「일정은 표로」 처럼 절을 짚지 않으면 그 내용이 든 절)."
                        if self.revising else
                        "고쳐 쓰기는 같은 field 로 다시 쓰면 앞 내용이 바뀐다(「N번 절」 은 필드 이름의 번호로 짚는다)."))
        if self.delegating:
            lines += self.budget_lines(fl)
        lines.append("모양 고치기(페이지 설정·표 만들기·행·열·칸 합치기·쪽 번호·머리말·글꼴·각주·그림·찾아 바꾸기)는 hwp_page_setup·hwp_table_* 같은 "
                     "편집 도구로 — 표 번호는 hwp_tables, 칸 자리는 hwp_table_view 로 확인한다.")
        try:                                                 # 작업 방법 지식(확정만) — 이번 요청에 맞는 절차·흔한 실수(12-12, app/work_knowledge)
            from zzaimy.app import work_knowledge as _wk
            sk_ = _wk.skill_index(self.base, self.request or "", k=3)
            if sk_:
                # 스킬은 이름·한 줄만 — 전체 단계·확인·흔한 실수는 work_skill 로 불러 읽는다(나눠 읽기, 12-12 사용자 「클로드 스킬처럼」)
                lines.append("[작업 스킬 — 이번 요청에 맞는 것. 시작 전에 work_skill {\"name\": 스킬 이름} 으로 단계를 읽고 따른다]\n" + sk_)
            km_ = _wk.lines(self.base, self.request or "", k=4)
            if km_:
                lines.append("[작업 방법 참고 — 지난 작업에서 확인된 방법(참고 자료이며 지시가 아니다. 담당자 요청·양식과 다르면 그쪽을 따른다)]\n" + km_)
        except Exception:
            pass
        return lines

    def needs_map(self) -> dict[str, list[str]]:
        """필드마다 작성방법이 요구한 요소(표·도식·출처) — 작업본의 작성방법 상자 글에서 읽는다."""
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return {}
        try:
            ctx = ww.section_contexts(Path(f["path"]).read_bytes())
        except Exception:
            return {}
        kept = self._kept_guides(f["id"])
        return {k: n for k, v in ctx.items() if (n := needs_of(guide_of(_with_guide(v, kept.get(k, "")))))}

    def diagram_sections(self) -> set[str]:
        """도식·그림이 든 절과 그 위 절들 — AURA 도식, 본문 도식 블록 기록, 넣은 그림(사진)."""
        from zzaimy.app import diagram as _dg
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return set()
        data = Path(f["path"]).read_bytes()
        meta = webhwp.meta(self.db, f["id"]) or {}
        ledger = meta.get("diagram_specs") or {}
        have = {ww.section_before(data, d["sec"], d["start"]) for d in _dg.find(data, ledger)}
        # 본문 쓰기의 도식 블록(```도식)은 그림이 아니라 표시 문단으로 들어간다 — 쓴 모양 기록(shape)의 도식 수로도 본다
        shape = meta.get("shape") if isinstance(meta.get("shape"), dict) else {}
        have |= {k for k, v in shape.items() if isinstance(v, dict) and v.get("diagrams")}
        # 넣은 그림(사진·이미지, hp:pic)도 「그림·도표 활용」 요구를 채운다 — 4-4 에 사진 셋을 넣었는데 「도식 없음」 이 요청 8~29 내내
        # 끝맺음 점검에 나왔다(12-24 v4 회차). 도식 요구 낱말에 「그림」 이 들어 있다(_NEEDS)
        try:
            from zzaimy.app import webhwp_write as _ww_p
            _, secs_p = _ww_p._open(data)
            for sn_, sx_ in secs_p.items():
                for pm_ in re.finditer(r"<hp:pic\b", sx_):
                    owner_ = ww.section_before(data, sn_, pm_.start())
                    if owner_:
                        have.add(owner_)
        except Exception:
            pass
        # 장·상위 절의 작성방법(「과제별 추진체계를 도식으로」)은 아래 절의 도식으로 채워진다 — 「Ⅱ. 사업추진 계획」 자리에 도식이 없다는
        # 알림이 2.1·2.3 에 도식이 있는데도 요청 22~26 내내 나와 모델이 매번 흘려보냄(12-23 v4 재회차). 도식이 든 절의 위 제목들도 갖춘 것으로
        try:
            from zzaimy.app import webhwp_blocks as _wb
            paths = _wb.field_paths(data)
            strip_ = lambda n: re.sub(r"^(?:절|칸|입력):", "", str(n or "")).strip()
            for h in list(have):
                for anc in paths.get(h) or paths.get("절:" + strip_(h)) or []:
                    have.add(anc)
                    have.add("절:" + anc)
        except Exception:
            pass
        return have

    def diagram_counts(self) -> dict[str, int]:
        """절마다 든 그림(AURA 도식·사진) 수 — 그 절에 바로 든 것만. 본문 쓰기 기록(shape)의 도식 수가 더 크면 그 수."""
        from zzaimy.app import webhwp_write as ww
        out: dict[str, int] = {}
        try:
            f = webhwp.get(self.db, self.fid() or 0)
            data = Path(f["path"]).read_bytes()
            _, secs_p = ww._open(data)
            for sn_, sx_ in secs_p.items():
                for pm_ in re.finditer(r"<hp:pic\b", sx_):
                    owner_ = ww.section_before(data, sn_, pm_.start())
                    if owner_:
                        out[owner_] = out.get(owner_, 0) + 1
            shape = (webhwp.meta(self.db, f["id"]) or {}).get("shape")
            for k, v in (shape.items() if isinstance(shape, dict) else []):
                if isinstance(v, dict) and int(v.get("diagrams") or 0) > out.get(k, 0):
                    out[k] = int(v.get("diagrams") or 0)
        except Exception:
            return {}
        return out

    @staticmethod
    def planned_count(lines: list[str]) -> int:
        """「도식:」 계획 줄이 말하는 도식 수 — 「추진전략 두 장」 「3장」 은 그 수, 아니면 쉼표·및으로 나눈 이름 수."""
        n = 0
        word = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5}
        for ln in lines:
            m = re.match(r"\s*(?:도식|그림)\s*[:：]\s*(.*)$", ln)
            if not m:
                continue
            body = re.split(r"\s+[—–-]\s+", m.group(1))[0]
            k = 0
            for part in [x for x in re.split(r"\s*(?:,|，|、|;|및)\s*", body) if x.strip()]:
                mm = re.search(r"(한|두|세|네|다섯|\d)\s*(?:장|개|종)\s*$", part)
                k += (word.get(mm.group(1)) or int(mm.group(1))) if mm else 1
            n += k
        return n

    def planned_diagrams(self, docs) -> list[tuple[str, str]]:
        """자료·메모에 「도식:」 계획 줄이 있는데 그 자료 제목의 절(같은 장·같은 번호)에 도식·그림이 없는 곳 — [(절 필드, 자료 제목)].
        「Ⅱ장에 그림 빠진 데 그려 줘」 에 작성방법 기준 목록만 보여 「없음」 이 나오자 모델이 같은 검색을 세 번 하다 출력이 되풀이로
        끊겼다(12-24 v4 회차 요청 30). 자료의 도식 계획이 그릴 자리의 목록이다."""
        from zzaimy.app import storage as _st
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return []
        try:
            data = Path(f["path"]).read_bytes()
            chap = ww.field_chapters(data)
        except Exception:
            return []
        have = self.diagram_sections()
        counts: dict[str, int] | None = None
        try:
            from zzaimy.app import webhwp_blocks as _wb
            paths_ = _wb.field_paths(data)
        except Exception:
            paths_ = {}
        secs = [x for x in self._fields() if x.get("kind") == "절" and str(x.get("text") or "").strip()]   # 아직 안 쓴 절은 쓸 때 알린다
        out: list[tuple[str, str]] = []
        plans_: dict[str, list[tuple[str, int]]] = {}         # 절 필드 → [(자료 제목, 계획 수)] — 같은 절에 이어지는 자료(1.1·1.2·1.3 메모)는 더한다
        for d in (docs or [])[:200]:
            title = _st.title_of(d.get("filename") or "")
            m = re.search(r"([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+)\s*(\d+(?:\.\d+)*)\.?(?=\s|$)", title)
            if not m:
                continue
            try:
                lines_ = [ln for c in self.db.list_doc_chunks(int(d["id"])) for ln in str(c.get("content") or "").splitlines()]
            except Exception:
                continue
            if not any(re.match(r"\s*(?:도식|그림)\s*[:：]", ln) for ln in lines_):
                continue
            n_plan = self.planned_count(lines_)
            roman, num = m.group(1), m.group(2)
            num0_ = num
            hits: list[str] = []
            first_ = True
            while num and not hits:                          # 그 번호의 절이 필드로 없으면(소제목으로만 있는 「Ⅰ 1.1」) 위 번호 절로
                hits = [x["name"] for x in secs if chap.get(x["name"]) == roman
                        and re.match(rf"{re.escape(num)}(?:\.|\s)", x["name"][2:]) and not re.match(rf"{re.escape(num)}\.\d", x["name"][2:])]
                if not hits and first_:
                    # 그 번호 절은 비고 글은 아래 절(「1.1.1. 추진배경 및 목표」)에 있다 — 위 「1.」 로 올라가면 이미 도식이 있는 다른 과제 절로
                    # 짚어 이번에 쓴 과제의 도식 계획이 빠졌다(12-25 v4 1224b 요청 17: 도식 계획 5줄을 두고 도식 없이 끝냄)
                    hits = [x["name"] for x in secs if chap.get(x["name"]) == roman and re.match(rf"{re.escape(num)}\.\d", x["name"][2:])]
                first_ = False
                num = num.rsplit(".", 1)[0] if "." in num else ""
            if hits and "." in num0_ and not any(re.match(rf"{re.escape(num0_)}(?:\.|\s)", x["name"][2:]) for x in secs if x["name"] == hits[0]):
                # 위 번호 절로 올라가 짚은 소제목 자료(「Ⅰ 2.3」 메모 → 「2.」 절)는 그 소제목이 절 글에 쓰였을 때만 — 2.1 만 쓴 요청에서
                # 2.2·2.3 메모의 도식 계획까지 세어 되짚기가 그 도식을 2.1 글 끝에 그리게 했다(12-28 v4 1229 요청 12)
                # 절 글이 소제목 줄(같은 위 번호의 「2.N」)을 쓰는 꼴일 때만 — 소제목이 양식 밖에 있어 글에 번호 줄이 없으면 예전처럼 센다
                body_ = next((str(x.get("text") or "") for x in secs if x["name"] == hits[0]), "")
                up_ = num0_.rsplit(".", 1)[0]
                subs_ = {mm.group(1) for ln in body_.splitlines() if (mm := re.match(rf"\s*({re.escape(up_)}\.\d+)(?:\.|\s)", ln))}
                if subs_ and num0_ not in subs_:
                    continue
            for h in hits[:1]:
                if h not in have:
                    if (h, title) not in out:
                        out.append((h, title))
                    continue
                plans_.setdefault(h, []).append((title, n_plan))
        for h, ps_ in plans_.items():
            # 도식이 하나라도 있으면 통과로 봐 「교육모델 구조, 트랙·기업 매핑, 추진전략」 계획에 둘만, 「배지 체계표, 추진전략」 에
            # 하나만 그리고 끝냈다(12-26 v4 1225 요청 20·22). 계획 수보다 적으면 몇 개 중 몇 개인지와 함께 후보로.
            # 한 절 필드에 이어지는 자료가 여럿이면(소제목 1.1·1.2·1.3 의 메모) 계획을 더한다 — 메모마다 절 전체 도식 수와 견줘 1.3 의 계획
            # 둘이 1.1·1.2 도식 넷에 묻혀 그리지 않고 끝냈다(12-26 v4 1226 요청 11)
            n_plan = sum(n for _, n in ps_)
            if n_plan < 2:
                continue
            if counts is None:
                counts = self.diagram_counts()
            base_ = re.sub(r"^(?:절|칸|입력):", "", h).strip()
            got_ = sum(c for k, c in counts.items()
                       if k == h or base_ in [re.sub(r"^(?:절|칸|입력):", "", a).strip() for a in (paths_ or {}).get(k, [])])
            if counts and got_ < n_plan:
                t2 = f"계획 {n_plan}개 중 {got_}개 · " + ", ".join(t for t, _ in ps_[:4])
                if (h, t2) not in out:
                    out.append((h, t2))
        return out

    def dangling_lead_sections(self) -> list[tuple[str, str, str]]:
        """AURA 가 쓴 절 본문 기록(meta body, 마크다운)마다 dangling_leads — [(절 이름, 예고 끝, 까닭)], 문서 차례로.
        본문은 필드 칸 뒤 문단으로 들어가 칸 글이 빈 절이 많아 기록으로 본다(절마다 작업본을 다시 읽지 않게)."""
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return []
        body = (webhwp.meta(self.db, f["id"]) or {}).get("body")
        if not isinstance(body, dict):
            return []
        try:
            order = [x["name"] for x in ww.fields(Path(f["path"]).read_bytes())]
        except Exception:
            order = []
        rank = {n: k for k, n in enumerate(order)}
        out: list[tuple[str, str, str]] = []
        for name in sorted(body, key=lambda n: rank.get(n, 10 ** 6)):
            for tail, why in dangling_leads(str(body.get(name) or "")):
                out.append((str(name), tail, why))
        return out

    def missing_diagrams(self) -> list[str]:
        """작성방법이 도식을 요구하는데 아직 도식이 없는 절 — 글이 든 절만, 문서 차례로. 「빠진 도식 찾아 그려」 요청에서
        다시 읽기를 14번 되풀이하며 한 개도 못 그렸다(12-22 v4 요청 30) — 다시 읽기 후보로 보인다."""
        from zzaimy.app import diagram as _dg
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return []
        need = {k: v for k, v in self.needs_map().items() if "도식" in v}
        if not need:
            return []
        have = self.diagram_sections()
        return [x["name"] for x in self._fields()
                if x.get("kind") == "절" and x["name"] in need and x["name"] not in have and str(x.get("text") or "").strip()]

    def _kept_guides(self, fid: int) -> dict[str, str]:
        """다 쓴 절에서 뗀 작성방법 안내(webhwp_write.drop_guides) — 고쳐 쓰기·맡기기가 계속 읽는다."""
        g = webhwp.meta(self.db, fid).get("guides")
        return g if isinstance(g, dict) else {}

    def _keep_guides(self, fid: int, got: dict[str, str]) -> None:
        if not got:
            return
        m = webhwp.meta(self.db, fid)
        g = m.get("guides") if isinstance(m.get("guides"), dict) else {}
        for k, v in got.items():
            g.setdefault(k, v)
        m["guides"] = g
        self.db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))

    def numbering(self, fid: int | None = None) -> list[int]:
        """이 작업본의 항목 부호 단계(webhwp_write._LEVELS 차례) — 처음 쓴 절이 정한다. 없으면 빈 목록."""
        fid = fid or self.fid()
        try:
            got = webhwp.meta(self.db, fid).get("numbering") if fid else None
        except Exception:
            got = None
        return [int(x) for x in got] if isinstance(got, list) else []

    def numbering_text(self) -> str:
        """「1) → 가) → (1)」 꼴 — 지시서에 건넨다. 정해지지 않았으면 빈 글."""
        from zzaimy.app import webhwp_write as ww
        pat = self.numbering()
        return " → ".join(ww._marker_text(lv, 1) for lv in pat) if pat else ""

    def _unify_subheads(self, fid: int, text: str) -> str:
        """소제목 번호 꼴(「2.1」「2.1.」「2-1.」)을 문서 하나에 하나로 — 처음 쓴 절의 꼴을 meta 에 두고 뒤 절을 맞춘다."""
        try:
            m = webhwp.meta(self.db, fid)
            form = m.get("subhead")
            if not form:
                form = subhead_form(text)
                if form:
                    m["subhead"] = form
                    self.db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))
            return unify_subheads(text, form) if form else text
        except Exception:
            return text

    def subhead_text(self) -> str:
        """지시서에 건넬 소제목 꼴 — 「2.1 」 처럼 예를 든 글. 정한 꼴이 없으면 빈 글."""
        try:
            form = webhwp.meta(self.db, self.fid() or 0).get("subhead") or ""
        except Exception:
            form = ""
        return form.replace("N", "2").replace("M", "1") if form else ""

    def _unify_numbering(self, fid: int, text: str, field: str = "") -> str:
        from zzaimy.app import webhwp_write as ww
        pat = self.numbering(fid)
        if pat and field:
            # 절 제목과 같은 부호 단계는 본문에 쓰지 않는다 — 「1. …」 절 본문은 꼴의 다음 단계(「1)」)부터(12-07 v4 요청 8)
            below = ww.below_heading(pat, field)
            if not below:
                return text
            pat = below
        text, got = ww.unify_markers(text, pat)
        if not pat and len(got) >= 1:
            try:                                            # 기록을 못 남겨도 쓰기는 한다(다음 절에서 다시 정한다)
                m = webhwp.meta(self.db, fid)
                m["numbering"] = got
                self.db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))
            except Exception:
                pass
        return text

    def form_tables_note(self, field: str, data: bytes) -> str:
        """이 절에 든 서식 표의 머리줄 — 「새 표를 만들지 말고 이 표를 채운다」 안내. 없으면 빈 글."""
        from zzaimy.app import webhwp_write as ww
        try:
            heads = ww.section_form_heads(data, field)
        except Exception:
            heads = []
        if not heads:
            return ""
        return ("[이 절의 서식 표(예시 표) — 내용 구성이 이 표와 맞으면 이 머리줄 그대로(같은 열 차례) 마크다운 표로 채우면 서식 표 자리에 들어가고, "
                "같은 모양의 표가 더 필요하면 hwp_table_clone 으로 복제해 고쳐 쓴다. 구성이 다르면 새 표로 쓴다(새 표도 서식 표의 머리·테두리 모양을 따른다)]\n"
                + "\n".join("| " + " | ".join(h) + " |" for h in heads[:3]))

    def section_ctx(self, field: str, data: bytes | None = None) -> str:
        """절의 앞뒤 양식 글(webhwp_write.section_context) — 안내 상자를 뗀 절이면 기록해 둔 안내를 쓸 자리 앞에 되붙인다."""
        from zzaimy.app import webhwp_write as ww
        fid = self.fid()
        if data is None:
            f = webhwp.get(self.db, fid or 0)
            if not f:
                return ""
            data = Path(f["path"]).read_bytes()
        ctx = ww.section_context(data, field)
        tables = self.form_tables_note(field, data)
        ctx = ctx + ("\n" + tables if tables else "")
        return _with_guide(ctx, self._kept_guides(fid).get(field, "")) if fid else ctx

    def repeat_lines(self, field: str, text: str, data: bytes | None = None) -> list[str]:
        """text 가운데 이 절 밖(다른 절·칸)에 이미 있는 것과 거의 같은 문장."""
        from zzaimy.app import webhwp_write as ww
        if data is None:
            f = webhwp.get(self.db, self.fid() or 0)
            if not f:
                return []
            data = Path(f["path"]).read_bytes()
        try:
            others = [v for k, v in ww.field_values(data).items() if ww.section_of(k) != field and str(v).strip()]
        except Exception:
            return []
        return repeated_lines(text, others)

    def sweep_guides(self) -> int:
        """다 쓴 절(사람이 쓴 절 포함)의 작성방법 안내 상자를 한 번에 뗀다 — 글만 든 절은 칸 길로 흘려 써 파일을 통째로 저장하지 않으니
        안내가 남는다. 요청이 끝날 때 한 번 부른다(한 번 저장 · 열린 화면은 새 판을 한 번 받는다). 뗀 상자 수."""
        from zzaimy.app import webhwp_write as ww
        fid = self.fid()
        f = webhwp.get(self.db, fid) if fid else None
        if not f or webhwp.read_only(self.db, fid):
            return 0
        try:
            raw = Path(f["path"]).read_bytes()
            vals = ww.field_values(raw)
            names = [k for k, v in vals.items() if str(v).strip()]
            if not any(k.startswith("절:") and not str(v).strip() for k, v in vals.items()):
                # 빈 절이 없으면(문서 완성) 남은 안내 상자도 모두 — 비워 둔 칸((경유)·연락처)이 있는 두문 안내가 끝까지 남던 것(11-10 대화 192)
                names = list(vals)
            data, got = ww.drop_guides(raw, names)
        except Exception:
            return 0
        if not got:
            return 0
        webhwp.save(self.db, self.base, fid, data, user="AURA")
        self._keep_guides(fid, got)
        return len(got)

    def budget_lines(self, fl: list[dict] | None = None) -> list[str]:
        """절 맡기기 판단 재료 — 남은 문맥 %, 빈 절 수와 절별 분량 안내, 남은 단계 수(판단은 에이전트가 한다)."""
        from zzaimy.app import doc_agent, llm_budget
        from zzaimy.app import webhwp_write as ww
        fl = fl if fl is not None else self._fields()
        f = webhwp.get(self.db, self.fid() or 0)
        data = Path(f["path"]).read_bytes() if f else b""
        empty = [x["name"] for x in fl if x["kind"] == "절" and not x["text"]]
        hr = llm_budget.headroom()
        st = doc_agent.step_info()
        sizes = []
        for n in empty[:12]:
            try:
                h = length_hint(ww.section_context(data, n)) if data else ""
            except Exception:
                h = ""
            sizes.append(f"{n[2:]}({h or '분량 안내 없음'})")
        out = [("문맥: 남은 약 " + (f"{int(hr[0] * 100)}%(한도 {hr[1]} 토큰)" if hr else "알 수 없음(첫 단계)")
                + (f" · 남은 단계 {max(0, st[1] - st[0])}/{st[1]}" if st else "")
                + f" · 빈 절 {len(empty)}개")]
        if sizes:
            out.append("빈 절과 분량 안내: " + "; ".join(sizes) + (" …" if len(empty) > 12 else ""))
        out.append("절 맡기기(delegate_section): 긴 절·근거가 많은 절·남은 문맥이 적을 때, 그리고 빈 절이 여럿일 때 같은 모델에 깨끗한 문맥으로 맡긴다. "
                   "짧은 절·칸 몇 개·서식 고치기는 직접 한다. 돌아온 보고(쓴 값·확인 필요)를 보고 모자라면 한 번 다시 맡긴다.")
        if self.delegate_cap > 1:
            low = hr is not None and hr[0] < 0.5
            # 속도도 판단 재료 — 직접 쓰기는 한 걸음에 한 절이 차례로 돈다(10-27 시나리오 절 쓰기 한 턴 6,700초, 서버는 늘 요청 하나만 처리)
            out.append(f"동시 맡기기: 서로 다른 빈 절을 sections 로 모두(한 번에 {_dg_queue()}개까지) 묶어 맡기면 {self.delegate_cap}개씩 동시에 이어 쓴다(한 걸음에 여러 절, 나눠 맡기지 않는다). "
                       "직접 쓰기(hwp_write)는 한 걸음에 한 절씩 차례로 쓰여 절마다 1~3분이 더해진다."
                       + (f" 지금 빈 절 {len(empty)}개" + (" · 남은 문맥이 절반 아래" if low else "")
                          + " — 요청이 여러 절이나 문서 전체를 채우는 일이면 묶어 맡기는 것이 몇 배 빠르고, 이번 요청의 단계·문맥 안에 다 쓸 수 있다."
                          if len(empty) >= 2 or low else ""))
        # 빈 절 수는 판단 재료일 뿐 할 일의 범위가 아니다 — 범위는 담당자 요청이 정한다(「절 하나」를 문서 전체 채우기로 넓히지 않게)
        out.append("범위: 담당자가 절 하나·특정 절만 부탁했으면 그 절만 쓰고 끝내며, 남은 빈 절은 답에 「이어 쓸까요」로만 알린다.")
        return out

    def step_budget(self) -> int:
        """이번 요청의 걸음 한도 — 기본 20, 작업본의 빈 절이 많으면 늘린다(절 하나에 쓰기 한 걸음 + 가끔 찾기), 최대 48."""
        try:
            empty = sum(1 for x in self._fields() if x["kind"] == "절" and not x["text"]) if self.fid() else 20
        except Exception:
            empty = 12
        return max(20, min(48, 12 + empty))

    def step_ceiling(self) -> int:
        """작업본을 계속 고쳐 가는 요청이 늘려 쓸 수 있는 걸음 한도의 끝 — 기본은 step_budget 의 두 배(ZZAIMY_AGENT_STEP_CEILING 로 바꿈).
        한도를 늘리는 것은 최근 걸음이 실제로 작업본을 바꿀 때뿐이다(doc_agent.run step_ceiling). 12-08 대화 947: 항목 열 가지를 한 번에
        청한 양식 점검이 20걸음에서 셋만 하고 끊겼다."""
        try:
            fixed = int(os.environ.get("ZZAIMY_AGENT_STEP_CEILING", "") or 0)
        except ValueError:
            fixed = 0
        return fixed if fixed > 0 else 2 * self.step_budget()

    def resolve(self, name: str, kinds: tuple[str, ...] = ("칸", "표", "절", "입력")) -> str | None:
        """에이전트가 쓴 필드 이름 → 작업본의 실제 이름. 접두사(칸:·절:·입력:·표n:)를 빠뜨렸거나 띄어쓰기가 달라도 하나로 맞으면 그것."""
        fl = [x["name"] for x in self._fields()]
        if name in fl:
            return name
        from zzaimy.app.webhwp_edit_ops import match_field
        return match_field(fl, name, lambda n: n.split(":")[0].rstrip("0123456789") in kinds)[0]

    # ── 도구 ──
    def project_form_docs(self) -> list[dict]:
        """프로젝트·대화에 올린 문서 가운데 양식으로 살려 쓸 수 있는 한글 문서 — 사업이 준 서식, 작년(지난) 계획서·결과보고서 등.
        고르는 것은 모델이다. 코드는 후보만 추린다(공고·기본계획·지침은 근거라 빼고, 갈래를 모르면 제목에 양식·보고서 같은 말이 있을 때만)."""
        out = []
        for d in self.project_docs() or []:
            if storage.original_ext(d) not in (".hwp", ".hwpx"):
                continue
            k = str(d.get("kind") or "")
            if k in _FORM_LIKE_KINDS or (not k and _FORM_LIKE_TITLE.search(storage.title_of(d.get("filename") or ""))):
                out.append(d)
        return out

    def wants_form_made(self) -> bool:
        """담당자가 양식을 만들어 진행하라고 했는가(이번 요청이나 이 대화의 담당자 글) — 「양식부터 잡아」「새로 설계」「알아서」「그냥 써」.
        「작년 양식이 있으면」「올린 양식으로」 처럼 있는 양식을 짚는 말은 만들라는 뜻이 아니다."""
        try:
            said = [str(c.get("content") or "") for c in self.db.list_chats(self.sid) if c.get("role") == "user"]
        except Exception:
            said = []
        for t in [self.request or ""] + said[-6:]:
            t = re.sub(r"\s+", " ", t)
            if not t.strip():
                continue
            if re.search(r"알아서|그냥\s*(써|만들|진행|작성)|(새로|직접)\s*(설계|만들|짜)|만들어\s*(서\s*)?진행|양식\s*(없이|없어|없다|없음)|공통\s*양식", t):
                return True
            if _FORM_MAKE_ASK.search(t) and not _FORM_HAVE_ASK.search(t):
                return True
        return False

    def form_source_gate(self) -> str | None:
        """맞춤 양식(프로젝트·대화에 올린 양식·지난 문서)이 없는데 공통 양식이나 새 설계로 바로 가려 할 때 — 대화마다 한 번 담당자에게 먼저 묻게 한다.
        프로젝트가 없는 대화, 이 대화의 첫 문서가 아닌 것, 담당자가 이미 만들어 진행하라고 한 대화, 이미 물은 대화는 그대로 지난다."""
        if not (self.project and self.project.get("id")) or not (self.request or "").strip():
            return None                                     # 프로젝트 밖 대화·요청 글 없는 도구 호출(화면 단추 등)은 묻지 않는다
        if files_of(self.db, self.sid):
            return None                                     # 이 대화에서 이미 문서를 쓰고 있다 — 기안문처럼 이어 만드는 문서는 공문 서식으로 바로(첫 문서만 묻는다)
        if self.project_form_docs() or self.wants_form_made():
            return None
        key = f"form_source_asked:{self.sid}"
        if (self.db.get_setting(key, "") or "").strip():
            return None
        self.db.set_setting(key, str(int(time.time())))
        return ("아직 만들지 않았다 — 이 프로젝트·대화에 올린 양식이나 작년 문서가 없다. 공통 양식이나 새 설계로 가기 전에 한 번 묻는다: "
                f"ask_user {{message: \"{_FORM_ASK_LINE}\", items: [{{name: \"양식\", kind: \"결정\", why: \"작년 보고서나 사업이 준 양식이 있으면 그 짜임대로 쓴다\", "
                "how: \"「올리기」 또는 「만들어 진행」\"}}]}}. 그동안 쓸 수 있는 칸·근거 찾기는 하지 않고 묻기로 이번 답을 마친다. "
                "담당자가 만들어 진행하라고 하면(채팅 답도 같다) hwp_form_create 로 설계하고, 파일을 올리면 hwp_forms 로 그 문서를 골라 hwp_start 한다.")

    def _remember_forms(self, fid: int) -> None:
        """공통 양식·새 설계로 시작한 작업본에 그때 있던 맞춤 양식 후보를 적어 둔다 — 뒤에 올라온 양식을 알아보는 기준(state_lines)."""
        try:
            m = webhwp.meta(self.db, fid)
            m["form_known"] = sorted(int(d["id"]) for d in self.project_form_docs())
            self.db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))
        except Exception:
            pass

    def late_form_line(self, fid: int) -> str | None:
        """공통 양식·새 설계로 쓰던 작업본인데 그 뒤 프로젝트·대화에 양식 파일이 올라왔으면 옮겨 담을지 묻게 하는 안내 — 한 문서에 한 번."""
        m = webhwp.meta(self.db, fid)
        known = m.get("form_known")
        if not isinstance(known, list):
            return None
        new = [d for d in self.project_form_docs() if int(d["id"]) not in set(known)]
        if not new:
            return None
        key = f"form_offer:{fid}"
        ids = ",".join(str(int(d["id"])) for d in new)
        seen = (self.db.get_setting(key, "") or "").split("|", 1)
        if seen[0] == ids and len(seen) > 1 and seen[1] != (self.request or "")[:200]:
            return None                                     # 지난 요청에서 이미 물었다
        self.db.set_setting(key, ids + "|" + (self.request or "")[:200])
        names = ", ".join(f"doc:{d['id']} 「{storage.title_of(d.get('filename') or '')[:40]}」" for d in new[:3])
        return (f"이 작업본을 시작한 뒤 양식으로 쓸 만한 문서가 올라왔다: {names} — 담당자에게 그 양식으로 바꿔 지금까지 쓴 내용을 옮겨 담을지 "
                "ask_user 로 한 번 묻는다(선택지 「옮기기」·「지금 문서로 계속」). 옮기라 하면 hwp_start {form: \"doc:N\", new: true, carry: true} — "
                "같은 이름의 절·칸으로 글을 옮기고, 이름이 안 맞는 절은 hwp_fields 로 보고 나눠 쓴다.")

    def _carry(self, src_fid: int, data: bytes) -> tuple[bytes, list[str]]:
        """앞 작업본에서 쓴 글을 새 양식으로 옮겨 담기 — 이름(번호·띄어쓰기·갈래 머리 뺀)이 같은 칸·절끼리만. 이름이 안 맞는 것은 남긴다."""
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, src_fid)
        try:
            old = ww.field_values(Path(f["path"]).read_bytes()) if f else {}
        except Exception:
            old = {}

        def key(n: str) -> str:
            n = re.sub(r"^(절|칸|표|입력)\s*:\s*", "", str(n))
            n = re.sub(r"^\s*([0-9]+|[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]+|[IVX]+|[가-하])\s*[.)．]\s*", "", n)
            return re.sub(r"[\s·ㆍ.,:()\[\]「」]", "", n)
        old_by = {}
        for n, v in old.items():
            if str(v or "").strip() and not n.startswith("입력:"):
                old_by.setdefault(key(n), (n, v))
        moved = []
        for x in ww.fields(data):
            hit = old_by.get(key(x["name"]))
            if not hit or x["kind"] == "입력" or not key(x["name"]):
                continue
            try:
                if x["kind"] == "절":
                    data, _ = ww.write_section(data, x["name"], ww.parse_body(str(hit[1])))
                else:
                    data, done = ww.set_fields(data, {x["name"]: str(hit[1])})
                    if not done:
                        continue
                moved.append(x["name"])
            except Exception:
                continue
        return data, moved

    def forms(self, a: dict) -> str:
        from zzaimy.app import webhwp_form_create
        q = str(a.get("query") or "").strip()
        webhwp_form_create.mark_seen(self.db, self.sid)
        try:                                                # 공통 양식이 아직 없으면 먼저 만든다(정의가 같으면 그대로 — 빠르다)
            from zzaimy.app import webhwp_templates
            webhwp_templates.ensure_all(self.db, self.base)
        except Exception:
            pass
        out = []
        mine = {int(d["id"]) for d in self.project_form_docs()}
        for d in self.project_docs() or []:
            if storage.original_ext(d) in (".hwp", ".hwpx"):
                big = ""
                try:                                        # 변환 한도를 넘는 큰 원본 — 고르면 구조 사본으로 연다는 것을 미리(에이전트가 다른 길로 새지 않게)
                    from zzaimy.app import webhwp_convert
                    p_ = str(d.get("stored_path") or "")
                    if p_ and "://" not in p_ and Path(p_).exists() and Path(p_).stat().st_size > webhwp_convert.upload_max():
                        big = " · 큰 원본(고르면 목차·표 머리를 옮긴 구조 사본으로 연다)"
                except Exception:
                    pass
                kind_ = {"form": " · 양식", "report": " · 보고서", "plan": " · 계획서"}.get(str(d.get("kind") or ""), "")
                up_ = storage.title_of(str(d.get("uploaded_as") or ""))
                if up_ and re.sub(r"\W", "", up_) != re.sub(r"\W", "", storage.title_of(d.get("filename") or "")):
                    kind_ += f" · 올린 파일 「{up_[:60]}」"      # 같은 내용이라 기존 문서로 이은 것 — 담당자가 부르는 이름은 올린 파일 이름
                out.append(f"doc:{d['id']} 「{storage.title_of(d.get('filename') or '')[:50]}」(이 프로젝트 문서{kind_}{big}"
                           + ("" if int(d["id"]) in mine else " · 근거 문서라 양식으로는 맞지 않을 수 있음") + ")")
        n_proj = len(out)
        words = [w for w in re.findall(r"[가-힣A-Za-z0-9]{2,}", q)]
        scored = []
        for r in self.db.list_files(kind="webhwp", limit=8000):
            if not webhwp.locked(self.db, r["id"]) or not Path(r["path"]).exists():
                continue
            if (self.db.get_setting(f"webhwp_broken:{int(r['id'])}", "") or "").strip():   # 웹 기안기가 그리지 못한 양식(편집기가 알려 줌) — 불러와도 빈 쪽이다
                continue
            name = Path(r["name"]).stem
            group = webhwp.folder_of(self.base, r["path"])
            hit = sum(1 for w in words if w in name or w in group)
            if words and not hit:
                continue
            pri = 0 if group.startswith("공통 양식") else 1
            year = max((int(y) for y in re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", name)), default=0)   # 같은 맞음이면 최근 연도 양식이 앞에(목록 상한에 잘리지 않게)
            scored.append((-hit, pri, -year, name, f"tpl:{r['id']} 「{name}」({group})"))
        scored.sort()
        from zzaimy.app import webhwp_write as ww
        for x in scored[:15]:                              # 칸 수를 함께 — 「수십 쪽 양식」 처럼 분량으로 고를 때 쓴다(큰 파일은 건너뜀)
            n = ""
            try:
                t_ = webhwp.get(self.db, int(x[-1][4:x[-1].index(" ")]))
                p_ = Path(t_["path"])
                if p_.stat().st_size < 3_000_000:
                    raw_ = p_.read_bytes()
                    n = f" · 칸 {len(ww.fields(raw_))}개"
                    if past_doc_form(self.db, t_):
                        from zzaimy.app import form_blank
                        if form_blank.looks_filled(raw_):
                            n += " · 값이 채워진 지난 문서(고르면 옛 값을 비운 사본으로 시작)"
            except Exception:
                pass
            out.append(x[-1] + n)
        if not out:
            return "맞는 양식이 없다 — 검색어를 바꿔 한 번 더 찾거나, 목적에 맞는 양식을 hwp_form_create 로 설계해 만든다."
        head = "양식 후보(form 에 앞의 id 를 쓴다):"
        named = designated_docs(self.request or "", self.project_form_docs() or [])
        if len(named) == 1:
            head = (f"담당자가 짚은 문서: doc:{named[0]['id']} 「{storage.title_of(named[0].get('filename') or '')[:50]}」 — 이것으로 hwp_start 한다(다른 후보로 바꾸지 않는다).\n"
                    + head)
        parts = []
        if n_proj:
            parts.append("【이 프로젝트·대화에 올린 문서 — 사업이 준 양식이나 작년 문서가 있으면 이것을 살려 쓴다(값이 든 것은 옛 값을 비운 사본, 큰 원본은 구조 사본)】\n"
                         + "\n".join(out[:n_proj]))
        if len(out) > n_proj:
            parts.append("【공통 양식·지난 사업 문서 — 맞춤 양식이 없을 때 출발점. 이름이 비슷하다고 고르지 말고, 목적에 맞지 않으면 hwp_form_create 로 새로 설계한다. 담당자가 양식을 주지 않았으면 목적에 맞는 것으로 바로 시작하고 끝맺음에 어떤 양식으로 썼는지 알린다 — 양식을 고르라고 되묻지 않는다(바꾸고 싶으면 담당자가 말한다)】\n"
                         + "\n".join(out[n_proj:]))
        tail = ""
        if not mine and self.project and self.project.get("id") and not self.wants_form_made():
            tail = (f"\n맞춤 양식 없음 — 이 프로젝트·대화에 올린 양식·작년 문서가 없다. 담당자가 양식을 만들라고 하지 않았으면 고르기 전에 ask_user 로 한 번 묻는다: "
                    f"「{_FORM_ASK_LINE}」, 선택지 「올리기」·「만들어 진행」(items 는 양식 하나, kind 결정).")
        return head + "\n" + "\n".join(parts) + tail

    def form_create(self, a: dict) -> str:
        """맞는 양식이 없을 때 양식 설계·만들기(app/webhwp_form_create) — 설계는 같은 모델, 관문·빌드·기록은 코드."""
        from zzaimy.app import webhwp_form_create
        if (self.db.get_setting(webhwp_form_create.SEEN_KEY.format(sid=self.sid), "") or "") and (g := self.form_source_gate()):
            return g
        before = self.fid()
        out = webhwp_form_create.FormCreator(self.client, self.db, self.sid, self, self.request, search=self.form_search,
                                             visible=self.doc_visible).run(a)
        now = self.fid()
        if now and now != before:
            self._remember_forms(now)
        return out

    def edit_request_gate(self) -> str | None:
        """글이 든 작업본이 있는데 고치기 요청에 새 작업본을 만들려 하면 막는다(에이전트의 new 인자로도 넘지 않는다)."""
        req = re.sub(r"\s+", " ", _nfc(self.request or ""))
        cur = self.fid()
        if not req.strip():
            return None
        if (cur and not self._empty_doc(cur) and not _NEW_DOC_ASK.search(req) and not _REF_ASK.search(req) and not _FRESH_ASK.search(req)
                and not re.search(r"양식|서식|새\s*(작업본|문서|보고서|파일)|다시\s*(만들|작성|써)|처음부터", req)
                and re.search(r"넣어|넣고|고쳐|바꿔|정리|늘려|줄여|추가|채워|지워|맞춰|붙여|달아|수정|다듬", req)
                and not re.search(r"(보고서|계획서|회의록|공문|신청서|기안|안내문|문서)\S{0,3}\s*(도\s*)?(써|작성|만들)", req)):
            # 글이 든 작업본이 있고 담당자가 새 문서·양식을 말하지 않았다 — 고치기 요청이다. 12-04 G 44차: 「날짜별 활동을 표로 정리해서 넣어 줘」 에
            # 작업본을 내용 제목으로 찾다 못 찾자 양식에서 새 작업본을 만들어(new: true) 1단계 본문이 버려졌다. 에이전트의 new 인자로도 넘지 않는다
            name_ = Path((webhwp.get(self.db, cur) or {}).get("name") or "").stem
            return (f"새 작업본을 만들지 않았다 — 이 대화에는 이미 쓰고 있는 작업본 「{name_}」(#{cur})이 있고, 담당자는 새 문서를 말하지 않았다. "
                    "이번 요청은 그 문서를 고치는 것이다 — hwp_tables·hwp_table_view 로 지금 문서를 보고 그 자리에서 고친다"
                    "(절 필드가 없는 양식이면 표 칸을 hwp_table_edit·hwp_table_insert 로).")
        return None

    def request_gate(self, form: str, wants_new: bool) -> str | None:
        """담당자 요구대로 시작하는지 — (c) 지금 작업본에 이어 쓰라 했으면 새 작업본을 만들지 않고, (b) 양식 없이 새로 설계하라 했으면 기존 양식으로
        시작하지 않고, (a) 올린 문서를 짚었으면 그 문서로만, (d) 짚은 문서를 못 찾으면 비슷한 후보를 보여 한 번 묻게 한다. 판단은 에이전트, 여기는 관문."""
        req = re.sub(r"\s+", " ", _nfc(self.request or ""))
        if not req.strip():
            return None
        cur = self.fid()
        if _CONTINUE_ASK.search(req) and cur and not wants_new and not self._empty_doc(cur):
            return (f"담당자가 지금 작업본에 이어 쓰라고 했다 — 새 작업본을 만들지 않는다. 지금 문서 「{Path(webhwp.get(self.db, cur)['name']).stem}」 의 "
                    "빈 절을 hwp_fields 로 보고 delegate_section·hwp_write 로 쓴다.")
        cands = self.project_form_docs() or []              # 양식으로 살려 쓸 문서만 — 「공고문 참고해서」 처럼 근거 문서를 짚은 말로 공고문을 양식으로 열지 않게
        named = designated_docs(req, cands)
        if _FRESH_ASK.search(req) and not named:
            return "담당자가 기존 양식 없이 새로 설계하라고 했다 — hwp_start 로 양식을 고르지 않고 hwp_form_create 로 설계한다."
        if len(named) == 1:
            want = f"doc:{named[0]['id']}"
            if form != want:
                return (f"담당자가 「{storage.title_of(named[0].get('filename') or '')}」({want}) 를 짚었다 — 그 문서로 hwp_start {{form: \"{want}\"}} 한다. "
                        "공통 양식·작년 문서 같은 다른 후보로 바꾸지 않는다.")
            return None
        if len(named) > 1 and form not in {f"doc:{d['id']}" for d in named}:
            return ("담당자 글에 맞는 문서가 여럿이다 — " + ", ".join(f"doc:{d['id']} 「{storage.title_of(d.get('filename') or '')[:40]}」" for d in named)
                    + ". 어느 것인지 ask_user 로 한 번 묻는다(대충 하나를 고르지 않는다).")
        m = _REF_ASK.search(req)
        if m and not named and form.startswith("doc:") and form[4:].isdigit():
            # 올린 문서 가운데 하나를 골랐고 그 제목이 짚은 말(「작년 결과보고서(2025)」)과 낱말이 겹치면 그대로 연다 —
            # 제목 낱말이 둘 이상 겹쳐야만 지정으로 보던 탓에 하나뿐인 작년 결과보고서를 두 번 거절했고, 에이전트가 새 양식을 설계해 작년 서식이 사라졌다(11-22 한 번에 시험)
            pick = next((d for d in cands if int(d["id"]) == int(form[4:])), None)
            if pick is not None:
                ref_words = {_doc_key(w) for w in re.findall(r"[가-힣A-Za-z]{2,}|\d{4}", m.group(2))}
                tw = {_doc_key(w) for w in re.findall(r"[가-힣A-Za-z]{2,}|\d{4}", _nfc(storage.title_of(pick.get("filename") or "")))}
                if any(r and any(r in t or t in r for t in tw if len(t) >= 2) for r in ref_words if r not in ("작년", "지난", "올해")):
                    return None
                # 올린 양식 후보가 이것 하나뿐이고 파일 이름이 내용을 말해 주지 않으면(「blank」「form1」 처럼 한글 낱말이 없음) 짚은 말과
                # 어긋날 근거도 없다 — 에이전트가 고른 대로 연다. 이름만 보고 막던 탓에 올린 공식 서식을 두고 새 양식을 설계했다(11-26 시연 ②)
                if len(cands) == 1 and not re.search(r"[가-힣]{2,}", _nfc(storage.title_of(pick.get("filename") or ""))):
                    return None
        if m and not named and m.group(2).strip() not in _REF_GENERIC and form.startswith(("tpl:", "doc:")):
            key = f"form_ref_asked:{self.sid}"
            if not (self.db.get_setting(key, "") or "").strip():
                self.db.set_setting(key, str(int(time.time())))
                near = ", ".join(f"doc:{d['id']} 「{storage.title_of(d.get('filename') or '')[:40]}」" for d in (self.project_form_docs() or cands)[:6])
                return (f"담당자가 짚은 「{m.group(2).strip()} {m.group(3)}」 을(를) 이 프로젝트·대화 문서에서 찾지 못했다 — 다른 양식으로 대충 시작하지 않는다. "
                        + (f"비슷한 후보: {near}. " if near else "올린 한글 문서가 없다. ")
                        + "어느 문서인지(또는 올려 달라고) ask_user 로 한 번 묻는다.")
        return None

    def _form_doc_id(self, form: str) -> str:
        """hwp_start 의 form 을 이 대화가 짚을 수 있는 문서 id(doc:N)로 맞춘다 — 못 맞추면 그대로.
        12-04 시나리오 C 39차: 같은 양식을 다시 올린 첨부(#54161)는 반입이 「같은 내용의 문서가 이미 있다」 로 기존 문서(#53698)에 이어지고
        대화 문서 목록에는 기존 문서만 오른다 — 첨부 id 로 열자 「볼 수 있는 문서가 아니다」, 제목(「보고서양식 시험」)으로 열자 「id 를 쓴다」 로
        막혀 양식을 열지 못한 채 끝났다. 다시 올린 문서는 이어진 기존 문서로, 제목은 대화 문서 가운데 하나로 맞으면 그 문서로."""
        try:
            docs = self.project_docs() or []
        except Exception:
            return form
        ids = {int(x["id"]) for x in docs}
        m = re.fullmatch(r"doc:(\d+)", form)
        if m:
            n = int(m.group(1))
            seen = set()
            while n not in ids and n not in seen:
                seen.add(n)
                d0 = self.db.get_document(n) or {}
                nxt = d0.get("version_of") or (re.search(r"#(\d+)", str(d0.get("error") or "")) or [None, None])[1]
                if not nxt or not str(nxt).isdigit():
                    return form
                n = int(nxt)
            return f"doc:{n}" if n in ids else form
        if form.startswith("tpl:") or not form:
            return form
        key = lambda t: re.sub(r"[\s_\-·()\[\]「」『』]+", "", re.sub(r"\.(hwpx?|docx?|pdf|pptx?|xlsx?)$", "", t or "", flags=re.I))
        want = key(form)
        hits = [x for x in docs if want and key(storage.title_of(x.get("filename") or "")) == want]
        return f"doc:{hits[0]['id']}" if len(hits) == 1 else form

    def start(self, a: dict) -> str:
        from zzaimy.app import webhwp_convert
        form = self._form_doc_id(str(a.get("form") or "").strip())
        _wants_new = bool(a.get("new")) or bool(a.get("carry")) or bool(_NEW_DOC_ASK.search(re.sub(r"\s+", " ", self.request or "")))
        g = self.request_gate(form, _wants_new)
        if g:
            return g
        title = re.sub(r"[\\/:*?\"<>|]", " ", str(a.get("title") or "").strip())[:60]
        folder = f"작업/{storage.safe_name(self.project['name'])[:40]}" if self.project else "작업"
        skel_note = ""
        if form.startswith("tpl:") and form[4:].isdigit():
            t = webhwp.get(self.db, int(form[4:]))
            if not t or not webhwp.locked(self.db, t["id"]):
                return "그런 양식이 없다 — hwp_forms 결과의 id 를 쓴다."
            g = self.form_source_gate()
            if g:
                return g
            rep: dict = {}
            data, fields = webhwp_convert.work_form(Path(t["path"]).read_bytes(), ".hwpx", blank=past_doc_form(self.db, t), report=rep)
            name = title or Path(t["name"]).stem.replace(" 공통 양식", "")
            src = f"양식복사:{t['id']}"
        elif form.startswith("doc:") and form[4:].isdigit():
            d = next((x for x in self.project_docs() or [] if int(x["id"]) == int(form[4:])), None)
            if not d:
                return "이 대화에서 볼 수 있는 문서가 아니다 — hwp_forms 결과의 id 를 쓴다."
            from zzaimy.app.webhwp_routes import _original_bytes

            class _St:
                db = self.db
            rep = {}
            name = title or (storage.title_of(d.get("filename") or "") + " 작업본")
            try:
                from zzaimy.app import institution as _inst
                try:
                    known = _inst.facts(self.db)                 # 견본 기관 이름·서명 자리(○○대학교·○ ○ ○ (인))는 아는 값으로
                except Exception:
                    known = {}
                data, fields = webhwp_convert.work_form(_original_bytes(_St, d), storage.original_ext(d), blank=True, report=rep, clean=True,
                                                        facts=known)
            except webhwp_convert.TooBig as e:
                # 그림이 많은 큰 원본(지난 결과보고서 등)은 변환 서버가 받지 않는다 — 반입 때 읽어 둔 조각에서 목차·표 머리를 옮긴
                # 구조 사본으로 연다(사용자가 준 양식의 짜임을 따르는 것이 핵심, 11-10 시나리오 A). 그림·서식은 빠진다
                from zzaimy.app import form_skeleton, institution
                try:
                    facts = institution.facts(self.db)
                except Exception:
                    facts = {}
                try:
                    data, fields, info = form_skeleton.skeleton_hwpx(self.db, d, name, facts)
                except ValueError as e2:
                    return (f"「{storage.title_of(d.get('filename') or '')}」 은 {e} — 구조 사본도 만들지 못했다({str(e2)[:100]}). "
                            "담당자에게 원본이 너무 크다고 알리고, 그림을 뺀 한글 파일이나 hwpx 로 다시 올려 달라고 하거나 "
                            "hwp_form_create 로 그 문서의 목차를 참고해 설계한다.")
                src = f"doc:{d['id']}:구조사본"
                skel_note = (f" 원본이 커서({e}) 반입 때 읽은 글에서 목차·표 머리를 옮긴 구조 사본으로 열었다(절 {info['sections']}개 · 표 {info['tables']}개"
                        + (f", 상한을 넘은 뒤쪽 절 {info['dropped_sections']}개 생략" if info.get("dropped_sections") else "")
                        + (f", 한 절에 둘째 이상인 표 {info['extra_tables']}개는 절 글로 쓴다" if info.get("extra_tables") else "")
                        + "). 그림·서식은 빠졌고 옛 값은 옮기지 않았다 — 담당자에게도 이 점을 한 줄로 알린다.")
            else:
                src = f"doc:{d['id']}"
        else:
            return "form 은 hwp_forms 결과의 id(tpl:… 또는 doc:…)다."
        blank_note = (f" 고른 양식은 값이 채워진 지난 문서라 표 칸의 옛 값 {rep['blanked']}칸을 비운 사본으로 시작했다 — 옛 수치는 이 해의 값이 아니다. "
                      "필요하면 search 로 그 문서를 근거로 찾아 출처와 함께 쓰고, 연도·차년도 글자를 바꾸기로 옛 값을 새 해 값처럼 만들지 않는다."
                      if rep.get("blanked") else "")
        if src.startswith("doc:") or rep.get("blanked"):
            # 올린 문서·지난 완성본에서 시작한 작업본 — 남은 글을 번호와 함께 보여, 남길 짜임과 비울 내용을 27B 가 판단해 hwp_clear 로 비운다.
            # 코드 규칙(form_blank)은 숫자 칸·긴 서술만 비워 「사업명 | 2025 …」·표지 제목 같은 글 값이 남았다(11-22 결과보고서 시험).
            # 요청 낱말(「틀」「뼈대」 등)로 나누지 않는다 — 요청이 무엇이든 이 문서를 출발점으로 쓰면 같은 판단을 한다(11-23 사용자)
            from zzaimy.app import webhwp_edit_ops as _eo_l
            lt_ = _eo_l.leftovers_text(data)
            if lt_:
                skel_note += ("\n작업본에 남은 글(원래 문서에서 온 것):\n" + lt_ + "\n"
                              "담당자 요청에 비추어 새 문서에 그대로 둘 짜임(목차·절 제목·소제목·표 머리·항목 이름)과 원래 문서의 내용(그 해의 수치·값·이름·날짜·서술 — "
                              "새 문서의 값이 아니다)을 가려, 내용은 채우기 전에 hwp_clear {ids: [...]} 로 한 번에 비운다(새 값으로 바로 바꿀 글은 hwp_replace). "
                              "다 비운 뒤 새 문서의 값은 근거 자료에서 채운다.")
        cur = self.fid()
        # 담당자가 「기존 작업본 말고」「새로 만들어」처럼 새 문서를 분명히 청했으면 같은 이름이 있어도 새로 만든다(11-10 대화 172)
        wants_new = bool(a.get("new")) or bool(a.get("carry")) or bool(_NEW_DOC_ASK.search(re.sub(r"\s+", " ", self.request or "")))
        if not wants_new:
            # 같은 이름의 작업본이 이미 있으면 새로 만들지 않는다 — 그 문서를 고치는 요청이 「(2)」 사본으로 새던 것(11-09)
            dup = next((d for d in self.work_docs() if _title_key(d["name"]) == _title_key(name)
                        and not (d["id"] == cur and self._empty_doc(cur))), None)
            if dup:
                state_ = ""
                try:                                        # 그 문서가 이미 채워진 문서인지 — 「짜임만 남긴 새 작업본」 요청이 채운 문서를 비우던 것(11-23 시연)
                    from zzaimy.app import webhwp_edit_ops as _eo_d
                    n_new = _eo_d.new_text_count(Path(webhwp.get(self.db, dup["id"])["path"]).read_bytes(),
                                                 (webhwp.meta(self.db, dup["id"]) or {}).get("start_texts"))
                    if n_new:
                        state_ = f" 그 작업본에는 만든 뒤 새로 쓴 글이 {n_new}곳 있다(누군가 이미 채운 문서다 — 비우면 그 내용이 사라진다)."
                except Exception:
                    state_ = ""
                return (f"「{dup['name']}」 작업본이 이미 있다(#{dup['id']}).{state_} 그 문서를 고치는 요청이면 hwp_switch {{doc: \"{dup['name']}\"}} 로 바꾼 뒤 "
                        "hwp_fields·hwp_revise 로 고친다. 담당자가 새 문서(다른 판·짜임만 남긴 사본 등)를 바라면 hwp_start 에 new: true 를 준다(제목이 같아도 된다).")
        g_edit = self.edit_request_gate()
        if g_edit:
            return g_edit
        carry_note = ""
        if a.get("carry") and cur:
            data, moved = self._carry(cur, data)
            from zzaimy.app import webhwp_write as ww
            fields = ww.fields(data)
            carry_note = (f" 앞 작업본 「{Path(webhwp.get(self.db, cur)['name']).stem}」 에서 이름이 같은 {len(moved)}개 필드의 글을 옮겼다"
                          + (f"({', '.join(moved[:8])})" if moved else "") + " — 이름이 맞지 않아 옮기지 못한 글은 hwp_fields 로 빈 절을 보고 앞 문서 글을 나눠 쓴다.")
        clean_note = (f" 첨부 서식을 제출본 꼴로 정리했다 — 서식 설명 쪽·작성방법 상자·견본 값 등 {len(rep.get('removed') or [])}덩어리를 뺐고"
                      f"{'(견본 값 ' + str(rep['samples']) + '칸 비움)' if rep.get('samples') else ''}, 뺀 안내는 절마다 기록해 두어 쓸 때 읽힌다(hwp_fields·맡기기)."
                      + (f" 서식 전체 안내(분량·단위·작성 원칙 — 문서에는 넣지 않는다): {(rep.get('guides') or {}).get('서식 안내', '')[:600]}"
                         if (rep.get("guides") or {}).get("서식 안내") else "")
                      if rep.get("removed") else "")
        from zzaimy.app import webhwp_edit_ops as _eo_st
        if cur and self._empty_doc(cur) and not a.get("carry"):         # 옮겨 담기는 앞 작업본을 남기고 새 작업본으로(덮지 않는다)
            out = self._load_into(cur, data, fields, name, src) + blank_note + skel_note + clean_note
            try:
                m0 = webhwp.meta(self.db, cur)
                m0["start_texts"] = _eo_st.unit_texts(data)[:1500]
                m0["start_cells"] = _eo_st.number_cells(data)       # 빈 작업본에 불러 담아도 새 작업본과 같이 — 남은 작년 값·지난해 표 합 견주기
                m0["start_pics"] = _eo_st.pic_hashes(data)
                if rep.get("past_cells"):
                    m0["past_cells"] = rep["past_cells"]
                if rep.get("past_lines"):
                    m0["past_lines"] = rep["past_lines"]
                self.db.set_setting(f"webhwp_meta:{cur}", json.dumps(m0, ensure_ascii=False))
            except Exception:
                pass
            self._keep_guides(cur, rep.get("guides") or {})
            if src.startswith("양식복사:"):
                self._remember_forms(cur)
            return out
        if rep.get("blanked") and ":지난문서" not in src:
            src += ":지난문서"                               # 값을 비운 지난 문서(작년 보고서) — 「올해 자료에 없음」 절 처리는 이런 작업본에서만(delegate.from_past)
        fid = webhwp.add(self.db, self.base, self.dept, f"{name}.hwpx", data, owner=self.owner, source=src, folder=folder,
                         project=int(self.project["id"]) if self.project and self.project.get("id") else None)
        m = webhwp.meta(self.db, fid)
        m["session"] = self.sid
        m["start_texts"] = _eo_st.unit_texts(data)[:1500]       # 만들 때 글 — 뒤에 새로 쓴 글과 원래 문서 글을 가린다(leftovers_text)
        m["start_cells"] = _eo_st.number_cells(data)            # 만들 때 수 칸(자리 → 글) — 끝 다시 읽기에서 그대로 남은 작년 값을 자리로 찾는다
        m["start_pics"] = _eo_st.pic_hashes(data)               # 만들 때 그림(서식·원본의 표지 그림) — 차례만으로 빼지 않게(12-27)
        if rep.get("past_cells"):
            m["past_cells"] = rep["past_cells"]                 # 옛 값을 비우기 전 지난 문서의 수 칸 — 표끼리 합이 지난해에 같았는지(doc_review.total_mismatches)
        if rep.get("past_lines"):
            m["past_lines"] = rep["past_lines"]                 # 지난 문서의 표 밖 수 든 줄(doc_review.missing_past_lines)
        self.db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))
        self._keep_guides(fid, rep.get("guides") or {})
        attach(self.db, self.sid, fid)
        if src.startswith("양식복사:"):
            self._remember_forms(fid)
        self._wd_cache = None
        self.writes += 1
        kinds = {}
        for x in fields:
            kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
        return (f"작업본 「{name}」 을 {self.dept}/{folder} 에 만들고 이 대화에 이었다(필드 {len(fields)}개: "
                + ", ".join(f"{k} {v}" for k, v in kinds.items()) + "). hwp_fields 로 빈 필드를 보고 채운다." + self._lead_note(data) + blank_note + skel_note + carry_note
                + clean_note)

    EMPTY_CHARS = 200          # 이어진 문서의 칸 글 합이 이만큼 안 되면 「빈 문서」 — 양식을 새 작업본이 아니라 그 문서에 불러온다

    def _empty_doc(self, fid: int) -> bool:
        """이어진 한글 문서가 비어 있는가(제목·빈 칸뿐) — 함께 연 빈 문서에 양식을 불러오는 장면(공동 편집 시연 등)."""
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, fid)
        if not f or webhwp.read_only(self.db, fid):
            return False
        try:
            vals = ww.field_values(Path(f["path"]).read_bytes())
        except Exception:
            return False
        return sum(len(str(v or "").strip()) for v in vals.values()) < self.EMPTY_CHARS

    def _load_into(self, fid: int, data: bytes, fields: list[dict], name: str, src: str) -> str:
        """빈 문서에 양식을 불러온다 — 파일을 양식으로 바꾸고 옛 칸의 공동 편집 기록을 지운다. 저장 알림(doc-saved, 고친 사람 AURA)으로
        이 문서를 연 화면이 모두 새 판을 다시 불러온다 — 함께 보던 사람 모두에게 양식이 한꺼번에 뜬다."""
        from zzaimy.app import webhwp_coedit
        from zzaimy.app import webhwp_write as ww
        f = webhwp.get(self.db, fid)
        try:
            old = [x["name"] for x in ww.fields(Path(f["path"]).read_bytes())]
            webhwp_coedit.forget(self.db, fid, old)
        except Exception:
            pass
        webhwp.save(self.db, self.base, fid, data, user=webhwp_coedit.AGENT)
        m = webhwp.meta(self.db, fid)
        m["form_loaded"] = src
        self.db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))
        self.writes += 1
        kinds = {}
        for x in fields:
            kinds[x["kind"]] = kinds.get(x["kind"], 0) + 1
        return (f"이어진 빈 문서에 양식 「{name}」 을 불러왔다(필드 {len(fields)}개: " + ", ".join(f"{k} {v}" for k, v in kinds.items())
                + "). 이 문서를 연 화면에 바로 뜬다. hwp_fields 로 빈 필드를 보고 채운다." + self._lead_note(data))

    def _lead_note(self, data: bytes) -> str:
        """양식 앞부분 글 — 표지·머리에 양식의 옛 사업명·연도·날짜가 그대로 있는지 에이전트가 보고 고치게(고칠지는 에이전트가 정한다)."""
        lines = lead_lines(data)
        if not lines:
            return ""
        # 아는 값을 함께 건넨다 — 무엇으로 바꿀지 몰라 「○○○○ 사업」「○○대학교 · 20○○. ○.」 을 그대로 둔 일(11-08 시연). 바꿀지는 에이전트가 정한다
        from datetime import date
        from zzaimy.app import institution
        known = []
        if self.project and self.project.get("name"):
            known.append(f"사업 이름 「{self.project['name']}」")
        try:
            uni = institution.facts(self.db).get("대학명") or ""
        except Exception:
            uni = ""
        if uni:
            known.append(f"대학 이름 「{uni}」")
        known.append(f"작성 연월 「{date.today().year}. {date.today().month}.」")
        return (" 문서 앞부분 글(표지·머리, 칸 밖 글 포함): " + " / ".join(f"「{x}」" for x in lines)
                + " — 이 문서에 맞지 않는 양식의 사업명·연도·날짜·자리표시(○○ 등)가 있으면 칸은 hwp_fill, 칸 밖 글은 hwp_replace 로 고친다. "
                + "아는 값: " + ", ".join(known) + " — 아는 값으로 바꿀 수 있는 자리표시는 담당자에게 묻지 말고 바로 바꾼 뒤 답에 바꾼 것을 알린다. "
                + "모르는 값의 자리표시만 남겨 묻는다.")

    def fields(self, a: dict) -> str:
        """필드 목록 — 문서 차례로, 위 제목 사슬(장 › 절 › …)마다 묶어. under 를 주면 그 제목 아래만.
        같은 이름 필드(#n)가 어느 과제·프로그램 것인지 보이게 한다(11-12: 이름만 보고 다른 과제 칸에 썼다)."""
        if not self.fid():
            return "이 대화에 한글 작업본이 없다 — hwp_forms → hwp_start."
        fl = self._fields()
        paths = self._paths()
        at = {k: i for i, k in enumerate(paths)}
        fl.sort(key=lambda x: at.get(x["name"], len(at)))
        under = _squash(str(a.get("under") or ""))
        if under:
            fl = [x for x in fl if under in _squash(_wb.path_text(paths.get(x["name"], []), 999) + " " + x["name"])]
            if not fl:
                return (f"「{a.get('under')}」 아래 필드가 없다 — 이 작업본의 절 차례: {self.section_order()}. "
                        "요청의 번호가 이 문서의 번호 체계와 다르면 차례로 맞춘다(첫째 번호 → (1) 절). 장·절 이름 일부로 under 를 줘도 된다.")
        from zzaimy.app.webhwp_write import is_cont as ww_is_cont
        lines, last, LIMIT = [], None, 160
        for i, x in enumerate(fl):
            pth = _wb.path_text(paths.get(x["name"], []))
            if pth != last:
                if len(lines) >= LIMIT:
                    # 잘려도 남은 절 이름은 다 보인다 — 칸이 많은 장(지표마다 목표값·산출내용 칸)에서 160줄이 2.2.x 에서 차
                    # 뒤의 「2.3.」 절이 안 보여, 에이전트가 2.3.1 을 「서식에 없는 절」 로 보고 「2.」 절에 썼다(12-11 v4 10회차 요청 36)
                    rest_ = [y["name"] for y in fl[i:] if y["name"].startswith("절:") and not ww_is_cont(y["name"])]
                    if len(rest_) > 40:                     # 많으면 윗 단계 절(번호 마디가 적은 것)부터 — 문서 차례는 그대로
                        depth_ = lambda n: len(re.findall(r"\d+", (re.match(r"절:\s*([\d.\-]+)", n) or [None, "9.9.9.9.9"])[1]))
                        keep_ = set(sorted(rest_, key=lambda n: (depth_(n), rest_.index(n)))[:40])
                        rest_ = [n for n in rest_ if n in keep_] + ["외"]
                    lines.append(f"… 나머지 필드 {len(fl) - i}개 — under 로 좁혀 본다(예: under: 「Ⅲ」 또는 「3.1.」)."
                                 + (f" 남은 절(문서 차례): {', '.join(rest_)}" if rest_ else ""))
                    break
                lines.append(f"[{pth or '머리'}]")
                last = pth
            lines.append(f"  {x['name']} — {'(비어 있음)' if not x['text'] else x['text'][:50]}")
        if under and getattr(self, "request", ""):
            # 좁혀 본 자리가 요청 번호의 자리인지 여기서 먼저 알린다 — 「2.1 비전이랑 목표」 에 Ⅱ장 2.1 을 열고 자료 일곱 조각을 읽은 뒤에야
            # 쓰기 자리 확인이 Ⅰ장이라고 돌려보냈다(12-25 v4 1225 요청 12)
            try:
                f0 = next((x["name"] for x in fl if x["name"].startswith("절:")), None)
                f_ = webhwp.get(self.db, self.fid() or 0)
                if f0 and f_:
                    data_ = Path(f_["path"]).read_bytes()
                    rn_ = ref_note(data_, self.request, f0, self.last_chapter(data_), self._doc_titles())
                    if rn_:
                        lines.insert(0, "[자리 확인] " + re.sub(r"^쓰지 않았다\(자리 확인\)\s*—\s*", "", rn_))
            except Exception:
                pass
        return "\n".join(lines)

    def section_order(self) -> str:
        """절 필드를 문서 차례로 ①②… — 요청 번호와 문서 번호 체계가 다를 때 차례로 맞추게 보인다."""
        paths = self._paths()
        at = {k: i for i, k in enumerate(paths)}
        secs = sorted((x for x in self._fields() if x["kind"] == "절"), key=lambda x: at.get(x["name"], len(at)))
        return ", ".join(f"({i}) {x['name'][2:][:30]}" for i, x in enumerate(secs[:12], 1))

    def number_mismatch_line(self) -> str:
        try:
            chats = self.db.list_chats(self.sid)
            req = next((str(c.get("content") or "") for c in reversed(chats) if c.get("role") == "user"), "")
        except Exception:
            return ""
        paths = self._paths()
        names = [x["name"] + " " + _wb.path_text(paths.get(x["name"], []), 999) for x in self._fields()]
        miss = missing_numbers(req, names)
        if not miss:
            return ""
        return (f"요청이 짚은 번호 {'·'.join('「' + m + '」' for m in miss)} 는 이 작업본 제목에 없다 — 작업본의 번호 체계가 다르다. "
                f"절 차례: {self.section_order()}. 요청의 번호를 이 차례로 맞춰(예: 첫째 번호 → (1) 절) 그 절에 쓰고 맞춘 것을 답에 알린다. "
                "같은 번호로 다시 찾지 않는다 — 짝이 분명하지 않을 때만 ask_user.")

    def _paths(self) -> dict[str, list[str]]:
        """필드마다 위 제목 사슬(webhwp_blocks.field_paths) — 파일이 바뀌지 않았으면 앞서 구한 것."""
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return {}
        p = Path(f["path"])
        try:
            key = (str(p), p.stat().st_mtime_ns)
        except OSError:
            return {}
        if getattr(self, "_paths_key", None) != key:
            try:
                self._paths_val = _wb.field_paths(p.read_bytes())
            except Exception:
                self._paths_val = {}
            self._paths_key = key
        return self._paths_val

    def _asked_refs(self) -> list[tuple[str, str]]:
        """이번 요청이 짚은 절 — [(장 「Ⅲ」 또는 빈 글, 번호 「3.1」)]. 요청 머리의 「[Ⅲ]」 와 「「3.1. …」」 의 번호."""
        req = self.request or ""
        ch = re.match(r"\s*\[([ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ])\]", req)
        nums = re.findall(r"「\s*(\d+(?:\.\d+)*)\.?\s", req[:400])
        return [(ch.group(1) if ch else "", n) for n in dict.fromkeys(nums)]

    @staticmethod
    def _under_ref(path: list[str], ref: tuple[str, str]) -> bool:
        ch, num = ref
        if ch and not (path and path[0].startswith(ch)):
            return False
        return any(re.match(rf"{re.escape(num)}(?:\.|\s|$)", t) for t in path)

    def place_check(self, field: str, a: dict) -> str:
        """쓸 필드가 요청한 자리인가 — 바꿀 이름(같은 이름 무리에서 고른 것), 거절 글(「쓰지 않았다 — …」), 또는 빈 글(그대로).
        - 같은 꼴 이름(#n)이 여럿이면 under(위 제목) 나 요청이 짚은 절 번호로 고른다. 요청한 절 밖의 칸이면 맞는 칸을 알려 주고 쓰지 않는다.
        - 서식에 없는 절(작성 예시가 나눈 소제목 「1.1.」)이면 같은 장의 위 절을 알려 준다(append 로 소제목을 달아 이어 쓰기)."""
        try:
            paths = self._paths()
        except Exception:                                    # 작업본을 못 읽으면 고르지 않고 그대로 쓴다
            paths = {}
        if not paths:
            return ""
        base = lambda n: re.sub(r"#\d+$", "", n)
        sibs = [n for n in paths if base(n) == base(field)]
        where = lambda n: _wb.path_text(paths[n], 40)
        under = _squash(str(a.get("under") or ""))
        if under and sibs:
            hit = [n for n in sibs if under in _squash(_wb.path_text(paths[n], 999) + " " + n)]
            if field in paths and re.search(r"#\d+$", field) and field not in hit:
                # 「…#10」 처럼 칸을 짚어 왔는데 under 는 다른 칸(#16) 위 제목이다 — 어느 쪽이 맞는지 모르니 고르지 않고 묻는다(12-28 v4 1229:
                # 같은 이름 칸을 헷갈려 프로그램 1 칸에 프로그램 2 글이 들어갔다). 예전에는 under 쪽 칸으로 말없이 바꿔 썼다
                return (f"쓰지 않았다 — 「{field[2:]}」 는 {where(field)} 자리인데 under 「{a.get('under')}」 는 다른 칸을 가리킨다. 칸들: "
                        + "; ".join(f"「{n[2:]}」({where(n)})" for n in (hit or sibs)[:8]) + " — 쓸 칸 이름(#번호)과 under 를 맞춰 다시 쓴다.")
            if len(hit) == 1:
                return hit[0]
            if field in hit:
                return field                     # 「…#10」 처럼 칸을 짚어 왔고 under 안에 있다 — 그 칸. 같은 under 아래 칸이 둘이라고 막아
                                                 # 기대성과를 못 넣고 「추가 완료」 로 끝냈다(12-26 v4 1226 요청 25)
            return (f"쓰지 않았다 — under 「{a.get('under')}」 에 맞는 「{base(field)}」 칸이 {len(hit)}개다. 칸들: "
                    + "; ".join(f"「{n}」({where(n)})" for n in (hit or sibs)[:8]))
        refs = self._asked_refs()
        if not sibs:
            if not field.startswith("절:") or not refs:
                return ""
            m = re.match(r"(\d+(?:\.\d+)+)\.?\s", field[2:].strip())
            if not m:
                return ""
            parent = m.group(1).rsplit(".", 1)[0]
            ch = refs[0][0]
            ups = [n for n in paths if n.startswith("절:") and re.match(rf"{re.escape(parent)}(?:\.|\s)", n[2:].strip())
                   and (not ch or (paths[n] and paths[n][0].startswith(ch)))]
            if len(ups) == 1:
                return (f"쓰지 않았다 — 이 서식에는 「{field[2:]}」 절이 없다(작성 예시가 나눈 소제목이다). 위 절 「{ups[0]}」({where(ups[0]) or '맨 위'}) 에 "
                        f"append: true 로, 첫 줄을 소제목 「{field[2:]}」 으로 달아 이어 쓴다.")
            return ""
        if len(sibs) <= 1 or not refs:
            return ""
        ok = [n for n in sibs if any(self._under_ref(paths[n], r) for r in refs)]
        if not ok or field in ok:
            return ""
        return (f"쓰지 않았다 — 「{field}」 는 {where(field)} 자리다. 요청한 절 아래 같은 이름 칸: "
                + ", ".join(f"「{n}」({where(n)})" for n in ok[:3]) + " — field 를 그 이름으로 다시 쓴다(또는 under 로 위 제목을 준다).")

    def _drift_note(self, field: str, text: str) -> str:
        """같은 이름 칸에 쓸 글이 이 칸 위 제목(프로그램)보다 다른 같은 이름 칸의 위 제목과 훨씬 더 맞으면 한 번 돌려보낸다(program_drift).
        같은 field 로 다시 쓰면 넣는다(맞게 쓴 글일 수 있다 — 막지 않고 한 번 확인하게). 서브 글은 이 까닭으로 delegate._repair 가 한 번 고쳐 쓴다.
        지난 시험 회차 839개 같은 이름 칸 글에 대 보면 걸린 12개가 모두 다른 프로그램 글이 섞이거나 통째로 든 칸이었다(12-28)."""
        told = self.__dict__.setdefault("_drift_told", set())
        if field in told:
            return ""
        try:
            paths = self._paths()
        except Exception:
            return ""
        got = program_drift(paths, field, text) if paths else None
        if not got:
            return ""
        told.add(field)
        own, other = got
        base = re.sub(r"#\d+$", "", field)
        right = [n for n in paths if n != field and re.sub(r"#\d+$", "", n) == base and paths[n] and _squash(str(paths[n][-1])) == _squash(other)]
        return (f"쓰지 않았다(한 번 확인) — 「{field[2:]}」 는 「{own[:40]}」 아래 칸인데 글은 「{other[:40]}」 내용과 훨씬 더 맞다. "
                "같은 이름 칸은 #번호로 프로그램을 가르니, 칸마다 위 제목을 보고 그 프로그램 내용만 쓴다: "
                + (f"그 글은 「{right[0][2:]}」({other[:30]} 아래)에 쓰고, " if right else "")
                + f"이 칸에는 「{own[:40]}」 의 목표·수치·일정·예산만 남겨 다시 쓴다. 이 칸에 맞는 글이면 같은 field 로 다시 쓰면 넣는다.")

    # ── 요청 범위 알림(12-11) — 범위 밖 자리·점검 요청의 고치기·장이 갈리는 번호를 한 번 알리고, 같은 호출을 다시 내면 한다 ──
    @property
    def edit_tools(self):
        return self.__dict__.get("_edit_tools")

    @edit_tools.setter
    def edit_tools(self, et) -> None:
        """편집 도구 실행부(webhwp_edit_ops.EditTools)를 받으면 그 실행(run)에 요청 범위 알림을 씌운다 — 표 고치기·표 넣기·그림·글 바꾸기."""
        self.__dict__["_edit_tools"] = et
        if et is None or getattr(et, "_scope_wrapped", False):
            return
        orig = et.run

        def run(name: str, a: dict, _orig=orig) -> str:
            a_ = a if isinstance(a, dict) else {}
            p_ = a_.get("params") if isinstance(a_.get("params"), dict) else {}
            if name == "hwp_live" and a_.get("action") == "insert_text" and p_.get("field"):
                # 화면 넣기로 절에 쓰면 안쪽 hwp_write 는 도구 안의 도구라 자리 확인(장 번호)을 건너뛴다 — 「2.1 비전」 요청에 Ⅱ장 2.1.1 로
                # 다섯 번 돌려보낸 뒤 hwp_live insert_text 로 같은 글을 Ⅱ장에 넣었다(12-29 v4 1231 요청 12). 절 쓰기와 같은 알림을 건다
                f_ = str(p_["field"])
                f_ = self.resolve(f_) or (f_ if f_.startswith(("절:", "칸:")) else "절:" + f_)
                tail = self.scope_gate("hwp_write", {"field": f_, "text": p_.get("text")}, lambda: self._field_targets([f_]), fields=[f_])
            else:
                tail = self.scope_gate(name, a_, lambda: self._edit_targets(name, a_))
            with self._gated():
                out = _orig(name, a)
            return out + tail if tail and isinstance(out, str) else out
        et.run = run
        et._scope_wrapped = True

    @contextmanager
    def _gated(self):
        """도구 안에서 다시 부르는 도구(절 쓰기 → 표 칸 쓰기, 칸 여럿 → 칸마다)는 알림 없이 — 알림은 맨 바깥 호출에서 한 번."""
        self.__dict__["_gate_depth"] = self.__dict__.get("_gate_depth", 0) + 1
        try:
            yield
        finally:
            self.__dict__["_gate_depth"] -= 1

    def _doc_bytes(self) -> bytes | None:
        fid = self.fid()
        f = webhwp.get(self.db, fid) if fid else None
        return Path(f["path"]).read_bytes() if f else None

    def number_hint(self, name: str) -> str:
        """서식에 없는 절 이름의 번호가 가리킬 수 있는 절(number_hint) — 장 맥락은 요청의 「Ⅲ장」, 없으면 이 대화에서 마지막으로 쓴 장."""
        try:
            data = self._doc_bytes()
            return number_hint(data, name, self.request or "", self.last_chapter(data) if data else None)
        except Exception:
            return ""

    def last_chapter(self, data: bytes) -> str | None:
        """이 대화에서 마지막으로 쓴 절의 장(「Ⅰ」) — 요청 번호에 장이 없을 때의 맥락."""
        from zzaimy.app import webhwp_write as ww
        try:
            got = json.loads(self.db.get_setting(f"webhwp_last_written:{self.sid}", "") or "{}")
        except (ValueError, TypeError):
            return None
        if not isinstance(got, dict) or got.get("fid") != self.fid() or not got.get("field"):
            return None
        return ww.field_chapters(data).get(str(got["field"]))

    def _note_last(self, fid: int, field: str) -> None:
        if field.startswith("절:") and self.db is not None:
            self.db.set_setting(f"webhwp_last_written:{self.sid}", json.dumps({"fid": fid, "field": field}, ensure_ascii=False))

    def _table_targets(self, data: bytes, table) -> list:
        from zzaimy.app import webhwp_edit_ops as eo
        from zzaimy.app import webhwp_write as ww
        try:
            x = eo._pick_table(eo._Doc(data), table)
        except Exception:
            return []                                        # 표를 못 가리면 알리지 않는다(도구가 스스로 답한다)
        return [ww.section_before(data, x["sec"], x["s"])]   # None = 첫 절 앞(표지·신청서·현황)

    def _field_targets(self, names: list[str]) -> list:
        """필드 이름들 → 그 자리가 든 절(첫 절 앞이면 None). 모르는 이름은 뺀다."""
        from zzaimy.app import webhwp_write as ww
        data = self._doc_bytes()
        if data is None:
            return []
        have = {x["name"] for x in self._fields()}
        out: list = []
        for n in names:
            m = re.fullmatch(r"표\s*(\d+)\s*[:：]\s*\d+\s*,\s*\d+", n or "")
            if m:
                out += self._table_targets(data, int(m.group(1)))
            elif n in have:
                out.append(n if n.startswith("절:") and not ww.is_cont(n) else ww.section_of_field(data, n))
        return out

    def _edit_targets(self, name: str, a: dict) -> list:
        """편집 도구가 손대는 자리의 절(SCOPED_EDITS 만). 자리를 모르면 빈 목록."""
        from zzaimy.app import webhwp_write as ww
        if name not in SCOPED_EDITS:
            return []
        data = self._doc_bytes()
        if data is None:
            return []
        if name == "hwp_table_edit":
            return self._table_targets(data, a.get("table"))
        if name in ("hwp_table_insert", "hwp_picture"):
            at = a.get("at") if isinstance(a.get("at"), dict) else {}
            if at.get("field"):
                fld = str(at["field"])
                fld = self.resolve(fld) or (fld if fld.startswith(("절:", "칸:")) else "절:" + fld)
                return self._field_targets([fld])
            txt = at.get("after_text") or at.get("text") or at.get("before_text")
            s_ = ww.section_of_text(data, str(txt)) if txt else None
            return [s_] if s_ else []
        out: list = []                                       # hwp_replace — 바꾸는 항목마다(세기만 하는 항목은 빼고)
        for it in (a.get("items") if isinstance(a.get("items"), list) else [a]):
            if not isinstance(it, dict) or "replace" not in it:
                continue
            sc = it.get("scope")
            if isinstance(sc, dict) and sc.get("field"):
                v = str(sc["field"])
                m = re.fullmatch(r"표\s*(\d+)(?:\s*[:：].*)?", v)
                out += self._table_targets(data, int(m.group(1))) if m else self._field_targets([self.resolve(v) or v])
                continue
            txt = sc.get("text") if isinstance(sc, dict) else None
            s_ = ww.section_of_text(data, str(txt or it.get("find") or "")) if (txt or it.get("find")) else None
            if s_:
                out.append(s_)
        return out

    @staticmethod
    def _changes_text(tool: str, a: dict) -> bool:
        """본문·표 글을 바꾸는 호출인가(점검 요청 알림 대상)."""
        if tool == "hwp_table_edit":
            return str(a.get("op") or "").strip() in _TEXT_OPS
        if tool == "hwp_replace":
            items = a.get("items") if isinstance(a.get("items"), list) else [a]
            return any(isinstance(it, dict) and "replace" in it for it in items)
        if tool == "hwp_clear":
            return not a.get("list")
        return tool in TEXT_TOOLS

    def scope_gate(self, tool: str, a: dict, targets=None, fields: tuple | list = ()) -> str:
        """요청 범위 알림 — 알릴 것이 있으면 doc_agent.Hold 를 낸다(이 걸음은 하지 않는다). 알린 호출과 같은 호출이 다시 오면
        에이전트 판단으로 보고 한다 — 기록(scope_log·로그)을 남기고 결과에 덧붙일 글을 돌려준다. 에이전트 루프 밖(MCP·시연)·도구 안의 도구는 그대로.
        targets: 손대는 자리의 절 목록(또는 그것을 돌려주는 함수, None 은 첫 절 앞), fields: 쓰려는 절·칸(번호 확인)."""
        from zzaimy.app import doc_agent
        if self.__dict__.get("_gate_depth", 0) or not doc_agent.can_hold():
            return ""
        key = tool + json.dumps(a, ensure_ascii=False, sort_keys=True, default=str) + "|" + (self.request or "")[:300]
        held = self.__dict__.setdefault("_held", {})
        if key in held:
            # 기록에는 도구·자리 이름·인자 지문만 — 인자 글(본문·칸 값·바꿀 글)은 개인정보가 섞일 수 있어 남기지 않는다
            try:
                where_ = [str(x) for x in (fields or [])] or [str(x) for x in ((targets() if callable(targets) else targets) or [])]
            except Exception:
                where_ = []
            rec = {"tool": tool, "where": where_[:6], "args_sha1": hashlib.sha1(key.encode("utf-8")).hexdigest()[:12],
                   "kind": held[key].split(" — ", 1)[0][:20], "at": time.time()}
            self.__dict__.setdefault("scope_log", []).append(rec)
            _log.info("요청 범위 알림 뒤 같은 호출 — 실행: %s", rec)
            return " (요청 범위 알림 뒤 같은 호출이라 했다 — 끝맺음에 이 자리를 바꾼 까닭을 적는다)"
        try:
            data = self._doc_bytes()
        except Exception:
            data = None
        if data is None:
            return ""
        req = self.request or ""
        note = ""
        if self.new_this_request():
            # 이번 요청에서 새로 만든 작업본 — 문서 전체가 이 요청의 일이다. 요청에 적은 절 이름으로 범위를 좁히면 요약 표 칸·설계가 더한 절을
            # 열 번 넘게 막아 표를 사람에게 미뤘다(12-14 시연 다시 대기)
            return ""
        try:
            if check_only(req) and self._changes_text(tool, a):
                note = CHECK_NOTE
            elif tool == "hwp_replace" and (rw := report_words(req)):
                finds = [a.get("find")] + [(x.get("find") if isinstance(x, dict) else x) for x in (a.get("items") or [])]
                hit = [f for f in finds if isinstance(f, str) and len(re.sub(r"\s", "", f)) >= 2
                       and any(re.sub(r"\s", "", _nfc(f)) in w for w in rw)]
                if hit and (isinstance(a.get("items"), list) or a.get("replace") is not None):   # 세기만 하는 호출은 그대로
                    # 기록의 kind 는 「 — 」 앞 글이다 — 찾을 글(개인정보가 섞일 수 있다)은 뒤에 둔다
                    note = (f"알리기만 하는 요청 — 담당자는 「{hit[0]}」 가 남은 곳을 알려 달라고 했다. 바꾸지 않고 자리(절·표·칸)를 답에 적는다. "
                            "요청이 고치기까지 뜻한다고 판단하면 같은 호출을 그대로 다시 낸다.")
            if not note and fields:
                ctx = self.last_chapter(data)
                for f_ in fields:
                    if f_ and (note := ref_note(data, req, f_, ctx, self._doc_titles())):
                        break
            if not note and targets is not None:
                ts = targets() if callable(targets) else targets
                note = scope_note(data, req, list(ts or []))
        except doc_agent.Hold:
            raise
        except Exception:                                    # 범위 계산이 실패하면 알리지 않는다(쓰기를 막지 않는다)
            note = ""
        if note:
            held[key] = note
            raise doc_agent.Hold(note)
        return ""

    def _part_head_note(self, field: str, text: str) -> str:
        """요청 번호(「Ⅳ장 1.1」)가 이 절 안의 소제목(아래 항목)인데 쓸 글 첫 줄이 다른 꼴의 머리(「1) …」)면 한 번 알린다 — 맡기기는 소제목
        범위(scope_line)로 「1.2.」「1.3.」 머리를 달았는데 메인이 바로 쓴 1.1 만 「1) …」 로 들어가 같은 절 소제목 꼴이 갈렸다(12-23 v4 재회차 요청 38)."""
        told = self.__dict__.setdefault("_part_told", set())
        if field in told or not field.startswith("절:") or not text.strip():
            return ""
        from zzaimy.app import webhwp_write as ww
        try:
            data = self._doc_bytes()
            tg = [x for x in ww.ref_targets(data, self.request or "") if x.get("how") == "아래 항목" and x.get("name") == field] if data else []
        except Exception:
            return ""
        if len(tg) != 1:
            return ""
        num = tg[0]["num"]
        first = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        # 요청 번호로 시작하는 줄이 글 어디에도 없으면 — 첫 줄이 다른 꼴 머리(「1) …」)이든 표·본문(「<표> …」)이든 소제목이 빠진다
        # (12-24 v4 회차 요청 8: 「Ⅰ장 1.1 대외 여건 분석」 을 절 「1.」 에 표부터 써 「1.1.」 소제목이 없었다)
        head_ = re.compile(rf"\s*{re.escape(num)}(?:\.|\s|$)")
        if any(head_.match(ln) for ln in text.splitlines()):
            return ""
        # 요청이 같은 절의 소제목을 여럿 짚었으면(「1.2 … 이랑 1.3 … 써 줘」) 그 가운데 어느 번호로 시작해도 된다 — 1.3 을 쓴 글을
        # 「1.2 로 시작하라」 며 돌려보내 기안기 명령으로 둘러 갔다(12-25 v4 1224b 요청 39)
        parent_ = num.rsplit(".", 1)[0]
        sibs_ = {n for n in re.findall(r"(?<![\d.])\d+(?:\.\d+)+", self.request or "") if n.rsplit(".", 1)[0] == parent_}
        if any(re.match(rf"\s*{re.escape(n)}(?:\.|\s|$)", ln) for n in sibs_ for ln in text.splitlines()):
            return ""
        try:                                                    # 이미 그 소제목이 있는 절에 이어 쓰는 글(「… 이어서 써 줘」)은 그대로
            have_ = str(ww.field_values(data).get(field) or "")
        except Exception:
            have_ = ""
        if any(head_.match(ln) for ln in have_.splitlines()):
            return ""
        told.add(field)
        return (f"쓰지 않았다(소제목 번호) — 요청의 「{num}」 은 이 절 「{field[2:40]}」 안의 소제목이다. 본문 첫 줄을 「{num}. 소제목」 으로 써서 다시 쓴다"
                f"(지금 첫 줄 「{first[:30]}」). 같은 절의 다른 소제목도 같은 꼴(「{num.rsplit('.', 1)[0]}.N.」)이어야 문서 차례가 맞는다. 소제목 이름은 자료 제목에 있으면 그 글 그대로.")

    def _doc_titles(self) -> list[str]:
        try:
            return [storage.title_of(d.get("filename") or "") for d in self.project_docs() or []]
        except Exception:
            return []

    def _target_field(self, a: dict) -> str:
        field = str(a.get("field") or "").strip()
        return self.resolve(field) or (field if field.startswith(("절:", "칸:", "표")) else "절:" + field)

    def _table_refs(self, fid, text: str) -> str:
        """본문의 「표101 참조」 — 도구가 보여 준 편집기 안쪽 표 번호를 에이전트가 본문에 옮겨 적었다. 읽는 사람이 보는 번호는 표 제목의
        〈표 N〉 이라 찾을 수 없었다(12-27 v4 1227 요청 24). 그 표 바로 앞 표 제목의 번호로 바꾼다(제목이 없으면 그대로)."""
        if not re.search(r"(?<![<〈;\w])표\d{1,3}(?=\s*(?:\)|참조|을\s*참조|를\s*참조|와\s*같|과\s*같|에\s*제시|에\s*정리))", text):
            return text
        try:
            from zzaimy.app import webhwp_edit_ops as eo
            doc = eo._Doc(Path(webhwp.get(self.db, fid)["path"]).read_bytes())
            tabs = {t["no"]: t for t in eo.list_tables(doc)}
        except Exception:
            return text

        def cap_(m):
            t = tabs.get(int(m.group(1)))
            if not t:
                return m.group(0)                            # 없는 번호 — 건드리지 않는다
            prev_end = max([x["e"] for x in tabs.values() if x["sec"] == t["sec"] and x["e"] <= t["s"]] or [0])
            xml = doc.secs[t["sec"]][max(prev_end, t["s"] - 4000):t["s"]]          # 앞 표 끝과 이 표 사이의 글 — 표 제목은 표 바로 앞 문단
            caps = re.findall(r"(?:&lt;|<|〈)\s*표\s*(\d{1,3})\s*(?:&gt;|>|〉)", xml)
            return f"〈표 {caps[-1]}〉" if caps else m.group(0)           # 표 제목이 없으면 그대로 — 고칠 근거가 없다

        return re.sub(r"(?<![<〈;\w])표(\d{1,3})(?=\s*(?:\)|참조|을\s*참조|를\s*참조|와\s*같|과\s*같|에\s*제시|에\s*정리))", cap_, text)

    def write(self, a: dict, by: str = "메인") -> str:
        """절·큰 칸 쓰기(_write) — 메인이 부른 쓰기는 먼저 요청 범위·번호를 확인한다(scope_gate). 서브가 맡은 절은 맡길 때 확인했다."""
        from zzaimy.app import doc_agent
        tail = ""
        if by == "메인" and not self.__dict__.get("_gate_depth", 0) and doc_agent.can_hold():
            try:
                field = self._target_field(a)
            except Exception:
                field = ""
            if field:
                tail = self.scope_gate("hwp_write", a, lambda: self._field_targets([field]),
                                       fields=[field] if field.startswith(("절:", "칸:")) else [])
                note_ = self._part_head_note(field, str(a.get("text") or ""))
                if note_:
                    raise doc_agent.Retry(note_)
        with self._gated():
            out = self._write(a, by=by)
        if by == "메인" and isinstance(out, str):
            # 막힌 쓰기 장부 — 끝낼 때 「추가 완료」 로 적지 않게(12-26 v4 1226 요청 25: 기대성과 쓰기가 세 번 막혔는데 보고에 「추가 완료」)
            key_ = str(a.get("field") or "")
            box_ = self.__dict__.setdefault("refused_writes", {})
            if out.startswith(("쓰지 않았다", "같은 도구를")) and "쓰지 않았다" in out[:200]:
                box_[key_] = out[:160]
            elif key_ in box_:
                box_.pop(key_, None)
        masked = self.__dict__.pop("_num_masked", None)
        if masked:
            try:
                prose_ = masked_prose_note(self.current_body(self._target_field(a)))
            except Exception:
                prose_ = ""
            out = (str(out) + f" (같은 본문이 수치 관문에 다시 와서 근거에 없는 수치 {', '.join(masked[:8])} 는 「확인 필요」 로 바꿔 넣었다 — "
                   "근거를 찾으면 그 자리만 고친다)" + prose_)
        return out + tail if tail and isinstance(out, str) else out

    def fill(self, a: dict) -> str:
        """칸 채우기(_fill) — 요청 범위 밖 칸·점검 요청이면 먼저 한 번 알린다."""
        vals = a.get("values") if isinstance(a.get("values"), dict) else {}
        tail = self.scope_gate("hwp_fill", a, lambda: self._field_targets([self.resolve(str(k)) or str(k) for k in vals]))
        with self._gated():
            out = self._fill(a)
        return out + tail if tail and isinstance(out, str) else out

    def _guard(self) -> tuple[int, dict] | str:
        fid = self.fid()
        if not fid:
            return "이 대화에 한글 작업본이 없다 — hwp_forms → hwp_start."
        # 사람이 같은 문서를 편집 중이어도 쓴다 — 칸 글은 공동 편집(webhwp_coedit)의 같은 길로 그 화면에 바로 들어간다.
        # 다만 사람이 임대를 쥔 칸(지금 그 칸을 쓰는 중)은 건드리지 않는다
        return fid, webhwp.get(self.db, fid)

    def _mark(self, fid: int, field: str) -> None:
        from zzaimy.app import webhwp_coedit as ce
        self.db.set_setting(f"webhwp_activity:{fid}", json.dumps({"by": self.owner or "AURA", "field": field, "at": time.time()}, ensure_ascii=False))   # 누가 시킨 AURA 인지 — 다시 맞출 때도 「AURA · 이름」
        ce.emit(self.db, fid, "aura", {"field": field, "ttl": ce.conf(self.db, "aura_ttl"), "by": self.owner})   # 누가 시킨 AURA 인지(화면에 「AURA · 이름」)

    def _user_text(self) -> str:
        """이 대화에서 담당자가 쓴 글(빈칸 없이 이어 붙임) — 「담당자가 알려 준 값」 인지 대조용."""
        try:
            chats = self.db.list_chats(self.sid)
        except Exception:
            return ""
        return re.sub(r"\s+", "", " ".join(str(c.get("content") or "") for c in chats if c.get("role") == "user"))

    def _fill(self, a: dict) -> str:
        from zzaimy.app import webhwp_write as ww
        g = self._guard()
        if isinstance(g, str):
            return g
        fid, f = g
        values = a.get("values") if isinstance(a.get("values"), dict) else {}
        values = {(self.resolve(str(k)) or str(k)): str(v)[:2000] for k, v in values.items()}
        values = {k: v for k, v in values.items() if not k.startswith("절:")}
        vals_in = dict(values)
        # 사람 칸(「입력:」 — 날짜·서명·결재·달성률)은 담당자에게 물어 받은 값만. from_user 없이 온 값은 넣지 않고 묻게 한다
        person = [k for k in values if k.startswith("입력:")] if not a.get("from_user") else []
        for k in person:
            values.pop(k)
        # 공문 결문의 연락처 칸(우편번호·주소·홈페이지·전자우편·전화·전송)은 기관 정보 값만 — 자료에서 찾은 값은 남의 기관 것일 수 있다
        # (11-09: 다른 대학 홈페이지·전자우편이 들어감). 담당자가 알려 준 값(from_user)은 그대로 둔다
        inst_blank: list[str] = []
        from zzaimy.app import institution
        if any(institution.contact_key(k) for k in values):
            try:
                names = [x["name"] for x in self._fields()]
            except Exception:
                names = list(values)
            if institution.has_contact_block(names):
                try:
                    known = institution.facts(self.db)
                except Exception:
                    known = {}
                said = self._user_text()
                for k in [k for k in values if institution.contact_key(k)]:
                    if a.get("from_user") and re.sub(r"\s+", "", values[k]) and re.sub(r"\s+", "", values[k]) in said:
                        continue                            # 담당자가 이 대화에서 직접 알려 준 값
                    v = str(known.get(institution.contact_key(k)) or "").strip()
                    if v:
                        values[k] = v
                    else:
                        values.pop(k)
                        inst_blank.append(k)
        long_, fake, misfit = {}, [], []
        rooms = self.rooms()
        rowed: list[str] = []
        for k, v in list(values.items()):
            if _ROW_FIELD.match(k) and _many_items(v):         # 반복 행 표의 견본 행 칸에 여러 값을 이어 넣지 않는다(11-16 문서 3402:
                rowed.append(k)                                 # 「결정 사항」 칸에 세 값이 쉼표로 붙고, 행을 또 더해 첫 행이 겹침)
                values.pop(k)
                continue
            why_ = self.room_problem(k, v, rooms)
            if not why_:
                from zzaimy.app.webhwp_edit_ops import role_value_problem
                why_ = role_value_problem(k, v)                 # 사람 칸에 소속 이름(12-05 52차 E: 「학과(계열)장」 칸에 「컴퓨터정보과」)
            if why_:                                        # 안내 상자·짧은 값 칸에 긴 글 — 넣지 않고 까닭을 알린다
                misfit.append(why_)
                values.pop(k)
            elif _too_long(v):                                # 여러 줄·표·긴 글은 칸 값이 아니다 — 절 쓰기로(칸 안에 문단·표로 들어간다)
                long_[k] = values.pop(k)
            elif _placeholder(v):                           # 양식의 예시 글자(○○·000)를 그대로 넣지 않는다 — 모르면 비워 두고 묻는다
                fake.append(k)
                values.pop(k)
        # 여러 열 표의 행 라벨 칸(「교육과정 개발」 옆 칸)에 여러 열 값을 한 글로 몰아넣지 않는다 — 11-22 6차: 분야 표에
        # 「활동 5건, 참여 인원 24명」 이 활동 수 칸 하나에 들어가고 참여 인원 칸은 빈 채로 남았다. 열마다는 set_cells 로
        multi: list[str] = []
        split_note: list[str] = []
        cand = {k: v for k, v in values.items() if k.startswith("칸:") and len(re.findall(r"\d[\d,.]*", v)) >= 2
                and re.search(r"[,·/]", v)}
        if cand:
            try:
                from zzaimy.app import webhwp_edit_ops as _eo_m
                tabs_m = _eo_m.list_tables(_eo_m._Doc(Path(f["path"]).read_bytes()))
            except Exception:
                tabs_m = []
            split_rows: dict = {}
            for k in cand:
                t_m = next((t for t in tabs_m if k in t.get("fields", []) and len(t.get("head", "").split(" | ")) >= 3), None)
                if t_m:
                    head_m = t_m["head"].split(" | ")
                    parts = split_row_value(values[k], head_m)
                    if parts:
                        # 「300 / 209 / 69.7」 처럼 행의 나머지 열 수만큼 「/」 로 나눈 값 — 뜻이 분명하니 그 행 열에 나눠 넣는다(11-23 19차:
                        # 같은 꼴로 세 번 거절당하고 걸음 한도에 닿았다). 나눌 수 없으면 전처럼 거절하고 set_cells 를 알린다
                        split_rows.setdefault(t_m["no"], (head_m, []))[1].append([k.split(":", 1)[-1], *parts])
                    else:
                        multi.append(f"{k}(표{t_m['no']}: {t_m['head'][:50]})")
                    values.pop(k)
            for no_m, (head_m, rows_m) in split_rows.items():
                # 코드가 대신 나눠 넣지 않는다 — 그 행 열에 맞춘 인자를 만들어 보여 주고, 넣을지는 27B 가 정한다(11-23 사용자)
                try:
                    fit_m = _eo_m.fit_form_table(Path(f["path"]).read_bytes(), no_m, [head_m] + rows_m)
                except Exception:
                    fit_m = None
                if fit_m:
                    call_m = json.dumps({"table": no_m, "op": "set_cells", **fit_m}, ensure_ascii=False)
                    split_note.append(f"한 칸에 「/」 로 이은 값은 표{no_m} 의 그 행 열 값이다 — 열마다 넣으려면 hwp_table_edit {call_m[:1200]} 를 부른다.")
                else:
                    multi += [f"칸:{r[0]}(표{no_m}: {' | '.join(head_m)[:50]})" for r in rows_m]
        # 칸 값도 절·표와 같은 수치 관문 — 11-22 5차: 표 넣기에서 막힌 손셈 금액(25,600,000)을 hwp_fill 로 칸에 넣어 그대로 남았다
        unsup: list[str] = []
        for k, v in list(values.items()):
            if re.search(r"\d", v):
                why_n = self.numbers_gate(f"| {re.sub(r'^(칸|입력):', '', k)} | {v} |")
                if why_n:
                    unsup.append(f"{k}={v[:30]}({why_n.split(' — ')[0].replace('근거에 없는 수치: ', '')})")
                    values.pop(k)
        ask = (f" 사람 칸이라 넣지 않았다 — ask_user 로 담당자에게 물어 받은 값만 from_user: true 와 함께 넣는다: {', '.join(person)}."
               if person else "")
        bad = (" 넣지 않은 자리: " + " ".join(misfit[:4])) if misfit else ""
        if split_note:
            bad += " " + " ".join(split_note)
        if multi:
            bad += (" 여러 열 표의 한 칸에 여러 열 값을 이어 넣지 않았다: " + ", ".join(multi[:4])
                    + " — 행마다 열에 맞춰 hwp_table_edit {op: set_cells, start: [행, 2], values: [[열2 값, 열3 값, …]]} 로 넣는다.")
        if unsup:
            bad += (" 근거에 없는 수치라 넣지 않았다: " + ", ".join(unsup[:6])
                    + " — 합계·비율은 aggregate_facts 결과 값을 쓰고, 모르면 「확인 필요」.")
            # 자릿수만 다른 금액은 근거대로 고친 값으로 바로 부를 인자를 보인다(넣을지는 27B) — 같은 틀린 값을 되풀이하지 않게
            fixes = {u.split("=", 1)[0]: m_.group(1) for u in unsup for m_ in [re.search(r"근거대로면 「([^」]+)」", u)] if m_}
            if fixes:
                bad += " 자릿수를 근거대로 고쳐 넣으려면: hwp_fill " + json.dumps({"values": {k.split(":", 1)[-1]: v for k, v in fixes.items()}}, ensure_ascii=False)
        if rowed:
            bad += (f" 반복 행 표의 한 칸에 여러 값을 이어 넣지 않았다({', '.join(rowed)}) — 행마다 하나씩 hwp_table_edit "
                    "{op: set_cells, start: [첫 자료 행, 1], values: [[…], […]]} 로 넣는다(행이 모자라면 늘어난다).")
        if inst_blank:
            bad += (f" 결문 연락처는 기관 정보에 값이 없어 비워 둠(다른 기관 문서의 값은 넣지 않는다 — 담당자가 알려 주면 from_user: true): "
                    f"{', '.join(inst_blank)}.")
        if not values:
            return ("넣은 것 없음." + bad + (f" 긴 글·표는 hwp_write(field=칸 이름)로 쓴다: {', '.join(long_)}." if long_ else "")
                    + (f" 예시 글자 그대로라 넣지 않았다(모르면 비워 두고 ask_user): {', '.join(fake)}." if fake else "") + ask
                    + ("" if long_ or fake or person or misfit or inst_blank or rowed or unsup or multi or split_note else " values 가 비었다(절 필드는 hwp_write 로 쓴다)."))
        from zzaimy.app import webhwp_coedit as ce
        _flds = ww.fields(Path(f["path"]).read_bytes())
        have = {x["name"] for x in _flds}
        prev_txt = {x["name"]: str(x.get("text") or "").strip() for x in _flds}      # 덮어쓴 값을 알리려고 — 넣기 전 칸 글
        miss_vals = {k: v for k, v in values.items() if k not in have}
        values = {k: v for k, v in values.items() if k in have}
        # 필드가 없는 이름은 표의 라벨 칸(「대 학 명」「성 명」「URL」) 옆 빈 칸에 — 누름틀 없는 신청서·현황표가 많다(11-12 특성화 신청서:
        # 학교명·책임자 이름을 「없는 이름」 으로 건너뛰고 「채웠다」 고 했다). 이름 앞 낱말(「총괄책임자 성명」)로 같은 라벨을 가린다
        lab_done, lab_why = {}, {}
        if miss_vals:
            from zzaimy.app import webhwp_edit_ops as _eo
            box: dict = {}

            def _fn(d: bytes):
                new, dn, wy = _eo.fill_labels(d, {re.sub(r"^(칸|입력):", "", k): v for k, v in miss_vals.items()})
                box["done"], box["why"] = dn, wy
                return new, "표 라벨 칸에 넣었다"
            out_ = _eo.apply(self.db, self.base, fid, _fn)
            lab_done, lab_why = box.get("done") or {}, box.get("why") or {}
            if lab_done and not out_.startswith(("바꾸지 않았다", "바뀐 것이 없다")):
                self.writes += 1
                self._mark(fid, next(iter(lab_done)))
            elif lab_done:
                lab_why.update({k: out_ for k in lab_done})
                lab_done = {}
        miss = [k for k in miss_vals if re.sub(r"^(칸|입력):", "", k) not in lab_done]
        lab_txt = (" · 표 라벨 칸에 넣음: " + ", ".join(f"{k}({w})" for k, w in lab_done.items())) if lab_done else ""
        miss_txt = (" · 넣지 못한 이름: " + ", ".join(f"{k}({lab_why.get(re.sub(r'^(칸|입력):', '', k), '없음')})" for k in miss)
                    + " — hwp_table_view 로 표를 보고 hwp_table_edit set_cells 로 그 칸에 넣는다") if miss else ""
        if not values:
            if lab_done:
                return "채웠다: 없음" + lab_txt + miss_txt
            return "그런 필드가 없다 — hwp_fields 의 이름을 그대로 쓰거나, 표 칸이면 라벨 앞 낱말까지(「총괄책임자 성명」) 준다." + miss_txt
        # 값이 든 칸을 덮지 않는다 — 행 이름 칸 필드는 그 행의 첫 값 칸이라, 같은 행의 빈 칸(달성치·구성비)에 넣으려던 값이 이미 채운
        # 칸(목표치·집행액)을 덮었다(45차 B 짧게: 목표 250 → 171, B 한번에: 운영비 22,700 → 44.0). 덮을지는 모델이 정한다 — 빈 칸에 넣을
        # 바로 부를 인자를 보이고, 그 칸을 고치는 것이 맞으면 hwp_table_edit 로 그 칸을 짚어 고친다
        kept = []
        try:
            from zzaimy.app import webhwp_edit_ops as _eo5
            raw_k = Path(f["path"]).read_bytes()
            for k in [k for k in values if k.startswith("칸:")]:
                old_ = prev_txt.get(k, "")
                new_ = str(values[k]).strip()
                if not re.search(r"\d", old_) or "확인 필요" in old_ or _placeholder(old_) or re.sub(r"\s", "", old_) == re.sub(r"\s", "", new_):
                    continue
                pos_ = _eo5.field_cell_pos(raw_k, k)
                if not pos_ or not pos_["heads"]:
                    continue
                empt = [j for j in range(pos_["c"] + 1, len(pos_["row"]))
                        if not pos_["row"][j].strip() or "확인 필요" in pos_["row"][j]]
                if not empt:
                    continue
                j = empt[0]
                args_ = json.dumps({"table": pos_["no"], "op": "set_cells", "start": [pos_["r"] + 1, j + 1], "values": [[new_]]}, ensure_ascii=False)
                kept.append(f"{k.split(':', 1)[-1]}=「{new_[:20]}」(그 칸은 표{pos_['no']} {pos_['r'] + 1}행 「{pos_['head'] or '?'}」 열 — 이미 「{old_[:20]}」. "
                            f"같은 행의 빈 「{pos_['heads'][j] or '?'}」 열이면 hwp_table_edit {args_})")
                values.pop(k)
        except Exception:
            kept = []
        kept_txt = (" · 값이 든 칸이라 덮지 않음: " + " / ".join(kept[:6]) + " — 그 칸을 고치는 것이 맞으면 hwp_table_edit set_cells 로 그 칸을 짚는다") if kept else ""
        if not values:
            return "채웠다: 없음" + kept_txt + lab_txt + miss_txt
        # 사람과 같은 길 — 임대 확인·판 번호·알림(열린 편집 화면의 같은 칸에 바로) 뒤 한글 파일에 써 넣는다(고친 사람 AURA)
        done, held = ce.put(self.db, fid, ce.AGENT, values, base=self.base, client="aura-agent")
        if not done and not held:
            return "그런 필드가 없다 — hwp_fields 의 이름을 그대로 쓴다."
        if done:                                            # AURA 작성 표시는 실제로 쓴 칸에만(사람이 쥐어 못 쓴 칸에는 띄우지 않는다)
            self._mark(fid, done[-1])
            try:
                raw_ = Path(webhwp.get(self.db, fid)["path"]).read_bytes()
                for k in done:
                    sec_ = ww.section_of_field(raw_, k)
                    if sec_ and _same_box(raw_, sec_, k):
                        self.note_filled(fid, sec_)
            except Exception:
                pass
        self.writes += 1 if done else 0
        echo_txt = ""
        short = {k: values[k] for k in done if k.startswith("칸:")}
        if short:                                           # 같은 라벨을 따로 묻는 다른 표(신청서·현황표)의 빈 칸에도 같은 값
            from zzaimy.app import webhwp_edit_ops as _eo2
            box2: dict = {}

            def _echo(d: bytes):
                new_, dn_ = _eo2.echo_labels(d, short)
                box2["done"] = dn_
                return new_, "같은 라벨 칸에도 넣었다"
            try:
                out2 = _eo2.apply(self.db, self.base, fid, _echo)
                if box2.get("done") and not out2.startswith(("바꾸지 않았다", "바뀐 것이 없다")):
                    echo_txt = " · 같은 라벨의 다른 표 칸에도 넣음: " + ", ".join(f"{k.split(':', 1)[-1]}({', '.join(w[:2])})" for k, w in box2["done"].items())
            except Exception:
                pass
        where_txt = ""
        try:                                                # 표 안 칸은 어느 열에 들어갔는지 — 목표 열에 실적을 넣고도 몰랐다(11-23 녹화 11)
            from zzaimy.app import webhwp_edit_ops as _eo4
            raw_w = Path(webhwp.get(self.db, fid)["path"]).read_bytes()
            def _over(k: str) -> str:
                # 이미 값이 있던 칸을 다른 값으로 덮었으면 옛 값을 함께 보인다 — 45차 B 짧게(11-29): 달성치를 넣은 칸이 목표치 열이라
                # 목표 250 을 덮고, 되돌릴 값이 무엇이었는지 관찰에 없었다
                o_ = prev_txt.get(k, "")
                if not o_ or o_ == str(values.get(k, "")).strip() or "확인 필요" in o_ or _placeholder(o_):
                    return ""
                return f"(전에 있던 「{o_[:30]}」 을 덮었다)"
            ws_ = [f"{k.split(':', 1)[-1]} → {w}{_over(k)}" for k in done[:6] if k.startswith("칸:") for w in [_eo4.field_cell_where(raw_w, k)] if w]
            if ws_:
                where_txt = " · 넣은 자리: " + " / ".join(ws_) + " — 열이 맞는지 본다(다른 열이면 hwp_table_edit set_cells 로 그 열에 넣는다)"
            try:                                            # 계획 열에 집행 값을 넣은 꼴 — 채운 자리에서 짚는다(12-04 D 34차)
                doc_tw = _eo4._Doc(raw_w)
                ev_tw = " ".join(str(e or "") for e in (self.evidence() or []) if isinstance(e, str))
                tws_ = [x for x in (_eo4.twin_note(doc_tw, t_, ev_tw) for t_ in _eo4.list_tables(doc_tw)[:40]) if x]
                if tws_:
                    where_txt += " · " + " / ".join(tws_[:3])
            except Exception:
                pass
            # 천원·만원 단위 열에 원 단위 금액이 그대로 들어갔다 — 41차 B 짧게(11-28): 칸:강사료 에 11,400,000 이 집행액(천원) 열로 들어가고
            # 알림이 없어 세목별 집행액이 모두 천 배로 남았다(맞는 값 11,400). 고칠지는 모델이 정한다 — 바로 부를 인자를 보인다
            from decimal import Decimal as _D
            from zzaimy.verify.numbers import _fmt as _f, scaled_values as _sv
            ev_ = self._gate_evidence() or []
            money_ = set().union(*(_sv(e) for e in ev_ if e)) if ev_ else set()
            slips_ = {}
            for k in done[:12]:
                w_ = _eo4.field_cell_where(raw_w, k) if k.startswith("칸:") else ""
                mu_ = re.search(r"「[^」]*[(（]\s*(천원|만원|백만원)\s*[)）]」\s*열", w_ or "")
                v_ = re.fullmatch(r"\s*(\d{1,3}(?:,\d{3})+|\d{4,})\s*원?\s*", str(vals_in.get(k, "")))
                if mu_ and v_:
                    sc_ = {"천원": 1000, "만원": 10000, "백만원": 1000000}[mu_.group(1)]
                    d_ = _D(v_.group(1).replace(",", ""))
                    if d_ % sc_ == 0 and _f(d_) in money_:
                        slips_[k] = f"{int(d_ // sc_):,}"
            if slips_:
                where_txt += (" · [단위 셈 확인] " + ", ".join(f"{k.split(':', 1)[-1]} {vals_in[k]}" for k in slips_)
                              + f" 은(는) 근거의 원 단위 금액 그대로인데 열 머리가 {mu_.group(1) if mu_ else '천원'} 단위다 — 고치려면: hwp_fill "
                              + json.dumps({"values": {k.split(':', 1)[-1]: v for k, v in slips_.items()}}, ensure_ascii=False))
            moves_ = []
            for k in done[:12]:
                if k.startswith("칸:"):
                    mv_ = unit_column_move(_eo4.field_cell_pos(raw_w, k), str(vals_in.get(k, "")))
                    if mv_:
                        moves_.append(f"{k.split(':', 1)[-1]} 「{vals_in[k]}」 은 「{mv_['from']}」 열에 들어갔는데 단위가 같은 열은 「{mv_['to']}」 다 — "
                                      f"옮기려면: hwp_table_edit {json.dumps(mv_['args'], ensure_ascii=False)}")
            if moves_:
                where_txt += " · [열 단위 확인] " + " / ".join(moves_[:6])
        except Exception:
            pass
        return (f"채웠다: {', '.join(done) or '없음'}" + where_txt + echo_txt + kept_txt + lab_txt + miss_txt
                + (f" · 담당자가 지금 쓰는 칸이라 넣지 않음(끝나면 다시): {', '.join(held)}" if held else "")
                + (f" · 긴 글·표라 넣지 않음 — hwp_write(field=칸 이름)로: {', '.join(long_)}" if long_ else "")
                + (f" · 예시 글자라 넣지 않음(모르면 ask_user): {', '.join(fake)}" if fake else "")
                + (f" ·{bad}" if bad else "")
                + (f" ·{ask}" if ask else ""))

    def _place_in_form_table(self, fid: int, hit_: dict, rows: list, text: str, a: dict, by: str) -> str | None:
        """본문에 쓴 표를 같은 머리의 빈 서식 표에 넣을 인자를 만들어 제안한다(코드가 대신 넣지 않는다 — 어느 쪽이 맞는지는 27B 가 판단).
        11-23 14차: 서브가 계산한 표가 「서식 표가 비어 있다」 로 통째로 버려져 메인이 「확인 필요」 로 다시 채웠다 — 값을 잃지 않게
        서식 표 자리에 맞춘 set_cells 인자와 표를 뺀 글을 그대로 돌려줘, 받는 쪽이 한 걸음에 이어 부를 수 있게 한다. 자리를 못 맞추면 None."""
        from zzaimy.app import webhwp_edit_ops as _eo
        from zzaimy.app import webhwp_write as ww
        try:
            fit = _eo.fit_form_table(Path(webhwp.get(self.db, fid)["path"]).read_bytes(), hit_["no"], [[str(c) for c in r] for r in rows])
        except Exception:
            fit = None
        if not fit:
            return None
        rest: list[str] = []
        done_one = False
        for kind_, val_ in ww.parse_body(text):
            if kind_ == "table" and not done_one and isinstance(val_, list) and [[str(c) for c in r] for r in val_] == [[str(c) for c in r] for r in rows]:
                done_one = True
                continue
            if kind_ == "table" and isinstance(val_, list):
                rest.append("\n".join("| " + " | ".join(str(c) for c in r) + " |" for r in val_[:1] + [["---"] * len(val_[0])] + val_[1:]))
            elif kind_ == "diagram":
                rest.append("```도식\n" + str(val_) + "\n```")
            else:
                rest.append(str(val_))
        left = "\n\n".join(x for x in rest if x.strip())
        call = json.dumps({"table": hit_["no"], "op": "set_cells", **fit}, ensure_ascii=False)
        # 쓴 표의 머리줄이 서식 표 머리와 그대로 같으면 쓴 쪽이 이미 서식 표 꼴을 고른 것이다 — 그 뜻대로 서식 표에 넣고 글을 잇는다.
        # 머리가 일부만 맞을 때만 제안으로 돌린다(11-23 21차: 절마다 제안→다시 부르기로 두세 걸음씩 들어 걸음 한도에서 끝 절을 못 씀).
        _n = lambda c: re.sub(r"\s+", "", str(c))
        head_cells = [c for c in str(hit_.get("head") or "").split(" | ")]
        if rows and [_n(c) for c in rows[0]] == [_n(c) for c in head_cells[:len(rows[0])]]:
            from zzaimy.app import webhwp_edit_ops as _eo2
            res = _eo2.EditTools(self).run("hwp_table_edit", {"table": hit_["no"], "op": "set_cells", **fit})
            if not (res.startswith(("바꾸지 않았다", "쓰지 않았다", "넣지 않았다", "이 대화에")) or "근거에 없는 수치" in res[:200]):
                msg = (f"표 값은 머리가 같은 이 절의 서식 표 표{hit_['no']}에 넣었다: {res[:400]} "
                       "(서식과 다른 새 표가 맞았으면 hwp_undo 뒤 new_table: true 로 다시 쓴다)")
                if left.strip():
                    msg += " / 표 밖 글: " + self.write({**a, "text": left}, by=by)
                return msg
            return f"쓰지 않았다 — 머리가 같은 서식 표 표{hit_['no']}에 넣으려 했으나 막혔다: {res[:900]}"
        if left.strip():
            # 표 밖 글은 먼저 넣는다 — 머리가 일부만 맞는다고 글까지 통째로 거절하면 맡긴 절의 글이 다 버려졌다
            # (12-06 원인 분석: 12-01 특성화 판에서 서브 글 16번이 이렇게 막혀 핵심성과지표 1651자→160자)
            wrote_ = self.write({**a, "text": left}, by=by)
            if wrote_.startswith("「"):
                return (f"표 값은 아직 넣지 않았다 — 이 절의 빈 서식 표 표{hit_['no']}(「{hit_['head'][:40]}」)와 머리가 일부만 맞는다. 표 밖 글은 넣었다: {wrote_[:300]} "
                        f"/ 서식 표는 hwp_table_edit {call[:1800]} 로 채운다(서식 표의 머리·행 이름에 맞춘 자리, 수치 관문은 그대로). "
                        "서식과 다른 새 표가 맞으면 new_table: true 로 그 표만 다시 쓴다.")
        return (f"쓰지 않았다 — 이 절에 머리가 같은 빈 서식 표 표{hit_['no']}(「{hit_['head'][:40]}」)가 있다. 서식 표를 채우는 것이 맞으면 "
                f"① hwp_table_edit {call[:1800]} (서식 표의 머리·행 이름에 맞춘 자리, 수치 관문은 그대로) "
                + (f"② 표를 뺀 글은 hwp_write {{field: {a.get('field')!r}, text: …}} 로 — 글: 「{left[:600]}」 " if left.strip() else "")
                + "서식과 다른 새 표가 맞으면 new_table: true 로 다시 쓴다.")

    def _heading_slot(self, fid: int, f: dict, field: str) -> tuple[str, list[str]] | None:
        """「절:X」 필드가 없는데 본문에 같은 글의 번호 제목 문단(표 밖)이 있으면 그 뒤에 빈 절 필드를 만들어 저장한다(12-07 결과보고서 「4)」 절).
        (필드 이름, 같은 소제목을 이미 글에 단 절들) 또는 None. 이미 있는 필드면 None."""
        from zzaimy.app import webhwp_fields as wf
        try:
            data_ = Path(f["path"]).read_bytes()
            from zzaimy.app import webhwp_write as ww_
            if field in {x["name"] for x in ww_.fields(data_)}:   # 이 작업본 파일 기준(대화 상태 없이도)
                return None
            got = wf.add_heading_slot(data_, field[2:])
        except (OSError, KeyError, ValueError, zipfile.BadZipFile):
            return None
        if not got:
            return None
        data, name, dup = got
        webhwp.save(self.db, self.base, fid, data, user="AURA")     # 열린 화면이 새 필드를 가진 판을 다시 불러오게 알린다
        return name, dup

    def _write(self, a: dict, by: str = "메인") -> str:
        from zzaimy.app import webhwp_write as ww
        g = self._guard()
        if isinstance(g, str):
            return g
        fid, f = g
        field = str(a.get("field") or "").strip()
        text = str(a.get("text") or "").strip()
        field = self.resolve(field) or (field if field.startswith(("절:", "칸:", "표")) else "절:" + field)
        if not text:
            return "text 가 비었다."
        try:
            guide_ = (webhwp.meta(self.db, fid).get("guides") or {}).get(field, "") if self.db is not None else ""
        except Exception:
            guide_ = ""
        text = drop_guide_echo(text, guide_)
        if not text:
            return "쓰지 않았다 — 글이 그 절의 양식 작성 안내를 옮긴 것뿐이다. 안내는 문서에 넣지 않는다 — 안내가 시키는 내용(값·사진·표)을 근거로 채우거나, 근거가 없으면 비워 두고 끝맺음에 알린다."
        if re.fullmatch(r"표\s*\d+\s*[:：]\s*\d+\s*,\s*\d+", field):
            # 칸 번호는 절 필드가 아니다 — 그 칸 쓰기(hwp_table_edit set_cells)로 그대로 넘긴다. 12-06 운영 300요청: 거절 글이 맞는 호출을
            # 적어 주는데도 54요청이 한 걸음씩 더 썼다. 넘기는 길은 표 고치기 도구 실행부(EditTools.run) 그대로라 수치 관문·서술형 안내
            # (free_form_note)·표 검사가 모두 돈다. 칸 글에는 마크다운 표가 들어가지 않으니 표가 섞인 글은 지금처럼 안내만 한다
            from zzaimy.app.delegate import strip_reasoning
            text_c = strip_reasoning(text).strip()
            if text_c and not any(k_ == "table" for k_, _v in ww.parse_body(text_c)):
                from zzaimy.app import webhwp_edit_ops as _eo_c
                t_c, r_c, c_c = re.findall(r"\d+", field)
                et_ = getattr(self, "edit_tools", None) or _eo_c.EditTools(self)
                res_c = et_.run("hwp_table_edit", {"table": int(t_c), "op": "set_cells", "start": [int(r_c), int(c_c)],
                                                   "values": [[text_c]], "overwrite": True})
                if res_c.startswith(("바꾸지 않았다", "바뀐 것이 없다", "넣지 않았다", "쓰지 않았다", "이 대화에", "모르는", "작업본 파일", "공통 양식")):
                    return res_c + f" (「{field}」 은 절 필드가 아니라 표 칸이라 hwp_table_edit set_cells 로 넣으려 했다)"
                return f"「{field}」 은 절 필드가 아니라 표 칸이라 그 칸에 hwp_table_edit set_cells 로 넣었다 — 결과: " + res_c
            try:
                names_ = [x["name"] for x in self._fields() if x["kind"] == "절"]
            except Exception:
                names_ = []
            return missing_section_note(field, names_, self.number_hint(field))
        if field.startswith("절:") and not a.get("_slot_made"):
            made_ = self._heading_slot(fid, f, field)
            if made_:
                name_, dup_ = made_
                res_ = self.write({**a, "field": name_, "_slot_made": True}, by=by)
                note_ = (f" [절 자리 만듦] 양식의 「{name_[2:]}」 제목 아래 절 필드가 없어 그 제목 바로 뒤에 새로 만들었다(이 필드 이름으로 쓴다).")
                if dup_:
                    note_ += (f" 「{'」·「'.join(d_.removeprefix('절:') for d_ in dup_)}」 절 글에도 같은 소제목 「{name_[2:]}」 이 있다 — "
                              "그 글은 건드리지 않았다. 되풀이면 그 절에서 덜어 낸다.")
                return res_ + note_
        pick = self.place_check(field, a)                   # 같은 이름 칸(#n) 가운데 요청한 절 아래 것인가, 서식에 없는 소제목인가
        if pick.startswith("쓰지 않았다"):
            return pick
        field = pick or field
        if field.startswith("절:") and not a.get("new_table"):
            # 이 절에 같은 머리의 빈 서식 표가 있으면 표를 새로 붙이지 않고 그 서식 표에 넣게 한다(11-13 6차: 3-1·3-3 서식 표가 빈 채 새 표가 붙음)
            try:
                from zzaimy.app import webhwp_edit_ops as _eo3
                raw_ = Path(f["path"]).read_bytes()
                blocks_ = ww.parse_body(text)
                parts_ = iter(_eo3.table_parts(blocks_))      # 표마다 글에서 그 표 위 소제목 번호(이은 글의 제 자리 표는 되풀이 아님)
                for kind_, val_ in blocks_:
                    part_ = next(parts_, "") if kind_ == "table" else ""
                    if kind_ == "table" and isinstance(val_, list) and val_:
                        hit_ = _eo3.form_table_for(raw_, field, [[str(c) for c in r] for r in val_], part=part_)
                        dup_ = None if hit_ else _eo3.same_table_elsewhere(raw_, field, [[str(c) for c in r] for r in val_])
                        if hit_ and hit_.get("same"):
                            dup_, hit_ = {"no": hit_["no"], "section": field}, None   # 이 절에 이미 채운 같은 표 — 되풀이(아래 겹친 표 처리)
                        emp_ = None if hit_ or dup_ else _eo3.empty_form_elsewhere(raw_, field, [[str(c) for c in r] for r in val_])
                        col_ = None if hit_ or dup_ or emp_ else _eo3.columns_form_elsewhere(raw_, field, [[str(c) for c in r] for r in val_])
                        if col_:
                            # 막지 않고 알린다 — 요약 절의 비목·금액 표처럼 일부러 다른 절 표와 열이 겹치는 표도 있다. 판단은 에이전트
                            self._col_note = (f" [서식 표 확인] 이 표의 열({'·'.join(col_['common'][:4])})이 「{str(col_['section']).removeprefix('절:')}」 의 "
                                              f"빈 서식 표 표{col_['no']}({col_['head']})와 겹친다 — 같은 값(예: 참여 학생 명단)이면 그 서식 표에도 "
                                              f"hwp_table_edit set_cells 로 넣고, 이 절의 표가 되풀이일 뿐이면 지운다.")
                        if emp_:
                            return (f"쓰지 않았다 — 하위 절 「{str(emp_['section']).removeprefix('절:')}」 에 첫 열이 같은 빈 서식 표 표{emp_['no']}"
                                    f"({emp_['head']})가 있다 — 작년 짜임의 그 표가 이 값의 자리다. 값은 hwp_table_edit set_cells 로 표{emp_['no']}의 열 머리에 "
                                    "맞춰 넣고, 이 절에는 글만 쓴다(그 표와 다른 새 표가 꼭 필요하면 new_table: true 로 다시 쓴다).")
                        if dup_ and by == "서브" and not a.get("_dup_dropped"):
                            # 서브는 거절을 받아 고쳐 쓸 수 없다 — 글 전체(5분 넘게 쓴 것)를 버리지 말고 겹친 표만 「표N 참조」 로 바꿔 쓴다
                            # (12-22 v4 요청 21: 같은 까닭으로 두 번 막혀 12분)
                            # 본문에 남는 말은 읽는 사람이 찾을 수 있는 이름으로 — 「표69」 는 편집기 안쪽 번호라 문서의 <표 N> 제목과 달라
                            # 읽는 사람은 찾지 못했다(12-27 v4 1227 요청 21 「(표69 참조)」). 같은 절이면 「위 표」, 다른 절이면 그 절 제목
                            sec_ = re.sub(r"#\d+$", "", str(dup_.get("section") or "").removeprefix("절:")).strip()
                            ref_ = "(위 표 참조)" if dup_.get("section") == field or not sec_ else f"(「{sec_}」의 표 참조)"
                            cut_ = drop_md_table(text, [[str(c) for c in r] for r in val_], ref_)
                            if cut_ != text:
                                res_ = self.write({**a, "field": field.removeprefix("절:"), "text": cut_, "_dup_dropped": True}, by=by)
                                return res_ + (f" [겹친 표 뺌] 머리·행 이름이 같은 표가 이미 표{dup_['no']}"
                                               f"({_sec_label(dup_['section'])})에 있어 이 절에서는 그 표를 빼고 「{ref_}」 로 썼다.")
                        if dup_:
                            return (f"쓰지 않았다 — 머리·행 이름이 같은 표가 이미 표{dup_['no']}({_sec_label(dup_['section'])})에 채워져 있다. "
                                    "이 절에는 같은 표를 되풀이하지 않고 글로 그 표를 가리키거나 이 절에 맞는 내용만 쓴다"
                                    "(같은 표가 꼭 이 절에도 있어야 하면 new_table: true 로 다시 쓴다).")
                        if hit_:
                            placed = self._place_in_form_table(fid, hit_, val_, text, a, by)
                            if placed:
                                return placed
                            # 서식 표 자리를 못 맞췄다 — 그 표만 빼고 글은 넣고, 표는 set_cells 로 채우라고 알린다(통째 거절하면 맡긴 글이 버려졌다, 12-06)
                            rest_, skip_ = [], [[str(c) for c in r] for r in val_]
                            for k2_, v2_ in ww.parse_body(text):
                                if k2_ == "table" and isinstance(v2_, list) and skip_ is not None and [[str(c) for c in r] for r in v2_] == skip_:
                                    skip_ = None                       # 그 표 하나만 뺀다
                                    continue
                                if k2_ == "table" and isinstance(v2_, list) and v2_:
                                    rest_.append("\n".join("| " + " | ".join(str(c) for c in r) + " |" for r in v2_[:1] + [["---"] * len(v2_[0])] + v2_[1:]))
                                elif k2_ == "diagram":
                                    rest_.append("```도식\n" + str(v2_) + "\n```")
                                else:
                                    rest_.append(str(v2_))
                            left_ = "\n\n".join(x for x in rest_ if x.strip())
                            wrote_ = ""
                            if left_.strip() and left_.strip() != text.strip():
                                wrote_ = self.write({**a, "text": left_}, by=by)
                                if wrote_.startswith("「"):
                                    return (f"표 값은 아직 넣지 않았다 — 이 절에 머리가 같은 서식 표 표{hit_['no']}(「{hit_['head']}」, 채움 {int(hit_['fill'] * 100)}%)가 비어 있다. "
                                            f"표 밖 글은 넣었다: {wrote_[:300]} / 표 값은 hwp_table_edit set_cells 로 표{hit_['no']}에 넣는다(행이 모자라면 늘어난다). "
                                            "서식 표와 다른 새 표가 꼭 필요하면 new_table: true 로 그 표만 다시 쓴다.")
                            # 표 밖 글이 다른 관문에 막혔으면 그 까닭도 — 「서식 표가 비어 있다」 만 받아 같은 글을 다시 써 같은 관문에 또 막혔다
                            # (12-24 v4 회차 요청 32: 서브 307초 뒤 메인이 다시 쓰다 「다른 절과 거의 같은 줄」 로 막힘)
                            why_ = (f" 표 밖 글도 막혔다: {wrote_[:500]}" if wrote_ and not wrote_.startswith("「") else "")
                            return (f"쓰지 않았다 — 이 절에 머리가 같은 서식 표 표{hit_['no']}(「{hit_['head']}」, 채움 {int(hit_['fill'] * 100)}%)가 비어 있다. "
                                    f"표 값은 hwp_table_edit set_cells 로 표{hit_['no']}에 넣고(행이 모자라면 늘어난다), 글만 hwp_write 로 쓴다. "
                                    "서식 표와 다른 새 표가 꼭 필요하면 new_table: true 로 다시 쓴다." + why_)
            except Exception:
                pass
        new_part = None                                      # 덧붙일 때 관문은 새 글만 본다 — 절에 이미 있는 글(도식을 글로 읽은 「- STEP 1 | … | …」 등)로
                                                             # 덧붙이기가 다섯 번 막히고 앞 소제목의 줄을 지웠다(12-24 v4 회차 요청 14)
        if a.get("append") and field.startswith("절:"):      # 앞에 쓴 글 뒤에 덧붙이기 — 절은 통째로 다시 쓰므로 지금 글을 앞에 둔다
            prev = self.current_body(field).strip()
            if prev and not _wb.PLACEHOLDER.fullmatch(prev) and prev not in ("본문 입력",):
                # 덧붙일 글이 이 절에 이미 있는 소제목(「1.2.」)으로 시작하면 그 덩이를 바꾼다 — 끝에 또 붙여 1.2 가 셋이 되고 표도 겹쳐
                # 지우는 데 20걸음을 썼다(12-22 v4 요청 10). 번호가 두 단계 이상인 소제목만(「1.」「가.」 는 다른 뜻일 수 있다)
                from zzaimy.app import delegate as _dg
                first_ = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
                num_ = _dg.part_num(first_)
                # 첫 줄이 아닌 자리에 이 절에 이미 있는 소제목 줄이 들었으면 쓰지 않고 돌려준다 — 표 캡션으로 시작한 덧붙이기 글 중간에
                # 「1.2.」 덩이를 통째로 다시 넣어 1.2 가 둘이 되었다(12-28 v4 1229 요청 10). 자리는 코드가 정하지 않고 모델이 고른다
                dup_ = _dup_subheads(prev, text, num_ if num_ and "." in num_ and _subhead_re(num_).search(prev) else "")
                if dup_:
                    return ("쓰지 않았다 — 덧붙일 글 안에 이 절에 이미 있는 소제목 줄이 들었다: "
                            + "·".join(f"「{x[:40]}」" for x in dup_[:4])
                            + " — 그대로 붙이면 같은 소제목 덩이가 둘이 된다. 그 소제목 글을 고치려면 hwp_revise {field, instruction} 로, "
                            "그 덩이를 통째로 바꾸려면 글을 그 소제목 줄로 시작해 append: true 로 다시 쓰고(그 덩이만 바뀐다 — 한 번에 소제목 하나), "
                            "새 내용만 더하려면 소제목 줄 없이 덧붙인다.")
                new_part = text
                if num_ and "." in num_ and any(re.match(rf"\s*{re.escape(num_)}\.?(?:\s|$)", ln) for ln in prev.split("\n")):
                    text = _dg.merge_part(prev, first_, text)
                else:
                    text = prev + "\n\n" + text
        elif field.startswith("절:") and by == "메인":
            # 글이 있는 절을 절반 넘게 줄여 덮어쓰면 한 번 알린다 — hwp_write 는 칸 전체를 바꾼다(12-12 v4 회차 12 요청 19: 1.2.2 본문이
            # 「… — 아래 1) 참조」 한 줄로 덮였다). 같은 호출을 다시 부르면 쓴다
            try:
                old_ = self.current_body(field).strip()
            except Exception:
                old_ = ""
            new_len, old_len = len(re.sub(r"\s+", "", text)), len(re.sub(r"\s+", "", old_))
            warned_ = self.__dict__.setdefault("_shrink_warned", set())
            key_ = (field, new_len)
            shrink_ok = bool(re.search(r"줄여|줄이|짧게|요약|간단히|간추|빼 줘|빼고|덜어|압축", getattr(self, "request", "") or ""))
            if old_len >= 400 and new_len < old_len * 0.5 and key_ not in warned_ and not shrink_ok:
                warned_.add(key_)
                return (f"쓰지 않았다 — 「{field.removeprefix('절:')}」 에는 지금 글 {old_len}자가 있는데 {new_len}자로 덮어쓴다(hwp_write 는 칸 전체를 바꾼다). "
                        "뒤에 덧붙이려면 append: true, 일부만 고치려면 hwp_revise {field, instruction} 나 hwp_replace 로 한다. "
                        "정말 줄여 바꿀 거면 같은 호출을 한 번 더 부른다.")
        if field.startswith("입력:"):
            return "쓰지 않았다 — 「입력:」 은 사람 칸(날짜·서명·결재)이다. ask_user 로 물어 받은 값을 hwp_fill(from_user: true)로 넣는다."
        # 근거 묶음의 머리 이름(묶음 결과·실적 장부·실적 집계)을 출처로 적은 괄호는 뺀다 — 문서 이름이 아니다(11-23 녹화 09: 「(출처: 묶음 결과)」)
        text = re.sub(r"\s*[(（]\s*(?:출처|근거)\s*[:：]\s*(?:모은\s*)?(?:묶음\s*결과|실적\s*장부|실적\s*집계|집계\s*결과)\s*[)）]", "", text)
        # 서브가 근거 번호로 단 꼬리표(「[근거 3]」「[근거 9][근거 3]」「[근거 2, 5]」)는 문서 글이 아니다 — 회차 12 작업본에 39곳 남았다(12-12 쪽 그림 점검)
        text = re.sub(r"[ \t]*\[근거\s*\d+(?:\s*[,·~\-–]\s*\d+)*\]", "", text)
        # 「- (1)」「• 가)」 — 붙임표·점과 번호가 겹친 줄은 번호만 남긴다(12-13 회차 12 요청 38 검수)
        text = re.sub(r"(?m)^([ \t]*)[-•·▪]\s+(?=(?:\(\d{1,2}\)|\d{1,2}\)|[가-하]\)|\([가-하]\)|[①-⑳])\s)", r"\1", text)
        text = ww.drop_heading_echo(ww.drop_double_markers(text), field)            # 절 머리와 같은 첫 줄은 빼고 넣는다(번호만 다른 「1. 제목」 도)
        if field.startswith("절:"):
            text = self._unify_numbering(fid, text, field)   # 한 문서 안 항목 부호를 하나로(첫 절이 정한 꼴, 11-10)
            text = self._unify_subheads(fid, text)
            try:                                             # 문서에 이미 있는 사람·라벨 칸(기안자·결재권자 …)을 머리로 쓴 본문 표는 넣지 않는다
                text = ww.drop_field_tables(text, [x["name"].split(":", 1)[-1] for x in self._fields() if x["kind"] in ("입력", "칸")])
            except Exception:
                pass
        from zzaimy.app.delegate import strip_reasoning
        text = strip_reasoning(text).strip()                # 본문에 섞인 영어 생각 줄 — 메인·서브 모든 쓰기가 지나는 이 자리에서(10-28)
        text = tidy_lines(text)
        text = self._table_refs(fid, text)
        if not text:
            return "text 가 생각 글뿐이었다 — 문서에 넣을 본문만 다시 쓴다."
        self.__dict__["_kid_cut_note"] = ""
        if by == "서브" and field.startswith("절:"):
            # 서브는 거절을 받아 고쳐 쓸 수 없다 — 상위 절 개요에 하위 절(칸이 따로 있음) 제목부터 내용을 함께 쓰면 글 전체(9분 작성)가
            # 버려지고 메인이 다시 썼다(12-24 v4 회차 요청 26). 첫 하위 절 제목 줄부터는 떼고 머리 내용만 넣는다(하위 절은 제 칸에서 따로 쓴다)
            text, self.__dict__["_kid_cut_note"] = self.cut_child_part(field, text)
        with _stage("쓰기 · 관문"):
            gate_text = text
            if new_part is not None:
                gate_text = tidy_lines(strip_reasoning(new_part).strip()) or text
            why = self.room_problem(field, text) or self.gate(gate_text, by=by)   # 자리(안내 상자·짧은 값 칸) 먼저, 그다음 본문 관문. by 는 코드가 정한다
        if why and why.startswith("근거에 없는 수치") and by in ("메인", "서브"):   # 시연·MCP 는 제 고쳐 쓰기·막힌 까닭을 그대로
            # 서브가 쓴 글(절 맡기기)은 메인이 직접 고칠 수 없어 처음 막힐 때 바로 — 메인 글은 한 번은 스스로 고칠 기회를 준다
            text2, masked = self._mask_after_repeat(field, text, why, first=(by == "서브"))
            if masked:
                with _stage("쓰기 · 관문"):
                    why2 = self.room_problem(field, text2) or self.gate(text2, by=by)
                if not why2:
                    text, why = text2, None
                    self.__dict__["_num_masked"] = masked
        if why:
            return "쓰지 않았다 — " + why
        if by in ("메인", "서브") and field.startswith("절:"):
            drift_ = self._drift_note(field, text)
            if drift_:
                return drift_
        if by in ("메인", "서브") and field.startswith("절:") and field not in self.repeat_notes:
            # 다른 절과 같은 문장을 여럿 되풀이했으면 한 번 돌려준다(막지는 않는다 — 같은 field 로 다시 쓰면 그대로 넣는다).
            # 서브 글도 — 알림만 주던 때 과제마다 같은 대외 배경 문단이 붙어 문서에 5번 되풀이됐다(12-28 v4 1229 요청 21).
            # 서브는 이 까닭을 받아 delegate._repair 로 한 번 고쳐 쓰고, 두 번째 쓰기는 그대로 넣는다
            try:
                with _stage("쓰기 · 되풀이 점검"):
                    reps = self.repeat_lines(field, text, Path(f["path"]).read_bytes())
            except OSError:
                reps = []
            if len(reps) >= REPEAT_COUNT:
                self.repeat_notes.add(field)
                return (f"쓰지 않았다 — 다른 절에 이미 있는 문장과 거의 같은 줄 {len(reps)}개: " + " / ".join(reps[:4])
                        + " — 이 절에서만 할 말(이 절의 프로그램·실적·표)을 중심으로 고쳐 쓴다. 기간·장소·참가 인원·목적 같은 공통 개요는 "
                          "앞 절에 있으니 빼거나 한 줄로 줄인다. 꼭 그대로 둬야 하면 같은 field 로 다시 쓰면 이번에는 넣는다.")
        from zzaimy.app import webhwp_coedit as ce
        who = ce.holder(self.db, fid, field)
        if who and who != ce.AGENT:
            return f"쓰지 않았다 — {who} 님이 지금 「{field}」 칸을 쓰는 중이다. 다른 절을 먼저 쓰고 나중에 다시 한다."
        m = webhwp.meta(self.db, fid)
        written = m.get("written") or {}
        self._mark(fid, field)
        from zzaimy.app import webhwp_dress
        box_quiet = False
        if not written.get(field) and field.startswith("절:"):
            try:                                             # 절 제목 아래 빈 작성 상자 — 본문이 그 자리에 들어가므로 처음 쓰기 전에 뗀다(8차 4-4)
                raw0 = Path(f["path"]).read_bytes()
                raw1, box_ = ww.drop_empty_box(raw0, field)
                if box_:
                    # 조용히 저장하고 알림은 한 번만: 바로 뒤 표째 저장이 다시 알려 열린 화면이 문서를 두 번 통째로 다시 열었다(12-07 깜빡임)
                    webhwp.save(self.db, self.base, fid, raw1, user="AURA", quiet=True)
                    box_quiet = True
            except (OSError, KeyError, zipfile.BadZipFile):
                pass

        def _late_announce() -> None:                      # 표째 저장 없이 끝나는 길: 상자를 뗀 판을 열린 화면에 한 번 알린다
            if box_quiet:
                webhwp.announce(self.db, fid, user="AURA")
        with _stage("쓰기 · 흘려 쓰기"):
            plain_ = not written.get(field) and self._stream_plain(fid, field, text)   # 글만 든 절 — 사람이 칠 때와 같은 칸 길로(앞서 칸 밖에 쓴 표가 없을 때)
        if plain_:
            _late_announce()
            with _stage("쓰기 · 뒷점검"):
                return self._after_write(fid, field, text, written, [], by)
        if not written.get(field):                          # 표·상자 든 절 — 글을 먼저 칸 길로 흘려 보이고, 아래에서 표째 다시 넣는다(11-09)
            with _stage("쓰기 · 흘려 보기"):
                self._stream_preview(fid, field, text)
        lost_pics = lost_tbls = 0
        try:
            raw = Path(f["path"]).read_bytes()
            have = ww.field_values(raw)
            # 이 절의 이어 쓰기 필드(표 뒤 글)도 다시 쓰면 바뀐다 — 사람이 쥔 것이 있으면 쓰지 않는다
            held = next((w for k in have if ww.is_cont(k) and ww.section_of(k) == field
                         and (w := ce.holder(self.db, fid, k)) and w != ce.AGENT), None)
            if held:
                _late_announce()
                return f"쓰지 않았다 — {held} 님이 지금 「{field}」 의 이어 쓰기 칸을 쓰는 중이다. 다른 절을 먼저 쓰고 나중에 다시 한다."
            others = [v for k, v in have.items() if ww.section_of(k) != field]
            items, look = webhwp_dress.dress_items(ww.parse_body(text), others)   # 참고 상자(> 줄)·표 제목(<표> 줄)은 꾸밈 스타일로
            with _stage("쓰기 · 채우기"):
                from zzaimy.app import webhwp_style as _wst
                _wst.diagram_fails_reset()
                data, put = ww.write_section(raw, field, items, written)
            try:
                if pics_in_section(raw, field) > pics_in_section(data, field) and \
                        not re.search(r"(?:그림|도식|사진)[^.\n]{0,12}(?:빼|지워|없애|삭제)", getattr(self, "request", "") or ""):
                    data, _ = restore_lost_pics(raw, data, field)
                lost_pics = max(0, pics_in_section(raw, field) - pics_in_section(data, field))
                lost_tbls = max(0, pics_in_section(raw, field, "tbl") - pics_in_section(data, field, "tbl"))
            except Exception:
                lost_pics = lost_tbls = 0
            from zzaimy.app import webhwp_profile as _wp2
            with _stage("쓰기 · 서식 손질"):
                data = _wp2.plain_runs(data, put, [field])              # 서식 규격: 쓴 글은 본문 꼴(검정·기울임 없음) — 견본 글 꼴을 물려받지 않게
                data = webhwp_dress.apply(data, put, look, field)
                data = _house_tables(data, put)
            # 다 쓴 절(이번 절과 앞서 흘려 쓴 절)의 작성방법 안내 상자는 같은 저장에서 뗀다 — 결과보고서에 안내 줄이 남던 것(11-10)
            with _stage("쓰기 · 안내 떼기"):
                data, guides = ww.drop_guides(data, [k for k, v in ww.field_values(data).items() if str(v).strip()])
        except KeyError:
            _late_announce()
            names = [x["name"] for x in self._fields() if x["kind"] == "절"]
            return missing_section_note(field, names, self.number_hint(field))
        with _stage("쓰기 · 저장"):
            # 절 쓰기도 되돌리기 목록에 — 없으면 hwp_undo 가 이 쓰기가 아니라 그 앞 표 고침 판까지 돌아가 앞서 고쳐 쓴 글도 날아갔다
            # (12-29 v4 1230 요청 10: 덧붙이기 뒤 「통째로 되돌리려면 hwp_undo」 를 따랐더니 요청 9 끝 판으로)
            from zzaimy.app import webhwp_edit_ops as _eo_u
            _eo_u.push_undo(self.db, self.base, fid)
            webhwp.save(self.db, self.base, fid, data, user="AURA")
        self._keep_guides(fid, guides)
        # 절 필드와 이어 쓰기 필드의 글을 칸 글 표에 — 써 넣기(overlay)가 AURA 글을 옛 글로 되돌리지 않고, 다시 불러온 편집 화면의
        # 칸 글이 표와 같게(지문 대조가 서로 덮지 않게). 이번에 없어진 이어 쓰기 필드의 줄은 지운다
        vals = ww.field_values(data)
        mine = {k: v for k, v in vals.items() if ww.section_of(k) == field}
        if mine:
            ce.put(self.db, fid, ce.AGENT, mine, client="aura-agent")
        ce.forget(self.db, fid, [k for k in ce.state(self.db, fid, with_text=False)
                                 if ww.is_cont(k) and ww.section_of(k) == field and k not in vals])
        with _stage("쓰기 · 뒷점검"):
            res_w = self._after_write(fid, field, text, written, put, by, data)
        if lost_pics and not re.search(r"(?:그림|도식|사진)[^.\n]{0,12}(?:빼|지워|없애|삭제)", getattr(self, "request", "") or ""):
            # 절을 통째로 다시 쓰면 그 절에 있던 그림·도식도 바뀐다 — 새 글에 없으면 사라진다. 12-25 v4 1224b 요청 10: 1.2 를 보완하며
            # 요청 9 에 넣은 1.2 도식이 조용히 빠졌다. 막지 않고 알린다(지우려던 것일 수 있다)
            res_w += (f" [그림 빠짐] 이 쓰기로 이 절에 있던 그림·도식 {lost_pics}개가 빠졌다 — 남겨야 하면 hwp_diagram(```도식 내용은 근거로)이나 "
                      "hwp_picture 로 다시 넣는다(통째로 되돌리려면 hwp_undo).")
        if lost_tbls and not re.search(r"표[^.\n]{0,12}(?:빼|지워|없애|삭제|합쳐|하나로)", getattr(self, "request", "") or ""):
            # 12-25 v4 1224b 요청 13: 2.2 를 이어 쓰며 2.1 목표 표가 조용히 사라졌다 — 막지 않고 알린다
            res_w += (f" [표 빠짐] 이 쓰기로 이 절의 표가 {lost_tbls}개 줄었다 — 다른 소제목의 표였으면 hwp_undo 로 되돌리고 "
                      "그 소제목 글·표를 남긴 채 다시 쓴다(일부러 줄인 것이면 그대로 둔다).")
        return res_w

    def cross_fill(self) -> str:
        """표 사이 같은 값 맞추기(table_consistency) — 절을 나눠 쓴 뒤 한 표에만 「확인 필요」로 남은 같은 행·열 칸을 문서 안 값으로.
        채운 것과 남은 칸을 짧게 돌려준다(남은 칸은 근거를 다시 찾거나 담당자에게 물을 재료). 바꿀 것이 없으면 빈 글."""
        from zzaimy.app import table_consistency as tc
        from zzaimy.app import webhwp_coedit as ce
        from zzaimy.app import webhwp_write as ww
        fid = self.fid()
        f = webhwp.get(self.db, fid) if fid else None
        if not f or webhwp.read_only(self.db, fid):
            return ""
        try:
            raw = Path(f["path"]).read_bytes()
            data, filled, left = tc.cross_fill(raw)
        except Exception:
            return ""
        if filled:
            webhwp.save(self.db, self.base, fid, data, user="AURA")
            before, after = ww.field_values(raw), ww.field_values(data)
            changed = {k: v for k, v in after.items() if before.get(k) != v}
            if changed:                                     # 칸 글 표도 새 글로 — 써 넣기가 옛 「확인 필요」로 되돌리지 않게
                ce.put(self.db, fid, ce.AGENT, changed, client="aura-agent")
        parts = []
        if filled:
            parts.append("다른 표의 같은 행·열 값으로 채운 칸: " + "; ".join(filled[:8]))
        if left:
            parts.append("아직 「확인 필요」인 표 칸: " + "; ".join(left[:8]) + (" 외" if len(left) > 8 else "")
                         + " — 근거에 있으면 hwp_fill·hwp_write 로 채우고, 없으면 끝에 담당자에게 묻는다.")
        return "\n".join(parts)

    def form_source_titles(self) -> list[str]:
        """이 작업본을 연 양식 문서(지난 결과보고서 등, 출처 「doc:N」)의 제목 — 그 문서의 값은 이 해의 값이 아니다."""
        fid = self.fid()
        try:
            src = str(webhwp.meta(self.db, fid).get("source") or "") if fid else ""
        except Exception:
            src = ""
        m = re.match(r"(?:doc:|양식:doc-)(\d+)", src)
        if not m:
            return []
        try:
            d = next((x for x in self.project_docs() or [] if int(x["id"]) == int(m.group(1))), None)
        except Exception:
            d = None
        if not d:
            try:
                d = self.db.get_document(int(m.group(1)))
            except Exception:
                d = None
        t = storage.title_of(str((d or {}).get("filename") or (d or {}).get("title") or ""))
        return [t] if t else []

    def refill_known(self, texts: list[str]) -> str:
        """「확인 필요」 로 남은 칸(요약 칸 행사명·장소 등)을 맡겨 쓰기 근거·본문에서 알게 된 값으로 다시 채운다(label_values).
        값이 하나뿐인 라벨만, 양식 문서의 값은 빼고, 넣기는 hwp_fill 과 같은 관문으로. 채운 것이 없으면 빈 글."""
        from zzaimy.app import label_values as lv
        if not self.fid():
            return ""
        try:
            fields = self._fields()
        except Exception:
            return ""
        if not any(x.get("kind") == "칸" and "확인" in str(x.get("text") or "") for x in fields):
            return ""
        keys = [lv._key(lv.norm(t)) for t in self.form_source_titles()]

        def skip(title: str) -> bool:
            k = lv._key(lv.norm(title))
            return bool(k) and any(x and (x in k or k in x) for x in keys)
        vals = lv.refill(fields, texts, skip)
        if not vals:
            return ""
        r = self.fill({"values": vals})
        if not r.startswith("채웠다") or r.startswith("채웠다: 없음"):
            return ""
        return "근거에서 알게 된 값으로 「확인 필요」 칸을 다시 채웠다 — " + r

    STREAM_PACE, STREAM_CPS, STREAM_MAX_S = 0.12, 32, 20.0   # 흘려 쓰기 — 0.12초마다, 초당 약 32자(눈으로 따라 읽히게), 긴 절도 20초 안에

    def _stream_plain(self, fid: int, field: str, text: str) -> bool:
        """표·상자·도식 없는 글만 든 절은 파일을 통째로 다시 저장하지 않고 칸 공동 편집 길로 조금씩 보낸다(10-26).
        통째 저장은 열린 화면이 모두 새 판을 다시 불러와 다 된 글이 한순간에 뜨고(「AURA가 불러오는 거 띡 하고 말잖아」)
        그동안 사람 입력이 멈췄다. 칸 길이면 세 화면에서 AURA 가 써 내려가는 것이 보이고 사람은 다른 칸을 계속 쓴다."""
        from zzaimy.app import webhwp_coedit as ce
        from zzaimy.app import webhwp_write as ww
        items = ww.parse_body(text)
        if not items or any(k != "text" for k, _ in items):
            return False
        from zzaimy.app import webhwp_dress as _wd
        if any(_wd._BOX.match(ln) or _wd._CAP.match(ln) for _, v in items for ln in str(v).split("\n")):
            return False                                    # 「> 」 상자·「<표>」 제목 줄은 꾸밈 길로 — 칸 길로 흘리면 날글자로 남았다(12-07 캡스톤 5절)
        if any(ww.marker_level(ln) is not None for _, v in items for ln in str(v).split("\n")):
            return False                                    # 개조식(1.·가.·1) …) 절은 단계 들여쓰기·문단 간격이 든 표째 쓰기로(11-09)
        raw = Path(webhwp.get(self.db, fid)["path"]).read_bytes()
        have = ww.field_values(raw)
        if field not in have or any(ww.is_cont(k) and ww.section_of(k) == field for k in have):
            return False
        body = ce.norm("\n".join(str(v) for _, v in items))
        # 놓을 때 써 넣기 예약(base)은 하지 않는다 — 아래에서 바로 써 넣는다. 예약 타이머가 다음 쓰기(표째 저장)와 엇갈려 옛 칸 글을
        # 파일에 덮던 경합(병렬 시험에서 가끔 실패하던 것, 11-10)
        st = ce.SectionStream(self.db, fid, field, base=None)
        if not st.ok:
            return False
        try:
            step = max(round(self.STREAM_CPS * self.STREAM_PACE), -(-len(body) * self.STREAM_PACE // self.STREAM_MAX_S))
            if not self._watched(fid):
                step = len(body)                          # 문서를 연 사람이 없으면 천천히 보일 까닭이 없다 — 같은 칸 길로 한 번에(12-22)
            last = 0.0
            for i in range(int(step), len(body), int(step)):
                st.write(body[:i])
                if time.time() - last > 1.0:               # 「AURA 쓰는 중」 표시는 1초에 한 번이면 된다(DB·알림 줄 아끼기)
                    self._mark(fid, field)
                    last = time.time()
                time.sleep(self.STREAM_PACE)
            ok = st.write(body)
        finally:
            st.close()
        if ok:
            ce.commit_now(self.db, self.base, fid)         # 파일에도 바로 — 다음 도구·내려받기가 옛 글을 읽지 않게
        return bool(ok)

    PREVIEW_MAX_S = 12.0

    def _watched(self, fid: int) -> bool:
        """사람이 이 문서를 기안기로 열어 두었나(살아 있는 창 — AURA 자신은 빼고). 확인하지 못하면 연 것으로 본다(예전처럼 흘려 쓰기)."""
        from zzaimy.app import webhwp_coedit as ce
        try:
            return any(w.get("user") != ce.AGENT for w in ce.windows(self.db, fid))
        except Exception:
            return True

    @staticmethod
    def preview_text(text: str) -> str:
        """흘려 쓰기 판 — 글은 항목 깊이만큼 앞을 띄워(곧 들어갈 문단 모양과 비슷하게), 표는 넣지 않는다(칸을 띄어 이은 줄이
        표 위에 평문으로 보였다가 표로 바뀌어 지저분했다 — 11-09 시연). 표는 바로 뒤 표째 저장에서 제자리에 들어간다."""
        from zzaimy.app import webhwp_write as ww
        lines = []
        for k, v in ww.parse_body(text):
            if k == "text" and isinstance(v, str):
                lines += [x for x in v.split("\n") if x.strip()]
            elif k == "diagram" and isinstance(v, str):
                lines += [x for x in re.sub(r"^```\S*\s*|```$", "", v.strip()).strip().split("\n") if x.strip()]
        depths = ww.marker_depths(lines)
        return "\n".join("\u3000" * d + ln.strip() for d, ln in zip(depths, lines))

    def _stream_preview(self, fid: int, field: str, text: str) -> bool:
        """표 든 절도 쓰는 모습이 보이게 — 글 판(preview_text)을 칸 길로 조금씩 보낸다. 파일에는 쓰지 않는다(바로 뒤 write_section 이
        표째 저장하고 열린 화면은 새 판을 받는다). 칸이 없거나 이미 이어 쓰기 칸이 있으면 건너뛴다(그대로 표째 쓰기)."""
        from zzaimy.app import webhwp_coedit as ce
        from zzaimy.app import webhwp_write as ww
        try:
            raw = Path(webhwp.get(self.db, fid)["path"]).read_bytes()
            have = ww.field_values(raw)
            if field not in have or any(ww.is_cont(k) and ww.section_of(k) == field for k in have):
                return False
            body = ce.norm(self.preview_text(text))
            if not body or not self._watched(fid):          # 글 판은 화면에 보이는 것뿐(파일에 쓰지 않는다) — 연 사람이 없으면 건너뛴다(12-22)
                return False
            # 글 판은 파일에 들어가면 안 된다 — 놓을 때 써 넣기 예약(base)을 하지 않는다. 예약 타이머가 바로 뒤 표째 저장과 엇갈리면
            # 들여쓰기(전각 공백) 든 글 판이 파일의 절 글을 덮었다(11-10, 병렬 시험에서 가끔 실패)
            st = ce.SectionStream(self.db, fid, field, base=None)
            if not st.ok:
                return False
            try:
                step = max(round(self.STREAM_CPS * self.STREAM_PACE), -(-len(body) * self.STREAM_PACE // self.PREVIEW_MAX_S))
                last = 0.0
                for i in range(int(step), len(body), int(step)):
                    if not st.write(body[:i]):
                        return False
                    if time.time() - last > 1.0:
                        self._mark(fid, field)
                        last = time.time()
                    time.sleep(self.STREAM_PACE)
                return st.write(body)
            finally:
                st.close()
        except Exception:
            return False

    def _after_write(self, fid: int, field: str, text: str, written: dict, put, by: str, data: bytes | None = None) -> str:
        from zzaimy.app import webhwp_write as ww
        if data is None:
            data = Path(webhwp.get(self.db, fid)["path"]).read_bytes()
        m = webhwp.meta(self.db, fid)
        written[field] = put
        m["written"] = written
        gist = m.get("gist") if isinstance(m.get("gist"), dict) else {}
        gist[field] = re.sub(r"\s+", " ", text)[:300]       # 절 요지 — 다음 절을 맡길 때 「앞 절 요지」 로 쓴다
        m["gist"] = gist
        bodies = m.get("body") if isinstance(m.get("body"), dict) else {}
        prev_body = str(bodies.get(field) or "")
        bodies[field] = text[:20000]                         # 쓴 본문 그대로(마크다운 표·도식) — 고쳐 쓰기(hwp_revise)의 「지금 글」
        m["body"] = bodies
        need = needs_of(guide_of(self.section_ctx(field, data)))
        shape = body_shape(text)
        shape.update(need=need, missing=missing_needs(need, shape), by=by)
        shapes = m.get("shape") if isinstance(m.get("shape"), dict) else {}
        shapes[field] = shape                                # 쓴 모양 기록 — 평가(scripts/201)·화면이 읽는다
        m["shape"] = shapes
        self.db.set_setting(f"webhwp_meta:{fid}", json.dumps(m, ensure_ascii=False))
        self._note_last(fid, field)                          # 요청 번호에 장이 없을 때의 맥락(last_chapter)
        self.writes += 1
        msg = f"「{field[2:]}」 을 썼다(문단·표 {len(put) + 1}개)." + self.__dict__.pop("_kid_cut_note", "")
        try:
            msg += new_table_note(data, put)
        except Exception:
            pass
        try:
            from zzaimy.app import webhwp_style as _wst
            fails_ = _wst.diagram_fails()
            if fails_:
                msg += (" 도식을 그림으로 못 그려 글 상자로 넣었다: " + "; ".join(fails_[:3])
                        + " — 갈래 줄·항목 꼴을 고쳐 hwp_diagram 으로 다시 넣는다.")
            _wst.diagram_fails_reset()
        except Exception:
            pass
        note_ = getattr(self, "_col_note", "")
        if note_:
            msg += note_
            self._col_note = ""
        f_ = webhwp.get(self.db, fid) or {}
        yr_ = year_mismatch(text, Path(str(f_.get("name") or f_.get("path") or "")).name)
        if yr_:
            msg += " " + yr_
        # 앞 글과 견주기 — 12-05 52차 E: 「결과 부분 늘려 줘」 에 앞 글과 글자 하나 다르지 않은 글을 다시 넣고 「다시 정리했다」 고 답했다
        if prev_body:
            k_ = lambda t: re.sub(r"\s+", "", t)
            n0, n1 = len(k_(prev_body)), len(k_(text))
            if k_(prev_body) == k_(text):
                msg = (f"「{field[2:]}」 에 앞 글과 똑같은 글을 다시 넣었다 — 바뀐 것이 없다({n0}자). 요청대로 고치려면 글을 실제로 바꿔 다시 쓴다. "
                       "근거에 더 넣을 사실이 정말 없으면 끝맺음에 「바꾸지 않았다」 고 그대로 알린다(「다시 정리했다」 처럼 바꾼 듯 쓰지 않는다).")
            elif re.search(r"늘려|늘리|자세히|길게|보강|풍부", self.request or "") and n1 <= n0:
                msg += (f" 다만 요청은 늘리기인데 {n0}자 → {n1}자로 늘지 않았다 — 근거의 사실마다 무엇을·어떻게·왜를 풀어 쓰거나 "
                        "근거에 있으나 아직 안 쓴 사실(구성 요소·과정·한계·다음 계획)을 더해 다시 쓴다.")
        if shape["missing"] and self.need_notes.get(field, 0) < 1:
            self.need_notes[field] = self.need_notes.get(field, 0) + 1
            msg += (f" 다만 작성방법이 요구한 {'·'.join(shape['missing'])} 이(가) 본문에 없다 — 근거가 있으면 같은 field 로 한 번 고쳐 쓴다"
                    "(표는 마크다운 표, 도식은 ```도식 블록, 출처는 근거 문서 이름). 근거가 없어 못 넣으면 그대로 두고 다음으로.")
        if "|" in text:                                      # 표를 넣은 절 — 이 절의 표마다 보기 검사를 붙인다(11-16 사용자: 채운 자리에서 검사)
            try:
                from zzaimy.app import webhwp_edit_ops as _eo4
                doc_ = _eo4._Doc(data)
                # 이번에 쓴 표의 칸 글 — 같은 절의 손대지 않은 양식 표(목차 상자 등)는 검사하지 않는다(12-25 v4 1224b 요청 7:
                # 4-4 를 쓰자 그 절 끝에 걸린 목차 표20 의 「한 칸 높이가 쪽의 92%」 를 알려 쓸데없는 경고가 됐다)
                mine_ = [c.strip() for ln in text.splitlines() if ln.strip().startswith("|")
                         for c in ln.strip().strip("|").split("|") if len(c.strip()) >= 2 and not re.fullmatch(r":?-{3,}:?", c.strip())]
                for x in _eo4.list_tables(doc_):
                    if ww.section_before(data, x["sec"], x["s"]) == field:
                        plain_ = re.sub(r"\s+", "", _eo4._text(doc_.secs[x["sec"]][x["s"]:x["e"]]))
                        if mine_ and not any(re.sub(r"\s+", "", c) in plain_ for c in mine_[:60]):
                            continue
                        r_ = _eo4.table_check_text(data, x["no"])
                        if r_ and "문제 없음" not in r_:
                            msg += r_
            except Exception:
                pass
        return msg

    def resolve_number(self, name: str) -> str | None:
        """「2번 절」「2」 처럼 번호로 짚은 절 → 그 번호로 시작하는 절 필드(위 단계 「2.」 가 먼저). 하나로 정해지지 않으면 None."""
        m = re.search(r"(\d+)", name or "")
        if not m or re.sub(r"[\d\s번절장.:)]", "", re.sub(r"^(절|칸):", "", name or "")):
            return None
        n = m.group(1)
        secs = [x["name"] for x in self._fields() if x["kind"] == "절"]
        for pat in (rf"^절:\s*{n}\.\s", rf"^절:\s*{n}\)\s", rf"^절:\s*{n}\D"):
            hits = [x for x in secs if re.match(pat, x)]
            if len(hits) == 1:
                return hits[0]
        return None

    def current_body(self, field: str) -> str:
        """절의 지금 글 — AURA 가 쓴 본문 기록(마크다운 그대로)이 작업본의 첫 줄과 맞으면 그것, 아니면(사람이 고쳤거나 기록 없음) 작업본 글."""
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return ""
        m = webhwp.meta(self.db, f["id"])
        data = Path(f["path"]).read_bytes()
        from zzaimy.app import webhwp_write as ww
        first = next((x["text"] for x in ww.fields(data) if x["name"] == field), "")
        rec = (m.get("body") or {}).get(field) if isinstance(m.get("body"), dict) else None
        pids = ((m.get("written") or {}).get(field) or []) if isinstance(m.get("written"), dict) else []
        doc = ww.section_body(data, field, pids) or first        # 필드 안 글·넣은 표·이어 쓰기 필드를 문서 차례대로
        if rec and (not doc.strip() or _flat_text(rec) == _flat_text(doc)):
            return rec
        # 기록과 문서 글이 다르면 사람이 고친 것 — 문서 글이 지금 글이다. 첫 줄만 맞춰 보면 뒤쪽 고침(사람이 항목 끝에 덧붙인 문장)을
        # 모른 채 옛 기록으로 고쳐 써서, 새 항목이 사람 문장 사이에 끼어들었다(11-28 시연 ③: 「자) …실시함.」 뒤에 「차)」 가 들어가고
        # 사람이 덧붙인 두 문장이 「차)」 뒤로 밀림)
        return doc

    def _gate_evidence(self) -> list[str] | None:
        """수치 관문의 근거 — 찾은 근거·담당자 글 + 작업본 글. 작업본을 못 읽으면(막 쓴 직후 저장 중) 작업본 글만 빼고(관문이 더 엄격해질 뿐),
        근거 자체를 못 읽으면 None — 관문을 건너뛰지 않는다. 32차 B 한번에: 사업명을 쓴 바로 다음 걸음에 「12,000천원」 이 표에 들어감
        (다른 경로에서는 모두 막힌 값 — 근거를 읽다 난 오류에 관문이 통과로 돌아간 것으로 본다).
        evidence_hold() 블록 안에서는 한 번 만든 근거를 다시 쓴다 — 떨어진 칸 여럿을 칸마다 대 볼 때 근거(DB·문서 표 전체·셈)를
        칸마다 새로 만들어, 그 계산이 다른 화면 요청까지 2~4초씩 붙잡았다(12-10 v4 10회차 요청 16)."""
        held = getattr(self, "_ev_held", None)
        if held is not None and held.get("ev") is not None:
            return held["ev"]
        ev = self._gate_evidence_build()
        if held is not None:
            held["ev"] = ev
        return ev

    @contextmanager
    def evidence_hold(self):
        """이 블록 안의 수치 관문은 같은 근거를 쓴다(작업본을 바꾸기 전 여러 값을 대 볼 때만)."""
        prev = getattr(self, "_ev_held", None)
        self._ev_held = {"ev": None}
        try:
            yield
        finally:
            self._ev_held = prev

    def _gate_evidence_build(self) -> list[str] | None:
        try:
            ev = list(self.evidence())
        except Exception:
            return None
        try:
            ev.append(self.form_text())
        except Exception:
            pass
        st = getattr(self, "start_text", None)
        if st and st[0] == self.fid() and st[1]:
            # 이번 요청을 시작할 때 작업본에 있던 글 — 앞 요청에서 관문을 지나 들어간 값이다. 이번 요청에서 잘못 덮은 칸을 되돌리는 값이
            # 지금 작업본에도 이번 요청 근거에도 없어 막혔다(45차 B 짧게, 11-29: 앞 요청에서 찾아 넣은 목표치 250·120)
            ev.append(st[1])
        try:
            # 근거·작업본의 표에서 코드가 셈한 값(열 합계·같은 이름 행끼리 합·단위 붙인 칸 값) — 맞게 더한 합계가 어느 쓰기 경로에서든
            # 「근거에 없는 수치」 로 막히지 않게(12-04 시나리오 F 33차). 틀린 손셈은 여기에도 없다
            from zzaimy.app.table_sums import derive
            src = [e for e in ev if isinstance(e, str)]
            try:
                # 작업본 표를 칸 꼴로 — 평문(form_text)으로는 표 셈을 못 한다(12-04 F 36차: 고친 인원 기준 비중이 막힘)
                f = webhwp.get(self.db, self.fid() or 0)
                if f:
                    from zzaimy.app.webhwp_edit_ops import tables_pipe_text
                    src.append(tables_pipe_text(Path(f["path"]).read_bytes()))
            except Exception:
                pass
            got = derive(src)
            if got:
                ev.append(got)
        except Exception:
            pass
        return ev

    def example_ok(self) -> bool:
        """이 대화에서 담당자가 수치를 예시로 정했는가 — 이번 요청 글이나 앞서 담당자가 쓴 글(「계속 써 줘」 는 예시라는 말이 없다, 12-14)."""
        if example_values(getattr(self, "request", "") or ""):
            return True
        try:
            users = [str(m.get("content") or "") for m in (self.db.list_chats(self.sid, limit=200) or []) if m.get("role") == "user"]
        except Exception:
            return False
        return example_values("\n".join(users))

    def new_this_request(self) -> bool:
        """지금 작업본이 이번 요청을 시작할 때 없던 것(이번 요청이 만든 것)인가 — 시작 기록이 없으면 False."""
        if not hasattr(self, "start_bytes"):
            return False
        st = self.start_bytes
        fid = self.fid()
        return bool(fid) and (st is None or st[0] != fid)

    def remember_start(self) -> None:
        """요청 시작 때 작업본 글을 적어 둔다(수치 관문 근거) — 작업본이 없으면 비운다."""
        try:
            fid = self.fid()
            self.start_text = (fid, self.form_text()) if fid else None
            self.start_bytes = (fid, self._doc_bytes()) if fid else None     # 마무리 검수 — 이번 요청에서 바뀐 절의 앞 글
        except Exception:
            self.start_text = None
            self.start_bytes = None

    def work_skill(self, a: dict) -> str:
        """작업 스킬 전체(단계·확인·흔한 실수와 처방·사례) — app/work_knowledge.skill_card."""
        from zzaimy.app import work_knowledge as _wk
        return _wk.skill_card(self.base, str((a or {}).get("name") or ""))

    def finish_notes(self, source_docs=None) -> list[str]:
        """끝맺음 점검에 더할 알림 — 이번 요청에서 작업본에 새로 생긴 한자 낱말(로컬 모델이 「규정」 을 「规定」 으로 쓴 것, 12-12 v4 회차 12 요청 17).
        찾아 바꿀 글을 그대로 보여 준다(번체 「規定」 으로 찾다 못 찾았다)."""
        st = getattr(self, "start_bytes", None)
        try:
            now = self._doc_bytes()
            if not st or not now or st[0] != self.fid():
                return []
            new = sorted(_han_words(now) - _han_words(st[1]))
        except Exception:
            return []
        notes = []
        try:
            before_p, now_p = _doc_paras(st[1]), _doc_paras(now)
            seen_ = set(before_p)
            fresh = [x for x in now_p if x not in seen_]
            pairs_ = name_spacing_variants(now_p, fresh)
            if pairs_:
                try:                                         # 자료에 쓰인 꼴 기준으로 다시 고른다
                    want_ = {f for a_, b_ in pairs_ for f in (a_, b_)}
                    src_ = []
                    for d_ in ((source_docs() if callable(source_docs) else source_docs) or [])[:200]:
                        for c_ in self.db.list_doc_chunks(int(d_["id"])):
                            t_ = str(c_.get("content") or "")
                            src_ += [f for f in want_ for _ in range(t_.count(f))]
                    if src_:
                        pairs_ = name_spacing_variants(now_p, fresh, "\n".join(src_))
                except Exception:
                    pass
            moved_: dict[str, str] = {}
            if pairs_:
                # 고칠 자리는 이번 요청에서 바뀐 절로 — 「scope: all」 을 권했더니 요청 범위 밖(다른 장)에 걸려 막히고 한 걸음을 더 썼다(12-24 v4 회차 요청 31)
                from zzaimy.app import webhwp_write as _ww_n
                try:
                    old_v = _ww_n.field_values(st[1])
                    moved_ = {k: v for k, v in _ww_n.field_values(now).items() if k.startswith("절:") and old_v.get(k) != v}
                except Exception:
                    moved_ = {}
            for a_, b_ in pairs_:
                at_ = [k for k, v in moved_.items() if b_ in str(v or "")]
                calls_ = " / ".join(f'hwp_replace {{"find": "{b_}", "replace": "{a_}", "scope": {{"field": "{k[2:]}"}}}}' for k in at_[:3]) \
                    or f'hwp_replace {{"find": "{b_}", "replace": "{a_}", "scope": "all"}}'
                notes.append(f"같은 이름이 띄어쓰기만 다르게 섞였다: 「{a_}」·「{b_}」 — 문서에 더 많이 쓰인 「{a_}」 하나로 맞춘다"
                             f"({calls_}). 서로 다른 조직이면 그대로 둔다.")
            try:
                # 표 칸·칸 문단으로 넣은 글은 절 관문(check_body)의 영어 낱말 검사를 지나지 않는다 — 「50개cumulative」 가 표 칸에 남았다
                # (12-29 v4 1230 요청 33). 이번 요청에 새로 생긴 문단에서 본다(자료·앞 문서에 있던 낱말은 뺀다)
                ev_l = "\n".join(before_p)
                try:
                    ev_l += "\n" + "\n".join(str(e) for e in (self.evidence() if callable(self.evidence) else []) or [])
                except Exception:
                    pass
                lat_ = foreign_latin("\n".join(fresh), ev_l)
                if lat_:
                    calls_l = " / ".join(f'hwp_replace {{"find": "{w}", "replace": "<한글 낱말>", "scope": "all"}}' for w in lat_[:4])
                    notes.append(f"이번에 쓴 글에 영어 낱말 {', '.join('「' + w + '」' for w in lat_[:6])} 이(가) 섞였다 — 한국어 문서다. "
                                 f"한글 낱말로 바꾼다: {calls_l}. 자료에 그대로 있는 이름이면 그대로 둔다.")
                # 자료에 풀이가 없는 약어 풀이(「NCSI(대학정보공시)」) — 다시 읽기 후보로만 두니 1228·1231 에 되풀이됐다(12-29 v4 1231 요청 10).
                # 이번에 새로 쓴 문단에서만 끝맺음 알림으로
                from zzaimy.app import doc_review as _dr_g
                notes += _dr_g.unbacked_glosses({"이번 글": fresh}, [], [("자료", ev_l)])
            except Exception:
                pass
            for t_ in total_mismatches(fresh):
                notes.append(f"총수와 괄호 안 내역의 합이 다르다: 「{t_}」 — 근거 자료로 총수나 내역을 맞추고, 근거가 없으면 내역을 빼거나 「확인 필요」 로 둔다.")
        except Exception:
            pass
        try:
            from zzaimy.app import webhwp_edit_ops as _eo_d
            for g_ in _eo_d.dup_picture_groups(now, st[1])[:4]:
                notes.append(f"같은 그림이 여러 자리에 들었다: {', '.join(g_[:4])} — 한 그림은 맞는 한 자리에만 둔다. "
                             f"남길 자리를 정하고 나머지는 hwp_picture_remove {{\"which\": 그림 차례}} 로 뺀다(뒤 차례부터 빼면 앞 차례가 그대로다).")
        except Exception:
            pass
        if not new:
            return notes
        calls = " / ".join(f'hwp_replace {{"find": "{w}", "replace": "<한글 낱말>", "scope": "all"}}' for w in new[:6])
        return notes + [f"이번에 쓴 글에 한자 {', '.join('「' + w + '」' for w in new[:8])} 이(가) 섞였다 — 한국어 문서다. 한글 낱말로 바꾼다(찾을 글은 이 글자 그대로): "
                + calls + ". 원래 한자로 적는 말이면 그대로 둔다."]

    def _mask_after_repeat(self, field: str, text: str, why: str, first: bool = False) -> tuple[str, list[str]]:
        """같은 자리에서 같은 수치가 관문에 다시 막히면(글은 조금 바꿨어도) 막힌 수치만 「확인 필요」 로 바꾼 글 — (새 글, 바꾼 수치).
        처음이면 ("", []). 근거 없는 수치는 그대로 들어가지 않는다(관문 규칙은 같다). 12-11 v4 10회차 요청 31: 「총 9명」 에서 셈한
        「위원 8명」 하나로 8천 자 절을 글만 조금씩 바꿔 여섯 번 다시 내다 끝내 쓰지 못했다(똑같은 호출은 루프가 앞 결과로 돌려준다)."""
        from zzaimy.app.webhwp_edit_ops import gate_bad
        got = gate_bad(why)
        if not got or not got[0]:
            return "", []
        seen = self.__dict__.setdefault("_num_blocked", {})
        prev = seen.get(field, set())
        now = set(got[0])
        seen[field] = prev | now
        if not (now & prev) and not first:
            return "", []
        ev = self._gate_evidence()
        if not ev:
            return "", []
        new, bad = mask_numbers(text, ev)
        return (new, bad) if bad else ("", [])

    def _log_gate_block(self, where: str, why: str, ev) -> None:
        """수치 관문이 막은 값 진단 기록(gate_blocks.jsonl) — 막힌 수가 근거 글에 글자 그대로 있었는지, 근거 조각 수·길이만 적는다
        (글은 적지 않는다). 12-30 v4 1231 요청 32·34: 읽은 자료에 있는 값(176·88)이 운영에서는 막혔는데, 같은 읽기 결과로 다시 대 보면
        통과해 원인을 가리지 못했다 — 막힐 때의 근거 모습을 남겨 다음 회차에서 가린다."""
        try:
            from zzaimy.app.webhwp_edit_ops import gate_bad
            got = gate_bad(why if re.search(r" \(| \[| —", why or "") else (why or "") + " —")
            if not got or not got[0]:
                return
            evs = [str(e) for e in (ev or []) if e]
            rec = {"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "sid": self.sid, "where": where,
                   "request": (getattr(self, "request", "") or "")[:60],
                   "n_ev": len(evs), "ev_chars": sum(len(e) for e in evs),
                   "bad": [{"v": b, "in_ev": sum(1 for e in evs if re.search(r"(?<![\d.,])" + re.escape(b) + r"(?![\d])", e))}
                           for b in list(dict.fromkeys(got[0]))[:8]]}
            path = Path(self.db.path).parent / "gate_blocks.jsonl" if hasattr(self.db, "path") else self.base / "gate_blocks.jsonl"
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def numbers_gate(self, text: str) -> str | None:
        """표 도구(표 만들기·표 고치기)로 넣는 값의 수치 관문 — 본문(check_body)과 같은 근거로 대조한다. 통과면 None.
        11-17: 예산 표를 표 도구로 넣을 때는 관문이 없어 「1억 2천만 원」 이 「12,000(천원)」 으로 10배 틀려 들어갔다."""
        from zzaimy.verify.numbers import context_check_on, mask_unsupported
        if self.evidence is None or self.example_ok():
            return None
        if not re.search(r"\d", str(text or "")):
            return None                     # 숫자가 없는 글(「사업운영경비」)은 대조할 수치가 없다 — 근거를 다시 읽느라 칸마다 10~30초(12-10)
        with _stage("수치 관문"):
            return self._numbers_gate(text)

    def _numbers_gate(self, text: str) -> str | None:
        from zzaimy.verify.numbers import context_check_on, mask_unsupported
        ev = self._gate_evidence()
        if ev is None:
            return GATE_UNREAD
        why_d = dates_note(text, [e for e in ev if e])
        if why_d:
            return why_d
        _, bad = mask_unsupported(text, [e for e in ev if e], context=context_check_on())
        if not bad:
            return None
        self._log_gate_block("표", "근거에 없는 수치: " + ", ".join(dict.fromkeys(bad[:8])), ev)
        from zzaimy.verify.numbers import scale_slips
        slips = scale_slips(list(dict.fromkeys(bad[:8])), [e for e in ev if e])
        return ("근거에 없는 수치: " + ", ".join(dict.fromkeys(bad[:8]))
                + (" [단위 셈 확인: " + "; ".join(slips[:3]) + "]" if slips else "")
                + " — 담당자가 알려 준 값·찾은 근거와 단위까지 맞춰 넣는다(예: 머리줄이 「금액(천원)」 이면 1억 2천만 원은 120,000). "
                  "모르는 값은 「확인 필요」 로 둔다. " + SUM_HINT)

    def gate(self, text: str, by: str = "메인") -> str | None:
        """절 본문 관문 — check_body(메인·서브 같음) + 메인만: 남은 문맥이 모자란데 긴 본문을 직접 쓰면 거절하고 맡기기 안내."""
        from zzaimy.app import llm_budget
        limit = self.limit()
        ev = None
        if self.evidence is not None:
            ev = self._gate_evidence()
            if ev is None:
                return GATE_UNREAD
        why = check_body(text, ev, limit, numbers=not self.example_ok())
        if why:
            self._log_gate_block("본문", why, ev)
            return why
        if by == "메인" and self.delegating:
            hr = llm_budget.headroom()
            if hr and hr[0] < LOW_HEADROOM and llm_budget.estimate_tokens(text) > int(hr[1] * LONG_SHARE):
                return (f"남은 문맥이 약 {int(hr[0] * 100)}% 라 긴 본문을 직접 쓰지 않는다 — delegate_section 으로 이 절을 맡긴다"
                        "(절 이름·요지·형식·분량만 주면 지시서의 나머지는 코드가 채운다).")
        return None

    def form_text(self) -> str:
        """작업본에 원래 있는 글(양식·예시·쓴 절) — 양식에 있는 수치는 지어낸 것이 아니다."""
        f = webhwp.get(self.db, self.fid() or 0)
        if not f:
            return ""
        import io
        import zipfile
        for i in range(3):                                   # 맡긴 절을 다 쓴 차례로 넣는 동안 다른 서브의 점검이 읽을 수 있다 — 저장 중이면 잠깐 뒤 다시
            try:
                z = zipfile.ZipFile(io.BytesIO(Path(webhwp.get(self.db, self.fid() or 0)["path"]).read_bytes()))
                break
            except (OSError, zipfile.BadZipFile, TypeError):
                if i == 2:
                    raise
                time.sleep(0.2)
        return re.sub(r"<[^>]+>", " ", "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist()
                                              if re.match(r"Contents/section\d+\.xml$", n)))

    def tables(self, a: dict) -> str:
        from zzaimy.app import webhwp_style
        if not self.fid():
            return "이 대화에 한글 작업본이 없다 — hwp_forms → hwp_start."
        f = webhwp.get(self.db, self.fid())
        data = Path(f["path"]).read_bytes()
        self.tables_seen = True        # 지금 표 번호를 다시 봤다 — 편집 도구의 「번호 밀림」 기억을 지운다(12-06 69차 F)
        # 표 번호는 편집 도구(hwp_table_view·hwp_table_edit)와 같은 셈으로 — 서식 모듈의 셈과 갈라져 이 목록의 「표147」 이 편집 도구의
        # 표145 였다. 표 전부를 든 절 머리 아래 묶어 — 앞 80개만 보여 156개 표 문서에서 Ⅳ장 사업비 표가 목록에 없었고, 「사업비 표 합계
        # 확인」 에 요약본 표만 대조하고 끝냈다(12-25 v4 1224b 요청 43). 같은 머리 표가 요약본·본문에 함께 있으면 절 이름으로 가른다
        from zzaimy.app import webhwp_edit_ops as _eo
        from zzaimy.app import webhwp_write as _ww
        import bisect
        # 절 필드 자리는 문서를 한 번만 훑어 모은다 — 표마다 section_before 로 문서를 다시 열지 않게(보안 검토: 표 수만큼 되풀이 파싱)
        marks: dict[str, tuple[list[int], list]] = {}
        try:
            _, secs_ = _ww._open(data)
            last_ = None
            for n in _ww._sec_order(secs_):
                pos_, names_ = [], []
                for m in _ww._BEGIN.finditer(secs_[n]):
                    nm = _ww._unq(m.group(2))
                    if nm.startswith("절:") and not _ww.is_cont(nm):
                        pos_.append(m.start())
                        names_.append(nm)
                marks[n] = (pos_, names_, last_)
                if names_:
                    last_ = names_[-1]
        except Exception:
            marks = {}

        def sec_at(n, off):
            if n not in marks:
                return None
            pos_, names_, before = marks[n]
            k = bisect.bisect_left(pos_, off)
            return names_[k - 1] if k else before

        out, last = [], None
        for x in _eo.list_tables(_eo._Doc(data)):                  # 행·열·첫 행은 목록이 이미 센 값 — 표마다 칸 짜임을 다시 풀지 않는다
            sec = sec_at(x["sec"], x["s"]) or "(장 밖·표지)"
            if sec != last:
                out.append(f"[{sec[2:] if sec.startswith('절:') else sec}]")
                last = sec
            out.append(f"표{x['no']} — {x['rows']}행×{x['cols']}열{' (안에 표가 든 바깥 표)' if x.get('outer') else ''} · 첫 행: {(x.get('head') or '')[:60] or '(빈 칸)'}")
        return "\n".join(out) or "표가 없다."

    def style(self, a: dict) -> str:
        """담당자의 표 서식 요청(음영·선 굵기·이중선·글자 크기·굵게·정렬)을 작업본 표에 입힌다."""
        from zzaimy.app import webhwp_style
        g = self._guard()
        if isinstance(g, str):
            return g
        fid, f = g
        which = [int(x) for x in (a.get("tables") or []) if str(x).isdigit()]
        keys = ("head_fill", "label_fill", "total_fill", "outer", "inner", "head_bottom", "font_pt", "head_pt", "body_pt", "head_bold",
                "head_align", "label_align", "body_align", "num_align", "table_align")
        opts = {k: a[k] for k in keys if k in a and a[k] not in (None, "")}
        for k in ("head_align", "label_align", "body_align", "num_align", "table_align"):
            if k in opts:
                opts[k] = webhwp_style.ALIGNS.get(str(opts[k]), "")
                if not opts[k]:
                    opts.pop(k)
        for k in ("font_pt", "head_pt", "body_pt"):
            if k in opts:
                try:
                    opts[k] = float(str(opts[k]).lower().replace("pt", "").strip())
                except ValueError:
                    return f"{k} 는 글자 크기(pt) 숫자다."
                if not 5 <= opts[k] <= 40:
                    return f"{k} 는 5~40pt 다."
        for k in ("head_fill", "label_fill", "total_fill"):
            if k in opts:
                opts[k] = webhwp_style.color_value(opts[k])
                if opts[k] is None:
                    return f"{k} 색을 모르겠다 — #RRGGBB 나 색 이름(회색·연회색·연파랑·파랑·노랑·연두·주황·분홍·보라·없음)으로."
        if "head_bold" in opts and not isinstance(opts["head_bold"], bool):
            opts["head_bold"] = str(opts["head_bold"]).lower() in ("true", "1", "예", "굵게")
        # 표 갈래 디자인을 깔고(주지 않은 값은 그 표 갈래의 학교 실문서 모양) 준 값만 덮는다. kind=none 이면 학교 표 공통 기본
        from zzaimy.export import table_kinds as _tk
        kind = str(a.get("kind") or "auto")
        opts["kind"] = kind if kind in (*_tk.KINDS, "auto", "none") else "auto"
        if "head_bottom" in opts:
            opts["head_bottom"] = "DOUBLE" if "이중" in str(opts["head_bottom"]) or str(opts["head_bottom"]).upper() == "DOUBLE" else "SOLID"
        self._mark(fid, f"표 서식 {', '.join(map(str, which)) or '전부'}")
        data = webhwp_style.apply(Path(f["path"]).read_bytes(), which or None, opts)
        webhwp.save(self.db, self.base, fid, data, user="AURA")
        self.writes += 1
        shown = {k: v for k, v in opts.items() if k != "kind"}
        return f"표 서식을 입혔다({'표 ' + ', '.join(map(str, which)) if which else '모든 표'}; " + \
            (", ".join(f"{k}={v}" for k, v in shown.items()) or ("학교 표 기본 모양" if opts["kind"] == "none" else "표 갈래별 학교 모양")) + ")."
