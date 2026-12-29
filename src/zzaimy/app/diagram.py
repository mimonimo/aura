"""사업계획서 개념도(추진전략·추진체계·PDCA 순환·단계별 로드맵·조직도) — 짧은 글 문법을 읽어 그림(PNG)으로 그리고 hwpx 에 넣는다.

글 위주 개념도는 대부분 몇 가지 배치의 조합이다: 맨 위 제목 띠(머리 + 한 줄 요지), 그 아래 나란한 묶음들 — 열(머리 띠 + 상자들),
순환(번호 단계가 돌아가는 고리), 단계(시기별 로드맵), 위계(조직도), 흐름(상자 → 상자). 27B 는 ```도식 블록에 갈래 낱말 줄과
「- 」 항목 줄만 쓰고, 그림은 코드가 그린다. 갈래 낱말이 하나도 없으면 옛 꼴(줄마다 「상자 → 상자」, 표 칸 도식)로 남는다.

    제목: 추진전략 | 전담 인력체계를 조기에 안착
    열: 운영주체별 역할
    - 총괄 의사결정 | 사업단, 인사위원회
    순환: PDCA 기반 운영
    · 요점 한 줄(묶음 위 요점 상자)
    - P 계획 | 필요 인력 산정
    - D 운영 | 위촉·배치
    단계: 연차별 로드맵
    - 1단계 | 2026 | 기반 구축
    위계: 추진 조직
    - 총장
      - 사업단
        - 운영팀
    아래: 정기 점검과 환류로 지속성 확보
    색: 밝게        글자: 작게

그린 그림에는 원래 글을 PNG 글 조각(iTXt, 열쇠 aura-diagram)으로 함께 담는다 — 작업본 안 그림만으로 원문을 다시 읽어
고쳐 그릴 수 있게(find·replace). 문법을 틀리게 써도 너그럽게 읽는다(낱말 동의어, 콜론·대괄호·머리표 꼴, 「|」 없는 항목).
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import zipfile
from pathlib import Path

SPEC_KEY = "aura-diagram"
W = 1600                      # 그림 폭(px) — 본문 폭(약 160mm)에 넣으면 기본 글자가 8~9pt 쯤
MAX_SECTIONS = 6
MAX_ITEMS = 12

# ── 문법 ──────────────────────────────────────────────────────────────
_KINDS = {
    "title": ("제목", "머리", "띠", "제목띠", "머리띠", "전략", "추진전략", "title", "banner"),
    "column": ("열", "칸", "묶음", "영역", "column", "col", "group"),
    "cycle": ("순환", "사이클", "pdca", "환류", "고리", "cycle", "loop"),
    "roadmap": ("단계", "로드맵", "추진단계", "연차", "일정", "roadmap", "stage", "stages", "timeline"),
    "tree": ("위계", "조직", "조직도", "체계도", "tree", "org"),
    "flow": ("흐름", "flow"),
    "bar": ("막대", "막대그래프", "막대차트", "차트", "그래프", "bar", "chart"),
    "line": ("선", "선그래프", "꺾은선", "꺾은선그래프", "line"),
    "matrix": ("매트릭스", "매핑", "매핑표", "연계표", "행렬", "대응표", "matrix", "mapping"),
    "stat": ("숫자", "숫자카드", "핵심수치", "수치카드", "지표카드", "성과카드", "kpi", "stat"),
    "donut": ("도넛", "도넛그래프", "원그래프", "파이", "파이차트", "구성비", "비율그래프", "donut", "pie"),
    "footer": ("아래", "주석", "하단", "꼬리", "바닥", "요약", "footer", "note"),
    "color": ("색", "색상", "색깔", "color", "colour"),
    "template": ("틀", "도식틀", "template", "layout"),            # 그림 틀(app/diagram_svg) — 「틀: 추진전략」
    "size": ("글자", "글씨", "글자크기", "크기", "font", "size"),
}
_KW = {w: k for k, ws in _KINDS.items() for w in ws}
_KW_RE = re.compile(r"^\s*(?:#+|>|[-–·*•■□◆◇●▶▷★☆]|\d+[.)])?\s*[\[【〔(]?\s*(" + "|".join(sorted(map(re.escape, _KW), key=len, reverse=True))
                    + r")\s*(?:([\]】〕)])\s*[:：]?|[:：])\s*(.*)$", re.I)
_KW_BARE = re.compile(r"^\s*[\[【〔]?\s*(" + "|".join(sorted(map(re.escape, _KW), key=len, reverse=True)) + r")\s*[\]】〕]?\s*$", re.I)
_ITEM = re.compile(r"^(\s*)(?:([-–+])|([*•·○◦▪●□■※ㆍ])|(\d{1,2}[.)])|([①-⑳]))\s*(.*)$")
_PERIOD = re.compile(r"(?:19|20)\d{2}|\d+\s*(?:년|차년?도?|월|분기|학기|개월)|단기|중기|장기|연차|상반기|하반기")


def _clean(s: str) -> str:
    s = re.sub(r"\*\*|__|`", "", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def _parts(s: str) -> list[str]:
    """항목 글을 칸으로 — 「|」 가 먼저, 없으면 「 : 」·「：」·「 - 」 한 번(앞이 짧을 때)."""
    s = _clean(s)
    if re.search(r"[|｜]", s):
        return [p.strip() for p in re.split(r"\s*[|｜]\s*", s) if p.strip()]
    m = re.match(r"^(.{1,24}?)\s*(?:[:：]\s+|\s[-–—]\s)(.+)$", s) or re.match(r"^(.{1,40}?)\s[–—]\s(.+)$", s)
    # 띄운 긴 줄표는 뚜렷한 가름 — 앞이 24자를 넘어도 나눈다(「2013~2025년 NCSI 13년 연속 1위 — 교육역량 신뢰도 입증」 이 한 덩이 머리가 되어
    # 연혁 상자 일곱 가운데 둘만 밑글이 비었다, 12-26 v4 1226 요청 10)
    if m and len(re.findall(r"[(（]", m.group(1))) > len(re.findall(r"[)）]", m.group(1))):
        # 괄호 안의 「:」 는 가름이 아니다 — 「추진위원회(위원장: 총장, 9명)」 가 「추진위원회(위원장」 + 「총장, 9명)」 으로 갈렸다(12-29 v4 1230 요청 36)
        m = None
    if m:
        return [m.group(1).strip(), m.group(2).strip()]
    return [s] if s else []


def _indent(s: str) -> int:
    return len(s.replace("\t", "    "))


MAX_SPEC, MAX_LINE, MAX_H = 6000, 300, 6000


def parse(text: str) -> dict | None:
    """```도식 글 → spec(읽은 뒤 흔한 쓰기 꼴을 바로잡는다 — _normalize). 축 × 단계 로드맵 꼴이면 먼저 그 꼴로(_grid_spec)."""
    try:
        g = _grid_spec(text)
    except Exception:
        g = None
    return g or _normalize(_parse_raw(text)) or _share_lines(text)


# 줄은 공백을 하나로 접은 뒤 맞춘다 — 겹치는 공백 반복이 없게(긴 공백 줄에서 되짚기가 커지지 않게, 보안 검토 12-30)
_SHARE_LINE = re.compile(r"^(?:[-·•] ?)?(\S.*?) ?[:：|]? ((?:\d[\d,]*(?:\.\d+)? ?[가-힣A-Za-z]{0,4} ?)?\(? ?(\d+(?:\.\d+)?) ?% ?\)?)$")


def _share_lines(text: str) -> dict | None:
    """갈래 줄 없는 도식 글이 「이름 금액(몫%)」 줄들뿐이고 몫의 합이 100 이면 구성비(도넛) — 갈래를 적지 않은 예산 비중 도식이
    읽히지 않아 줄마다 ↓ 로 이은 글 상자가 됐다(12-30 v4 1231 요청 38, 메모 「도식: 영역별 예산 차트」)."""
    lines = [re.sub(r"\s+", " ", ln).strip()[:200] for ln in str(text or "")[:4000].splitlines() if ln.strip()]
    if not 2 <= len(lines) <= 8:
        return None
    its, tot = [], 0.0
    for ln in lines:
        m = _SHARE_LINE.match(ln)
        if not m:
            return None
        try:
            tot += float(m.group(3))
        except ValueError:
            return None
        its.append({"parts": [m.group(1).strip(), m.group(2).strip()], "points": [], "depth": 0})
    if not 97.0 <= tot <= 103.0:
        return None
    return {"title": None, "sections": [{"kind": "donut", "title": "", "points": [], "items": its, "note": "", "rows": []}],
            "footer": "", "color": [], "size": 1.0}


def _normalize(spec: dict | None) -> dict | None:
    """모델이 흔히 쓰는 두 꼴을 틀이 그릴 수 있는 꼴로(12-25 v4 1225 요청 21 도식 비교).
    · 「틀: 전후」 인데 열 하나에 「- 항목 | 현재 | 바뀐 모습」 줄들 → 열 둘(AS-IS·TO-BE). 현재와 바뀐 모습이 한 상자 글로 붙었다.
    · 「열: 프로그램 1 | 프로그램 2」 처럼 열 제목에 이름 k개, 상자도 k개 → 열 k개, 상자 글의 「A → B → C」 는 단계마다 상자로.
      열 제목이 「|」 째 찍히고 화살표 줄이 한 문장으로 붙었다."""
    if not spec:
        return spec
    secs = spec.get("sections") or []
    for sec_ in secs:
        if sec_.get("kind") in ("bar", "line") and sec_.get("items"):
            # 차트 줄 가운데 값 칸이 수가 아닌 줄(「'27 | 개편 5건 시행」)은 막대가 아니라 아래 줄 글 — 「5건」「70명」 을 값으로 읽어
            # 연도 축에 엉뚱한 막대 둘이 붙었다(12-26 v4 1226 요청 17 정원 추이 차트)
            keep_, text_ = [], []
            for k_, it in enumerate(sec_["items"]):
                pp = [x for x in (it.get("parts") or [])]
                vals = [x for x in pp[1:] if x.strip()]
                if k_ and vals and not any(_NUM_CELL.fullmatch(v) for v in vals):
                    text_.append(" ".join(x.strip() for x in pp if x.strip()))
                else:
                    keep_.append(it)
            if text_ and len(keep_) >= 2:
                sec_["items"] = keep_
                spec["footer"] = " · ".join(([spec["footer"]] if spec.get("footer") else []) + text_)[:300]
    if (len(secs) >= 2 and secs[0].get("kind") == "flow" and not secs[0].get("items")
            and len(secs[0].get("rows") or []) == 1 and len(secs[0]["rows"][0]) == 1 and any(x.get("items") for x in secs[1:])):
        # 「제목:」 앞 맨 글 한 줄이 괄호 속 화살표(「(As-Is → To-Be)」) 때문에 한 칸 흐름이 됐다 — 그림 뜻(caption)으로.
        # 왼쪽에 외딴 상자로 그려졌다(12-26 v4 1226 요청 20)
        spec.setdefault("caption", _clean(secs[0]["rows"][0][0])[:60])
        secs = spec["sections"] = secs[1:]
    cols = [x for x in secs if x.get("kind") == "column" and x.get("items")]
    try:
        from zzaimy.app import diagram_svg as _ds
        tpl = _ds.template_of(spec.get("template") or "")
    except Exception:
        tpl = None
    if tpl == "org" and not any(x.get("kind") == "tree" for x in secs):
        for x in cols:
            if len({it.get("depth", 0) for it in x["items"]}) >= 2:
                x["kind"] = "tree"                       # 「틀: 조직」 에 들여 쓴 「- 」 항목 — 위계로. 들여쓰기를 버린 격자가 됐다(12-26 v4 1226 요청 20)
                break
    if tpl == "beforeafter" and len(cols) == 1 and len(cols[0]["items"]) >= 4:
        its0_ = cols[0]["items"]
        hdr_ = [k for k, it in enumerate(its0_) if len(it.get("parts") or []) == 1
                and re.search(r"as[\s-]*is|to[\s-]*be|현재|바뀐|목표|전환|미래|개선", it["parts"][0], re.I) and len(it["parts"][0]) <= 20]
        if len(hdr_) >= 2 and hdr_[0] == 0:
            # 「- 현재 (As-Is)」「- 전환동력」「- 바뀐 모습 (To-Be)」 머리 줄 아래 「항목 | 내용」 — 머리마다 묶음. 머리 줄이 상자 하나가 되어
            # 머리·항목이 한 격자에 뒤섞였다(12-26 v4 1226 요청 23). 처음·끝 묶음이 두 칸, 가운데(전환동력)는 밑줄 글로
            groups_ = []
            for k, it in enumerate(its0_):
                if k in hdr_:
                    groups_.append({"kind": "column", "title": it["parts"][0], "points": [], "note": "", "rows": [], "items": []})
                else:
                    groups_[-1]["items"].append(dict(it, depth=0))
            groups_ = [g for g in groups_ if g["items"]]
            if len(groups_) >= 2:
                mid_ = groups_[1:-1]
                if mid_:
                    spec["footer"] = " · ".join([x for x in [spec.get("footer") or ""] + [
                        f"{g['title']}: " + " / ".join(" — ".join(it["parts"]) for it in g["items"]) for g in mid_] if x])[:300]
                i_ = secs.index(cols[0])
                spec["sections"] = secs[:i_] + [groups_[0], groups_[-1]] + secs[i_ + 1:]
                return spec
    if tpl == "beforeafter" and len(cols) == 1 and len(cols[0]["items"]) == 2:
        its2_ = cols[0]["items"]
        hd2_ = [" ".join((it.get("parts") or [""])[:1]) for it in its2_]
        if (re.search(r"as[\s-]*is|현재|현행|기존", hd2_[0], re.I) and re.search(r"to[\s-]*be|목표|미래|개선|바뀐", hd2_[1], re.I)
                and all(len(it.get("parts") or []) >= 2 for it in its2_)):
            # 「- 현재: As-Is | 미스매치, 경로 부족」「- 바뀐 모습: To-Be | 매칭체계, 연결 고도화」 두 줄 — 줄마다 한 칸, 설명은 상자로.
            # 머리 쌍점을 세 조각으로 갈라 왼쪽 칸에 머리만, 오른쪽 칸에 설명이 몰렸다(12-26 v4 1226 요청 29)
            def col_(it):
                pp = [x.strip() for x in it["parts"] if x.strip()]
                title = re.sub(r"\s*[:：]\s*", " ", pp[0]).strip()
                body = [x.strip() for x in re.split(r"\s*[,，]\s*(?![^()]*\))", " · ".join(pp[1:])) if x.strip()]
                return {"kind": "column", "title": title, "points": [], "note": "", "rows": [],
                        "items": [{"parts": [b], "points": [], "depth": 0} for b in body][:MAX_ITEMS]}
            i_ = secs.index(cols[0])
            spec["sections"] = secs[:i_] + [col_(its2_[0]), col_(its2_[1])] + secs[i_ + 1:]
            return spec
    if tpl == "beforeafter" and len(cols) == 1 and len(cols[0]["items"]) >= 3:
        hd_ = [re.split(r"[:：|]", " ".join((it.get("parts") or [""])[:1]))[0] for it in cols[0]["items"]]
        if re.search(r"as[\s-]*is|현재|현행|기존", hd_[0], re.I) and re.search(r"to[\s-]*be|목표|미래|개선", hd_[-1], re.I):
            # 줄 머리가 「현재(As-Is)·전환동력·목표(To-Be)」 — 줄이 단계다. 전후 두 칸에 같은 세 머리가 되풀이됐다(12-26 v4 1226 요청 20)
            its_ = []
            for it in cols[0]["items"]:
                pp = [x.strip() for x in it.get("parts") or [] if x.strip()]
                m_ = re.match(r"^([^:：]{1,16})[:：]\s*(.+)$", pp[0]) if pp else None
                head, rest = (m_.group(1), [m_.group(2), *pp[1:]]) if m_ else (pp[0] if pp else "", pp[1:])
                its_.append({"parts": [head.strip(), " · ".join(rest)] if rest else [head.strip()], "points": [], "depth": 0})
            cols[0].update(kind="roadmap", items=its_)
            spec["template"] = ""
            return spec
    if tpl == "beforeafter" and len(cols) == 1:
        # 「- 산학협력: 현재 | 바뀐 모습」 — 머리를 쌍점으로 붙인 꼴은 세 조각으로, 「|」 없는 「- 전환동력: …」 줄은 밑줄 글로
        # (12-26 v4 1225 요청 29: 머리와 현재가 한 덩이 제목이 되고 전환동력이 셋째 상자가 됨)
        keep_, notes_ = [], []
        for it in cols[0]["items"]:
            pp = list(it.get("parts") or [])
            m_ = re.match(r"^([^:：]{1,14})[:：]\s*(.+)$", pp[0]) if pp else None
            if m_ and len(pp) >= 2:
                keep_.append(dict(it, parts=[m_.group(1).strip(), m_.group(2).strip(), *pp[1:]]))
            elif m_ and len(pp) == 1 and len(cols[0]["items"]) >= 3:
                notes_.append(f"{m_.group(1).strip()} — {m_.group(2).strip()}")
            elif len(pp) == 2 and sum(1 for x in cols[0]["items"] if len(x.get("parts") or []) >= 3) >= 2:
                notes_.append(f"{pp[0]} — {pp[1]}")          # 다른 줄은 「항목 | 현재 | 바뀐 모습」 인데 이 줄만 둘 — 전환동력 같은 덧말
            else:
                keep_.append(it)
        if notes_ and keep_:
            cols[0]["items"] = keep_
            spec["footer"] = " · ".join([x for x in [spec.get("footer") or ""] + notes_ if x])
        elif keep_:
            cols[0]["items"] = keep_
    if tpl == "beforeafter" and len(cols) == 1 and len(cols[0]["items"]) >= 3:
        its0 = cols[0]["items"]
        hd = list(its0[0].get("parts") or [])
        rest = its0[1:]
        if (len(hd) == 2 and not any(re.search(r"\d[\d,]{2,}|[+-]\d", h) for h in hd)      # 「('27)」 같은 연도 표기는 머리다
                and sum(1 for it in rest if len(it.get("parts") or []) == 2) >= 2 and all(len(it.get("parts") or []) <= 2 for it in rest)):
            # 「- 국가·지역 인력 수요 | 본교 공급('27)」 머리 쌍 아래 「- 반도체 +127,000명 | 반도체 184명」 — 왼쪽·오른쪽 열로.
            # 쌍이 한 상자의 제목·밑글로 붙어 수요와 공급이 한 상자에 섞였다(12-26 v4 1226 요청 8)
            left = [it["parts"][0] for it in rest if len(it.get("parts") or []) == 2]
            right = [it["parts"][1] for it in rest if len(it.get("parts") or []) == 2]
            notes_ = []
            for it in rest:
                pp = it.get("parts") or []
                if len(pp) == 1:
                    if len(pp[0]) <= 24 and re.search(r"\d", pp[0]):
                        (left if len(left) < len(right) else right).append(pp[0])
                    else:
                        notes_.append(pp[0])
            mk = lambda title, xs: {"kind": "column", "title": title, "points": [], "note": "", "rows": [],
                                    "items": [{"parts": [x], "points": [], "depth": 0} for x in xs][:MAX_ITEMS]}
            i_ = secs.index(cols[0])
            spec["sections"] = secs[:i_] + [mk(hd[0], left), mk(hd[1], right)] + secs[i_ + 1:]
            if notes_:
                spec["footer"] = " · ".join([x for x in [spec.get("footer") or ""] + notes_ if x])
            return spec
    if tpl == "beforeafter" and len(cols) == 1 and len(cols[0]["items"]) >= 1 \
            and all(len(it.get("parts") or []) >= 3 for it in cols[0]["items"]):
        c0 = cols[0]
        names = [_clean(x) for x in re.split(r"\s*(?:→|->|⇒|\|)\s*", c0.get("title") or "") if _clean(x)]
        before = {"kind": "column", "title": names[0] if len(names) == 2 else "AS-IS", "points": [], "note": "", "rows": [],
                  "items": [{"parts": [it["parts"][0], it["parts"][1]], "points": [], "depth": 0} for it in c0["items"]]}
        after = {"kind": "column", "title": names[1] if len(names) == 2 else "TO-BE", "points": [], "note": "", "rows": [],
                 "items": [{"parts": [it["parts"][0], " · ".join(it["parts"][2:])], "points": [], "depth": 0} for it in c0["items"]]}
        i_ = secs.index(c0)
        spec["sections"] = secs[:i_] + [before, after] + secs[i_ + 1:]
        return spec
    grouped = []
    for sec in secs:
        its = sec.get("items") or []
        if (sec.get("kind") == "column" and len(its) >= 4 and its[0].get("depth", 0) == 0
                and sum(1 for it in its if it.get("depth", 0) == 0) >= 2 and any(it.get("depth", 0) > 0 for it in its)):
            # 「- 프로그램 1 | 이름」 아래 들여 쓴 「  - 추진방향 | …」 — 위 항목마다 열 하나, 아래 항목이 그 열의 상자.
            # 한 열에 열 개 상자로 펼쳐 프로그램과 그 내용이 뒤섞인 격자가 됐다(12-26 v4 1225 요청 26 추진전략 도식)
            for it in its:
                if it.get("depth", 0) == 0:
                    grouped.append({"kind": "column", "title": " ".join(it.get("parts") or []), "points": [], "note": "", "rows": [], "items": []})
                else:
                    grouped[-1]["items"].append(dict(it, depth=0))
            grouped = [g for g in grouped if g["items"] or g["title"]]
        else:
            grouped.append(sec)
    secs = []
    ttl_ = " ".join([str((spec.get("title") or {}).get("head") or ""), str((spec.get("title") or {}).get("text") or ""), str(spec.get("caption") or "")])
    for sec in grouped:
        its_ = sec.get("items") or []
        bar_ = _table_as_bar(sec)
        if bar_:
            sec, foot_ = bar_
            if foot_:
                spec["footer"] = " · ".join([x for x in [spec.get("footer") or ""] + foot_ if x])
            its_ = sec["items"]
        multi_ = _share_donuts(sec, ttl_)
        if multi_:
            secs += multi_
            continue
        if (sec.get("kind") == "column" and len(its_) >= 3 and re.search(r"비중|구성비|비율|배분|분포", ttl_ + " " + str(sec.get("title") or ""))
                and all(len(it.get("parts") or []) >= 2 and (_num(it["parts"][1]) or 0) > 0 for it in its_)):
            # 「영역별 예산 비중」 아래 「① 영역 | 104백만원(1.04%)」 — 몫을 나란한 상자 글로만 보였다. 비중은 도넛으로
            # (12-26 v4 1225 요청 38)
            sec = {**sec, "kind": "donut"}
        if (sec.get("kind") == "column" and len(its_) >= 2
                and all(len(it.get("parts") or []) == 2 and len(_arrow_split(it["parts"][1])) >= 3 for it in its_)):
            # 「P1 이름: 가 → 나 → 다」 줄들 — 이름을 왼쪽 머리로 둔 흐름 줄로. 열 상자 안에 화살표 글이 한 덩이로 들어갔다
            # (12-26 v4 1225 요청 30 학생 모집·학습지속 도식)
            sec = {"kind": "flow", "title": sec.get("title") or "", "points": [], "note": "", "items": [], "lead": True,
                   "rows": [[it["parts"][0], *[_clean(x) for x in _arrow_split(it["parts"][1]) if _clean(x)]][:6] for it in its_]}
        secs += _split_scales(sec)
    out = []
    for sec in secs:
        names = [_clean(x) for x in re.split(r"\s*\|\s*", sec.get("title") or "") if _clean(x)]
        if len(names) >= 2:
            # 다른 갈래 제목을 되풀이한 이름(「열: 운영주체 | 성과관리」 — 성과관리는 위 순환의 제목)은 열 이름에서 뺀다.
            # 상자 둘이 이름 둘에 하나씩 나뉘어 같은 제목 칸이 둘 생겼다(12-26 v4 1226 요청 21)
            others_ = {_clean(x.get("title") or "") for x in secs if x is not sec}
            names = [n for n in names if n not in others_] or names
            if len(names) == 1:
                sec = dict(sec, title=names[0])
        if (len(names) == 2 and len(names[1]) >= 14 and len(names[1]) >= 1.6 * len(names[0]) and len(names[1].split()) >= 3
                and sec.get("kind") == "column"):
            # 「열: 인력체계 구축 전략 | JA교원·MD전담교원… 3종 전담인력 확립」 — 「|」 뒤는 열 이름이 아니라 요지 문장. 이름 둘로 읽어
            # 상자를 둘로 쪼개거나 「|」 째 긴 제목이 됐다(12-26 v4 1226 요청 24). 이름 하나 + 밑줄 글로
            sec = dict(sec, title=names[0], note=(sec.get("note") or names[1]))
            names = names[:1]
        its_ = sec.get("items") or []
        grp_ = _label_run_split(sec, spec.get("title") or {}) if sec.get("kind") == "column" and len(names) <= 1 else None
        if grp_:
            out += grp_
            continue
        if (sec.get("kind") == "column" and len(names) >= 2 and len(its_) >= 2 and len(its_) != len(names)
                and all(len(it.get("parts") or []) == 1 and len(_arrow_split(it["parts"][0])) >= len(names) for it in its_)
                and sum(1 for it in its_ if len(_arrow_split(it["parts"][0])) == len(names)) >= 0.6 * len(its_)):
            # 「열: 프로그램1 | 프로그램2」 아래 「A → B」 줄마다 열별 한 칸 — 열로 갈라 넣는다. 열 제목이 「|」 째 찍히고 줄마다
            # 화살표 낀 상자 하나가 됐다(12-26 v4 1225 요청 29)
            for j, nm in enumerate(names):
                out.append({"kind": "column", "title": nm, "points": [], "note": "", "rows": [],
                            "items": [{"parts": _parts(_cells_k(it["parts"][0], len(names))[j]), "points": [], "depth": 0} for it in its_][:MAX_ITEMS]})
            continue
        if (sec.get("kind") == "column" and len(names) >= 2 and len(its_) >= 2 * len(names) and len(its_) % len(names) == 0
                and all(len(it.get("parts") or []) == 2 for it in its_)
                and all(len(it["parts"][0]) <= 14 for it in its_)
                and sum(len(it["parts"][1]) for it in its_) >= 2 * sum(len(it["parts"][0]) for it in its_)):
            # 「열: 프로그램 1 — … | 프로그램 2 — …」 아래 「- 거버넌스 구축 | 설명」 머리·설명 줄 여섯 — 차례대로 열마다 나눈다.
            # 칸 j 를 열 j 로 읽어 머리는 왼쪽, 설명은 오른쪽 열로 찢어졌다(12-26 v4 1226 요청 21 과제2 추진전략)
            per = len(its_) // len(names)
            for j, nm in enumerate(names):
                out.append({"kind": "column", "title": nm, "points": [], "note": "", "rows": [],
                            "items": [dict(it, depth=0) for it in its_[j * per:(j + 1) * per]][:MAX_ITEMS]})
            continue
        if (sec.get("kind") == "column" and len(names) >= 2 and len(its_) >= 2 and len(its_) != len(names)
                and all(len(it.get("parts") or []) == len(names) for it in its_)):
            # 「열: 대외 여건 | 대내 역량」 아래 「- 수요 173,600명 | 연혁 58년」 — 칸 j 를 열 j 로. 한 상자에 대외·대내가 위아래로 붙었다
            # (12-26 v4 1226 요청 12 비전 체계)
            for j, nm in enumerate(names):
                out.append({"kind": "column", "title": nm, "points": [], "note": "", "rows": [],
                            "items": [{"parts": _parts(it["parts"][j]), "points": [], "depth": 0} for it in its_][:MAX_ITEMS]})
            continue
        if sec.get("kind") == "column" and len(names) >= 2 and len(names) == len(sec.get("items") or []):
            for nm, it in zip(names, sec["items"]):
                parts = list(it.get("parts") or [])
                if len(parts) >= 2 and (parts[0] in nm or nm.startswith(parts[0][:4])):
                    parts = parts[1:]                    # 상자 첫 조각이 열 이름이면 뗀다(「프로그램 1 | 거버넌스 → …」)
                body = " ".join(parts)
                m_ = re.match(r"^(.{1,16}?)\s*[|｜]\s*(.+)$", body)   # 화살표 줄은 조각으로 안 나뉜다 — 「프로그램 1 | …」 머리 떼기
                if m_ and (m_.group(1) in nm or nm.startswith(m_.group(1)[:4])):
                    body = m_.group(2)
                steps = [x.strip() for x in _arrow_split(body) if x.strip()]
                items = ([{"parts": _parts(x), "points": [], "depth": 0} for x in steps] if len(steps) >= 2
                         else [{"parts": parts or [nm], "points": list(it.get("points") or []), "depth": 0}])
                out.append({"kind": "column", "title": nm, "points": [], "note": "", "rows": [], "items": items[:MAX_ITEMS]})
        else:
            out.append(sec)
    spec["sections"] = out
    return spec


def _share_donuts(sec: dict, spec_title: str = ""):
    """「학과 구성 차트」 아래 「- 공학계열: 10개 학과, 917명」 — 몫이 값 여럿이면 값 자리마다 도넛 하나(나란히). 상자 글로만 보였다
    (12-26 v4 1226 요청 9 — 메모의 「학과 구성 차트」 계획). 모든 줄이 같은 자리에 같은 단위의 수를 가질 때만. 맞지 않으면 None."""
    its = sec.get("items") or []
    if sec.get("kind") != "column" or len(its) < 3 \
            or not re.search(r"구성|비중|비율|배분|분포", spec_title + " " + str(sec.get("title") or "")):
        return None
    rows = []
    for it in its:
        pp = list(it.get("parts") or [])
        if len(pp) < 2:
            return None
        vals = [v.strip() for x in pp[1:] for v in re.split(r"\s*[,，/·]\s*", x) if v.strip()]
        if not vals or any(_num(v) is None or not re.match(r"^[\d,.]+", v) for v in vals):
            return None
        rows.append((pp[0], vals))
    k = len(rows[0][1])
    unit = lambda v: re.sub(r"^[\d,.]+\s*", "", v)
    if k < 2 or any(len(v) != k for _, v in rows) or any(len({unit(v[j]) for _, v in rows}) != 1 for j in range(k)):
        return None
    out = []
    for j in range(k):
        u = unit(rows[0][1][j]).strip()
        m_ = re.match(r"^개\s*(\S+)$", u)                       # 「10개 학과」 → 학과 수, 「917명」 → 인원(명)
        lab = f"{m_.group(1)} 수" if m_ else "인원(명)" if u == "명" else f"금액({u})" if re.search(r"원$", u) else (u or f"값 {j + 1}")
        out.append({"kind": "donut", "title": lab, "points": [], "note": "", "rows": [],
                    "items": [{"parts": [nm, v[j]], "points": [], "depth": 0} for nm, v in rows][:MAX_ITEMS]})
    return out


def _table_as_bar(sec: dict):
    """열 안에 「|」 표를 적은 꼴 — 머리 줄(값 없음) 아래 같은 칸 수의 수치 줄이 둘 넘으면 막대 차트로. 상자에 「+127,000 · +15,000 …」 가
    한 줄로 붙어 보였다(12-26 v4 1226 요청 8). 머리 칸이 줄보다 많으면 머리 칸을 가로축으로(표를 돌려), 「합계」 칸·줄은 막대에서 뺀다.
    칸 수가 다른 덧말 줄(「주 | …」)은 밑글로 돌려준다. 맞지 않으면 None."""
    its = sec.get("items") or []
    if sec.get("kind") != "column" or len(its) < 3:
        return None
    hd = list(its[0].get("parts") or [])
    if len(hd) < 3 or any(_num(c) is not None for c in hd[1:]):
        return None
    body = [list(it.get("parts") or []) for it in its[1:] if len(it.get("parts") or []) == len(hd)]
    extra = [(pp[0] + ": " + " ".join(pp[1:])) if len(pp) >= 2 and len(pp[0]) <= 4 else " ".join(pp)
             for it in its[1:] for pp in [list(it.get("parts") or [])] if len(pp) != len(hd)]
    is_v = lambda c: _num(c) is not None or c.strip() in ("-", "–", "—", "")
    if len(body) < 2 or not all(all(is_v(c) for c in r[1:]) for r in body) \
            or sum(1 for r in body for c in r[1:] if _num(c) is not None) < len(body) * (len(hd) - 1) * 0.5:
        return None
    total_ = re.compile(r"^(?:합계|총계|계|소계|전체)$")
    keep_c = [j for j in range(1, len(hd)) if not total_.match(hd[j].strip())]
    body = [r for r in body if not total_.match(r[0].strip())]
    if len(keep_c) >= len(body):                             # 머리 칸이 가로축 — 줄마다 계열
        rows_ = [[hd[j], *[r[j] for r in body]] for j in keep_c]
        series_ = [hd[0], *[r[0] for r in body]]
    else:
        rows_ = [[r[0], *[r[j] for j in keep_c]] for r in body]
        series_ = [hd[0], *[hd[j] for j in keep_c]]
    rows_ = [[c if _num(c) is not None or k == 0 else "" for k, c in enumerate(r)] for r in rows_]
    items = [{"parts": series_, "points": [], "depth": 0}] + [{"parts": r, "points": [], "depth": 0} for r in rows_]
    return {"kind": "bar", "title": sec.get("title") or "", "points": [], "note": "", "rows": [], "items": items[:MAX_ITEMS + 1],
            "head": True}, extra


def _arrow_split(text: str) -> list[str]:
    """상자 사이 화살표로 나눈다 — 괄호 안이나 숫자 사이 화살표(「15→30개사」「(15 → 50개사)」)는 값의 변화라 나누지 않는다.
    「15→30개사」 에서 상자가 「…, 15」 와 「30개사 등록」 으로 갈렸다(12-26 v4 1225 요청 29)."""
    out, buf, depth, i = [], "", 0, 0
    arrows = ("=>", "->", "→", "⇒")
    while i < len(text):
        ch = text[i]
        if ch in "(（[":
            depth += 1
        elif ch in ")）]" and depth:
            depth -= 1
        hit = next((a for a in arrows if text.startswith(a, i)), None)
        if hit and depth == 0:
            prev_ = buf.rstrip()[-1:] if buf.rstrip() else ""
            nxt_ = text[i + len(hit):].lstrip()[:1]
            if not (prev_.isdigit() and nxt_.isdigit()):
                out.append(buf.strip())
                buf, i = "", i + len(hit)
                continue
        buf += ch
        i += 1
    out.append(buf.strip())
    return out


def _cells_k(text: str, k: int) -> list[str]:
    """화살표로 나눈 조각을 k 칸으로 — 넘치는 조각은 마지막 칸에 화살표로 이어 붙인다."""
    segs = _arrow_split(text)
    return segs[:k - 1] + [" → ".join(segs[k - 1:])]


def _split_scales(sec: dict) -> list[dict]:
    """선 차트의 계열 크기가 여덟 배 넘게 다르면 크기 무리마다 차트를 나눈다 — 480 건과 4 건을 한 눈금에 그려 작은 계열이
    바닥에 깔리고 값 글자가 겹쳤다(12-26 v4 1225 요청 27 연차별 목표 추이). 막대는 작은 계열을 꺾은선으로 겹쳐 따로 다룬다."""
    if sec.get("kind") != "line":
        return [sec]
    items = [it for it in sec.get("items") or [] if it.get("parts")]
    if len(items) < 3 or not all(_num(c) is None for c in items[0]["parts"][1:]):
        return [sec]
    head, body = items[0]["parts"], items[1:]
    n = len(head) - 1
    if n < 2:
        return [sec]
    smax = []
    for k in range(n):
        vs = [_num(it["parts"][k + 1]) for it in body if len(it["parts"]) > k + 1]
        smax.append(max((v for v in vs if v is not None), default=0) or 0)
    if not all(smax) or max(smax) < 8 * min(smax):
        return [sec]
    order = sorted(range(n), key=lambda k: -smax[k])
    groups: list[list[int]] = [[order[0]]]
    for k in order[1:]:
        if smax[groups[-1][0]] < 8 * smax[k]:
            groups[-1].append(k)
        else:
            groups.append([k])
    out = []
    for g in groups:
        g = sorted(g)
        its = [{"parts": [head[0]] + [head[k + 1] for k in g], "points": [], "depth": 0}]
        its += [{"parts": [it["parts"][0]] + [(it["parts"][k + 1] if len(it["parts"]) > k + 1 else "") for k in g], "points": [], "depth": 0}
                for it in body]
        out.append(dict(sec, items=its, title=sec.get("title") or ""))
    return out


def _parse_raw(text: str) -> dict | None:
    """```도식 글 → spec. 갈래 낱말 줄(제목·열·순환·단계·위계·흐름)이 하나도 없으면 None(옛 「상자 → 상자」 표 도식으로)."""
    text = str(text or "")[:MAX_SPEC]
    text = "\n".join(ln[:MAX_LINE] for ln in text.split("\n"))   # 줄·전체 길이 상한(보안 검토)
    # 울타리 뒤 낱말은 언어 이름(「```도식」)일 때만 뗀다 — 「```흐름:」「```단계: 제목」 처럼 갈래 줄이 울타리에 붙으면 그 갈래를 같이 떼어
    # 「갈래 줄이 없다」 로 거절되거나 단계 도식이 제목 띠를 잃었다(12-26 v4 1226 요청 13)
    src = re.sub(r"^```(?:[^\s:：]*(?=\s*$|\s*\n))?\s*|```\s*$", "", str(text or "").strip()).strip("\n")
    src = _tree_glyphs(src)
    spec: dict = {"title": None, "sections": [], "footer": "", "color": [], "size": 1.0}
    cur: dict | None = None
    seen_kw = False

    def new_section(kind: str, title: str) -> dict:
        sec = {"kind": kind, "title": _clean(title), "points": [], "items": [], "note": "", "rows": []}
        spec["sections"].append(sec)
        return sec

    for raw in src.split("\n"):
        line = raw.rstrip()
        if not line.strip() or re.fullmatch(r"\s*[↓⇓▼]+\s*", line):
            continue
        if re.match(r"\s*```", line):
            # 도식 글 가운데 끼운 울타리 줄(「```도식」) — 「도식」 이 상자가 되고 흐름 줄이 열 상자에 글로 들어갔다(12-26 v4 1226 요청 17)
            rest_ = re.sub(r"^\s*```(?:[^\s:：]*(?=\s*$))?\s*", "", line)
            cur = None                                       # 울타리 안 글은 앞 묶음의 상자가 아니라 새 묶음
            if not rest_.strip():
                continue
            line = rest_
        kline = re.sub(r"^\s*#+\s*", "", re.sub(r"\*\*|__", "", line))       # 「## 열」「**[추진전략]**」 도 갈래 줄로
        m = _KW_RE.match(kline) or _KW_BARE.match(kline)
        if (m and m.re is _KW_RE and cur is not None and cur["items"] and cur["kind"] == "cycle"
                and _KW[m.group(1).lower()] == "cycle" and m.group(1).lower() in ("환류", "고리") and _clean(m.group(3) or "")):
            # 같은 갈래 묶음 안의 「환류: 개선」 은 단계 이름이 갈래 낱말과 같은 항목 — 새 빈 순환 묶음이 되어 넷째 단계가 사라졌다
            # (12-26 v4 1225 요청 36 점검 중 발견)
            m = None
        if m:
            kind = _KW[m.group(1).lower()]
            rest = _clean(m.group(3) if m.re is _KW_RE else "")
            seen_kw = seen_kw or kind not in ("color", "size", "footer", "template")
            if kind == "title":
                rest = re.sub(r"^(?:(?:제목|머리|title)\s*[:：]\s*)+", "", rest, flags=re.I)   # 「제목: 제목: …」(12-26 v4 1226 요청 17)
                p = _parts(rest)
                word = m.group(1)
                if p and len(p) == 1 and word.lower() not in ("제목", "머리", "띠", "제목띠", "머리띠", "title", "banner"):
                    p = [word, p[0]]                             # 「[추진전략] 요지」 — 낱말이 머리, 뒤 글이 요지
                spec["title"] = {"head": p[0] if p else "", "text": " ".join(p[1:]) if len(p) > 1 else ""}
                cur = None
                continue
            if kind == "color":
                spec["color"] += [w for w in re.split(r"[\s,·/]+", rest) if w]
                continue
            if kind == "template":
                spec["template"] = rest
                continue
            if kind == "size":
                mm = re.search(r"(\d{2,3})\s*%", rest)
                spec["size"] = (int(mm.group(1)) / 100 if mm else 0.85 if re.search(r"작|줄|small", rest) else
                                1.15 if re.search(r"크|키|large|big", rest) else 1.0)
                spec["size"] = min(max(spec["size"], 0.7), 1.3)
                continue
            if kind == "footer":
                spec["_footer_pending"] = (cur, rest)
                spec["footer"] = rest
                continue
            if spec.get("_footer_pending") and spec["_footer_pending"][0] is not None:
                spec["_footer_pending"][0]["note"] = spec["_footer_pending"][1]          # 묶음 사이의 「아래」 는 그 묶음 밑줄
                spec["footer"] = ""
            spec.pop("_footer_pending", None)
            if len(spec["sections"]) >= MAX_SECTIONS:
                cur = None
                continue
            cur = new_section(kind, rest)
            continue
        hm_ = re.fullmatch(r"\s*(?![-*•·])([^:：|→]{1,24}?)\s*[:：]\s*", kline)
        if hm_ and cur is not None and cur.get("kind") == "roadmap" and cur.get("items") and len(spec["sections"]) < MAX_SECTIONS:
            # 단계 묶음 뒤 「P2 전공적응·기초역량 강화 전략:」 — 같은 갈래 새 묶음. 가운뎃점 때문에 이름 줄로 못 읽어 여섯째 단계 상자가
            # 됐다(12-26 v4 1226 요청 23)
            cur = new_section("roadmap", hm_.group(1))
            continue
        if hm_ and cur is not None and len(spec["sections"]) < MAX_SECTIONS:
            # 묶음 안의 「주체:」 처럼 갈래 낱말이 아닌 이름만 쓴 줄은 새 묶음(열)의 제목 — 순환 단계 넷 뒤에 「주체:」 와 조직 넷이
            # 순환 상자로 들어가 8단계 순환이 됐다(12-26 v4 1225 요청 36 성과관리 체계 도식)
            cur = new_section("column", hm_.group(1))
            continue
        if cur is None:
            if "→" in line or "->" in line:
                cur = new_section("flow", "")
            elif spec["title"] is not None and (_ITEM.match(line) and _ITEM.match(line).group(2)
                                                or re.match(r"^\s*[①-⑳]", line) and re.search(r"[|｜]", line)):
                # 「① 이름 | 값」 처럼 머리표 없이 번호로 쓴 항목 줄도 — 제목 띠만 남고 영역 넷이 사라졌다(12-26 v4 1225 요청 38 예산 비중)
                # 「제목:」 아래 갈래 줄 없이 쓴 「- 1차년도 | …」 항목들 — 첫 줄만 제목 요지가 되고 나머지는 버려졌다
                # (12-26 v4 1225 요청 23 추진전략 도식, 다섯 해 중 넷이 사라짐). 이름 없는 열로 받는다
                cur = new_section("column", "")
            elif spec["title"] is not None and not spec["sections"] and not spec["title"]["text"]:
                spec["title"]["text"] = _clean(line)             # 제목 줄 바로 다음 맨 글 줄은 요지
                continue
            else:
                if spec["title"] is None and not spec["sections"] and not spec.get("caption"):
                    # 갈래 줄 앞 맨 글 첫 줄(「학과 구성 차트」)은 그리지 않지만 도식 뜻으로 남긴다 — 버려져 구성 차트를 상자 글로 그렸다(12-26 v4 1226 요청 9)
                    spec["caption"] = _clean(line)[:60]
                continue
        if spec.get("_footer_pending"):
            spec.pop("_footer_pending", None)
        if cur["kind"] in ("roadmap", "column", "cycle") and re.match(r"^\s*(?:→|->|⇒)\s*\S", line) and len([b for b in _arrow_split(line) if b.strip()]) <= 1:
            # 「단계:」 아래 「→ 전환: …」 처럼 앞에만 화살표를 붙인 단계 줄 — 화살표를 떼고 「이름: 내용」 으로 읽는다. 화살표째
            # 한 덩이 머리가 되어 밑글이 비었다(12-26 v4 1226 요청 19 추진전략)
            line = re.sub(r"^(\s*)(?:→|->|⇒)\s*", r"\1", line)
        if cur["kind"] == "flow" or ("→" in line or "->" in line) and cur["kind"] != "tree":
            boxes = [_clean(b) for b in _arrow_split(re.sub(r"^\s*[-*•·]\s+", "", line)) if _clean(b)]
            # 둘째 상자부터 「3대 전략: 학사구조 혁신 | 채용직결형 | …」 — 상자 안 나열의 「|」 는 가운뎃점으로(세로줄째 찍혔다,
            # 12-26 v4 1226 비전 흐름). 첫 상자의 「|」 는 줄 이름 머리라 그대로
            boxes = boxes[:1] + [re.sub(r"\s*[|｜]\s*", " · ", b) for b in boxes[1:]]
            if boxes:
                if cur["kind"] != "flow":
                    # 「  - 5개년 목표 | 1차 … → 2차 …」 — 「|」 머리·들여쓰기를 살린다(이름과 화살표 줄이 한 덩이 굵은 글이 됐다, 12-26 v4 1225 요청 26)
                    im_ = _ITEM.match(line)
                    body_ = im_.group(6) if im_ else line.strip()
                    lab_ = re.match(r"^([^:：→|]{1,30})[:：]\s*(.+)$", body_)
                    pp_ = (_parts(body_) if re.search(r"[|｜]", body_.split("→")[0])
                           else [lab_.group(1).strip(), lab_.group(2).strip()] if lab_ else [" → ".join(boxes)])
                    cur["items"].append({"parts": pp_, "points": [], "depth": _indent(im_.group(1)) if im_ else 0})
                else:
                    hp_ = _parts(boxes[0]) if re.search(r"[|｜]", boxes[0]) else [boxes[0]]
                    lb_ = re.match(r"^([^:：]{1,20})[:：]\s*(.+)$", boxes[0])
                    if (len(hp_) == 1 and lb_ and len(boxes) >= 3
                            and not any(re.match(r"^[^:：]{1,20}[:：]\s*\S", b) for b in boxes[1:])):
                        # 「P1 모집·충원 전략: 체험캠프 → 전환관리 → 정착」 — 쌍점 앞은 줄 이름(왼쪽 머리). 이름이 첫 상자 글에 붙었다
                        # (12-26 v4 1226 요청 23). 다른 상자에도 「이름:」 이 있으면 상자마다 머리라 그대로 둔다
                        hp_ = [lb_.group(1).strip(), lb_.group(2).strip()]
                    if len(hp_) > 1:
                        # 「- 학생 모집 전략 | 체험캠프 → 협력고교 → …」 — 「|」 앞은 줄 이름(왼쪽 머리 상자). 첫 상자에 이름이 붙어
                        # 「전략 | 체험캠프 개발」 한 상자가 됐다(12-26 v4 1225 요청 23)
                        cur["lead"] = True
                        cur["rows"].append([" · ".join(hp_[:-1]), hp_[-1], *boxes[1:]][:6])
                    elif len(boxes) > 6 and not cur.get("lead") and not cur["rows"]:
                        # 상자 일곱 넘는 한 줄 흐름은 접어 잇는다 — 여섯에서 잘려 7단계 절차의 「사후 환류」 가 사라졌다(12-26 v4 1225 요청 39)
                        cur["wrap"] = True
                        bx_ = boxes[:MAX_ITEMS]
                        per_ = -(-len(bx_) // -(-len(bx_) // CHAIN_ROW))         # 줄마다 고르게(7 → 4+3)
                        cur["rows"] += [bx_[j:j + per_] for j in range(0, len(bx_), per_)]
                    else:
                        cur["rows"].append(([""] if cur.get("lead") else []) + boxes[:6])
            continue
        im = _ITEM.match(line)
        depth = _indent(im.group(1)) if im else _indent(re.match(r"^\s*", line).group(0))
        body = im.group(6) if im else line
        is_point = bool(im and im.group(3))
        if not _clean(body):
            continue
        if cur["kind"] == "matrix":
            # 매핑 칸은 빈 칸도 자리다 — 빈 조각을 버리면 뒤 ●·○ 가 앞 열로 밀린다
            cells = [_clean(c) for c in re.split(r"\s*[|｜]\s*", body)]
            cur["items"].append({"parts": cells, "points": [], "depth": 0})
        elif cur["kind"] == "tree":
            cur["items"].append({"parts": _parts(body), "points": [], "depth": depth})
        elif is_point and cur["items"]:
            cur["items"][-1]["points"].append(_clean(body))
        elif is_point:
            cur["points"].append(_clean(body))
        else:
            cur["items"].append({"parts": _parts(body), "points": [], "depth": depth, "_bare": not im})
    secs_ = []
    for sec in spec["sections"]:
        its_ = sec["items"]
        heads_ = [i for i, it in enumerate(its_) if it.pop("_bare", False)]
        if (sec["kind"] == "column" and not sec["title"] and len(heads_) >= 2 and heads_[0] == 0
                and all(b - a >= 2 for a, b in zip(heads_, heads_[1:] + [len(its_)]))):
            # 「열:」 아래 머리 줄(글머리 없음)마다 「- 항목」 이 딸린 꼴 — 머리 줄이 열 이름이다. 한 묶음 상자 열둘로 펼쳐져
            # 「P2 매칭 및 유지취업 관리」 가 항목 사이에 끼었다(12-26 v4 1226 요청 29)
            for a, b in zip(heads_, heads_[1:] + [len(its_)]):
                secs_.append({**sec, "title": " · ".join(its_[a]["parts"]), "items": its_[a + 1:b], "points": []})
            continue
        if not sec["title"] and heads_ == [0] and len(its_) >= 3 and sec["kind"] not in ("matrix", "tree"):
            # 「단계:」 (제목 없음) 다음 글머리 없는 한 줄 + 「- 항목」 들 — 그 한 줄은 제목이다. 첫 상자로 읽혀 단계가 하나 늘고
            # 여섯 칸이 다섯+하나로 접혔다(12-29 v4 1230 요청 30: 「1단계 기반 구축·전환('26~'27)」 이 첫 단계 상자)
            sec = {**sec, "title": " · ".join(its_[0]["parts"]), "items": its_[1:]}
        secs_.append(sec)
    spec["sections"] = secs_
    fp = spec.pop("_footer_pending", None)
    if fp:
        spec["footer"] = fp[1]
    for sec in spec["sections"]:
        if not (sec["items"] or sec["points"] or sec["rows"]) and sec["kind"] in ("column", "cycle", "roadmap") and "|" in sec["title"]:
            # 「열: S(반도체) | 코어기업 … 」 처럼 갈래 줄 하나에 제목과 내용을 함께 쓰고 항목 줄이 없는 묶음 — 빈 묶음으로 버려져
            # 열 넷이 사라지고 제목 띠만 남았다(12-23 v4 재회차 2.1 트랙 도식). 앞은 묶음 제목, 뒤는 상자 하나로
            p_ = _parts(sec["title"])
            if len(p_) >= 3 and sec["kind"] == "column":
                # 「열: 정원 확대 | 비특성화 감축 | 표준절차 | 전담조직」 — 셋 넘게 나란한 이름은 상자들(첫 이름이 묶음 제목, 나머지가
                # 한 상자 글로 뭉쳤다, 12-26 v4 1226 요청 17)
                sec["title"] = ""
                sec["items"] = [{"parts": [x], "points": [], "depth": 0} for x in p_[:MAX_ITEMS]]
                continue
            sec["title"] = p_[0] if p_ else ""
            if len(p_) > 1:
                sec["items"] = [{"parts": p_[1:], "points": [], "depth": 0}]
        if (len(sec["items"]) == 1 and sec["kind"] in ("column", "cycle", "roadmap") and len(sec["items"][0]["parts"]) == 1
                and not sec["items"][0]["points"]):
            # 「열:」 아래 상자 넷을 한 줄에 「→」 로 이어 써 상자 하나가 됐다(12-23 v4 재회차 요청 38 영역별 예산 비중) — 화살표마다 상자로
            segs_ = [x.strip() for x in _arrow_split(sec["items"][0]["parts"][0]) if x.strip()]
            if len(segs_) >= 2:
                sec["items"] = [{"parts": _parts(x), "points": [], "depth": 0} for x in segs_]
        if not sec["items"] and sec["points"] and sec["kind"] in ("column", "cycle", "roadmap"):
            sec["items"] = [{"parts": _parts(p), "points": [], "depth": 0} for p in sec["points"]]     # 머리표만 쓴 묶음 — 그 줄들이 상자
            sec["points"] = []
        sec["items"] = sec["items"][:MAX_ITEMS if sec["kind"] != "tree" else 30]
        sec["points"] = sec["points"][:6]
    spec["sections"] = [s for s in spec["sections"] if s["items"] or s["rows"] or s["points"]]
    if not seen_kw:
        return _template_only(src, spec) or _with_meta(_infer(_strip_meta(src)), spec)
    if spec.get("template") and not any(x["items"] or x["rows"] or x["points"] for x in spec["sections"]):
        # 「틀: 단계 / 제목: … / - STEP …」 — 제목 줄만 갈래로 읽혀 단계 항목이 통째로 버려졌다(12-22 v4 작업본 86쪽)
        got = _template_only(src, spec)
        if got:
            return got
    if not spec["sections"] and not (spec["title"] and spec["title"]["head"]):
        return None
    return spec


def _infer(src: str) -> dict | None:
    """갈래 낱말 없이 쓴 도식 — 첫 맨 글 줄은 제목, 「|」 로 나눈 줄은 나란한 상자(열), 「A → B」 줄은 흐름으로 읽는다.
    갈래 낱말을 빼먹으면 옛 화살표 칸 표로만 남아 그림이 되지 않았다(12-12 v4 회차 12: 메인 도식 13개 중 8개)."""
    lines = [ln.strip() for ln in src.split("\n") if ln.strip() and not re.fullmatch(r"[↓⇓▼]+", ln.strip())
             and not re.match(r"`{3}", ln.strip())]
    # 「→ 다음 상자」 로 시작하는 줄은 앞 줄 흐름의 이음 — 「정원조정위원회 / → 법인 이사회 / → …」 의 첫 상자가 제목 띠가 되고
    # 흐름이 셋으로 쪼개졌다(12-25 v4 1225 요청 17)
    merged: list[str] = []
    for ln in lines:
        m_ = re.match(r"^(?:→|->|⇒|=>)\s*(.+)$", ln)
        if m_ and merged:
            merged[-1] = merged[-1] + " → " + m_.group(1)
        else:
            merged.append(ln)
    lines = merged
    arrows = [ln for ln in lines if re.search(r"→|->|⇒", ln)]
    pipes = [ln for ln in lines if re.search(r"[|｜]", ln) and ln not in arrows]
    if not arrows and not pipes:
        return _infer_chain(src, lines)
    piped = [ln for ln in arrows if re.search(r"[|｜]", re.split(r"→|->|⇒|=>", ln)[0])]
    if len(arrows) >= 2 and len(piped) * 2 >= len(arrows):
        return _infer_steps(lines, arrows)
    staged = _infer_staged(lines, arrows)
    if staged:
        return staged
    pairs = [ln for ln in arrows if len(re.split(r"\s*(?:→|->|⇒|=>)\s*", ln.strip())) == 2]
    if not pipes and not (len(arrows) >= 2 and len(pairs) == len(arrows)):
        return None                                    # 「상자 → 상자」 흐름만 있으면 한글에서 고치기 쉬운 옛 표 도식 그대로
    spec: dict = {"title": None, "sections": [], "footer": "", "color": [], "size": 1.0}
    first = lines[0] if lines else ""
    rest = lines
    if first and first not in arrows and first not in pipes:
        spec["title"] = {"head": _clean(first.rstrip(":：")), "text": ""}
        rest = lines[1:]
    lefts = {_clean(re.split(r"\s*(?:→|->|⇒|=>)\s*", re.sub(r"^\s*[-*•·]\s+", "", ln))[0]) for ln in arrows}
    pipes = [ln for ln in pipes if not set(_parts(ln)) <= lefts]   # 화살표 줄 앞쪽을 늘어놓은 줄은 되풀이라 뺀다
    if pipes:
        parts = [p for ln in pipes for p in _parts(re.sub(r"^\s*[-*•·]\s+", "", ln))]
        if len(pipes) == 1:
            spec["sections"].append({"kind": "column", "title": "", "points": [], "note": "", "rows": [],
                                     "items": [{"parts": [x], "points": [], "depth": 0} for x in parts[:MAX_ITEMS]]})
        else:
            spec["sections"].append({"kind": "column", "title": "", "points": [], "note": "", "rows": [],
                                     "items": [{"parts": _parts(re.sub(r"^\s*[-*•·]\s+", "", ln)), "points": [], "depth": 0} for ln in pipes[:MAX_ITEMS]]})
    if arrows:
        rows = [[_clean(b) for b in _arrow_split(re.sub(r"^\s*[-*•·]\s+", "", ln)) if _clean(b)][:6] for ln in arrows]
        spec["sections"].append({"kind": "flow", "title": "", "points": [], "note": "", "rows": [r for r in rows if r][:8], "items": [],
                                 "map": len(arrows) > 1 and all(len(r) == 2 for r in rows if r)})
    spec["sections"] = [x for x in spec["sections"] if x["items"] or x["rows"]]
    return spec if spec["sections"] else None


_GROUP_HEAD = re.compile(r"^(?:[-*•·]\s*)?([^:：|→]{2,16}?)\s*[:：]\s*(.*)$")
_SEQ_WORD = re.compile(r"절차|단계|흐름|과정|순서|일정")
CHAIN_ROW = 5                                         # 흐름 한 줄에 놓는 상자 수 — 넘으면 다음 줄로 접는다


_TPL_KIND = {"steps": "단계", "org": "위계", "beforeafter": "열", "hub": "열"}


def chain_spec(src: str) -> str | None:
    """갈래 낱말 없이 쓴 화살표 흐름(「A / → B / → C」·「A → B → C」)을 흐름 도식 글로 — 그림 도식(hwp_diagram)에서만 쓴다.
    본문 ```도식 블록의 단순 흐름은 한글에서 고치기 쉬운 옛 표로 두지만(_infer), 그림으로 그려 달라는 부름에서 같은 글이 첫 상자를
    제목 띠로 잘못 읽거나(12-25 v4 1225 요청 17) 갈래 없음으로 거절됐다."""
    src = "\n".join(ln[:MAX_LINE] for ln in str(src or "")[:MAX_SPEC].split("\n"))   # 정규식 전에 길이 상한(_parse_raw 와 같이)
    lines = [ln.strip() for ln in src.split("\n") if ln.strip() and not re.match(r"`{3}", ln.strip())
             and not re.fullmatch(r"[↓⇓▼]+", ln.strip())]
    lv_ = _level_tree(lines) or _map_tree(lines)
    if lv_:
        return lv_
    merged: list[str] = []
    for ln in lines:
        m_ = re.match(r"^(?:→|->|⇒|=>)\s*(.+)$", ln)
        if m_ and merged:
            merged[-1] = merged[-1] + " → " + m_.group(1)
        else:
            merged.append(ln)
    chains = [ln for ln in merged if re.search(r"→|->|⇒|=>", ln)]
    if not chains:
        return None
    rest = [ln for ln in merged if ln not in chains and not _is_meta(ln)]
    head = ("제목: " + _clean(rest[0].rstrip(":：")) + "\n") if len(rest) == 1 else ""
    out = head + "흐름:\n" + "\n".join(chains)
    return out if parse(out) else None


