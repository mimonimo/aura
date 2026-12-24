"""근거 글에 든 표(엑셀·문서 표를 옮긴 「| 칸 | 칸 |」 줄, 탭 줄)에서 코드가 셈한 값 — 수치 관문의 근거에 덧붙인다.

12-04 시나리오 F 33차: 엑셀의 월별 실적(참여 인원 24·31·18·42·27·35)을 표로 옮기며 합계 행 177·프로그램별 합 77 을 넣자
수치 관문이 「근거에 없는 수치」 로 막아, 합계 행·여러 절이 「확인 필요」 로 비었다. 앞서 표 칸 고치기 경로에만 넣은 셈 확인
(_verified_totals)이 본문 쓰기·표 넣기·절 맡기기 경로에는 없었다. 관문 자체의 근거에 셈한 값을 넣어 어느 경로든 같게 한다.

셈은 코드가 한다(열 합계, 같은 이름 행끼리 묶은 합, 칸 값에 머리의 단위를 붙인 꼴). 틀린 손셈(169)은 여전히 근거에 없다.
"""
from __future__ import annotations

import re

_NUM = re.compile(r"^\s*(-?[\d,]+(?:\.\d+)?)\s*([가-힣%]{0,2})\s*$")
_TOTAL = re.compile(r"^\s*(?:합\s*계|총\s*계|소\s*계|계|합\s*산|누\s*계|total)\s*$", re.I)
_UNIT = re.compile(r"[(（]\s*([가-힣%]{1,3})\s*[)）]\s*$")


_TIME_HEAD = re.compile(r"(?:19|20)\d{2}|['’‘]\d{2}|\d\s*차\s*년도|\d{2,4}\s*년|기준값|목표값")


def _num(v: str) -> tuple[float, str] | None:
    m = _NUM.match(v or "")
    if not m or not re.search(r"\d", m.group(1)):
        return None
    try:
        return float(m.group(1).replace(",", "")), m.group(2)
    except ValueError:
        return None


def _fmt(v: float) -> list[str]:
    if v != int(v):
        return [f"{v:.2f}".rstrip("0").rstrip("."), f"{v:,.2f}".rstrip("0").rstrip(".")]
    i = int(v)
    return list(dict.fromkeys([f"{i:,}", str(i)]))


def _tables(text: str) -> list[list[list[str]]]:
    """「| a | b |」 줄 덩어리·탭으로 나뉜 줄 덩어리 → 표(행 목록). 구분 줄(---)은 뺀다."""
    out, cur, kind = [], [], None
    for ln in (text or "").splitlines():
        s = ln.strip()
        # 맨 앞 「|」 없이 「3월 | 코딩 기초 특강 | 24 | 2 | 480000」 꼴(엑셀 읽기 결과)도 표 줄이다 — 12-04 F 38차: 이 꼴을 못 알아봐
        # 「운영 횟수(회)」 열의 2·3 이 「2회·3회」 로 막혔다
        k = ("pipe" if (s.startswith("|") and s.count("|") >= 3) or s.count(" | ") >= 2
             else ("tab" if s.count("\t") >= 2 else None))
        if k and (kind in (None, k)):
            kind = k
            if k == "pipe":
                cells = [c.strip() for c in s.strip("|").split("|")]
                if all(re.fullmatch(r":?-{2,}:?", c) or not c for c in cells):
                    continue
            else:
                cells = [c.strip() for c in s.split("\t")]
            cur.append(cells)
            continue
        if len(cur) >= 3:
            out.append(cur)
        cur, kind = [], None
        if k:
            kind = k
            cur.append([c.strip() for c in (s.strip("|").split("|") if k == "pipe" else s.split("\t"))])
    if len(cur) >= 3:
        out.append(cur)
    return out


def _count_line(n: int, words: str = "") -> str:
    """목록 줄·표 행의 개수 — 「총 4회」「4건」 처럼 항목 수를 센 값. 12-06 시나리오 G 61차: PDF 날짜별 활동 4줄을 「총 4회」 로 쓰자
    「근거에 없는 수치」 로 막혀, 같은 쓰기를 되풀이하다 걸음 한도에 걸려 본문을 비웠다. 셈은 코드가 한다(줄 수)."""
    # 따로 한 줄 「이름: 값」 꼴 — 수치 맥락 대조가 줄 머리 이름(목록 제목·항목 이름)을 값의 대상으로 본다(작은 수는 둘레 낱말이 겹쳐야 통과)
    w = re.sub(r"\s+", " ", re.sub(r"[\d:：|]", " ", words or "")).strip()[:24]
    return f"{w} 항목 수: {n}개 {n}회 {n}건 {n}차례 {n}번 {n}가지".strip()


