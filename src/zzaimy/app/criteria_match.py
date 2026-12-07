"""대화에 맞는 기준 문서 고르기 — 작업 패널 「적용 기준」 의 「이 대화에 맞는 기준」.

예전에는 대화 글과 기준 문서 이름이 낱말 하나만 겹쳐도 추천했다. 대화가 길면 「학과」·「계열」·「운영」·「학생」 같은
흔한 낱말이 어디든 들어 있어, 캡스톤디자인 결과보고서 대화에 「학과(계열) 폐지 규정」·「특성화고 연계 지침」 이 걸렸다(12-07).

이제는 문서 이름의 주제 낱말로 판정한다.
- 기준 문서 이름 여럿에 두루 나오는 낱말(기관 이름·「규정」·「지침」·「운영」·날짜)은 주제가 아니다. 문서 이름 묶음 안의
  빈도(df)로 가른다. 낱말 목록을 박아 두지 않는다.
- 이름에 남은 주제 낱말 가운데 가장 드문 낱말(그 문서를 가르는 낱말)이 대화에 나와야 한다. 「학과(계열) 폐지 규정」 이면
  「폐지」 가 대화에 없을 때 「학과」·「계열」 이 겹쳐도 맞는 기준이 아니다.
  빈도가 두 배 안쪽인 낱말은 같은 급으로 본다.
- 드문 정도(idf)로 무게를 준 주제 낱말의 4할 이상이 대화에 나와야 한다.
맞는 것이 없으면 빈 목록이 맞다.
"""
from __future__ import annotations

import math
import re
from collections import Counter

_WORD = re.compile(r"[0-9A-Za-z가-힣]{2,}")
# 대화 낱말 끝의 조사 — 「캡스톤디자인의」 가 「캡스톤디자인」 과 맞게. 조사는 낱말 목록이 아니라 문법 꼴이다
_JOSA = ("에서", "으로", "에게", "까지", "부터", "은", "는", "이", "가", "을", "를", "의", "에", "로", "와", "과", "도", "만")
_COMMON_SHARE = 0.05          # 기준 문서 이름의 5% 넘게 나오는 낱말은 주제가 아니다
_COMMON_FLOOR = 3             # 문서가 적을 때도 세 번 넘게 나오면 흔한 낱말
_COVER = 0.4                  # 주제 낱말 무게의 4할 이상이 대화에 나와야
_RARE_SLACK = math.log(2)     # 가장 드문 낱말과 빈도가 두 배 안쪽이면 같은 급으로 본다(df 1·2 는 우연한 차이)


def words(text: str) -> set[str]:
    """낱말 모음 — 숫자가 든 토막(연도·날짜·조항 번호)은 주제가 아니라 뺀다."""
    return {w for w in _WORD.findall(text or "") if not any(ch.isdigit() for ch in w)}


def _said_forms(text: str) -> set[str]:
    """대화 낱말과 조사를 뗀 꼴."""
    out: set[str] = set()
    for w in words(text):
        out.add(w)
        for j in _JOSA:
            if w.endswith(j) and len(w) - len(j) >= 2:
                out.add(w[: -len(j)])
    return out


def match(said: str, docs: list[dict], *, focus: str = "", name_key: str = "filename") -> list[tuple[float, int, dict]]:
    """대화 글(said)에 맞는 기준 문서 — (점수, 문서 id, 문서) 를 점수 높은 순으로. 맞는 것이 없으면 [].
    focus(대화 제목·프로젝트 이름)의 낱말과 맞은 문서를 앞에 둔다 — 주제가 가장 또렷한 곳이다."""
    head = _said_forms(focus)
    spoken = _said_forms(said) | head
    if not spoken or not docs:
        return []
    titles = [(d, words(d.get(name_key) or "")) for d in docs]
    df = Counter(w for _, ws in titles for w in ws)
    n = len(docs)
    common = max(_COMMON_FLOOR, _COMMON_SHARE * n)
    out: list[tuple[float, int, dict]] = []
    for d, ws in titles:
        topic = {w: math.log((n + 1) / df[w]) for w in ws if df[w] <= common}
        if not topic:
            continue
        hit = {w for w in topic if w in spoken}
        if not hit:
            continue
        rarest = max(topic.values())
        if not any(topic[w] >= rarest - _RARE_SLACK - 1e-9 for w in hit):      # 이 문서를 가르는 낱말이 대화에 없다
            continue
        got, total = sum(topic[w] for w in hit), sum(topic.values())
        if got < _COVER * total:
            continue
        out.append(((1.0 if hit & head else 0.0) + got / total + got / 100.0, int(d["id"]), d))
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return out