_RUN_LABEL = re.compile(r"^(\S{1,6}?)\s*\d{1,2}\s*[:：.]?\s")


def _label_run_split(sec: dict, title) -> list[dict] | None:
    """한 열에 두 묶음이 이어진 꼴 — 앞 상자들은 번호 머리 없이, 뒤 상자들은 「전략 1: …」「전략 2: …」 처럼 같은 낱말+번호 머리.
    두 묶음을 한 줄로 이어 그려 전략방향 넷과 전략 셋이 한 덩이 상자 일곱이 되었다(12-26 v4 1226 요청 13 연계 구조).
    제목이 「A × B」 꼴이면 두 열 제목으로 쓴다."""
    its_ = sec.get("items") or []
    if len(its_) < 4:
        return None
    heads = [((it.get("parts") or [""])[0]) for it in its_]
    labs = [(_RUN_LABEL.match(h + " ").group(1) if _RUN_LABEL.match(h + " ") else None) for h in heads]
    k = next((i for i, l in enumerate(labs) if l), None)
    if k is None or k < 2 or len(its_) - k < 2:
        return None
    if any(l != labs[k] for l in labs[k:]) or any(labs[:k]):
        return None
    t_ = (title.get("head") or title.get("text") or "") if isinstance(title, dict) else str(title or "")
    pair = [x.strip() for x in re.split(r"\s+[×xX✕]\s+", t_) if x.strip()]
    if len(pair) == 2:
        names = [pair[0], re.sub(r"\s*(?:연계|정렬|매핑|대응)?\s*(?:구조|체계|관계)?\s*$", "", pair[1]) or pair[1]]
    else:
        names = [sec.get("title") or "", labs[k]]
    base = {"kind": "column", "points": [], "note": "", "rows": []}
    return [{**base, "title": names[0], "items": its_[:k]}, {**base, "title": names[1], "items": its_[k:]}]