_PAIR = re.compile(r"(?:([가-힣]{1,6})\s*:?\s*)?(\d[\d,]*(?:\.\d+)?)\s*([가-힣%]{1,2})(?![가-힣])")
_ORDER_UNITS = ("월", "일", "년", "차", "회차", "시", "분", "학년", "호", "층", "번")


_INLINE_ITEM = re.compile(r"^\s*([가-힣A-Za-z][^\d+/|]{0,24}?)\s*\+?\s*(\d[\d,]*(?:\.\d+)?)\s*([가-힣%]{0,2})\s*$")


def _inline_sum(line: str) -> list[str]:
    """한 줄에 「이름 값」 을 「/」 로 늘어놓은 목록(「반도체 +127,000 / 피지컬AI +15,000 / AI데이터센터 +31,600」)의 합 — 단위가 같을 때만.
    12-25 v4 1224b 요청 11: 메모의 세 분야 인력 수요를 더한 173,600명이 근거에 없는 수치로 막혔다."""
    head, _, rest = line.partition(":") if re.search(r"[:：]", line) else ("", "", line)
    rest = rest if rest else line
    items = [x for x in re.split(r"\s+/\s+|\s*\|\s*", rest) if x.strip()]
    if len(items) < 3:
        return []
    got = []
    for it in items:
        m = _INLINE_ITEM.match(it)
        if not m:
            return []
        try:
            got.append((m.group(1).strip(), float(m.group(2).replace(",", "")), m.group(3)))
        except ValueError:
            return []
    units = {u for _, _, u in got}
    if len(units) != 1 or next(iter(units)) in _ORDER_UNITS:
        return []
    unit = next(iter(units))
    tot = sum(v for _, v, _ in got)
    names = "·".join(n for n, _, _ in got)
    return [f"{head.strip()} 합계({names}) " + "+".join(_fmt(v)[-1] for _, v, _ in got) + "=" + " ".join(f"{x}{unit}" for x in _fmt(tot))]


def _list_sums(text: str) -> list[str]:
    """목록 줄 덩어리(「- 9월 13일 … 참여 12명, 봉사 24시간」 처럼 같은 이름·단위의 수가 줄마다 되풀이)에서 이름·단위마다 더한 값.
    12-04 시나리오 G 34차: PDF 활동 기록의 날짜별 줄을 표로 옮기며 넣은 합계 45명이 「근거에 없는 수치」 로 막혔다(표 꼴만 셈했다)."""
    out: list[str] = []
    block: list[dict] = []
    bullets = [0]
    heading = [""]

    def flush():
        if len(block) >= 2:
            keys = {}
            for d in block:
                for k_, v in d.items():
                    keys.setdefault(k_, []).append(v)
            for (lab, unit), vs in keys.items():
                if len(vs) >= 2:
                    tot = sum(vs)
                    out.append(f"{lab + ' ' if lab else ''}" + "+".join(_fmt(v)[-1] for v in vs) + "=" + " ".join(f"{x}{unit}" for x in _fmt(tot)))
            if bullets[0] == len(block):                 # 줄마다 목록 표시(-·•·1.)가 있는 덩어리만 항목으로 센다
                labs = " ".join(dict.fromkeys(k_[0] for d in block for k_ in d if k_[0]))
                out.append(_count_line(len(block), (heading[0] + " " + labs).strip()))
        block.clear()
        bullets[0] = 0

    for ln in (text or "").splitlines():
        out.extend(_inline_sum(ln))
        if re.match(r"\s*[-·•*]?\s*(?:총|합\s*계|소\s*계|누\s*계|계\s*[:：])", ln):
            flush()                                      # 합계 줄은 더할 값이 아니다
            continue
        d: dict = {}
        for m in _PAIR.finditer(ln):
            unit = m.group(3)
            if unit in _ORDER_UNITS:
                continue
            try:
                v = float(m.group(2).replace(",", ""))
            except ValueError:
                continue
            d.setdefault((m.group(1) or "", unit), v)
        if not d and not block and ln.strip() and len(ln.strip()) <= 30:
            heading[0] = ln.strip()                      # 목록 바로 위 제목 줄(「날짜별 활동」)
        if d:
            block.append(d)
            bullets[0] += bool(re.match(r"\s*(?:[-·•*▪○●□]|\d{1,2}[.)])\s", ln))
        else:
            flush()
    flush()
    return out


_SAME_AS_ABOVE = re.compile(r"^\s*(?:〃|″|\"|↑|-|–|—|➜|→|ㆍ)?\s*$")


def _cell_key(v: str) -> str:
    return re.sub(r"[\s/]+", "", v or "")


