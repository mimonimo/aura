"""이 대화에 올린 첨부 자료의 고유 낱말 — 작업본에 빠졌는지 다시 읽기·쓰기 결과에 알린다(판단은 27B, 12-03)."""
from __future__ import annotations

import re


def attachment_terms(text: str) -> list[str]:
    """첨부 자료의 고유 낱말 — 「」·『』·따옴표로 묶인 이름, 영문 낱말(QR·ZOOM), 「항목: 값」 줄의 값 첫 낱말(「주제: 빌림판 …」 → 빌림판).
    본문에 빠졌는지 다시 읽기 후보로만 쓴다(12-03 시나리오 A: 메모의 서비스 이름 「빌림판」·QR·오리엔테이션을 빼고 씀)."""
    out: list[str] = []
    for m in re.finditer(r"[「『\"'‘“]([^」』\"'’”\n]{2,20})[」』\"'’”]", text):
        out.append(m.group(1).strip())
    out += re.findall(r"(?<![A-Za-z])([A-Z][A-Za-z]{1,12})(?![A-Za-z])", text)
    for ln in text.splitlines():
        m = re.match(r"\s*[-•·*]?\s*[가-힣A-Za-z ]{1,8}\s*[:：]\s*([가-힣A-Za-z][가-힣A-Za-z0-9]{1,15})", ln)
        if m:
            # 값 첫 낱말에 붙은 조사는 뗀다 — 12-05 58차 A: 「느낀 점: AI로 코드를…」 의 「AI로」 를 본문(「AI를 이용하면」)에 없다고 짚었다
            w = re.sub(r"(?<=[A-Za-z0-9가-힣])(?:으로|에서|로|를|을|이|가|은|는|와|과|의|에|도)$", "", m.group(1)) if len(m.group(1)) > 2 else m.group(1)
            out.append(w)
    stop = {"없음", "있음", "확인", "기타", "합계", "내용", "비고"}
    return [x for x in dict.fromkeys(out) if x not in stop and len(x) >= 2]


def attachment_terms_missing(db, sid, raw: bytes) -> list[str]:
    """이 대화에 올린 첨부(양식 빼고) 글의 고유 낱말 가운데 작업본에 없는 것."""
    import io as _io
    import zipfile as _zf
    from zzaimy.app import grant_search as _gs
    z = _zf.ZipFile(_io.BytesIO(raw))
    body = re.sub(r"\s+", "", re.sub(r"<[^>]+>", "", "".join(z.read(n).decode("utf-8", "ignore") for n in z.namelist() if re.match(r"Contents/section\d+\.xml$", n))))
    miss: list[str] = []
    from zzaimy.app.read_failure import resolve_linked as _rl
    for f in db.list_files(kind="attachment", session_id=int(sid), limit=20):
        d = db.get_document(int(f["doc_id"])) if f.get("doc_id") else None
        d = _rl(db, [d])[0] if d else None                 # 같은 내용을 다시 올린 첨부는 먼저 읽은 문서로(새 줄은 「같은 내용」 표시로 남는다)
        if not d or d.get("status") != "reviewed" or d.get("kind") == "form" or re.search(r"\.(png|jpe?g|gif|bmp|hwpx?)$", str(f.get("name") or ""), re.I):
            continue
        txt = "\n".join(_gs._text(c) for c in db.list_doc_chunks(int(d["id"])) if c.get("kind") in _gs.TEXT_KINDS)
        miss += [t for t in attachment_terms(txt) if re.sub(r"\s+", "", t) not in body]
    return list(dict.fromkeys(miss))


def attachment_lines(db, sid, terms: list[str]) -> list[str]:
    """이 대화 첨부(다시 올린 것은 먼저 읽은 문서)에서 낱말이 든 줄 — 「자료에 없다」 고 잘못 여기지 않게 근거 줄을 보인다."""
    from zzaimy.app import grant_search as _gs
    from zzaimy.app.read_failure import resolve_linked as _rl
    out: list[str] = []
    for f in db.list_files(kind="attachment", session_id=int(sid), limit=20):
        d = db.get_document(int(f["doc_id"])) if f.get("doc_id") else None
        d = _rl(db, [d])[0] if d else None
        if not d or d.get("status") != "reviewed":
            continue
        for c in db.list_doc_chunks(int(d["id"])):
            if c.get("kind") not in _gs.TEXT_KINDS:
                continue
            for ln in _gs._text(c).splitlines():
                if any(t in ln for t in terms) and ln.strip() not in out:
                    out.append(ln.strip()[:160])
    return out