_GLYPH = re.compile(r"^([ \t│┃|]*)(?:├|└|┣|┗|┠|┖|\+|`)[─━-]*\s*(.*)$")


def _tree_glyphs(src: str) -> str:
    """「├─ 교원 채널」「│  └─ 하위」 처럼 나무 글자로 그린 위계 — 들여쓴 「- 」 항목으로. 나무 글자째 한 층 상자로 그려
    위계가 없어졌다(12-26 v4 1226 요청 19 의견수렴 체계). 나무 글자 줄이 둘 못 되면 그대로."""
    lines = src.split("\n")
    if sum(1 for ln in lines if _GLYPH.match(ln) and re.search(r"[├└┣┗]", ln)) < 2:
        return src
    out = []
    for i, ln in enumerate(lines):
        m = _GLYPH.match(ln)
        if m and re.search(r"[├└┣┗┠┖]", ln):
            depth = len(re.findall(r"[│┃|]", m.group(1))) + 1 + (len(m.group(1).replace("│", "").replace("┃", "")) // 6)
            out.append("  " * depth + "- " + m.group(2).strip())
        elif (ln.strip() and not _KW_RE.match(ln.strip()) and not ln.lstrip().startswith(("-", "*", "•"))
              and i + 1 < len(lines) and _GLYPH.match(lines[i + 1]) and re.search(r"[├└┣┗]", lines[i + 1])):
            out.append("- " + ln.strip())                    # 나무 글자 바로 위 맨 글 줄은 뿌리
        else:
            out.append(ln)
    return "\n".join(out)


def split_specs(spec: str) -> list[str]:
    """한 부름에 울타리 도식 글이 둘 넘게 든 것 — 「의견수렴 체계 / ```도식 위계 … ``` / 추진전략 / ```도식 단계 … ```」. 앞 줄
    이름은 그 도식의 제목으로. 둘째 도식만 그려지고 첫 도식이 사라졌다(12-26 v4 1226 요청 19). 하나면 [spec]."""
    parts, cur, title, inside = [], [], "", False
    blocks: list[tuple[str, list[str]]] = []
    for ln in str(spec or "").split("\n"):
        if re.match(r"^\s*```", ln):
            if not inside:
                inside, cur = True, []
                rest_ = re.sub(r"^\s*```(?:[^\s:：]*(?=\s*$))?\s*", "", ln).lstrip("\\")
                rest_ = re.sub(r"^도식\s*$", "", rest_)
                if rest_.strip():
                    cur.append(rest_)
            else:
                inside = False
                blocks.append((title, cur))
                title = ""
            continue
        if inside:
            cur.append(ln)
        elif ln.strip():
            title = ln.strip().rstrip(":：")
    if len(blocks) < 2:
        return [spec]
    for t_, body in blocks:
        txt = "\n".join(body).strip()
        if t_ and not re.search(r"^\s*제목\s*[:：]", txt, re.M):
            txt = f"제목: {t_}\n" + txt
        parts.append(txt)
    return [x for x in parts if x.strip()]


def _level_tree(lines: list[str]) -> str | None:
    """「위계:」 아래 단계를 「→ 」 로 시작하는 줄로 쓴 꼴 — 「특성화사업추진위원회 / → 특성화사업단 / → 기계계열 | 전자계열 | …」.
    줄마다 한 단계, 「|」 는 같은 단계의 여러 상자다. 화살표를 이어 한 줄 흐름으로 그려 여섯 학과가 한 상자에 「|」 째 들어갔다
    (12-26 v4 1226 요청 12 추진체계·비전 체계). 한 상자 단계가 이어지는 동안은 위계(아래 단계가 그 자식), 여러 상자 단계 뒤에 오는
    단계는 아래 열로 둔다. 「위계」 갈래 줄이 없거나 단계 줄이 둘 못 되면 None."""
    kw = next((ln for ln in lines if re.match(r"^(?:위계|조직|조직도|체계도)\s*[:：]", ln)), None)
    if kw is None:
        return None
    body = [ln for ln in lines if ln is not kw and not _is_meta(ln) and not re.match(r"^(?:제목|틀)\s*[:：]", ln)]
    title_ = next((re.sub(r"^제목\s*[:：]\s*", "", ln) for ln in lines if re.match(r"^제목\s*[:：]", ln)), "")
    levels: list[list[str]] = []
    labels: list[str] = []
    for ln in body:
        m_ = re.match(r"^(?:→|->|⇒|=>)\s*(.+)$", ln)
        txt = m_.group(1) if m_ else ln
        if not m_ and levels:
            return None                                        # 화살표 없는 줄이 단계 사이에 — 다른 꼴
        lm_ = re.match(r"^([^:：|]{1,12})[:：]\s*(?=.*[|｜])", txt)    # 「3대 전략: A | B」 의 머리말은 떼어 열 제목으로
        labels.append(_clean(lm_.group(1)) if lm_ else "")
        txt = txt[lm_.end():] if lm_ else txt
        levels.append([_clean(x) for x in re.split(r"\s*[|｜]\s*", txt) if _clean(x)])
    if len(levels) < 2 or sum(1 for lv in levels[1:] if lv) < 1:
        return None
    out = ["제목: " + _clean(title_)] if title_ else []
    head = (_clean(kw.split(":", 1)[-1].split("：", 1)[-1]) if re.search(r"[:：]\s*\S", kw) else "")
    out.append("위계: " + head if head else "위계:")
    depth, rest = 0, []
    for k, lv in enumerate(levels):
        if rest or (k > 0 and len(levels[k - 1]) > 1):
            rest.append((labels[k], lv))
            continue
        for x in lv[:MAX_ITEMS]:
            out.append("  " * depth + "- " + x)
        depth += 1
    for lab, lv in rest:
        out.append("열: " + lab if lab else "열:")
        out += ["- " + x for x in lv[:MAX_ITEMS]]
    text = "\n".join(out)
    return text if parse(text) else None


def _is_meta(line: str) -> bool:
    m = _KW_RE.match(re.sub(r"^\s*#+\s*", "", line)) or _KW_BARE.match(line)
    return bool(m) and _KW[m.group(1).lower()] in ("template", "color", "size")


def _strip_meta(src: str) -> str:
    """틀·색·글자 줄을 뺀 도식 글 — 갈래 낱말 없이 쓴 도식에서 「틀: 단계」 가 제목 띠 글로 찍혔다(12-22 v4 쪽 그림 비교)."""
    return "\n".join(ln for ln in src.split("\n") if not _is_meta(ln))


def _with_meta(spec_: dict | None, meta: dict) -> dict | None:
    if spec_:
        spec_["color"] = meta.get("color") or spec_.get("color") or []
        spec_["size"] = meta.get("size") or spec_.get("size") or 1.0
    return spec_


def _template_only(src: str, meta: dict) -> dict | None:
    """「틀: 단계」 처럼 틀만 적고 갈래 줄(단계·위계·열)이 없는 도식 — 틀이 받는 갈래 줄을 틀 줄 다음에 넣어 다시 읽는다.
    틀 줄은 갈래로 세지 않아 틀 안내(GUIDE)대로 쓴 「틀: 단계 / - STEP 1 | 제목 | 할 일」 이 틀 그림이 되지 못하고
    옛 화살표 칸 표나 「틀: 단계」 제목 그림이 됐다(12-22 v4: 같은 꼴 도식 4개). 단계 줄의 「가 → 나」 는 할 일 나열로 읽는다."""
    from zzaimy.app import diagram_svg as _ds
    kind_word = _TPL_KIND.get(_ds.template_of(meta.get("template") or "") or "")
    if not kind_word:
        return None
    out, put, titled = [], False, False
    src_lines = [ln for ln in src.split("\n") if ln.strip() and not re.fullmatch(r"\s*[↓⇓▼]+\s*", ln)]
    k = 0
    while k < len(src_lines):
        ln = src_lines[k]
        k += 1
        hd_ = (re.match(r"^\s*([^:：|\-–·•*\d][^:：|]{0,14})[:：]\s*(.+)$", ln)
               if put and not _ITEM.match(ln) and not _is_meta(ln) and not _KW_RE.match(ln) else None)
        if hd_:
            # 단계 항목 뒤에 모르는 머리 줄 — 「축: 학사구조 | 교육모델 | 취업경로」 + 축마다 「- 학사구조 | 1단계: … | 2단계: …」 가
            # STEP 4~6 으로 읽혀 「축: 학사구조」 단계가 생겼다(12-27 v4 1227 요청 14 서브). 항목 첫 칸이 머리 줄 칸이면 대응 매트릭스,
            # 항목 없는 한 줄(「목표 도달: 충원율 100% | …」)이면 아래 줄로
            heads_ = [_clean(x) for x in re.split(r"[|｜]", hd_.group(2)) if _clean(x)]
            rows_ = []
            while k < len(src_lines) and _ITEM.match(src_lines[k]):
                rows_.append(_parts(_ITEM.match(src_lines[k]).group(6)))
                k += 1
            if len(rows_) >= 2 and all(r_ and r_[0] in heads_ for r_ in rows_):
                cells_ = [r_[1:] for r_ in rows_]
                pre_ = [re.match(r"^([^:：]{1,12})[:：]", c_) for c_ in cells_[0]]
                cols_ = ([m_.group(1).strip() for m_ in pre_] if pre_ and all(pre_) else [str(i_ + 1) for i_ in range(len(cells_[0]))])
                out += [f"매트릭스: {hd_.group(1).strip()}", "- " + " | ".join([hd_.group(1).strip(), *cols_])]
                out += ["- " + " | ".join([r_[0], *(re.sub(r"^[^:：]{1,12}[:：]\s*", "", c_) for c_ in r_[1:])]) for r_ in rows_]
            elif not rows_:
                out.append(f"아래: {hd_.group(1).strip()}: {hd_.group(2).strip()}")
            else:
                out += [ln, *("- " + " | ".join(r_) for r_ in rows_)]
            continue
        if _ITEM.match(ln) and not put:
            out.append(f"{kind_word}:")                  # 갈래 줄은 첫 항목 바로 앞 — 틀 줄 다음에 두면 뒤따르는 「제목:」 줄이 묶음을 끊었다
            put = True
        if kind_word == "단계" and _ITEM.match(ln):
            ln = re.sub(r"\s*(?:→|->|⇒|=>)\s*", " · ", ln)
        elif not _is_meta(ln) and not _ITEM.match(ln) and not titled and not _KW_RE.match(ln):
            titled = True                                # 항목 기호 없는 머리 줄은 제목 띠(「연계 구조 | P1 → P2」 가 첫 단계가 됐다)
            hd = _parts(re.sub(r"[:：]\s*", " | ", ln, count=1))
            out.insert(0, "제목: " + " | ".join(hd))
            continue
        out.append(ln)
    if not put:
        return None
    sp = parse("\n".join(out))
    if not sp or not any(sec.get("items") for sec in sp.get("sections") or []):
        return None
    return sp


# ── 축 × 단계 로드맵 ──────────────────────────────────────────────────────
# 「단계별 추진 로드맵」 처럼 단계(열)와 추진 축(행)이 함께 있는 도식. 모델은 이런 꼴로 쓴다:
#   · 단계 줄 + 축 머리 줄:  「단계: 로드맵 / - 1단계 | '26~'27 | 기반 구축 / 축: 학사구조 / - 1단계: … / - 2단계: … / 축: 교육모델 / …」
#   · 들여 쓴 나열:          「- 학사구조 /   - 1단계: … /   - 2단계: …」(위가 축, 아래가 단계)
#   · 표 꼴:                 「- 학사구조 | 1단계: … | 2단계: …」, 「| 구분 | 1단계 | 2단계 |」 머리 행 + 「| 학사구조 | … | … |」
# 옛 읽기는 축 이름을 단계로 읽어 STEP 4~6 에 「축: 학사구조」 가 그려지거나(12-27 v4 1227 요청 14) 단계 그림과 따로 떨어진 표가 됐다.
# 모양(같은 단계 이름이 축마다 되풀이됨, 머리 행·머리 열)으로만 알아보고, 낱말 목록은 시기·단계 꼴(_STAGE_LIKE)만 쓴다.
GRID_MAX_STAGES = 6
GRID_MAX_AXES = 8
_STAGE_LIKE = re.compile(r"단계|차\s*년?도|\d+\s*차(?![가-힣])|연차|(?:19|20)\d{2}|['‘’]\s*\d{2}|\d+\s*(?:년|월|분기|학기|개월)|step|phase|stage|"
                         r"단기|중기|장기|이후|사업\s*(?:후|종료)|후속|상반기|하반기|year", re.I)
_GLAB = re.compile(r"^([^:：|]{1,18}?)\s*[:：]\s*(.*)$")
_MARKER = re.compile(r"(?:step|phase|stage)\s*\d+|\d+\s*단계|[①-⑳]|\d{1,2}", re.I)


def _stage_like(s: str) -> bool:
    s = _clean(s)
    return bool(s) and len(s) <= 30 and bool(_STAGE_LIKE.search(s))


def _when_cell(s: str) -> bool:
    s = _clean(s)
    return bool(s) and (_when_like(s) or (len(s) <= 16 and bool(re.fullmatch(r"[\s\d'‘’~∼\-–.년월/()（）]+", s)) and bool(re.search(r"\d", s))))


def _gkey(s: str) -> str:
    return re.sub(r"[\s·•ㆍ()（）\[\]【】'‘’\"“”.,:：]", "", _clean(s)).lower()


def _pipe_cells(s: str) -> list[str]:
    cells = [_clean(c) for c in re.split(r"\s*[|｜]\s*", _clean(s))]
    while cells and not cells[0]:
        cells.pop(0)
    while cells and not cells[-1]:
        cells.pop()
    return cells


def _grid_head(parts: list[str]) -> dict:
    """단계 머리 칸 — 「STEP 1 | 1단계 기반 구축 ('26~'27) | 할 일」 → 표시(STEP 1)·이름·시기·설명."""
    parts = [p for p in (_clean(x) for x in parts) if p]
    when = ""
    for k, q in enumerate(parts[:3]):
        m = re.match(r"^(.*?)\s*[(（]\s*([^()（）]*\d[^()（）]*)\s*[)）]?\s*$", q)
        if m and m.group(1).strip() and len(q) <= 40:
            parts[k], when = m.group(1).strip(), m.group(2).strip()      # 「1단계 기반 구축 ('26~'27)」 괄호 속 시기
            break
    if not when:
        for k, q in enumerate(parts[1:4], 1):
            if _when_like(q) or (len(q) <= 16 and re.fullmatch(r"[\s\d'‘’~∼\-–.년월/()（）]+", q) and re.search(r"\d", q)):
                when = parts.pop(k)
                break
    if not parts:
        return {"mark": "", "name": "", "when": when, "desc": ""}
    mark = ""
    if len(parts) >= 2 and len(parts[0]) <= 8 and len(parts[1]) <= 24:
        mark = parts.pop(0)                               # 짧은 앞 칸(「STEP 1」「1단계」「사업 후」)은 작은 머리표, 다음 칸이 이름
    name = parts[0]
    if mark and _gkey(mark) in _gkey(name):
        mark = ""                                         # 「1단계 | 1단계 기반 구축」 — 같은 말을 두 번 쓰지 않는다
    return {"mark": mark, "name": name, "when": when, "desc": " / ".join(parts[1:])}


def _grid_tokens(src: str) -> dict | None:
    """도식 글 줄 → 낱말 조각(제목·아래·단계 갈래·머리 줄·항목). 다른 갈래(열·순환·위계·흐름·차트·매핑)가 있으면 None."""
    out = {"title": None, "footer": [], "kw": None, "context": False, "toks": [], "meta": {"color": [], "size": 1.0, "template": ""}}
    for raw in src.split("\n"):
        line = raw.rstrip()
        if not line.strip() or re.fullmatch(r"\s*[↓⇓▼]+\s*", line) or re.match(r"\s*```", line):
            continue
        if re.fullmatch(r"\s*[|｜]?\s*:?-{2,}:?\s*(?:[|｜]\s*:?-{2,}:?\s*)*[|｜]?\s*", line):
            continue                                       # 표 꼴의 「|---|---|」 가름 줄
        kline = re.sub(r"^\s*#+\s*", "", re.sub(r"\*\*|__", "", line))
        m = _KW_RE.match(kline) or _KW_BARE.match(kline)
        if m:
            kind = _KW[m.group(1).lower()]
            rest = _clean(m.group(3) if m.re is _KW_RE else "")
            if kind == "template":
                out["meta"]["template"] = rest
                try:
                    from zzaimy.app import diagram_svg as _ds
                    out["context"] |= _ds.template_of(rest) == "steps"
                except Exception:
                    pass
                continue
            if kind == "color":
                out["meta"]["color"] += [w for w in re.split(r"[\s,·/]+", rest) if w]
                continue
            if kind == "size":
                continue
            if kind == "title":
                if out["title"] is not None or out["toks"]:
                    return None
                p = _parts(rest)
                out["title"] = {"head": p[0] if p else "", "text": " ".join(p[1:])}
                continue
            if kind == "footer":
                out["footer"].append(rest)
                continue
            if kind == "roadmap" and out["kw"] is None:
                out["context"] = True
                out["kw"] = rest
                out["toks"].append(("kw", rest))
                continue
            return None
        im = _ITEM.match(line)
        if im and _clean(im.group(6)):
            out["toks"].append(("item", _indent(im.group(1)), _clean(im.group(6)), bool(im.group(3))))
            continue
        if re.match(r"^\s*[|｜]", line):
            out["toks"].append(("item", 0, _clean(line.strip().strip("|｜")), False))
            continue
        hm = _GLAB.match(_clean(line))
        if hm:
            out["toks"].append(("head", _clean(hm.group(1)).strip("[]【】〔〕"), _clean(hm.group(2))))
        else:
            out["toks"].append(("bare", _clean(line).strip("[]【】〔〕")))
    return out


def _grid_build(stage_labels, axes, cells, stage_list, corner, title, footer, extra_heads=None) -> dict | None:
    """단계 이름들·축들·칸 → 축×단계 묶음 spec. 단계 목록(「- STEP 1 | …」)이 있으면 이름으로(없으면 순서로) 단계 머리에 붙인다."""
    heads = [_grid_head([lab]) for lab in stage_labels]
    if extra_heads:
        heads = [_grid_head(h) for h in extra_heads]
    if stage_list:
        keyed = [_gkey(" ".join(it[:2])) for it in stage_list]
        pick = []
        for lab in stage_labels:
            hit = [k for k, ky in enumerate(keyed) if _gkey(lab) and _gkey(lab) in ky]
            pick.append(hit[0] if len(hit) == 1 else None)
        if all(x is not None for x in pick) and len(set(pick)) == len(pick) and len(pick) == len(stage_list):
            heads = [_grid_head(stage_list[k]) for k in pick]
        elif len(stage_list) == len(stage_labels):
            heads = [_grid_head(it) for it in stage_list]
        else:
            return None                                   # 단계 목록과 칸 이름이 맞지 않는다 — 옛 읽기로(아무것도 버리지 않게)
    sec = {"kind": "grid", "title": "", "points": [], "note": "", "rows": [], "corner": corner or "",
           "stages": heads, "axes": axes, "cells": cells,
           "items": [{"parts": [a["name"], *(" / ".join(c) for c in row)], "points": [], "depth": 0} for a, row in zip(axes, cells)],
           "expect": {"stages": len(heads), "axes": len(axes), "cells": sum(1 for row in cells for c in row if c)}}
    return {"title": title, "sections": [sec], "footer": " · ".join(f for f in footer if f)[:300], "color": [], "size": 1.0}


def _grid_spec(text: str) -> dict | None:
    """축 × 단계 로드맵 꼴이면 그 spec, 아니면 None(옛 읽기로). 단계 갈래 줄·「틀: 단계」·로드맵 제목이 있을 때만 본다."""
    text = "\n".join(ln[:MAX_LINE] for ln in str(text or "")[:MAX_SPEC].split("\n"))
    src = re.sub(r"^```(?:[^\s:：]*(?=\s*$|\s*\n))?\s*|```\s*$", "", text.strip()).strip("\n")
    tk = _grid_tokens(src)
    if not tk:
        return None
    toks = tk["toks"]
    title = tk["title"]
    if title is None and toks and toks[0][0] == "bare":
        title = {"head": toks[0][1], "text": ""}           # 갈래 줄 앞 맨 글 첫 줄은 제목
        tk["context"] |= any(re.search(re.escape(w), toks[0][1], re.I) for w in _KINDS["roadmap"])
        toks = toks[1:]
    if not tk["context"]:
        return None
    kw = tk["kw"] or ""
    kw_cells = _pipe_cells(kw) if re.search(r"[|｜]", kw) else []
    sec_title = "" if kw_cells else kw
    if title is None and sec_title:
        title, sec_title = {"head": sec_title, "text": ""}, ""
    footer = list(tk["footer"])
    toks = [t for t in toks if t[0] != "kw"]
    # 뒤쪽 항목 없는 머리 줄(「목표 도달: 가 | 나」)은 아래 줄
    while toks and toks[-1][0] in ("head", "bare"):
        t = toks.pop()
        footer.insert(0, (f"{t[1]}: " + re.sub(r"\s*[|｜]\s*", " · ", t[2])) if t[0] == "head" else t[1])
    if not toks:
        return None
    got = _grid_rows(toks, kw_cells) or _grid_groups(toks, kw_cells)
    if not got:
        return None
    labels, axes, cells, stage_list, corner, extra = got
    if len(labels) < 2 or len(axes) < 2 or all(_stage_like(a["name"]) for a in axes):
        return None                                       # 축이 모두 시기 꼴이면 한 겹 단계 나열(「- STEP 1 | 이름 | 할 일」)
    if any(all(_when_cell(" ".join(row[j])) for row in cells) for j in range(len(labels))):
        return None                                       # 한 단계 칸이 모두 시기(「'26」「1차년도('26~'27)」) — 줄마다 단계인 한 겹 로드맵
    if not stage_list and not extra and kw_cells and len(kw_cells) == len(labels):
        stage_list = [[c] for c in kw_cells]              # 「단계: 1단계 기반 구축 | 2단계 확산」 — 갈래 줄 칸이 단계 머리
    sp = _grid_build(labels, axes, cells, stage_list, corner, title, footer, extra)
    if not sp:
        return None
    sp["sections"][0]["title"] = sec_title if not (title and sec_title == title.get("head")) else ""
    sp["color"] = tk["meta"]["color"]
    return sp


def _grid_rows(toks: list, kw_cells: list[str]):
    """표 꼴 — 「- 축 | 1단계: … | 2단계: …」 줄들, 또는 머리 행(「구분 | 1단계 | 2단계」·단계 갈래 줄 칸)과 「- 축 | … | …」 줄들."""
    items = [(i, t) for i, t in enumerate(toks) if t[0] == "item"]
    rows = [(i, _pipe_cells(t[2])) for i, t in items if not t[3]]
    rows = [(i, c) for i, c in rows if len(c) >= 3]
    if len(rows) < 2:
        return None
    # 같은 칸 수로 이어진 줄 묶음들 — 칸마다 「이름: 」 이 붙은 묶음을 먼저, 다음은 긴 것부터 맞춰 본다
    runs, run = [], []
    for i, c in rows:
        if run and (i != run[-1][0] + 1 or len(c) != len(run[-1][1])):
            runs.append(run)
            run = []
        run.append((i, c))
    runs.append(run)
    runs = [r for r in runs if len(r) >= 2]
    runs.sort(key=lambda r: (not all(_GLAB.match(x) for _, c in r for x in c[1:]), -len(r)))
    for best in runs:
        got = _grid_rows_run(toks, best, kw_cells)
        if got:
            return got
    return None


def _grid_rows_run(toks: list, best: list, kw_cells: list[str]):
    first_i, last_i = best[0][0], best[-1][0]
    after = toks[last_i + 1:]
    if any(t[0] == "item" for t in after):
        return None                                        # 표 뒤에 다른 항목 — 다른 꼴
    before = toks[:first_i]
    head_toks = [t for t in before if t[0] in ("head", "bare")]
    pre_items = [t for t in before if t[0] == "item"]
    if head_toks and any(t[0] == "item" for t in before[before.index(head_toks[-1]) + 1:]):
        return None                                        # 머리 줄과 표 사이의 항목 — 다른 꼴
    stage_list = [_pipe_cells(t[2]) or [t[2]] for t in pre_items if t[1] == 0 and not t[3]]
    if len(stage_list) != len([t for t in pre_items if not t[3]]):
        return None
    tbl = [c for _, c in best]
    n = len(tbl[0]) - 1
    corner = ""
    head_names: list[str] = []
    if head_toks:
        h = head_toks[-1]
        if h[0] == "head":
            corner = h[1]
            head_names = _pipe_cells(h[2]) if re.search(r"[|｜]", h[2]) else []
    extra = None
    labs = [[_GLAB.match(c) for c in r[1:]] for r in tbl]
    if all(all(m and _clean(m.group(1)) for m in r) for r in labs):
        seqs = [[_gkey(m.group(1)) for m in r] for r in labs]
        if any(s != seqs[0] for s in seqs) or len(set(seqs[0])) != n:
            return None
        labels = [_clean(m.group(1)) for m in labs[0]]
        body = [[re.sub(r"^[^:：]{1,18}[:：]\s*", "", c) for c in r[1:]] for r in tbl]
        axes_names = [r[0] for r in tbl]
        if sum(map(_stage_like, axes_names)) > sum(map(_stage_like, labels)):
            # 줄이 단계, 칸 이름이 축 — 뒤집는다
            labels, axes_names = axes_names, labels
            body = [list(col) for col in zip(*body)]
    else:
        rows_first = [r[0] for r in tbl]
        hdr = None
        row_stage = all(_stage_like(c) for c in rows_first)  # 줄 머리가 모두 시기 꼴이면 줄이 단계 — 위 머리 줄 칸을 단계 머리로 쓰지 않는다
        if kw_cells and len(kw_cells) in (n, n + 1) and not row_stage:
            hdr = kw_cells[-n:]
            corner = kw_cells[0] if len(kw_cells) == n + 1 else corner
        elif head_names and len(head_names) in (n, n + 1) and not row_stage and not set(map(_gkey, head_names)) & set(map(_gkey, rows_first)):
            hdr = head_names[-n:]
            if len(head_names) == n + 1:
                corner = head_names[0]
        elif len(tbl) >= 3 and not _stage_like(tbl[0][0]) and (all(_stage_like(c) for c in tbl[0][1:]) and not any(_stage_like(c) for c in rows_first[1:])
                                or not any(_stage_like(c) for c in tbl[0][1:]) and all(_stage_like(c) for c in rows_first[1:])):
            hdr = tbl[0][1:]
            corner = tbl[0][0]
            tbl = tbl[1:]
        if not hdr:
            return None
        labels, axes_names, body = list(hdr), [r[0] for r in tbl], [r[1:] for r in tbl]
        if sum(map(_stage_like, axes_names)) > sum(map(_stage_like, labels)):
            labels, axes_names = axes_names, labels
            body = [list(col) for col in zip(*body)]
            stage_list = [] if stage_list and len(stage_list) != len(labels) else stage_list
    axes = [{"name": a, "sub": ""} for a in axes_names]
    cells = [[[x] if x else [] for x in r] for r in body]
    return labels, axes, cells, stage_list, corner, extra


def _grid_groups(toks: list, kw_cells: list[str]):
    """머리 줄 묶음 꼴 — 「축: 학사구조」(또는 「학사구조:」·들여 쓴 「- 학사구조」) 아래 「- 1단계: …」 항목들.
    같은 이름표가 둘 넘는 묶음에 되풀이될 때만 두 겹 그림으로 본다."""
    groups: list[dict] = []
    stage_list: list[list[str]] = []
    k = 0
    # 맨 앞 항목들 — 뒤에 머리 줄 묶음이 오면 단계 목록
    lead = []
    while k < len(toks) and toks[k][0] == "item":
        lead.append(toks[k])
        k += 1
    if k < len(toks):
        if any(t[1] != 0 or t[3] for t in lead):
            return None
        stage_list = [_pipe_cells(t[2]) or [t[2]] for t in lead]
        rest = toks[k:]
    else:
        rest = lead                                       # 머리 줄 없이 들여 쓴 나열
    cur = None
    child_depth = None
    for t in rest:
        if t[0] in ("head", "bare"):
            name, sub, cat = (t[1], "", "") if t[0] == "bare" else (t[1], t[2], t[1])
            if t[0] == "head" and re.search(r"[|｜]", sub):
                return None
            cur = {"head": name, "sub": sub, "cat": cat, "kids": [], "nested": False}
            groups.append(cur)
            child_depth = None
            continue
        _, depth, body, point = t
        lab = _GLAB.match(body)
        pc = _pipe_cells(body)
        if cur is not None and cur["nested"] and depth <= cur["depth"]:
            cur = None
        if cur is None:
            # 들여 쓴 나열의 위 줄(「- 학사구조」·「- 학사구조:」) — 이름표 없는 줄만
            if lab and _clean(lab.group(2)):
                return None
            name = _clean(lab.group(1)) if lab else (pc[0] if pc else body)
            sub = " · ".join(pc[1:]) if len(pc) >= 2 and not lab else ""
            cur = {"head": name, "sub": sub, "cat": "", "kids": [], "nested": True, "depth": depth}
            groups.append(cur)
            child_depth = None
            continue
        if child_depth is None:
            child_depth = depth
        if depth > child_depth or point and cur["kids"] and depth >= child_depth and not lab:
            if not cur["kids"]:
                return None
            cur["kids"][-1][1].append(re.sub(r"^\s*", "", body))   # 손자 줄은 그 칸의 덧 항목
            continue
        if len(pc) >= 3 and _MARKER.fullmatch(pc[0]):
            return None                                   # 「- STEP 1 | 이름 | 할 일」 — 묶음마다 제 단계 상자(한 겹 로드맵 여럿)
        if lab and _clean(lab.group(2)):
            cur["kids"].append([_clean(lab.group(1)), [_clean(lab.group(2))]])
        elif len(pc) >= 2:
            cur["kids"].append([pc[0], [" · ".join(pc[1:])]])
        else:
            return None                                   # 이름표 없는 항목 — 한 겹 나열
    groups = [g for g in groups if g["kids"]]
    if len(groups) < 2:
        return None
    from collections import Counter
    seen = Counter(_gkey(lb) for g in groups for lb in {_gkey(x[0]): x[0] for x in g["kids"]}.values())
    shared = {ky for ky, c in seen.items() if c >= 2}
    n_kids = sum(len(g["kids"]) for g in groups)
    if len(shared) < 2 or sum(1 for g in groups for x in g["kids"] if _gkey(x[0]) in shared) * 10 < n_kids * 6:
        return None
    order: list[str] = []
    label_of: dict[str, str] = {}
    for g in groups:
        for lb, _ in g["kids"]:
            ky = _gkey(lb)
            if ky not in label_of:
                label_of[ky] = lb
                order.append(ky)
    if kw_cells:
        ko = [_gkey(c) for c in kw_cells]
        if set(order) <= set(ko):
            order = [x for x in ko if x in set(order)] if len(ko) == len(order) else order
    cats = {g["cat"] for g in groups}
    corner = next(iter(cats)) if len(cats) == 1 else ""
    # 「축: 학사구조」 꼴(머리 이름이 모두 같다) — 이름은 뒤 글, 머리 이름은 모서리 칸
    axes = []
    for g in groups:
        if corner and g["sub"]:
            axes.append({"name": g["sub"], "sub": ""})
        else:
            axes.append({"name": g["head"], "sub": g["sub"]})
    cells = []
    for g in groups:
        row = {ky: [] for ky in order}
        for lb, vals in g["kids"]:
            row[_gkey(lb)] += [v for v in vals if v]
        cells.append([row[ky] for ky in order])
    labels = [label_of[ky] for ky in order]
    extra = None
    heads_like = sum(_stage_like(a["name"]) for a in axes)
    if heads_like > sum(map(_stage_like, labels)):
        # 머리 줄이 단계(「1단계: 기반 구축 (2026~2027)」), 이름표가 축 — 뒤집는다
        extra = [[a["name"], a["sub"]] if a["sub"] else [a["name"]] for a in axes]
        new_axes = [{"name": lb, "sub": ""} for lb in labels]
        cells = [list(col) for col in zip(*cells)]
        labels = [a["name"] for a in axes]
        axes = new_axes
        corner = ""
        if stage_list:
            return None
    return labels, axes, cells, stage_list, corner, extra


def _grid_check(sec: dict) -> bool:
    """그린 단계·축·칸 수가 도식 글과 같은지 — 다르면 그리지 않고 표 격자로(아무것도 버리거나 합치지 않게)."""
    d = sec.get("_drawn") or {}
    return d == sec.get("expect")


def _grid_as_matrix(sec: dict) -> list[dict]:
    """축×단계 묶음을 표 격자(매트릭스)로 — 단계가 많으면 일곱 칸씩 나눠 여러 표로."""
    out = []
    stages = sec.get("stages") or []
    step = -(-max(len(stages), 1) // -(-max(len(stages), 1) // 7))          # 표마다 일곱 칸 안에서 고르게(8 → 4+4)
    for a in range(0, max(len(stages), 1), step):
        hdr = [sec.get("corner") or "구분"] + [" ".join(x for x in (h.get("mark"), h.get("name"), f"({h['when']})" if h.get("when") else "") if x)
                                               for h in stages[a:a + step]]
        rows = [{"parts": hdr, "points": [], "depth": 0}]
        if any(h.get("desc") for h in stages[a:a + step]):
            rows.append({"parts": [""] + [h.get("desc") or "" for h in stages[a:a + step]], "points": [], "depth": 0})
        for ax, row in zip(sec.get("axes") or [], sec.get("cells") or []):
            rows.append({"parts": [ax["name"]] + [" / ".join(c) for c in row[a:a + step]], "points": [], "depth": 0})
        out.append({"kind": "matrix", "title": sec.get("title") if not a else "", "points": [], "note": "", "rows": [], "items": rows})
    return out


def _infer_steps(lines: list[str], arrows: list[str]) -> dict | None:
    """「STEP 1 | 이름 | 가 → 나 → 다」 줄들 — 줄마다 왼쪽 단계 상자(「|」 앞 조각들) + 오른쪽 흐름 상자, 줄 사이는 아래 화살표.
    갈래 낱말 없이 이렇게 쓰면 옛 화살표 칸 표로 남아 단계 이름이 좁은 칸에 세로로 한 글자씩 접혔다(12-22 v4 쪽 그림 비교)."""
    spec: dict = {"title": None, "sections": [], "footer": "", "color": [], "size": 1.0}
    if lines and lines[0] not in arrows and not re.search(r"[|｜]", lines[0]):
        spec["title"] = {"head": _clean(lines[0].rstrip(":：")), "text": ""}
    rows = []
    for ln in arrows[:MAX_ITEMS]:
        ln = re.sub(r"^\s*[-*•·]\s+", "", ln)
        segs = [x for x in _arrow_split(ln)]
        head_parts = _parts(segs[0]) if re.search(r"[|｜]", segs[0]) else [segs[0]]
        lead = " · ".join(_clean(x) for x in head_parts[:-1] if _clean(x)) if len(head_parts) > 1 else ""
        boxes = [_clean(b) for b in [head_parts[-1], *segs[1:]] if _clean(b)][:5]
        if boxes:
            rows.append([lead, *boxes])
    if len(rows) < 2:
        return None
    spec["sections"].append({"kind": "flow", "title": "", "points": [], "note": "", "items": [], "map": False, "lead": True,
                             "rows": rows})
    return spec


def _infer_staged(lines: list[str], arrows: list[str]) -> dict | None:
    """「1단계: 기반 구축 (2026~2027)」 같은 단계 머리 줄(화살표 없음) 아래 「학사구조: 가 → 나 → 다」 흐름 줄들 — 단계마다
    흐름 묶음(줄 왼쪽 머리는 앞 상자로). 옛 화살표 칸 표로 남아 19행 표에 「↓」 줄이 끼고 일부 줄이 한 칸씩 밀렸다
    (12-26 v4 1226 요청 14 단계별 로드맵). 머리 줄이 둘 못 되거나 머리 아래 흐름이 없으면 None."""
    heads = [i for i, ln in enumerate(lines) if ln not in arrows and _GROUP_HEAD.match(ln)]
    if len(heads) < 2 or heads[0] > 1:
        return None
    spec: dict = {"title": None, "sections": [], "footer": "", "color": [], "size": 1.0}
    if heads[0] == 1:
        spec["title"] = {"head": _clean(lines[0].rstrip(":：")), "text": ""}
    for k, i in enumerate(heads):
        m = _GROUP_HEAD.match(lines[i])
        title = _clean(m.group(1)) + (" " + _clean(m.group(2)) if _clean(m.group(2)) else "")
        rows = []
        for ln in lines[i + 1:(heads[k + 1] if k + 1 < len(heads) else len(lines))]:
            if ln not in arrows:
                return None                                   # 단계 아래 화살표 없는 줄 — 다른 꼴
            ln = re.sub(r"^\s*[-*•·]\s+", "", ln)
            lm = re.match(r"^([^:：→]{1,12})[:：]\s*(.+)$", ln)
            lead, rest = (_clean(lm.group(1)), lm.group(2)) if lm else ("", ln)
            boxes = [_clean(b) for b in _arrow_split(rest) if _clean(b)][:5]
            if boxes:
                rows.append([lead, *boxes])
        if not rows:
            return None
        if not any(r[0] for r in rows):
            rows = [r[1:] for r in rows]
        spec["sections"].append({"kind": "flow", "title": title, "points": [], "note": "", "items": [], "map": False,
                                 "lead": any(r and r[0] for r in rows) and all(len(r) >= 2 for r in rows), "tracks": True,
                                 "rows": rows[:MAX_ITEMS]})
    return spec if len(spec["sections"]) >= 2 else None


def _top_split(s: str) -> list[str]:
    """「/」「|」 와 괄호 밖 쉼표로 나누기 — 한 번 훑기(괄호 깊이를 센다)."""
    out, cur, depth = [], [], 0
    for ch in s:
        if ch in "(（":
            depth += 1
        elif ch in ")）":
            depth = max(0, depth - 1)
        if depth == 0 and ch in "/｜|,":
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur).strip())
    return [x for x in out if x]