def _distinct_counts(head: list[str], body: list[list[str]], txt_cols: list[int]) -> list[str]:
    """글 열마다 서로 다른 값의 수, 첫 글 열(묶음)마다 다른 열의 서로 다른 값 수 — 「3개 영역·10개 과제·21개 프로그램」「(2과제·4프로그램)」.
    합친 칸은 행마다 같은 값으로 풀려 있어 행 수가 곧 항목 수가 아니다 — 12-24 v4 회차 1224b 요청 4: 총괄표를 센 과제·프로그램 수가
    「근거에 없는 수치」 로 막혀 요약본 사업추진 계획을 서브에 넘겼다. 셈은 코드가 한다. 머리 반복 행·〃·빈 칸은 세지 않는다."""
    out: list[str] = []
    cols = []
    for j in txt_cols[:4]:
        h = (head[j] if j < len(head) else "").strip()
        if not h or len(h) > 12 or sum(1 for x in head if (x or "").strip() == h) > 1:   # 합친 머리(「연차별 추진일정」 여러 열)는 무엇을 세는지 흐리다
            continue
        vals = [r[j].strip() for r in body if j < len(r)]
        vals = [v for v in vals if v and not _SAME_AS_ABOVE.match(v) and _cell_key(v) != _cell_key(h) and len(v) >= 2]
        keys = list(dict.fromkeys(_cell_key(v) for v in vals))
        if 2 <= len(keys) <= 60:
            cols.append((j, h, keys))
    if len(cols) < 1:
        return out
    word = lambda h: re.sub(r"[^가-힣A-Za-z]", "", h)
    def cnt(h: str, n: int) -> str:
        w = word(h)
        return f"{h} 항목 수: {n}개" + (f" {n}{w}" if w and len(w) <= 5 else "")
    out.append(" · ".join(cnt(h, len(keys)) for _, h, keys in cols))
    if len(cols) >= 2:
        g, gh, gkeys = cols[0]
        if len(gkeys) <= 12:
            for gk in gkeys:
                rows = [r for r in body if g < len(r) and _cell_key(r[g]) == gk]
                name = re.sub(r"\s*/\s*", " ", next((r[g].strip() for r in rows), "")).strip()[:40]
                for j, h, _k in cols[1:]:
                    ks = {_cell_key(r[j]) for r in rows if j < len(r) and r[j].strip() and not _SAME_AS_ABOVE.match(r[j])
                          and _cell_key(r[j]) != _cell_key(h)}
                    if ks and name:
                        # 묶음 이름을 셈 바로 앞에 — 맥락 대조는 수치 둘레 낱말을 본다
                        n_, w_ = len(ks), word(h)
                        out.append(f"{h} 항목 수 — {name}: {n_}개" + (f" {n_}{w_}" if w_ and len(w_) <= 5 else ""))
    return out[:24]