def _map_tree(lines: list[str]) -> str | None:
    """「총장 → 위원회 / 사업단 / 기획처」「사업단 → 참여학과 / 지원 부서」 — 줄마다 윗 상자 → 아래 상자들, 뒤 줄의 왼쪽이 앞 줄의
    아래 상자(괄호 앞 이름이 같으면 같다)면 위계로. 두 칸 흐름 넷으로 그려 「/」 째 한 상자에 들어갔다(12-26 v4 1226 요청 14 전사 지원체계)."""
    title_ = ""
    rows = []
    for ln in lines:
        segs = [x.strip() for x in re.split(r"\s*(?:→|->|⇒|=>)\s*", ln)]
        if len(segs) == 1 and not rows and not title_:
            title_ = _clean(re.sub(r"^제목\s*[:：]\s*", "", ln).rstrip(":："))
            continue
        if len(segs) != 2:
            return None
        kids = [_clean(x) for x in _top_split(segs[1]) if _clean(x)]
        if len(kids) < 2 and len(rows) == 0:
            return None
        rows.append((_clean(segs[0]), kids))
    if len(rows) < 2:
        return None
    key = lambda x: re.sub(r"\s*[(（].*$", "", x).strip()
    children: dict[str, list[str]] = {}
    seen = {key(rows[0][0])}
    for par, kids in rows:
        if rows.index((par, kids)) and key(par) not in seen:
            return None                                       # 왼쪽이 앞에 나온 상자가 아니다 — 위계가 아니다
        children.setdefault(key(par), []).extend(kids)
        seen.update(key(k) for k in kids)
    out = ["제목: " + title_] if title_ else []
    out.append("위계:")

    visited: set[str] = set()

    def walk(name: str, depth: int):
        # 상자 수 상한·한 번만 펼치기 — 같은 이름이 여러 곳 아래에 있어도 일이 지수로 늘지 않게
        if len(out) >= MAX_ITEMS + 2 or depth > 8:
            return
        out.append("  " * depth + "- " + name)
        k_ = key(name)
        if k_ in visited:
            return
        visited.add(k_)
        for c in list(dict.fromkeys(children.get(k_, [])))[:MAX_ITEMS]:
            walk(c, depth + 1)
    walk(rows[0][0], 0)
    text = "\n".join(out)
    return text if parse(text) else None


def _peers(line: str) -> list[str]:
    """띄어 쓴 「 · 」 로 나란히 적은 이름들(층 하나) — 띄어 쓰지 않은 「·」 는 낱말 안(「입학·학생처」)이라 나누지 않는다."""
    return [_clean(x) for x in re.split(r"\s+·\s+", line) if _clean(x)]


def _infer_chain(src: str, lines: list[str]) -> dict | None:
    """「↓」 로만 이은 세로 사슬 — 「대내 채널: …」 같은 묶음 머리 줄이 둘 넘으면 묶음마다 열(절차·단계 묶음은 흐름),
    없으면 다섯 상자씩 접은 흐름. 옛 화살표 칸 표로 상자 15개가 한 줄로 두 쪽을 차지했다(12-22 v4 시각 비교, 의견수렴 도식)."""
    if not re.search(r"[↓⇓▼]", src):
        return None
    body = [re.sub(r"^\s*[-*•·]\s+", "", ln) for ln in lines]
    if len(body) < 3:
        return None
    spec: dict = {"title": None, "sections": [], "footer": "", "color": [], "size": 1.0}
    first = body[0]
    layered = sum(1 for x in body if len(_peers(x)) >= 2) >= 1 and not any(_GROUP_HEAD.match(ln) for ln in lines)
    if layered:
        pass                                             # 층 도식은 첫 줄(맨 위 기관)도 층이다
    elif not _GROUP_HEAD.match(lines[0]) or not lines[0].lstrip().startswith(("-", "*", "•", "·")):
        m0 = _GROUP_HEAD.match(first)
        spec["title"] = {"head": _clean(m0.group(1) if m0 else first), "text": _clean(m0.group(2)) if m0 else ""}
        body, lines = body[1:], lines[1:]
    heads = [i for i, ln in enumerate(lines) if _GROUP_HEAD.match(ln)]
    if len(heads) >= 2:
        for k, i in enumerate(heads):
            m = _GROUP_HEAD.match(lines[i])
            title, lead = _clean(m.group(1)), _clean(m.group(2))
            items = ([lead] if lead and not re.fullmatch(r"\d+\s*단계", lead) else []) + \
                    [_clean(x) for x in body[i + 1:(heads[k + 1] if k + 1 < len(heads) else len(body))] if _clean(x)]
            if not items:
                continue
            if _SEQ_WORD.search(title) and len(items) >= 3:
                rows = [items[j:j + CHAIN_ROW] for j in range(0, min(len(items), MAX_ITEMS), CHAIN_ROW)]
                spec["sections"].append({"kind": "flow", "title": title, "points": [], "note": "", "rows": rows, "items": [], "map": False,
                                         "wrap": True})
            else:
                spec["sections"].append({"kind": "column", "title": title, "points": [], "note": "", "rows": [],
                                         "items": [{"parts": [x], "points": [], "depth": 0} for x in items[:MAX_ITEMS]]})
    elif sum(1 for x in body if len(_peers(x)) >= 2) >= 1 and len(body) <= 8:
        # 「총장 ↓ 위원회 · 사업단 · 기획처 ↓ …」 — 「·」 로 나란히 적은 줄은 같은 층(조직·위계). 한 줄 흐름으로 뭉개졌다(12-22 v4 표28)
        rows = [_peers(x)[:8] for x in body if _clean(x)]
        spec["sections"].append({"kind": "flow", "title": "", "points": [], "note": "", "items": [], "map": False, "layers": True,
                                 "rows": rows})
    else:
        items = [_clean(x) for x in body if _clean(x)][:MAX_ITEMS]
        if len(items) < 2:
            return None
        spec["sections"].append({"kind": "flow", "title": "", "points": [], "note": "", "items": [], "map": False, "wrap": True,
                                 "rows": [items[j:j + CHAIN_ROW] for j in range(0, len(items), CHAIN_ROW)]})
    spec["sections"] = [x for x in spec["sections"] if x["items"] or x["rows"]]
    return spec if spec["sections"] else None


def describe(spec: dict) -> str:
    """도식 한 줄 설명 — 「제목 띠 + 열 3칸 + 순환 4단계」."""
    # 갈래 이름은 _KINDS 첫 낱말에서 — 막대·선이 빠져 「제목」 + 「막대」 도식이 KeyError 로 죽고 도식 글이 본문에 글로 남았다(12-23 v4 재회차 요청 16)
    names = {k: v[0] for k, v in _KINDS.items()}
    bits = []
    if spec.get("title") and spec["title"].get("head"):
        bits.append(f"제목 띠 「{spec['title']['head']}」")
    for s in spec.get("sections") or []:
        n = len(s["items"]) or len(s["rows"])
        bits.append(f"{names.get(s['kind'], s['kind'])}{('「' + s['title'][:16] + '」') if s['title'] else ''} {n}개")
    return " + ".join(bits)


# ── 색·글꼴 ──────────────────────────────────────────────────────────────
_THEMES = {
    "남색": {"main": (31, 56, 100), "band": (222, 230, 242), "head": (190, 207, 234), "box": (241, 243, 247), "ink": (34, 34, 34),
             "steps": [(76, 56, 150), (35, 77, 124), (30, 168, 160), (46, 112, 186), (84, 130, 53), (178, 112, 20)]},
    "파랑": {"main": (21, 87, 160), "band": (220, 234, 248), "head": (178, 210, 240), "box": (240, 245, 251), "ink": (30, 30, 30),
             "steps": [(21, 87, 160), (38, 132, 196), (28, 160, 190), (60, 110, 200), (40, 70, 140), (90, 150, 210)]},
    "초록": {"main": (40, 96, 60), "band": (225, 238, 228), "head": (190, 220, 198), "box": (242, 247, 243), "ink": (30, 30, 30),
             "steps": [(40, 96, 60), (60, 130, 80), (30, 150, 130), (90, 140, 50), (20, 110, 110), (120, 150, 60)]},
    "회색": {"main": (64, 64, 64), "band": (232, 232, 232), "head": (205, 205, 205), "box": (244, 244, 244), "ink": (30, 30, 30),
             "steps": [(64, 64, 64), (96, 96, 96), (120, 120, 120), (80, 80, 80), (140, 140, 140), (110, 110, 110)]},
}
_THEME_WORDS = {"남색": "남색", "네이비": "남색", "navy": "남색", "파랑": "파랑", "파란": "파랑", "파란색": "파랑", "blue": "파랑",
                "초록": "초록", "녹색": "초록", "green": "초록", "회색": "회색", "흑백": "회색", "gray": "회색", "grey": "회색"}


def _mix(c, t, k):
    return tuple(int(a + (b - a) * k) for a, b in zip(c, t))


def theme(words: list[str]) -> dict:
    """색 줄 낱말(남색·파랑·초록·회색, 밝게·진하게) → 색 묶음."""
    name = next((_THEME_WORDS[w.lower()] for w in words if w.lower() in _THEME_WORDS), "남색")
    t = {k: (list(v) if isinstance(v, list) else v) for k, v in _THEMES[name].items()}
    light = sum(1 for w in words if re.search(r"밝|연하|옅|light|pastel", w, re.I))
    dark = sum(1 for w in words if re.search(r"진하|어둡|짙|dark", w, re.I))
    k = 0.28 * light - 0.22 * dark
    for key in ("main", "band", "head", "box", "steps"):
        vals = t[key] if key == "steps" else [t[key]]
        vals = [_mix(c, (255, 255, 255), k) if k > 0 else _mix(c, (0, 0, 0), -k * (0.4 if key in ("band", "box") else 1)) for c in vals]
        t[key] = vals if key == "steps" else vals[0]
    return t