def derive(texts: list[str], limit: int = 40) -> str:
    """근거 글들의 표마다 셈한 값 줄 — 「[셈] 참여 인원(명) 합계 177명 · 진로 멘토링 참여 인원(명) 77명 …」. 표가 없으면 빈 글."""
    lines: list[str] = []
    seen: set[str] = set()
    for t in texts:
        for tb in _tables(t if isinstance(t, str) else ""):
            if len(lines) >= limit:
                break
            head = tb[0]
            body = [r for r in tb[1:] if r and not _TOTAL.match(r[0] or "")]
            if len(body) < 2:
                continue
            nc = max(len(r) for r in tb)
            # 열쇠는 표 내용 전체 — 머리줄·행 수만 보면 원본 엑셀 표가 먼저 들어온 뒤 값을 고친 작업본 표(같은 꼴)를 건너뛰어,
            # 고친 값으로 다시 셈한 묶음 합(진로 멘토링 45+35=80)이 근거에 없었다(12-04 F 45차)
            key = "\n".join("|".join(r) for r in tb)
            if key in seen:
                continue
            seen.add(key)
            num_cols = [j for j in range(nc) if sum(1 for r in body if j < len(r) and _num(r[j])) >= max(2, len(body) // 2)
                        # 날짜·차례 열(3월·연번·연도)은 더하지 않는다
                        and not re.search(r"^(?:월|일|일자|날짜|연도|년도|학년|연번|번호|순번|no\.?|차시|회차)$", (head[j] if j < len(head) else "").strip(), re.I)
                        and not any(_num(r[j]) and _num(r[j])[1] in ("월", "일", "년", "차") for r in body if j < len(r))]
            txt_cols = [j for j in range(nc) if j not in num_cols]
            parts: list[str] = []
            for j in num_cols:
                h = head[j] if j < len(head) else f"{j + 1}열"
                unit = (_UNIT.search(h) or [None, ""])[1] if _UNIT.search(h) else ""
                vals = [_num(r[j]) for r in body if j < len(r)]
                vals = [v for v in vals if v]
                if not vals:
                    continue
                unit = unit or next((u for _, u in vals if u), "")
                tot = sum(v for v, _ in vals)
                parts.append(f"{h} 합계 " + " ".join(f"{x}{unit}" for x in _fmt(tot)))
                # 칸 값에 머리 단위를 붙인 꼴 — 「운영 횟수(회)」 열의 3 이 본문에서 「3회」 로 쓰여 막혔다
                if unit:
                    parts.append(f"{h} 값 " + " ".join(dict.fromkeys(f"{_fmt(v)[0]}{unit}" for v, _ in vals)))
                # 행마다 열 합계에 대한 비중 — 「비중(%)」 칸을 코드가 셈한 값으로(12-04 F 36차: 인원을 고친 뒤 비중을 근거가 없어 비웠다)
                lab_col = txt_cols[0] if txt_cols else None
                if tot and lab_col is not None and len(vals) <= 20 and any(re.search(r"비중|비율|구성비|점유|%", x or "") for x in head):
                    shares = []
                    for r in body:
                        if j < len(r) and lab_col < len(r) and r[lab_col].strip() and _num(r[j]):
                            pct = _num(r[j])[0] / tot * 100
                            shares.append(f"{r[lab_col].strip()} {round(pct, 1)}% {round(pct, 2)}%")
                    if len(shares) >= 2:
                        parts.append(f"{h} 비중 " + " · ".join(shares) + " · 합계 100% 100.0%")
                for g in txt_cols:
                    groups: dict[str, float] = {}
                    count: dict[str, int] = {}
                    for r in body:
                        if j < len(r) and g < len(r) and r[g].strip() and _num(r[j]):
                            groups[r[g].strip()] = groups.get(r[g].strip(), 0) + _num(r[j])[0]
                            count[r[g].strip()] = count.get(r[g].strip(), 0) + 1
                    if 2 <= len(groups) < len(body) and any(c >= 2 for c in count.values()):
                        parts.append(" · ".join(f"{name} {h} " + " ".join(f"{x}{unit}" for x in _fmt(v))
                                                for name, v in groups.items() if count[name] >= 2))
            # 해·차년도가 열 머리인 표(2023 | 2024 | 2025, 1차년도 …)는 행마다 처음→끝 증감 — 현황 분석의 추이를 코드가 셈한 값으로
            # 근거에 둔다(12-06: 분석을 먼저 하게 했더니 증감률을 손셈하다 틀리거나 근거 밖 수치로 막혔다)
            ts_cols = [j for j in num_cols if j < len(head) and _TIME_HEAD.search(head[j] or "")]
            lab_col0 = txt_cols[0] if txt_cols else None
            if len(ts_cols) >= 2 and lab_col0 is not None:
                a_, z_ = ts_cols[0], ts_cols[-1]
                trend = []
                for r in body[:20]:
                    if max(a_, z_, lab_col0) >= len(r):
                        continue
                    va, vz = _num(r[a_]), _num(r[z_])
                    if not va or not vz:
                        continue
                    d_ = vz[0] - va[0]
                    unit_ = vz[1] or va[1] or ""
                    item = f"{r[lab_col0].strip()} {head[a_].strip()} {_fmt(va[0])[0]}{unit_} → {head[z_].strip()} {_fmt(vz[0])[0]}{unit_}: 차 {'+' if d_ > 0 else ''}{_fmt(round(d_, 2))[0]}{unit_ if unit_ != '%' else '%p'}"
                    if va[0]:
                        pct = d_ / abs(va[0]) * 100
                        item += f" · 증감률 {'+' if pct > 0 else ''}{round(pct, 1)}%"
                    trend.append(item)
                if trend:
                    parts.append("추이 " + " · ".join(trend))
            if parts:
                lines.append("[셈] " + " · ".join(parts))
                lines.append("[셈] " + _count_line(len(body), " ".join(head[j] for j in txt_cols if j < len(head))))
            lines += ["[셈] " + x for x in _distinct_counts(head, body, txt_cols)]
    for t in texts:
        if len(lines) >= limit:
            break
        got = [x for x in _list_sums(t if isinstance(t, str) else "") if x not in seen]
        seen.update(got)
        cnt = [x for x in got if " 항목 수: " in x or x.startswith("항목 수: ")]
        got = [x for x in got if x not in cnt]
        if got:
            lines.append("[셈] " + " · ".join(got[:12]))
        lines += ["[셈] " + x for x in cnt[:4]]
    return "\n".join(lines[:limit])