_REG = ["/usr/share/fonts/truetype/nanum/NanumGothic.ttf", "/usr/share/fonts/nanum/NanumGothic.ttf",
        str(Path.home() / "Library/Fonts/NanumGothic.ttf"), "C:/Windows/Fonts/malgun.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 0), "/System/Library/Fonts/Supplemental/AppleGothic.ttf"]
_BOLD = ["/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf", "/usr/share/fonts/nanum/NanumGothicBold.ttf",
         str(Path.home() / "Library/Fonts/NanumGothicBold.ttf"), "C:/Windows/Fonts/malgunbd.ttf",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
         ("/System/Library/Fonts/AppleSDGothicNeo.ttc", 6), "/System/Library/Fonts/Supplemental/AppleGothic.ttf"]
_FONTS: dict = {}


def font(size: int, bold: bool = False):
    """한글 글꼴 — ZZAIMY_DIAGRAM_FONT(굵게는 ZZAIMY_DIAGRAM_FONT_BOLD) → 나눔고딕 → 맑은 고딕 → 노토 CJK → 애플 고딕."""
    from PIL import ImageFont

    key = (size, bold)
    if key in _FONTS:
        return _FONTS[key]
    env = os.environ.get("ZZAIMY_DIAGRAM_FONT_BOLD" if bold else "ZZAIMY_DIAGRAM_FONT")
    for c in ([env] if env else []) + (_BOLD if bold else _REG):
        path, idx = (c if isinstance(c, tuple) else (c, 0))
        if path and Path(path).exists():
            try:
                _FONTS[key] = ImageFont.truetype(path, size, index=idx)
                return _FONTS[key]
            except Exception:
                continue
    _FONTS[key] = ImageFont.load_default(size=size)
    return _FONTS[key]


# ── 그리기 ──────────────────────────────────────────────────────────────
class _Pen:
    """글자 재기·줄 나누기·그리기 도구 — 같은 함수로 재고(dry) 그린다(겹침·잘림 없이 높이가 맞게)."""

    def __init__(self, draw, scale: float, th: dict):
        self.d, self.s, self.t = draw, scale, th

    def f(self, size: int, bold=False):
        return font(max(12, int(size * self.s)), bold)

    def lh(self, fnt) -> int:
        return int(fnt.size * 1.34)

    def wrap(self, text: str, fnt, width: int) -> list[str]:
        out: list[str] = []
        for para in str(text or "").split("\n"):
            cur = ""
            for word in re.split(r"(\s+)", para):
                if not word:
                    continue
                trial = cur + word
                if self.d.textlength(trial, font=fnt) <= width:
                    cur = trial
                    continue
                if cur.strip():
                    out.append(cur.strip())
                    cur = word.lstrip()
                else:
                    cur = word.lstrip()
                while self.d.textlength(cur, font=fnt) > width and len(cur) > 1:    # 한 낱말이 폭보다 길면 글자 단위로
                    lo, hi = 1, len(cur)                      # 폭에 드는 가장 긴 앞부분 — 둘로 나눠 찾기(보안 검토 12-06)
                    while lo < hi:
                        mid = (lo + hi + 1) // 2
                        if self.d.textlength(cur[:mid], font=fnt) <= width:
                            lo = mid
                        else:
                            hi = mid - 1
                    k = max(1, lo)
                    out.append(cur[:k])
                    cur = cur[k:]
            if cur.strip() or not out:
                out.append(cur.strip())
        return out or [""]

    def text_h(self, text, fnt, width) -> int:
        return len(self.wrap(text, fnt, width)) * self.lh(fnt) if text else 0

    def text(self, x, y, width, text, fnt, fill, align="center") -> int:
        """글을 폭 안에 줄 나눠 쓰고 쓴 높이를 돌려준다."""
        if not text:
            return 0
        lh = self.lh(fnt)
        for i, ln in enumerate(self.wrap(text, fnt, width)):
            tw = self.d.textlength(ln, font=fnt)
            tx = x + (width - tw) / 2 if align == "center" else x
            self.d.text((tx, y + i * lh + (lh - fnt.size) * 0.38), ln, font=fnt, fill=fill)
        return len(self.wrap(text, fnt, width)) * lh

    def box(self, x, y, w, h, fill, r=10, outline=None, width=1):
        self.d.rounded_rectangle([x, y, x + w, y + h], radius=r, fill=fill, outline=outline, width=width)

    def arrow(self, x0, y0, x1, y1, color, size=14):
        """작은 화살표 — 굵은 선 + 삼각 머리."""
        import math
        ang = math.atan2(y1 - y0, x1 - x0)
        bx, by = x1 - size * math.cos(ang), y1 - size * math.sin(ang)
        if math.hypot(x1 - x0, y1 - y0) > size:
            self.d.line([x0, y0, bx, by], fill=color, width=max(3, size // 3))
        pts = [(x1, y1), (bx + size * 0.75 * math.sin(ang), by - size * 0.75 * math.cos(ang)),
               (bx - size * 0.75 * math.sin(ang), by + size * 0.75 * math.cos(ang))]
        self.d.polygon(pts, fill=color)


PAD = 18
GAP = 18


def _head_bar(p: _Pen, x, y, w, title, dry) -> int:
    if not title:
        return 0
    fnt = p.f(30, True)
    h = p.text_h(title, fnt, w - 2 * PAD) + 2 * 12
    if not dry:
        p.box(x, y, w, h, p.t["head"], r=12)
        p.text(x + PAD, y + 12, w - 2 * PAD, title, fnt, p.t["main"])
    return h + 10


def _points_panel(p: _Pen, x, y, w, points, dry) -> int:
    if not points:
        return 0
    fnt = p.f(26)
    inner = w - 2 * PAD
    # 짧은 요점 여럿은 한 줄에 둘씩
    lines = ["• " + q for q in points]
    h = sum(p.text_h(q, fnt, inner) for q in lines) + 2 * 12
    if not dry:
        p.box(x, y, w, h, p.t["box"], r=12)
        yy = y + 12
        for q in lines:
            yy += p.text(x + PAD, yy, inner, q, fnt, p.t["ink"])
    return h + 10


def _card(p: _Pen, x, y, w, title, desc, points, dry, h=None, fill=None, bold_title=True) -> int:
    """상자 — 굵은 제목 + 작은 설명 + 작은 요점. h 를 주면 그 높이에 글을 세로 가운데."""
    ft, fd = p.f(29, bold_title), p.f(25)
    inner = w - 2 * PAD
    body = [(title, ft, p.t["ink"] if bold_title else p.t["ink"]), (desc, fd, (70, 70, 70))] + [("· " + q, fd, (70, 70, 70)) for q in points]
    need = sum(p.text_h(t_, f_, inner) for t_, f_, _ in body if t_) + 2 * 14 + (6 if title and (desc or points) else 0)
    if dry:
        return need
    hh = max(h or need, need)
    p.box(x, y, w, hh, fill or p.t["box"], r=12)
    yy = y + (hh - need) / 2 + 14
    for i, (t_, f_, c_) in enumerate(body):
        if t_:
            yy += p.text(x + PAD, yy, inner, t_, f_, c_) + (6 if i == 0 and (desc or points) else 0)
    return hh


def _desc(it: dict) -> tuple[str, str]:
    """상자 제목과 설명 — 「- 세부프로그램① | 이름 | 설명」 처럼 셋 넘게 나눈 줄은 짧은 머리표와 이름을 제목으로, 나머지를 설명으로.
    조각을 빈칸으로만 이어 이름과 설명이 한 문장처럼 붙었다(12-25 v4 1225 요청 20 추진체계 도식)."""
    parts = it["parts"] or [""]
    if len(parts) >= 3 and len(parts[0]) <= 8 and re.search(r"[\d①-⑳]\s*$", parts[0]):
        return f"{parts[0]} {parts[1]}", " · ".join(parts[2:])
    return parts[0], " · ".join(parts[1:])


def _sec_column(p: _Pen, sec, x, y, w, h, dry) -> int:
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    y += _points_panel(p, x, y, w, sec["points"], dry)
    items = sec["items"]
    cols = min(len(items), 4) if w >= 900 else 1
    cols = max(cols, 1)
    rows = [items[i:i + cols] for i in range(0, len(items), cols)]
    cw = (w - GAP * (cols - 1)) / cols
    need = [max(_card(p, 0, 0, cw, *_desc(it), it["points"], True) for it in r) for r in rows]
    note_h = p.text_h(sec["note"], p.f(23), w) + 6 if sec["note"] else 0
    base = (y - y0) + sum(need) + GAP * max(len(rows) - 1, 0) + note_h
    if dry:
        return base
    extra = max(0, (h - base)) / max(len(rows), 1) if h else 0
    for r, nh in zip(rows, need):
        for j, it in enumerate(r):
            _card(p, x + j * (cw + GAP), y, cw, *_desc(it), it["points"], False, h=nh + extra)
        y += nh + extra + GAP
    if sec["note"]:
        p.text(x, y0 + h - note_h + 3, w, sec["note"], p.f(23), (80, 80, 80))
    return h


def _step_parts(it: dict, n: int) -> tuple[str, str, str]:
    """순환 단계 — (글머리 글자, 이름, 설명). 「P 계획」「P(계획)」「1. 계획」 모두."""
    name, desc = _desc(it)
    name = re.sub(r"^\s*(?:\d{1,2}\s*(?:[.)단계]\s*)?|[①-⑳]\s*)", "", name).strip() or name
    m = re.match(r"^([A-Za-z])[A-Za-z]*\s*[(（]\s*(.+?)\s*[)）]$", name) or re.match(r"^([A-Za-z])(?:\s*[.:)\-]\s*|\s+)(\S.*)$", name)
    if m:
        return m.group(1).upper(), m.group(2), desc
    return "", name, desc


def _step_card(p: _Pen, x, y, w, i, it, color, dry, h=None) -> int:
    letter, name, desc = _step_parts(it, i)
    fh, fl, fd = p.f(28, True), p.f(40, True), p.f(25)
    head = max(p.lh(fh), p.lh(fl) if letter else 0) + 8
    badge = int(head * 0.72)
    title = name
    tw = w - badge - 3 * 12 - (p.d.textlength(letter, font=fl) + 14 if letter else 0)
    title_lines = p.wrap(title, fh, tw)
    head = max(head, len(title_lines) * p.lh(fh) + 10)
    sub, fs = "", p.f(25, True)
    pp = [str(x) for x in it.get("parts") or []]
    if len(pp) >= 3 and desc.startswith(pp[1] + " · "):
        # 「P 계획 | 성과계획·지표설정 | 목표 수립, 수단 선정, …」 — 둘째 칸은 굵은 소제목, 셋째 칸은 쉼표마다 한 줄. 「소제목 · 긴 글」 한
        # 덩이로 이어 써 읽기 어려웠다(12-26 v4 1225 요청 37 성과 공유·확산 PDCA)
        sub = pp[1]
        rest = " · ".join(pp[2:])
        segs = [x.strip() for x in re.split(r",\s+|;\s*", rest) if x.strip()]
        desc = "\n".join("· " + x for x in segs) if len(segs) >= 2 and all(len(x) <= 40 for x in segs) else rest
    body_txt = [desc] + ["· " + q for q in it["points"]]
    body = sum(p.text_h(t_, fd, w - 2 * PAD) for t_ in body_txt if t_) + 2 * 14 + (p.text_h(sub, fs, w - 2 * PAD) + 6 if sub else 0)
    need = head + body
    if dry:
        return need
    hh = max(h or need, need)
    p.box(x, y, w, hh, p.t["box"], r=10)
    p.d.rounded_rectangle([x, y, x + w, y + head], radius=10, fill=color)
    p.d.rectangle([x, y + head - 10, x + w, y + head], fill=color)
    cx, cy = x + 12 + badge / 2, y + head / 2
    p.d.ellipse([cx - badge / 2, cy - badge / 2, cx + badge / 2, cy + badge / 2], fill=(255, 255, 255))
    fb = p.f(24, True)
    num = str(i + 1)
    p.d.text((cx - p.d.textlength(num, font=fb) / 2, cy - fb.size * 0.62), num, font=fb, fill=color)
    tx = x + 12 + badge + 14
    if letter:
        p.d.text((tx, y + (head - fl.size) / 2 - fl.size * 0.12), letter, font=fl, fill=(255, 255, 255))
        tx += p.d.textlength(letter, font=fl) + 14
    ty = y + (head - len(title_lines) * p.lh(fh)) / 2
    for k, ln in enumerate(title_lines):
        p.d.text((tx, ty + k * p.lh(fh) + (p.lh(fh) - fh.size) * 0.38), ln, font=fh, fill=(255, 255, 255))
    yy = y + head + (hh - need) / 2 + 14
    if sub:
        yy += p.text(x + PAD, yy, w - 2 * PAD, sub, fs, color) + 6
    for t_ in body_txt:
        if t_:
            yy += p.text(x + PAD, yy, w - 2 * PAD, t_, fd, p.t["ink"])
    return hh


def _ring(n: int) -> list[tuple[int, int]]:
    """두 줄 고리 자리 — 1 은 왼쪽 위, 오른쪽 열을 내려가고 왼쪽 열을 올라온다(PDCA: 1 2 / 4 3)."""
    r = (n + 1) // 2
    pos = [(0, 0)] + [(k, 1) for k in range(r)]
    pos += [(k, 0) for k in range(r - 1, 0, -1)]
    return pos[:n]


def _sec_cycle(p: _Pen, sec, x, y, w, h, dry) -> int:
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    y += _points_panel(p, x, y, w, sec["points"], dry)
    items = sec["items"][:8]
    n = len(items)
    steps = p.t["steps"]
    note_h = p.text_h(sec["note"], p.f(23), w) + 8 if sec["note"] else 0
    if n <= 1 or w < 640:                                   # 좁으면 한 줄로 내려가고 옆 선으로 되돌아온다
        side = 46
        cw = w - side
        hs = [_step_card(p, 0, 0, cw, i, it, steps[i % len(steps)], True) for i, it in enumerate(items)]
        ag = 34
        base = (y - y0) + sum(hs) + ag * max(n - 1, 0) + note_h + 10
        if dry:
            return base
        extra = max(0, h - base) / max(n, 1)
        tops = []
        for i, it in enumerate(items):
            tops.append(y)
            hh = _step_card(p, x + side, y, cw, i, it, steps[i % len(steps)], False, h=hs[i] + extra)
            if i < n - 1:
                p.arrow(x + side + cw / 2, y + hh + 4, x + side + cw / 2, y + hh + ag - 4, p.t["main"], 14)
            y += hh + ag
        if n > 1:
            ly = tops[-1] + (hs[-1] + extra) / 2
            fy = tops[0] + (hs[0] + extra) / 2
            p.d.line([x + side, ly, x + 16, ly, x + 16, fy], fill=p.t["main"], width=4)
            p.arrow(x + 16, fy, x + side, fy, p.t["main"], 14)
        if sec["note"]:
            p.text(x, y0 + h - note_h + 4, w, sec["note"], p.f(23), (80, 80, 80))
        return h
    rows = (n + 1) // 2
    gx, gy = 56, 44
    cw = (w - gx) / 2
    pos = _ring(n)
    hs = [_step_card(p, 0, 0, cw, i, it, steps[i % len(steps)], True) for i, it in enumerate(items)]
    rh = max(hs)
    base = (y - y0) + rows * rh + (rows - 1) * gy + note_h + 6
    if dry:
        return base
    extra = max(0, h - base) / rows
    rh += extra
    top = y
    cell = lambda rc: (x + rc[1] * (cw + gx), top + rc[0] * (rh + gy))
    for i, it in enumerate(items):
        cx, cy = cell(pos[i])
        _step_card(p, cx, cy, cw, i, it, steps[i % len(steps)], False, h=rh)
    col = p.t["main"]
    for i in range(n):
        a, b = pos[i], pos[(i + 1) % n]
        ax, ay = cell(a)
        bx, by = cell(b)
        if a[0] == b[0] and a[1] != b[1]:                     # 같은 줄 — 가로
            mid = ay + rh / 2
            if a[1] < b[1]:
                p.arrow(ax + cw + 10, mid, bx - 10, mid, col, 16)
            else:
                p.arrow(ax - 10, mid, bx + cw + 10, mid, col, 16)
        elif a[1] == b[1] and a[0] != b[0]:                   # 같은 열 — 세로
            mx = ax + cw / 2
            if a[0] < b[0]:
                p.arrow(mx, ay + rh + 8, mx, by - 8, col, 16)
            else:
                p.arrow(mx, ay - 8, mx, by + rh + 8, col, 16)
        else:                                                 # 홀수 — 마지막(오른쪽 아래)에서 왼쪽 빈 자리를 지나 1 로
            mid = ay + rh / 2
            lx = x + cw / 2
            p.d.line([ax - 10, mid, lx, mid, lx, by + rh + 22], fill=col, width=5)
            p.arrow(lx, by + rh + 30, lx, by + rh + 8, col, 16)
    if sec["note"]:
        p.text(x, y0 + h - note_h + 4, w, sec["note"], p.f(23), (80, 80, 80))
    return h


def _when_like(q: str) -> bool:
    return len(q) <= 24 and bool(_PERIOD.search(q)) and len(re.sub(r"[\s\d.,~∼\-–()（）/·]", "", _PERIOD.sub("", q))) <= 6


def _when_col(items: list[dict]) -> int | None:
    """단계들에서 시기 칸 자리 — 칸마다 따로 고르면 「'28년: 환류」 처럼 짧은 내용 칸만 시기로 뽑혀 그 단계만 이름·내용 자리가 바뀌었다
    (12-27 v4 1227 요청 23). 이름 뒤 칸 가운데 절반 넘는 단계에서 시기 꼴인 자리 하나만 쓴다."""
    from collections import Counter
    c = Counter(k for it in items for k, q in enumerate((it.get("parts") or [""])[1:]) if _when_like(q))
    if not c:
        return None
    k, n = c.most_common(1)[0]
    return k if n * 2 > len(items) else None


def _stage_parts(it: dict, when_col: int | None = -1) -> tuple[str, str, str]:
    """로드맵 단계 — (이름, 시기, 내용). 시기는 연도·연차·학기 꼴인 칸, 이름 괄호 안 시기도. when_col 이 주어지면(-1 이 아니면) 그 자리만 시기 칸."""
    parts = list(it["parts"] or [""])
    name = parts.pop(0)
    when = ""
    m = re.match(r"^(.*?)\s*[(（]\s*([^()（）]+)\s*[)）]\s*$", name)
    if m and _PERIOD.search(m.group(2)):
        name, when = m.group(1).strip(), m.group(2).strip()
    if not when and when_col != -1:
        if when_col is not None and when_col < len(parts) and _when_like(parts[when_col]):
            when = parts.pop(when_col)
    elif not when:
        for k, q in enumerate(parts):
            # 시기 칸은 시기가 거의 전부인 칸 — 「VISION2030 4대 전략방향 정렬」 이 2030 때문에 시기로 뽑혀 머리 밑에 붙고 내용과
            # 자리가 바뀌었다(12-26 v4 1226 요청 13)
            if len(q) <= 24 and _PERIOD.search(q) and len(re.sub(r"[\s\d.,~∼\-–()（）/·]", "", _PERIOD.sub("", q))) <= 6:
                when = parts.pop(k)
                break
    if re.fullmatch(r"\d+\s*단계|\d+\s*차(?:년도?)?|(?:phase|step)\s*\d+", name, re.I) and len(parts) >= 2:
        name = name + " " + parts.pop(0)                    # 「3단계 | 성과 확산 | 2028 | …」 — 번호만인 이름은 다음 칸을 이름에 붙인다
    return name, when, " ".join(parts)


def _sec_roadmap(p: _Pen, sec, x, y, w, h, dry) -> int:
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    y += _points_panel(p, x, y, w, sec["points"], dry)
    items = sec["items"]
    per = max(1, min(len(items), 5, int((w + 30) // 230)))
    rows = [items[i:i + per] for i in range(0, len(items), per)]
    ag = 30
    cw = (w - ag * (per - 1)) / per
    fh, fw, fd = p.f(28, True), p.f(23, True), p.f(25)
    note_h = p.text_h(sec["note"], p.f(23), w) + 8 if sec["note"] else 0

    wc = _when_col(items)

    def heads(it):
        name, when, desc = _stage_parts(it, wc)
        hh = p.text_h(name, fh, cw - 2 * 12) + (p.text_h(when, fw, cw - 2 * 12) + 2 if when else 0) + 2 * 12
        body_ = [t_ for t_ in [desc] + ["· " + q for q in it["points"]] if t_]
        # 설명·세부가 없는 단계는 아래 칸을 두지 않는다 — 빈 회색 띠가 상자마다 붙었다(12-29 v4 1230 요청 30 로드맵)
        bb = sum(p.text_h(t_, fd, cw - 2 * PAD) for t_ in body_) + 2 * 14 if body_ else 0
        return hh, bb
    meas = [[heads(it) for it in r] for r in rows]
    rh = [(max(a for a, _ in m), max(b for _, b in m)) for m in meas]
    base = (y - y0) + sum(a + b for a, b in rh) + GAP * (len(rows) - 1) + note_h
    if dry:
        return base
    extra = max(0, h - base) / max(len(rows), 1)
    k = 0
    total = len(items)
    for r, (hh, bb) in zip(rows, rh):
        bb += extra if bb else 0                          # 아래 칸이 없는 줄은 늘이지 않는다
        for j, it in enumerate(r):
            name, when, desc = _stage_parts(it, wc)
            cx = x + j * (cw + ag)
            col = _mix(p.t["main"], (255, 255, 255), 0.55 * (1 - k / max(total - 1, 1)))   # 뒤 단계일수록 진하게
            if bb:
                p.box(cx, y, cw, hh + bb, p.t["box"], r=10)
            p.d.rounded_rectangle([cx, y, cx + cw, y + hh], radius=10, fill=col)
            if bb:
                p.d.rectangle([cx, y + hh - 10, cx + cw, y + hh], fill=col)
            yy = y + 12
            yy += p.text(cx + 12, yy, cw - 24, name, fh, (255, 255, 255))
            if when:
                p.text(cx + 12, yy + 2, cw - 24, when, fw, (235, 240, 248))
            yy = y + hh + 14
            for t_ in [desc] + ["· " + q for q in it["points"]]:
                if t_:
                    yy += p.text(cx + PAD, yy, cw - 2 * PAD, t_, fd, p.t["ink"])
            if j < len(r) - 1:
                p.arrow(cx + cw + 4, y + hh / 2, cx + cw + ag - 4, y + hh / 2, p.t["main"], 14)
            k += 1
        y += hh + bb + GAP
    if sec["note"]:
        p.text(x, y0 + h - note_h + 4, w, sec["note"], p.f(23), (80, 80, 80))
    return h


def _tree(items: list[dict]) -> list[dict]:
    """들여쓰기 → 나무(노드마다 children). 들여쓰기 칸 수가 들쑥날쑥해도 앞 노드보다 깊으면 자식."""
    roots: list[dict] = []
    stack: list[tuple[int, dict]] = []
    for it in items:
        node = {"label": it["parts"][0] if it["parts"] else "", "sub": " ".join(it["parts"][1:]), "children": []}
        while stack and stack[-1][0] >= it["depth"]:
            stack.pop()
        (stack[-1][1]["children"] if stack else roots).append(node)
        stack.append((it["depth"], node))
    if len(roots) >= 3 and not roots[0]["children"] and any(r["children"] for r in roots[1:]):
        # 조직도를 들여쓰기 없이 「- 총장」「- 추진위원회」「- 사업단」 + 사업단 아래만 들여 쓴 꼴 — 맨 앞 홀로 선 마디가 꼭대기다.
        # 나란한 부서라면 맨 앞만 아래가 없고 뒤에만 있는 꼴이 드물다. 모두 한 줄에 나란히 서 위아래가 사라졌다(12-29 v4 1230 요청 31)
        roots = [{**roots[0], "children": roots[1:]}]
    return roots


def _sec_tree(p: _Pen, sec, x, y, w, h, dry) -> int:
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    roots = _tree(sec["items"])
    chain: list[dict] = []
    level = roots
    while len(level) == 1 and level[0]["children"]:             # 하나뿐인 윗선(총장 → 사업단)은 세로로 잇는다
        chain.append(level[0])
        level = level[0]["children"]
    if not level:
        level = []
    fb, fs, fl = p.f(28, True), p.f(23), p.f(25)
    vg = 36
    top_w = min(w * 0.5, 520)

    def node_h(nd, ww, f_=fb):
        return p.text_h(nd["label"], f_, ww - 2 * 14) + (p.text_h(nd["sub"], fs, ww - 2 * 14) if nd["sub"] else 0) + 2 * 12
    n = max(len(level), 1)
    sg = 16
    sw = (w - sg * (n - 1)) / n

    def flat(nd, d=0):
        out = []
        for c in nd["children"]:
            out.append((d, c))
            out += flat(c, d + 1)
        return out
    subs = [flat(nd) for nd in level]
    ch = [node_h(nd, top_w) for nd in chain]
    lh = max([node_h(nd, sw) for nd in level] or [0])
    leaf_h = lambda d, nd: node_h(nd, sw - 24 - d * 18, fl)
    sub_h = [sum(leaf_h(d, nd) + 10 for d, nd in s) for s in subs]
    base = (y - y0) + sum(c + vg for c in ch) + lh + (max(sub_h or [0]) + 24 if any(sub_h) else 0)
    if dry:
        return base
    cx = x + w / 2
    col = p.t["main"]
    for nd, hh in zip(chain, ch):
        nx = cx - top_w / 2
        k = chain.index(nd)
        p.box(nx, y, top_w, hh, col if k == 0 else p.t["head"], r=10)
        yy = y + 12
        yy += p.text(nx + 14, yy, top_w - 28, nd["label"], fb, (255, 255, 255) if k == 0 else col)
        if nd["sub"]:
            p.text(nx + 14, yy, top_w - 28, nd["sub"], fs, (235, 240, 248) if k == 0 else (70, 70, 70))
        p.d.line([cx, y + hh, cx, y + hh + vg], fill=col, width=3)
        y += hh + vg
    if level:
        mids = [x + j * (sw + sg) + sw / 2 for j in range(len(level))]
        if chain and len(level) > 1:
            bus = y - vg / 2
            p.d.line([mids[0], bus, mids[-1], bus], fill=col, width=3)
            for m_ in mids:
                p.d.line([m_, bus, m_, y], fill=col, width=3)
        elif chain:
            pass
        for j, nd in enumerate(level):
            nx = x + j * (sw + sg)
            p.box(nx, y, sw, lh, p.t["head"] if chain else col, r=10)
            yy = y + (lh - node_h(nd, sw)) / 2 + 12
            yy += p.text(nx + 14, yy, sw - 28, nd["label"], fb, col if chain else (255, 255, 255))
            if nd["sub"]:
                p.text(nx + 14, yy, sw - 28, nd["sub"], fs, (70, 70, 70) if chain else (235, 240, 248))
            yy = y + lh + 24
            if subs[j]:
                p.d.line([nx + 14, y + lh, nx + 14, yy + sub_h[j] - 10 - leaf_h(*subs[j][-1]) / 2], fill=col, width=2)
            for d, c in subs[j]:
                hh = leaf_h(d, c)
                lx = nx + 24 + d * 18
                p.d.line([nx + 14, yy + hh / 2, lx, yy + hh / 2], fill=col, width=2)
                p.box(lx, yy, sw - 24 - d * 18, hh, (255, 255, 255), r=8, outline=_mix(col, (255, 255, 255), 0.45), width=2)
                y2 = yy + 12
                y2 += p.text(lx + 14, y2, sw - 24 - d * 18 - 28, c["label"], fl, p.t["ink"])
                if c["sub"]:
                    p.text(lx + 14, y2, sw - 24 - d * 18 - 28, c["sub"], fs, (80, 80, 80))
                yy += hh + 10
    return h


def _sec_flow(p: _Pen, sec, x, y, w, h, dry) -> int:
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    rows = sec["rows"] or [[_desc(it)[0] for it in sec["items"]]]
    fb = p.f(27, True)
    ag, vg = 40, 34
    if sec.get("lead"):
        return _sec_steps(p, sec, x, y, w, h, dry, y0)
    if sec.get("layers"):
        return _sec_layers(p, sec, x, y, w, h, dry, y0)
    wrap = bool(sec.get("wrap")) and len(rows) > 1          # 접은 사슬 — 줄마다 같은 상자 폭, 앞 줄 끝에서 다음 줄 첫 상자로 잇는다
    ncol = max(len(r) for r in rows) if wrap else 0
    meas = []
    for r in rows:
        n_ = ncol or len(r)
        cw = (w - ag * (n_ - 1)) / max(n_, 1)
        meas.append((cw, max(p.text_h(b, fb, cw - 2 * PAD) for b in r) + 2 * 16))
    base = (y - y0) + sum(m[1] for m in meas) + vg * (len(rows) - 1)
    if dry:
        return base
    extra = 0
    y += max(0, h - base) / 2                               # 흐름 상자는 늘이지 않고 세로 가운데
    for i, (r, (cw, rh)) in enumerate(zip(rows, meas)):
        rh += extra
        for j, b in enumerate(r):
            bx = x + j * (cw + ag)
            first_ = i == 0 or wrap
            p.box(bx, y, cw, rh, p.t["head"] if first_ else p.t["box"], r=10)
            th = p.text_h(b, fb, cw - 2 * PAD)
            p.text(bx + PAD, y + (rh - th) / 2, cw - 2 * PAD, b, fb, p.t["main"] if first_ else p.t["ink"])
            if j < len(r) - 1:
                p.arrow(bx + cw + 6, y + rh / 2, bx + cw + ag - 6, y + rh / 2, p.t["main"], 14)
        y += rh
        if i < len(rows) - 1:
            if wrap:                                        # 끝 상자 밑 → 줄 사이 → 다음 줄 첫 상자 위(꺾은 화살표)
                ex = x + (len(r) - 1) * (cw + ag) + cw / 2
                sx = x + cw / 2
                my = y + vg / 2
                lw = max(3, 14 // 3)
                p.d.line([ex, y + 2, ex, my], fill=p.t["main"], width=lw)
                p.d.line([sx, my, ex, my], fill=p.t["main"], width=lw)
                p.arrow(sx, my, sx, y + vg - 4, p.t["main"], 14)
            elif not sec.get("map"):                        # 짝 목록(「A → B」 줄들)은 줄 사이에 차례가 없다
                p.arrow(x + w / 2, y + 4, x + w / 2, y + vg - 4, p.t["main"], 14)
            y += vg
    return h


def _sec_layers(p: _Pen, sec, x, y, w, h, dry, y0) -> int:
    """층 도식 — 줄마다 나란한 상자(가운데 맞춤, 상자 폭은 층마다 같게), 층 사이 아래 화살표. 맨 위 층은 진한 색."""
    rows = sec["rows"]
    fb = p.f(25, True)
    ag, vg = 24, 30
    nmax = max(len(r) for r in rows)
    cw = min((w - ag * (nmax - 1)) / max(nmax, 1), w / 3)
    meas = [max(p.text_h(b, fb, cw - 2 * PAD) for b in r) + 2 * 16 for r in rows]
    base = (y - y0) + sum(meas) + vg * (len(rows) - 1)
    if dry:
        return base
    y += max(0, h - base) / 2
    for i, (r, rh) in enumerate(zip(rows, meas)):
        tw = len(r) * cw + ag * (len(r) - 1)
        bx0 = x + (w - tw) / 2
        for j, b in enumerate(r):
            bx = bx0 + j * (cw + ag)
            top = i == 0
            p.box(bx, y, cw, rh, p.t["main"] if top else (p.t["head"] if i == 1 else p.t["box"]), r=10)
            th = p.text_h(b, fb, cw - 2 * PAD)
            p.text(bx + PAD, y + (rh - th) / 2, cw - 2 * PAD, b, fb, (255, 255, 255) if top else (p.t["main"] if i == 1 else p.t["ink"]))
        y += rh
        if i < len(rows) - 1:
            p.arrow(x + w / 2, y + 4, x + w / 2, y + vg - 4, p.t["main"], 14)
            y += vg
    return h


def _sec_steps(p: _Pen, sec, x, y, w, h, dry, y0) -> int:
    """단계 줄 — 왼쪽 단계 상자(진한 색) + 오른쪽 흐름 상자(같은 폭 칸에 맞춤), 줄 사이 아래 화살표(단계 상자 밑)."""
    rows = sec["rows"]
    fb, fl = p.f(25, True), p.f(25)
    ag, vg = 34, 30
    lead_w = int(w * 0.22) if any(r[0] for r in rows) else 0
    ncol = max(len(r) - 1 for r in rows)
    rest_w = w - lead_w - (ag if lead_w else 0)
    cw = (rest_w - ag * (ncol - 1)) / max(ncol, 1)
    meas = []
    for r in rows:
        hh = max([p.text_h(b, fl, cw - 2 * PAD) for b in r[1:]] + ([p.text_h(r[0], fb, lead_w - 2 * PAD)] if lead_w else []))
        meas.append(hh + 2 * 16)
    base = (y - y0) + sum(meas) + vg * (len(rows) - 1)
    if dry:
        return base
    y += max(0, h - base) / 2
    for i, (r, rh) in enumerate(zip(rows, meas)):
        if lead_w:
            p.box(x, y, lead_w, rh, p.t["main"], r=10)
            th = p.text_h(r[0], fb, lead_w - 2 * PAD)
            p.text(x + PAD, y + (rh - th) / 2, lead_w - 2 * PAD, r[0], fb, (255, 255, 255))
            p.arrow(x + lead_w + 6, y + rh / 2, x + lead_w + ag - 6, y + rh / 2, p.t["main"], 14)
        bx0 = x + lead_w + (ag if lead_w else 0)
        boxes = r[1:]
        bw = (rest_w - ag * (len(boxes) - 1)) / max(len(boxes), 1)    # 상자가 적은 줄은 그 줄 폭을 나눠 쓴다(빈 자리 없이)
        for j, b in enumerate(boxes):
            bx = bx0 + j * (bw + ag)
            last = j == len(boxes) - 1
            p.box(bx, y, bw, rh, p.t["head"] if last else p.t["box"], r=10)
            th = p.text_h(b, fl, bw - 2 * PAD)
            p.text(bx + PAD, y + (rh - th) / 2, bw - 2 * PAD, b, fl, p.t["main"] if last else p.t["ink"])
            if not last:
                p.arrow(bx + bw + 6, y + rh / 2, bx + bw + ag - 6, y + rh / 2, p.t["main"], 14)
        y += rh
        if i < len(rows) - 1:
            if not sec.get("tracks"):                         # 나란한 갈래(학사구조·교육모델·취업경로)는 줄 사이에 차례가 없다
                ax = x + (lead_w / 2 if lead_w else w / 2)
                p.arrow(ax, y + 4, ax, y + vg - 4, p.t["main"], 14)
            y += vg
    return h


_NUM_CELL = re.compile(r"\s*[-+]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?\s*(?:[%％]|[가-힣]{1,3}|[A-Za-z]{1,3})?\s*(?:\([^()]{0,12}\))?\s*")


def _num(s: str):
    m = re.search(r"-?\d{1,3}(?:,\d{3})+(?:\.\d+)?|-?\d+(?:\.\d+)?", str(s or ""))
    try:
        return float(m.group(0).replace(",", "")) if m else None
    except ValueError:
        return None


_UNIT_PAREN = re.compile(r"[(（]([^()（）]{1,16})[)）]\s*$")
_UNIT_TOKEN = re.compile(r"^(?:%p|[%％]|[가-힣]{1,4}|[A-Za-z]{1,4})$")
_CELL_UNIT = re.compile(r"\d\s*(%p|[%％]|[가-힣]{1,3})\s*$")


def _series_unit(name: str, cells: list[str]) -> str:
    """계열 단위 — 이름 끝 괄호(「(개사)」「(%)」「(’27, 명)」 의 쉼표 뒤 마지막 토막)에서, 없으면 값 칸 꼬리(「70%」「15명」)에서.
    연도·수만 든 괄호는 단위가 아니다. 모르면 빈 글."""
    m = _UNIT_PAREN.search(str(name or "").strip())
    if m:
        tok = re.split(r"[,，/·]", m.group(1))[-1].strip().replace("％", "%")
        if _UNIT_TOKEN.match(tok):
            return tok
    tails = {mm.group(1).replace("％", "%") for c in cells if (mm := _CELL_UNIT.search(str(c or "").strip()))}
    return tails.pop() if len(tails) == 1 else ""


def bar_unit_groups(series: list[str], cells: list[list[str]]) -> list[tuple[str, list[int]]]:
    """막대 계열을 단위 묶음으로 — [(단위, [계열 번호…])…]. 아는 단위가 둘 넘게 갈릴 때만 나누고(모르는 단위 계열은 따로 한 묶음),
    아니면 한 묶음 그대로. 개사 15~50 과 % 70~90 을 한 높이 축에 세워 막대 높이 비교가 뜻이 없었다(12-29 v4 1230 요청 27 그림 비교)."""
    nser = max([len(series)] + [len(r) for r in cells])
    units = [_series_unit(series[k] if k < len(series) else "", [r[k] for r in cells if k < len(r)]) for k in range(nser)]
    known = list(dict.fromkeys(u for u in units if u))
    if len(known) < 2:
        return [("", list(range(nser)))]
    groups = [(u, [k for k in range(nser) if units[k] == u]) for u in known]
    rest = [k for k in range(nser) if not units[k]]
    return groups + ([("", rest)] if rest else [])


def _chart_panels(p: _Pen, sec, groups, series, items, x, y, w, h, dry, y0) -> int:
    """단위 묶음마다 나란한 작은 막대 그래프 — 한 줄 셋까지, 넘으면 다음 줄. 칸 제목은 계열 이름(단위). 칸마다 색을 이어 돌린다."""
    ncol = min(3, len(groups))                                         # 섹션 제목 띠는 _sec_chart 가 이미 그렸다
    pg = GAP * 2
    pw = (w - pg * (ncol - 1)) / ncol
    fh = p.f(24, True)
    panels = []
    for gi, (unit, ks) in enumerate(groups):
        names = [series[k] if k < len(series) else "" for k in ks]
        label = " · ".join(n for n in names if n) or (f"({unit})" if unit else "")
        if unit and label and not _UNIT_PAREN.search(label):
            label += f" ({unit})"
        sub_items = [{"parts": [r[0]] + [r[1 + k] if 1 + k < len(r) else "" for k in ks]} for r in items]
        sub = dict(sec, title="", head=True, _c0=sum(len(g) for _, g in groups[:gi]),
                   items=[{"parts": ["구분"] + names}] + sub_items)
        lh_ = p.text_h(label, fh, pw - 20) + 10 if label else 0
        panels.append((label, sub, lh_, _sec_chart(p, sub, 0, 0, pw, 0, True)))
    for r0 in range(0, len(panels), ncol):
        line = panels[r0:r0 + ncol]
        lab_h = max(l_ for _, _, l_, _ in line)
        ph = max(c_ for *_, c_ in line)
        if not dry:
            for j, (label, sub, _, _) in enumerate(line):
                px = x + j * (pw + pg)
                if label:
                    p.text(px + 10, y, pw - 20, label, fh, p.t["main"])
                _sec_chart(p, sub, px, y + lab_h, pw, ph, False)
        y += lab_h + ph + (GAP if r0 + ncol < len(panels) else 0)
    return max(h, y - y0) if not dry else y - y0


def _sec_chart(p: _Pen, sec, x, y, w, h, dry) -> int:
    """막대·선 차트 — 항목 줄 「- 라벨 | 값 | 값2 …」, 머리 줄 「- 구분 | 계열1 | 계열2」(값 없는 첫 줄)는 계열 이름.
    정원 추이·예산 비율 같은 차트 계획이 글 상자로만 그려지던 것(12-12 v4 회차 12)."""
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    items = [it["parts"] for it in sec["items"] if it.get("parts")]
    series: list[str] = []
    # 머리 줄을 안다고 표시한 차트(표에서 바꾼 것)는 첫 줄이 계열 이름 — 「본교 공급(’27, 명)」 의 ’27 을 값으로 읽어 머리가 막대가 됐다(12-26 v4 1226 요청 8)
    if items and len(items[0]) > 1 and (sec.get("head") or all(_num(c) is None for c in items[0][1:])):
        series, items = items[0][1:], items[1:]
    rows = [(r[0], [_num(c) for c in r[1:]]) for r in items if len(r) > 1]
    rows = [(lab, vals) for lab, vals in rows if any(v is not None for v in vals)][:12]
    if sec["kind"] == "bar" and rows:
        # 단위가 다른 계열(개사와 %)은 한 축에 두지 않고 단위 묶음마다 나란한 그래프로(12-29 v4 1230 요청 27 그림 비교)
        groups = bar_unit_groups(series, [r[1:] for r in items if len(r) > 1])
        if len(groups) > 1:
            return _chart_panels(p, sec, groups, series, [r for r in items if len(r) > 1], x, y, w, h, dry, y0)
    plot_h = int((380 if sec["kind"] == "bar" else 260) * p.s)
    fl, fv = p.f(22), p.f(20, True)
    leg_h = p.lh(fl) + 8 if len(series) > 1 else 0
    base = (y - y0) + plot_h + p.lh(fl) * 2 + 16 + leg_h
    if dry or not rows:
        return base
    nser = max(len(v) for _, v in rows)
    allv = [v for _, vals in rows for v in vals if v is not None]
    vmax = max(allv, default=1) or 1
    vmin = min(0.0, min(allv, default=0))
    if sec["kind"] == "line" and allv and min(allv) > 0:
        lo, hi = min(allv), max(allv)                       # 선은 값 범위에 맞춰 — 26.7~30.4% 가 평평한 줄로 보였다
        pad_ = max((hi - lo) * 0.35, hi * 0.02)
        vmin, vmax = max(0.0, lo - pad_), hi + pad_ * 0.6
    top, bottom = y + leg_h + 10, y + leg_h + 10 + plot_h
    left, right = x + 20, x + w - 20
    palette = [p.t["main"], p.t.get("accent", (230, 140, 60)), (90, 160, 110), (150, 110, 190), (200, 80, 90), (60, 150, 180)]
    c0 = sec.get("_c0", 0) % 6                                         # 단위 묶음 칸은 앞 칸 다음 색부터
    palette = palette[c0:] + palette[:c0]
    if leg_h:
        lx = left
        for k, name in enumerate(series[:6]):               # 계열 다섯째부터 범례에서 빠졌다(12-26 요청 27)
            p.box(lx, y + 4, 22, 22, palette[k % 6], r=4)
            p.text(lx + 28, y + 2, 240, name, fl, p.t["ink"], align="left")
            lx += 28 + p.d.textlength(name, font=fl) + 30
    p.d.line([left, bottom, right, bottom], fill=(170, 176, 186), width=2)
    # 막대 계열끼리 크기가 열 배 넘게 다르면(입학정원 2,161 명과 특성화 비율 26.7 %) 작은 계열은 바닥에 눌려 안 보였다
    # (12-23 v4 재회차 정원 감축 차트). 작은 계열은 제 눈금의 꺾은선으로 겹쳐 그린다 — 계획서의 막대+꺾은선 꼴
    smax = [max((vals[k] for _, vals in rows if k < len(vals) and vals[k] is not None), default=0) for k in range(nser)]
    side = ({k for k in range(nser) if smax[k] > 0 and max(smax) >= smax[k] * 10}
            if sec["kind"] == "bar" and nser > 1 else set())
    if side:
        main_v = [v for _, vals in rows for k, v in enumerate(vals) if v is not None and k not in side]
        vmax, vmin = max(main_v, default=1) or 1, min(0.0, min(main_v, default=0))
    span = (vmax - vmin) or 1
    bar_h = (plot_h - 30) * (0.5 if side else 1.0)                     # 꺾은선을 겹칠 때 막대는 아래 절반
    yv = lambda v: bottom - (v - vmin) / span * bar_h
    slot = (right - left) / len(rows)
    nbar = nser - len(side)
    for k in sorted(side):
        sv = [vals[k] for _, vals in rows if k < len(vals) and vals[k] is not None]
        lo, hi = min(sv), max(sv)
        pad_ = max((hi - lo) * 0.35, hi * 0.02)
        s_lo, s_hi = max(0.0, lo - pad_), hi + pad_ * 0.6
        band_top, band_h = top + p.lh(fv) + 10, (plot_h - 30) * 0.32     # 막대 위쪽 띠에 선을 — 막대 값 글자와 겹치지 않게
        yk = lambda v, a=s_lo, b=s_hi: band_top + band_h - (v - a) / ((b - a) or 1) * band_h
        pts = [(left + slot * (i + 0.5), yk(vals[k]), vals[k]) for i, (_, vals) in enumerate(rows)
               if k < len(vals) and vals[k] is not None]
        col = palette[k % 6]
        if len(pts) > 1:
            p.d.line([(a, b) for a, b, _ in pts], fill=col, width=5)
        for px, py, v in pts:
            p.d.ellipse([px - 9, py - 9, px + 9, py + 9], fill=col, outline=(255, 255, 255), width=3)
            txt = f"{v:,.1f}".rstrip("0").rstrip(".") if v % 1 else f"{int(v):,}"
            p.text(px - slot / 2, py - p.lh(fv) - 12, slot, txt, fv, col)
    if sec["kind"] == "line":
        for k in range(nser):
            pts = [(left + slot * (i + 0.5), yv(vals[k])) for i, (_, vals) in enumerate(rows) if k < len(vals) and vals[k] is not None]
            if len(pts) > 1:
                p.d.line(pts, fill=palette[k % 6], width=5)
            for (px, py), (_, vals) in zip(pts, rows):
                p.d.ellipse([px - 8, py - 8, px + 8, py + 8], fill=palette[k % 6])
    for i, (lab, vals) in enumerate(rows):
        cx = left + slot * i
        if sec["kind"] == "bar":
            bw = slot * (0.5 if side else 0.7) / max(nbar, 1)
            for k, v in enumerate([v for k_, v in enumerate(vals) if k_ not in side]):
                if v is None:
                    continue
                bx = cx + slot * (0.25 if side else 0.15) + k * bw
                p.box(bx, yv(v), bw - 6, bottom - yv(v), palette[k % 6], r=4)
                txt = f"{v:,.1f}".rstrip("0").rstrip(".") if v % 1 else f"{int(v):,}"
                p.text(bx - 20, yv(v) - p.lh(fv) - 2, bw + 34, txt, fv, p.t["ink"])
        else:
            used_: list[float] = []                          # 같은 해의 값 글자가 겹치면 뒤 것은 건너뛴다
            for k, v in sorted(enumerate(vals), key=lambda kv: -(kv[1] or 0)):
                if v is not None:
                    ty_ = yv(v) - p.lh(fv) - 10
                    if any(abs(ty_ - u) < p.lh(fv) for u in used_):
                        continue
                    used_.append(ty_)
                    txt = f"{v:,.1f}".rstrip("0").rstrip(".") if v % 1 else f"{int(v):,}"
                    p.text(cx, ty_, slot, txt, fv, palette[k % 6] if nser > 1 else p.t["ink"])
        p.text(cx, bottom + 8, slot, lab, fl, p.t["ink"])
    return h


def _sec_donut(p: _Pen, sec, x, y, w, h, dry) -> int:
    """구성 비율 도넛 — 항목 줄 「- 라벨 | 값」. 가운데에 합계, 오른쪽에 범례(라벨 · 값 · 비율).
    정답 계획서의 학과 수·입학정원 구성 같은 원그래프를 막대나 글 상자로만 그릴 수 있었다(12-26 정답 도식 비교).
    비율은 코드가 값에서 셈한다(값이 이미 % 면 그대로)."""
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    rows = []
    for it in sec["items"]:
        parts = it.get("parts") or []
        if len(parts) >= 2 and _num(parts[1]) is not None and _num(parts[1]) > 0:
            rows.append((parts[0], parts[1], _num(parts[1])))
    rows = rows[:8]
    fl, fv, fc, fp = p.f(24, True), p.f(22), p.f(34, True), p.f(22, True)
    dia = int(min(w * 0.46, 420 * p.s))
    lw = w - dia - 70
    leg_hs = [p.text_h(f"{lab}  {txt}", fl, lw - 44) + 14 for lab, txt, _v in rows]
    leg_h = sum(leg_hs) + 10 * len(rows)
    base = (y - y0) + max(dia, leg_h) + 24
    if dry or not rows:
        return base
    tot = sum(v for *_, v in rows) or 1
    pct_in = all(str(t).strip().endswith("%") for _, t, _v in rows)
    cols = list(p.t.get("steps") or []) + [p.t["main"], (110, 160, 200), (150, 190, 215), (95, 175, 170), (170, 150, 200)]
    cx, cy, r = x + 20 + dia / 2, y + 12 + dia / 2, dia / 2
    ri = r * 0.55
    a0 = -90.0
    import math
    for k, (lab, txt, v) in enumerate(rows):
        a1 = a0 + 360.0 * v / tot
        p.d.pieslice([cx - r, cy - r, cx + r, cy + r], a0, a1, fill=cols[k % len(cols)], outline=(255, 255, 255), width=4)
        share = v / tot
        if share >= 0.06:                              # 조각 위 비율 — 좁은 조각은 범례로만
            am = math.radians((a0 + a1) / 2)
            rm = (r + ri) / 2
            lab_ = (f"{v:g}%" if pct_in else f"{100 * share:.1f}%")
            p.text(cx + rm * math.cos(am) - 60, cy + rm * math.sin(am) - p.lh(fp) / 2, 120, lab_, fp, (255, 255, 255))
        a0 = a1
    p.d.ellipse([cx - ri, cy - ri, cx + ri, cy + ri], fill=(255, 255, 255))
    # 단위만 — 「104백만원(1.04%) — 기반 마련」 의 뒷글이 통째로 합계 뒤에 붙었다(12-26 v4 1225 요청 38)
    um_ = re.match(r"^[\d,.\s]+([^\d\s(（,·—\-|]{0,6})", str(rows[0][1]))
    unit = um_.group(1).strip() if um_ else ""
    if not pct_in:
        tv = f"{tot:,.1f}".rstrip("0").rstrip(".") if tot % 1 else f"{int(tot):,}"
        p.text(cx - ri, cy - p.lh(fc) / 2 - p.lh(fv) / 2, ri * 2, "합계", fv, p.t["ink"])
        p.text(cx - ri, cy - p.lh(fc) / 2 + p.lh(fv) / 2, ri * 2, tv + unit, fc, p.t["main"])
    lx, ly = x + 50 + dia, y + 12 + max(0, (dia - leg_h) / 2)
    for k, (lab, txt, v) in enumerate(rows):
        bh = leg_hs[k]
        p.box(lx, ly, lw, bh, p.t["band"], r=8)
        p.box(lx, ly, 14, bh, cols[k % len(cols)], r=4)
        p.text(lx + 30, ly + 7, lw - 44, f"{lab}  {txt}", fl, p.t["ink"], align="left")
        ly += bh + 10
    return h


def _sec_stat(p: _Pen, sec, x, y, w, h, dry) -> int:
    """숫자 강조 카드 — 항목 줄 「- 이름 | 큰 수치 | 작은 설명」 을 가로로 나란히(넘치면 다음 줄).
    정답 계획서의 「입시 100% · 교육 627명 · 취업 90%」 같은 성과 목표 수치 카드를 글 상자로만 그릴 수 있었다(12-26 정답 도식 비교)."""
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    cards = [it.get("parts") or [] for it in sec["items"] if it.get("parts")][:8]
    if not cards:
        return y - y0
    per = min(len(cards), 4)
    cw = (w - GAP * (per - 1)) / per
    fl, fn, fd = p.f(26, True), p.f(int(54 if per <= 3 else 46), True), p.f(21)
    def card_h(c):
        name, big = c[0], (c[1] if len(c) > 1 else "")
        desc = " ".join(c[2:])
        return (p.text_h(name, fl, cw - 30) + 20 + (p.lh(fn) + 16 if big else 0)
                + (p.text_h(desc, fd, cw - 40) + 14 if desc else 0) + 10)
    rows_ = [cards[i:i + per] for i in range(0, len(cards), per)]
    hs = [max(card_h(c) for c in r) for r in rows_]
    total = (y - y0) + sum(hs) + GAP * (len(rows_) - 1)
    if dry:
        return total
    for r, rh in zip(rows_, hs):
        for j, c in enumerate(r):
            cx = x + j * (cw + GAP)
            name, big = c[0], (c[1] if len(c) > 1 else "")
            desc = " ".join(c[2:])
            p.box(cx, y, cw, rh, (255, 255, 255), r=14, outline=p.t["head"], width=3)
            nh = p.text_h(name, fl, cw - 30) + 20
            p.box(cx, y, cw, nh, p.t["main"], r=14)
            p.box(cx, y + nh - 14, cw, 14, p.t["main"], r=0)
            p.text(cx + 15, y + 10, cw - 30, name, fl, (255, 255, 255))
            yy = y + nh + 8
            if big:
                p.text(cx + 10, yy, cw - 20, big, fn, p.t["main"])
                yy += p.lh(fn) + 16
            if desc:
                p.box(cx + 14, yy - 6, cw - 28, p.text_h(desc, fd, cw - 40) + 12, p.t["band"], r=8)
                p.text(cx + 20, yy, cw - 40, desc, fd, p.t["ink"])
        y += rh + GAP
    return h


_MARKS = set("●○◎◐◑■□▲△✓✔√★☆")


def _sec_matrix(p: _Pen, sec, x, y, w, h, dry) -> int:
    """대응 매트릭스 — 첫 항목 줄이 머리 행(「- 구분 | 기업A | 기업B」), 다음 줄들이 행(「- S 반도체 | ● | ○」).
    트랙×기업·역량×교과 같은 매핑을 열 상자로만 그려 무엇이 무엇과 이어지는지 한눈에 안 보였다(12-26 v4 1225 요청 20, 메모
    「트랙·기업 매핑」 도식 계획). 칸의 ●·○ 는 크게, 글은 그대로."""
    y0 = y
    y += _head_bar(p, x, y, w, sec["title"], dry)
    rows = [list(it.get("parts") or []) for it in sec["items"] if it.get("parts")]
    if len(rows) < 2:
        return y - y0
    n = min(max(len(r) for r in rows), 8)
    rows = [(r + [""] * n)[:n] for r in rows]
    fh, fc, fl, fm = p.f(22, True), p.f(20), p.f(21, True), p.f(30, True)
    lw = min(max(w * 0.22, max(len(r[0]) for r in rows) * 22 + 40), w * 0.34)      # 행 이름 열은 이름 길이에 맞게(넓이의 22~34%)
    cw = (w - lw) / max(n - 1, 1)
    def cell_w(j):
        return lw if j == 0 else cw
    def row_h(r, head):
        return max(p.text_h(c, fh if head else (fl if j == 0 else (fm if c.strip() in _MARKS else fc)), cell_w(j) - 20)
                   for j, c in enumerate(r)) + 22
    hs = [row_h(r, i == 0) for i, r in enumerate(rows)]
    total = (y - y0) + sum(hs)
    if dry:
        return total
    line_c = p.t["head"]
    for i, (r, rh) in enumerate(zip(rows, hs)):
        cx = x
        for j, c in enumerate(r):
            cwj = cell_w(j)
            if i == 0:
                fill, fnt, ink = p.t["main"], fh, (255, 255, 255)
            elif j == 0:
                fill, fnt, ink = p.t["band"], fl, p.t["main"]
            else:
                mark = c.strip() in _MARKS
                fill, fnt, ink = (255, 255, 255), (fm if mark else fc), (p.t["main"] if mark else p.t["ink"])
            p.box(cx, y, cwj, rh, fill, r=0, outline=line_c, width=2)
            th = p.text_h(c, fnt, cwj - 20)
            p.text(cx + 10, y + (rh - th) / 2, cwj - 20, c, fnt, ink)
            cx += cwj
        y += rh
    return h


def _sec_grid(p: _Pen, sec, x, y, w, h, dry) -> int:
    """축 × 단계 로드맵 — 위 머리 행은 단계(색 띠, 오른쪽으로 뾰족한 화살 꼴), 왼쪽 머리 열은 추진 축, 칸마다 짧은 항목.
    단계 설명이 있으면 머리 행 아래 옅은 줄로. 그린 단계·축·칸 수를 sec["_drawn"] 에 적어 render 가 도식 글과 맞대 본다."""
    y0 = y
    y += _head_bar(p, x, y, w, sec.get("title"), dry)
    stages = (sec.get("stages") or [])[:GRID_MAX_STAGES]
    axes = (sec.get("axes") or [])[:GRID_MAX_AXES]
    cells = [(row or [])[:len(stages)] for row in (sec.get("cells") or [])[:len(axes)]]
    n = max(len(stages), 1)
    g = 6                                                  # 칸 사이
    fm, fn, fw, fd = p.f(20, True), p.f(26, True), p.f(21), p.f(21)
    fa, fs, fc = p.f(24, True), p.f(20), p.f(22)
    names = [a["name"] for a in axes] + [sec.get("corner") or "구분"]
    lw = min(max(w * 0.15, max((p.d.textlength(s_, font=fa) for s_ in names if s_), default=0) / 2 + 2 * PAD), w * 0.24)
    cw = (w - lw - g * n) / n
    tip = 18

    def head_h(hd):
        return (sum(p.text_h(t_, f_, cw - 2 * 12 - tip) for t_, f_ in ((hd.get("mark"), fm), (hd.get("name"), fn), (hd.get("when"), fw)) if t_)
                + 2 * 14)

    def cell_lines(c):
        return ["· " + q for q in c] if len(c) > 1 else list(c)

    hh = max([head_h(hd) for hd in stages] + [p.text_h(sec.get("corner") or "구분", fa, lw - 2 * 12) + 28])
    descs = [hd.get("desc") or "" for hd in stages]
    dh = max([p.text_h(d_, fd, cw - 2 * 14) for d_ in descs] + [0]) + 2 * 12 if any(descs) else 0
    rhs = []
    for a, row in zip(axes, cells):
        ah = p.text_h(a["name"], fa, lw - 2 * 12) + (p.text_h(a.get("sub"), fs, lw - 2 * 12) + 4 if a.get("sub") else 0)
        ch = max([sum(p.text_h(q, fc, cw - 2 * 14) for q in cell_lines(c)) for c in row] + [0])
        rhs.append(max(ah, ch) + 2 * 14)
    total = (y - y0) + hh + (dh + g if dh else 0) + sum(r + g for r in rhs)
    sec["_drawn"] = {"stages": len(stages), "axes": len(axes), "cells": sum(1 for row in cells for c in row if c)}
    if dry:
        return total
    th = p.t
    corner = sec.get("corner") or "구분"
    # 칸 글 가지런히 — 모든 칸이 한 줄이면 가운데, 하나라도 줄이 넘거나 여러 항목이면 모두 왼쪽
    one_line = all(len(cell_lines(c)) <= 1 and p.text_h(" ".join(c), fc, cw - 28) <= p.lh(fc) for row in cells for c in row)
    # 모서리 칸 + 단계 머리(뒤 단계일수록 진하게, 오른쪽 뾰족)
    ch_ = hh + (g + dh if dh else 0)
    p.box(x, y, lw, ch_, th["main"], r=8)
    ct = p.text_h(corner, fa, lw - 24)
    p.text(x + 12, y + (ch_ - ct) / 2, lw - 24, corner, fa, (255, 255, 255))
    for j, hd in enumerate(stages):
        cx = x + lw + g + j * (cw + g)
        col = _mix(th["main"], (255, 255, 255), 0.36 * (1 - j / max(len(stages) - 1, 1)))
        right = cx + cw + (tip - 4 if j < len(stages) - 1 else 0)
        pts = [(cx, y), (right - tip, y), (right, y + hh / 2), (right - tip, y + hh), (cx, y + hh)]
        if j:
            pts.append((cx + tip, y + hh / 2))
        p.d.polygon(pts, fill=col)
        inner = cw - 2 * 12 - tip
        tx = cx + 12 + (tip if j else 0) / 2
        need = head_h(hd) - 28
        yy = y + (hh - need) / 2
        for t_, f_, c_ in ((hd.get("mark"), fm, (225, 232, 245)), (hd.get("name"), fn, (255, 255, 255)), (hd.get("when"), fw, (232, 238, 248))):
            if t_:
                yy += p.text(tx, yy, inner, t_, f_, c_)
    y += hh
    if dh:
        y += g
        for j, d_ in enumerate(descs):
            cx = x + lw + g + j * (cw + g)
            p.box(cx, y, cw, dh, th["band"], r=6)
            p.text(cx + 14, y + 12, cw - 28, d_, fd, th["main"], align="left")
        y += dh
    for a, row, rh in zip(axes, cells, rhs):
        y += g
        p.box(x, y, lw, rh, th["head"], r=8)
        ah = p.text_h(a["name"], fa, lw - 24) + (p.text_h(a.get("sub"), fs, lw - 24) + 4 if a.get("sub") else 0)
        yy = y + (rh - ah) / 2
        yy += p.text(x + 12, yy, lw - 24, a["name"], fa, th["main"])
        if a.get("sub"):
            p.text(x + 12, yy + 4, lw - 24, a["sub"], fs, (70, 70, 70))
        for j, c in enumerate(row):
            cx = x + lw + g + j * (cw + g)
            p.box(cx, y, cw, rh, th["box"], r=6, outline=th["head"], width=2)
            lines = cell_lines(c)
            need = sum(p.text_h(q, fc, cw - 28) for q in lines)
            yy = y + (rh - need) / 2
            for q in lines:
                yy += p.text(cx + 14, yy, cw - 28, q, fc, th["ink"], align="center" if one_line else "left")
        y += rh
    return max(h, total)


_DRAW = {"grid": _sec_grid, "matrix": _sec_matrix, "stat": _sec_stat, "donut": _sec_donut, "column": _sec_column, "cycle": _sec_cycle, "roadmap": _sec_roadmap, "tree": _sec_tree, "flow": _sec_flow,
         "bar": _sec_chart, "line": _sec_chart}


def _weight(sec) -> float:
    if sec["kind"] == "grid":
        return 5.5                                       # 축×단계 로드맵은 한 줄을 다 쓴다
    if sec["kind"] == "cycle":
        return 2.2
    if sec["kind"] == "roadmap":
        return max(2.0, min(len(sec["items"]), 5) * 0.9)
    if sec["kind"] == "tree":
        return 2.4
    if sec["kind"] == "flow":
        return max(1.5, max((len(r) for r in sec["rows"]), default=2) * 0.7)
    if sec["kind"] in ("bar", "line"):
        return 3.0
    if sec["kind"] == "donut":
        return 2.0
    if sec["kind"] == "matrix":
        return 3.0
    if sec["kind"] == "stat":
        return max(2.0, min(len(sec["items"]), 4) * 1.0)
    return 1.0


def _rows_of(sections: list[dict]) -> list[list[dict]]:
    """묶음을 줄로 — 한 줄 무게 합이 5.5 를 넘으면 다음 줄."""
    rows, cur, tot = [], [], 0.0
    for s in sections:
        wt = _weight(s)
        if cur and tot + wt > 5.5:
            rows.append(cur)
            cur, tot = [], 0.0
        cur.append(s)
        tot += wt
    if cur:
        rows.append(cur)
    return rows


def render(text_or_spec, width: int = W) -> bytes:
    """도식 글(또는 parse 결과) → PNG 바이트(원래 글을 iTXt 조각으로 담는다). 못 읽으면 ValueError."""
    from PIL import Image, ImageDraw
    from PIL.PngImagePlugin import PngInfo

    src = text_or_spec if isinstance(text_or_spec, str) else ""
    spec = parse(text_or_spec) if isinstance(text_or_spec, str) else text_or_spec
    if not spec:
        raise ValueError("도식 갈래(제목·열·순환·단계·위계·흐름·막대·선·도넛·숫자·매핑) 줄이 없다")
    if spec.get("template"):                          # 틀 도식 — SVG 로 그리고 PNG 로(원문 글과 SVG 를 함께 담는다). 못 그리면 아래 기본 그림
        from zzaimy.app import diagram_svg as _ds
        svg = _ds.to_svg(spec, width)
        png = _ds.to_png(svg) if svg else None
        if png:
            im = Image.open(io.BytesIO(png)).convert("RGB")
            out = io.BytesIO()
            info = PngInfo()
            info.add_itxt(SPEC_KEY, src or _unparse(spec), zip=True)
            info.add_itxt(_ds.SVG_KEY, svg, zip=True)
            im.save(out, "PNG", pnginfo=info, optimize=True)
            return out.getvalue()
    th = theme(spec.get("color") or [])
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))
    pen = _Pen(probe, float(spec.get("size") or 1.0), th)
    M = 14
    inner = width - 2 * M

    def title_h(dry_pen, y, draw=False):
        t = spec.get("title")
        if not t or not t.get("head"):
            return 0
        fh, ft = dry_pen.f(38, True), dry_pen.f(32)
        hw = min(max(dry_pen.d.textlength(t["head"], font=fh) + 2 * 30, 200), inner * 0.34)
        if not t.get("text"):
            hw = inner                                   # 요지 없는 제목 — 머리 상자를 띠 전체로(오른쪽이 빈 띠로 남았다, 12-23)
        head_lines = dry_pen.wrap(t["head"], fh, hw - 40)
        tw = inner - hw - 40 - 30
        hh = max(len(head_lines) * dry_pen.lh(fh), dry_pen.text_h(t["text"], ft, tw)) + 2 * 22
        if draw:
            d = dry_pen.d
            d.rectangle([M, y, M + inner, y + hh], fill=th["band"])
            d.rectangle([M, y, M + hw, y + hh], fill=th["main"])
            if hw < inner:
                d.polygon([(M + hw, y + hh / 2 - 14), (M + hw + 14, y + hh / 2), (M + hw, y + hh / 2 + 14)], fill=th["main"])
            dry_pen.text(M + 20, y + (hh - len(head_lines) * dry_pen.lh(fh)) / 2, hw - 40, t["head"], fh, (255, 255, 255))
            if t["text"]:
                th_ = dry_pen.text_h(t["text"], ft, tw)
                dry_pen.text(M + hw + 40, y + (hh - th_) / 2, tw, t["text"], ft, th["ink"], align="left")
        return hh + GAP

    rows = _rows_of(spec["sections"])
    layout = []
    for r in rows:
        wts = [_weight(s) for s in r]
        ws = [(inner - GAP * (len(r) - 1)) * wt / sum(wts) for wt in wts]
        hs = [_DRAW[s["kind"]](pen, s, 0, 0, w_, 0, True) for s, w_ in zip(r, ws)]
        layout.append((r, ws, max(hs or [0])))
    if any(s["kind"] == "grid" and not _grid_check(s) for r in rows for s in r):
        # 그린 단계·축·칸 수가 도식 글과 다르다(단계 일곱 넘음·축 아홉 넘음 등) — 버리거나 합치지 않고 표 격자로 다시 짠다
        spec = dict(spec, sections=[m for s in spec["sections"] for m in (_grid_as_matrix(s) if s["kind"] == "grid" and not _grid_check(s) else [s])])
        rows = _rows_of(spec["sections"])
        layout = []
        for r in rows:
            wts = [_weight(s) for s in r]
            ws = [(inner - GAP * (len(r) - 1)) * wt / sum(wts) for wt in wts]
            hs = [_DRAW[s["kind"]](pen, s, 0, 0, w_, 0, True) for s, w_ in zip(r, ws)]
            layout.append((r, ws, max(hs or [0])))
    foot = spec.get("footer") or ""
    ff = pen.f(25, True)
    foot_h = pen.text_h(foot, ff, inner - 40) + 2 * 12 if foot else 0
    total = M + title_h(pen, 0) + sum(h_ + GAP for *_, h_ in layout) + (foot_h + 6 if foot else 0) + M - (GAP if layout and not foot else 0)
    total = min(int(total), MAX_H)                    # 그림 높이 상한 — 터무니없이 긴 도식 글이 큰 그림을 만들지 않게
    img = Image.new("RGB", (width, int(total) + 2), (255, 255, 255))
    pen.d = ImageDraw.Draw(img)
    y = M
    y += title_h(pen, y, draw=True)
    for r, ws, h_ in layout:
        x = M
        for s, w_ in zip(r, ws):
            _DRAW[s["kind"]](pen, s, x, y, w_, h_, False)
            x += w_ + GAP
        y += h_ + GAP
    if foot:
        pen.box(M, y, inner, foot_h, th["band"], r=10)
        pen.text(M + 20, y + 12, inner - 40, foot, ff, th["main"])
    out = io.BytesIO()
    info = PngInfo()
    info.add_itxt(SPEC_KEY, src or _unparse(spec), zip=True)
    img.save(out, "PNG", pnginfo=info, optimize=True)
    return out.getvalue()


def _unparse(spec: dict) -> str:
    """spec → 도식 글(spec 으로 그렸을 때 담을 원문)."""
    # 갈래 이름은 _KINDS 첫 낱말에서 — 막대·선이 빠져 「제목」 + 「막대」 도식이 KeyError 로 죽고 도식 글이 본문에 글로 남았다(12-23 v4 재회차 요청 16)
    names = {k: v[0] for k, v in _KINDS.items()}
    out = [f"틀: {spec['template']}"] if spec.get("template") else []
    if spec.get("title"):
        out.append(f"제목: {spec['title'].get('head', '')}" + (f" | {spec['title']['text']}" if spec["title"].get("text") else ""))
    for s in spec.get("sections") or []:
        if s["kind"] == "grid":
            # 축×단계 — 단계 목록 + 「- 축 | 단계: 칸 | …」 줄(다시 읽으면 같은 꼴)
            out.append(f"{names['roadmap']}: {s['title']}")
            hd_ = s.get("stages") or []
            out += ["- " + " | ".join(x for x in (h.get("mark"), h.get("name") + (f" ({h['when']})" if h.get("when") else ""), h.get("desc")) if x)
                    for h in hd_]
            out.append(f"{s.get('corner') or '구분'}: " + " | ".join(a["name"] for a in s.get("axes") or []))
            for a, row in zip(s.get("axes") or [], s.get("cells") or []):
                out.append("- " + " | ".join([a["name"]] + [f"{h.get('name')}: {' / '.join(c) or '-'}" for h, c in zip(hd_, row)]))
            continue
        out.append(f"{names[s['kind']]}: {s['title']}")
        out += [f"· {q}" for q in s["points"]]
        for it in s["items"]:
            out.append(" " * it.get("depth", 0) + "- " + " | ".join(it["parts"]))
            out += [f"  · {q}" for q in it["points"]]
        out += [" → ".join(r) for r in s["rows"]]
        if s.get("note"):
            out.append(f"아래: {s['note']}")
    if spec.get("footer"):
        out.append(f"아래: {spec['footer']}")
    return "\n".join(out)


def spec_of_png(png: bytes) -> str | None:
    """그림에 담긴 도식 글(우리가 그린 도식이 아니면 None)."""
    if not png or not png.startswith(b"\x89PNG"):
        return None
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png))
        v = (getattr(im, "text", None) or {}).get(SPEC_KEY) or im.info.get(SPEC_KEY)
        return str(v) if v else None
    except Exception:
        return None


def pixel_key(png: bytes) -> str:
    """그림 픽셀의 지문 — 기안기가 그림을 다시 압축해 글 조각을 잃어도 장부에서 원문을 찾게."""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(png)).convert("RGB")
        im.thumbnail((200, 200))
        return hashlib.sha1(im.tobytes()).hexdigest()[:20]
    except Exception:
        return hashlib.sha1(png or b"").hexdigest()[:20]


# ── hwpx ──────────────────────────────────────────────────────────────
_PIC = re.compile(r"<hp:pic\b.*?</hp:pic>", re.S)


def _open(data: bytes):
    zin = zipfile.ZipFile(io.BytesIO(data))
    names = zin.namelist()
    secs = {n: zin.read(n).decode("utf-8") for n in sorted(names, key=lambda s: int(re.sub(r"\D", "", s) or 0))
            if re.match(r"Contents/section\d+\.xml$", n)}
    hpf_name = next((n for n in names if n.endswith("content.hpf")), None)
    return zin, names, secs, hpf_name


def _bin_href(zin, hpf: str, bid: str) -> str | None:
    m = re.search(rf'<opf:item\b[^>]*\bid="{re.escape(bid)}"[^>]*\bhref="([^"]+)"', hpf) or \
        re.search(rf'<opf:item\b[^>]*\bhref="([^"]+)"[^>]*\bid="{re.escape(bid)}"', hpf)
    if m and m.group(1) in zin.namelist():
        return m.group(1)
    return next((n for n in zin.namelist() if n.startswith("BinData/") and Path(n).stem == bid), None)


def _plain(xml: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", xml)).strip()


def find(data: bytes, ledger: dict | None = None) -> list[dict]:
    """작업본 속 우리 도식 — 문서 차례대로 [{no, bin, href, spec, title, near, sec, start}]. ledger 는 {픽셀 지문: 원문} 예비 장부."""
    zin, names, secs, hpf_name = _open(data)
    hpf = zin.read(hpf_name).decode("utf-8") if hpf_name else ""
    out: list[dict] = []
    for n, xml in secs.items():
        for m in _PIC.finditer(xml):
            b = re.search(r'binaryItemIDRef="([^"]+)"', m.group(0))
            if not b:
                continue
            href = _bin_href(zin, hpf, b.group(1))
            png = zin.read(href) if href else b""
            spec = spec_of_png(png)
            if not spec and ledger:
                spec = ledger.get(pixel_key(png))
            if not spec:
                continue
            before = _plain(xml[max(0, m.start() - 4000):m.start()])
            sp = parse(spec)
            t = (sp or {}).get("title") or {}
            title = (t.get("head", "") + (" | " + t["text"] if t.get("text") else "")) if t.get("head") else \
                next((s["title"] for s in (sp or {}).get("sections", []) if s["title"]), "")
            wide_ = _plain(xml[max(0, m.start() - 120000):m.start()])[-6000:]
            subs_ = re.findall(r"(?<![\d.])(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?\.\s?[가-힣A-Za-z][^\d]{1,24})", wide_)
            out.append({"no": len(out) + 1, "bin": b.group(1), "href": href, "spec": spec, "title": title[:60],
                        "near": before[-50:], "sec": n, "start": m.start(), "png": png, "under": (re.split(r"(?<=[가-힣)])(?=[가-하]\.\s?[가-힣])", subs_[-1])[0].strip() if subs_ else "")})
    return out


def _spec_grams(spec: str) -> set:
    t = re.sub(r"[^가-힣A-Za-z0-9]", "", spec or "")
    return {t[i:i + 2] for i in range(len(t) - 1)}


def twin_diagrams(data: bytes, ledger: dict | None = None, cut: float = 0.7) -> list[tuple[dict, dict, float]]:
    """글이 거의 같은 도식 둘(같은 비전 체계를 틀만 바꿔 두 번 그림) — 낱말 두 글자 조각 겹침 비율이 cut 이상인 짝.
    12-29 v4 1230 t36: 비전 도식 둘이 나란히(0.95), 4트랙 코어기업 도식 둘(0.88). 다른 도식끼리는 0.5 아래였다."""
    ds = find(data, ledger)
    gs = [_spec_grams(d["spec"]) for d in ds]
    out = []
    for i in range(len(ds)):
        for j in range(i + 1, len(ds)):
            if len(gs[i]) < 8 or len(gs[j]) < 8:
                continue
            r = len(gs[i] & gs[j]) / max(1, len(gs[i] | gs[j]))
            if r >= cut:
                out.append((ds[i], ds[j], r))
    return out


def listing(data: bytes, ledger: dict | None = None) -> str:
    ds = find(data, ledger)
    if not ds:
        return "작업본에 AURA 가 그린 도식 그림이 없다(표 칸으로 그린 단순 도식은 표 도구로 고친다)."
    return "도식 " + str(len(ds)) + "개: " + "; ".join(
        f"{d['no']}) 「{d['title'] or describe(parse(d['spec']) or {})[:40]}」 (앞 글 「…{d['near'][-24:]}」)" for d in ds)


def _pic_size(png: bytes, width_hu: int, max_h: int | None = None) -> tuple[int, int, int, int]:
    from PIL import Image
    im = Image.open(io.BytesIO(png))
    org_w, org_h = im.size[0] * 75, im.size[1] * 75
    w = width_hu
    h = int(w * org_h / org_w)
    if max_h and h > max_h:
        w, h = int(w * max_h / h), max_h
    return w, h, org_w, org_h


def _repack(zin, replaced: dict[str, bytes], added: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for info in zin.infolist():
            body = replaced.get(info.filename, None)
            if body is None:
                body = zin.read(info.filename)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.external_attr = info.external_attr
            stored = info.filename == "mimetype" or info.filename.startswith("BinData/")
            z.writestr(zi, body, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
        for name, b in added.items():
            z.writestr(name, b, compress_type=zipfile.ZIP_STORED)
    return buf.getvalue()


MAX_H_HU = 62000          # 그림 높이 상한(약 219mm) — 쪽 본문에 제목 한 줄과 함께 들어가게


def _new_bin(names: list[str], hpf: str) -> str:
    from zzaimy.ingest import hwpx_fill as hf
    used = set(hf._MANIFEST_ID.findall(hpf)) | {Path(x).stem for x in names if x.startswith("BinData/")}
    k = 1
    while f"image{k}" in used:
        k += 1
    return f"image{k}"


def place_markers(data: bytes, pngs: dict[str, bytes], width_hu: int, para_center=None) -> bytes:
    """표시 문단(글이 pngs 열쇠와 같은 문단)을 그 그림 문단으로 — 글자처럼 취급하는 그림, 본문 폭. 문단 id 는 그대로.
    para_center(pp) 를 주면 그 문단 모양을 가운데 정렬로 바꿔 쓴다(header 등록은 부르는 쪽)."""
    from zzaimy.ingest import hwpx_fill as hf
    if not pngs:
        return data
    zin, names, secs, hpf_name = _open(data)
    if not hpf_name:
        return data
    hpf = zin.read(hpf_name).decode("utf-8")
    ids = [int(x) for x in re.findall(r'<hp:pic id="(\d+)"', "".join(secs.values()))]
    nxt = max(ids or [1_000_000]) + 1
    added: dict[str, bytes] = {}
    replaced: dict[str, bytes] = {}
    for n, xml in secs.items():
        changed = False

        def sub(m):
            nonlocal nxt, changed, hpf
            p = m.group(0)
            key = _plain(p)
            png = pngs.get(key)
            if png is None:
                return p
            bid = _new_bin(list(names) + list(added), hpf)
            added[f"BinData/{bid}.png"] = png
            hpf = hpf.replace("</opf:manifest>", f'<opf:item id="{bid}" href="BinData/{bid}.png" media-type="image/png" isEmbeded="1"/></opf:manifest>', 1)
            w, h, ow, oh = _pic_size(png, width_hu, MAX_H_HU)
            pid = re.search(r'\bid="(\d+)"', p).group(1)
            pp = re.search(r'paraPrIDRef="(\d+)"', p).group(1)
            cp_m = re.search(r'charPrIDRef="(\d+)"', p)
            pp = para_center(pp) if para_center else pp
            changed = True
            nxt += 1
            return hf.picture_xml(bid, nxt, w, h, ow, oh, pp, cp_m.group(1) if cp_m else "0").replace('<hp:p id="0"', f'<hp:p id="{pid}"', 1)
        xml2 = re.sub(r"<hp:p\b[^>]*>(?:(?!<hp:p\b).)*?</hp:p>", sub, xml, flags=re.S)
        if changed:
            replaced[n] = xml2.encode("utf-8")
    if not added:
        return data
    replaced[hpf_name] = hpf.encode("utf-8")
    return _repack(zin, replaced, added)


def replace(data: bytes, which, text: str, ledger: dict | None = None) -> tuple[bytes, str]:
    """도식 which(차례 1부터 또는 제목 글)를 새 글 text 로 다시 그려 같은 자리에 — 그림 폭은 지금 폭, 높이는 새 비율."""
    from zzaimy.ingest import hwpx_fill as hf
    ds = find(data, ledger)
    if not ds:
        raise ValueError("작업본에 AURA 가 그린 도식 그림이 없다")
    d = pick(ds, which)
    png = render(text)
    zin, names, secs, hpf_name = _open(data)
    xml = secs[d["sec"]]
    m = _PIC.match(xml, d["start"])
    old = m.group(0)
    cur_w = int(re.search(r'<hp:curSz width="(\d+)"', old).group(1))
    pic_id = re.search(r'<hp:pic id="(\d+)"', old).group(1)
    w, h, ow, oh = _pic_size(png, cur_w, MAX_H_HU)
    new_p = hf.picture_xml(d["bin"], int(pic_id), w, h, ow, oh, "0", "0")
    new_pic = _PIC.search(new_p).group(0)
    xml = xml[:m.start()] + new_pic + xml[m.end():]
    replaced = {d["sec"]: xml.encode("utf-8")}
    href = d["href"] or f"BinData/{d['bin']}.png"
    added = {}
    if href.lower().endswith(".png") and href in names:
        replaced[href] = png
    else:                                              # 원래 그림이 다른 꼴로 바뀌어 있으면 새 png 항목으로
        hpf = zin.read(hpf_name).decode("utf-8")
        bid = _new_bin(names, hpf)
        added[f"BinData/{bid}.png"] = png
        hpf = hpf.replace("</opf:manifest>", f'<opf:item id="{bid}" href="BinData/{bid}.png" media-type="image/png" isEmbeded="1"/></opf:manifest>', 1)
        replaced[hpf_name] = hpf.encode("utf-8")
        xml = xml[:m.start()] + new_pic.replace(f'binaryItemIDRef="{d["bin"]}"', f'binaryItemIDRef="{bid}"') + xml[m.start() + len(new_pic):]
        replaced[d["sec"]] = xml.encode("utf-8")
    sp = parse(text)
    return _repack(zin, replaced, added), f"도식{d['no']}을 다시 그렸다({describe(sp)})."


def pick(ds: list[dict], which) -> dict:
    """도식 고르기 — 차례(1부터), 「도식2」, 제목·앞 글 낱말. 하나뿐이면 그것."""
    if which in (None, "") and len(ds) == 1:
        return ds[0]
    s = str(which or "").strip()
    m = re.fullmatch(r"(?:도식\s*)?(\d+)", s)
    if m:
        k = int(m.group(1))
        if 1 <= k <= len(ds):
            return ds[k - 1]
        raise ValueError(f"도식은 1~{len(ds)}번까지다")
    hits = [d for d in ds if s and (s in d["title"] or s in d["spec"] or s in d["near"])]
    if len(hits) == 1:
        return hits[0]
    raise ValueError(("「" + s + "」 에 맞는 도식이 " + ("여럿이다" if hits else "없다") + " — 차례 번호로 짚는다. ") + listing_from(ds))


def listing_from(ds: list[dict]) -> str:
    return "; ".join(f"{d['no']}) 「{d['title'][:30]}」" for d in ds)


GUIDE = ("도식 글 문법(줄마다 하나, 위에서 아래로): 「제목: 머리 | 한 줄 요지」(맨 위 짙은 띠) · 「열: 열 제목」 다음 「- 굵은 제목 | 작은 설명」 상자들 · "
         "「순환: 제목」 다음 「- P 계획 | 설명」 단계들(번호·화살표가 고리로 돈다, PDCA 면 글머리 글자) · 「단계: 제목」 다음 「- 1단계 | 2026 | 내용」(시기별 로드맵) · "
         "「위계: 제목」 다음 들여쓰기 「- 총장」「  - 사업단」「    - 운영팀」(조직도) · 「흐름:」 다음 「상자 → 상자」 · 묶음 위 요점은 「· 요점」, 상자 밑 요점은 들여 쓴 「  · 요점」 · "
         "수치 차트 「막대: 제목」·「선: 제목」 다음 「- 구분 | 계열1 | 계열2」·「- '26 | 2,161 | 577」, 구성 비율은 「도넛: 제목」 다음 「- 계열 이름 | 917명」(합계·비율은 그림이 셈, 도넛 둘이면 나란히) · "
         "무엇이 무엇과 이어지는지(트랙×기업, 역량×교과)는 「매핑: 제목」 다음 머리 줄 「- 구분 | 기업A | 기업B」, 행 줄 「- S 반도체 | ● | ○」 · "
         "목표·성과 수치 강조는 「숫자: 제목」 다음 「- 입시 | 100% | 신입생 충원율」(이름 | 큰 수치 | 작은 설명, 카드가 나란히) · "
         "「아래: 밑줄 글」 · 꾸밈 「색: 남색|파랑|초록|회색, 밝게|진하게」「글자: 작게|크게」. 묶음(열·순환·단계·위계·흐름)은 차례대로 나란히 놓인다(한 줄에 무게 넘치면 다음 줄). "
         "사람이 칸·구조를 다 적지 않아도 바라는 내용·느낌에 맞는 갈래를 골라 짠다. 사실·수치는 자료에 있는 것만. "
         "틀 고르기(맨 위 「틀: 이름」): 추진전략(제목 띠+열 역할+순환 PDCA+열 성과관리) · 허브(가운데 기구+둘레 부서 열) · 단계(「- STEP 1 | 제목 | 할 일」) · "
         "전후(열 둘, 현재→바뀐 모습) · 조직(위계, 위원회는 양옆).")
