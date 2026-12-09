"""한글 파일 → 기안기 작업 양식 — hwp 는 기안기 서버(필터 서버 open→save)로 hwpx 로 바꾸고, 쓸 자리 누름틀을 박는다.

사업 공고가 준 양식(프로젝트·문서함의 hwp·hwpx 원본)을 그대로 기준 삼아 쓰기 위한 단계다(10-22 사용자 — 사업 양식이 있으면 그 양식대로).
일괄 수집(scripts/200)과 화면의 「기안기로 작업」 이 같은 함수를 쓴다. 다른 형식으로 내려받기(webhwp_export)도 같은 변환 길(convert)을 쓴다.
"""
from __future__ import annotations

import re
from urllib.parse import quote

import os


class TooBig(RuntimeError):
    """기안기 변환 서버가 받지 못하는 큰 파일(웹 한글 기안기 업로드 한도, 운영 실측 약 56MB)."""


def upload_max() -> int:
    """기안기 변환 서버가 받는 한 파일 크기 상한(바이트) — 설치마다 다를 수 있어 설정(ZZAIMY_WEBHWP_UPLOAD_MAX_MB)으로."""
    try:
        return int(float(os.environ.get("ZZAIMY_WEBHWP_UPLOAD_MAX_MB", "55")) * 1024 * 1024)
    except ValueError:
        return 55 * 1024 * 1024


def convert(data: bytes, src_format: str, out_format: str, out_name: str, http=None) -> bytes:
    """기안기 필터 서버로 형식 바꾸기 — open(파일→문서 데이터, src_format) → save(out_format) → 받기.

    src_format 은 HWP·HWPX, out_format 은 필터 서버가 받는 이름(HWPX·HWP·PDF·OOXML 등). 실패하면 RuntimeError."""
    import httpx
    from zzaimy.app import webhwp
    own = http is None
    http = http or httpx.Client(timeout=httpx.Timeout(240, connect=20))
    src_ext = ".hwp" if src_format.upper() == "HWP" else ".hwpx"
    if len(data) > upload_max():
        raise TooBig(f"파일이 {len(data) // (1024 * 1024)}MB 로 한글 변환 한도(약 {upload_max() // (1024 * 1024)}MB)를 넘습니다")
    try:
        base = webhwp.base_url()
        try:
            r = http.post(f"{base}/webhwpctrl/open", files={"openFile": ("x" + src_ext, data)},
                          data={"format": src_format.upper(), "args": ""}, timeout=240)
            if r.status_code in (413, 500) and len(data) > 20 * 1024 * 1024:
                # 기안기가 큰 파일을 받지 않으면 500(MaxUploadSizeExceeded)을 낸다 — 연결 문제가 아니라 크기 문제다
                raise TooBig(f"파일이 {len(data) // (1024 * 1024)}MB 로 한글 변환 서버가 받지 않았습니다")
            r.raise_for_status()
            j = r.json()
        except httpx.HTTPError as e:
            raise RuntimeError(f"한글 변환 서버가 응답하지 않습니다({type(e).__name__}) — 잠시 뒤 다시 하거나 관리자에게 알립니다") from e
        if not j.get("json"):
            raise RuntimeError("기안기가 이 한글 파일을 열지 못했습니다(옛 판·암호 문서일 수 있습니다)")
        # 그림은 저장 때 함께 보낸다 — 기안기 화면은 문서 데이터의 bi(그림 목록)마다 그림을 「images」 로 붙여 save 한다.
        # 문서 데이터만 보내면 hwp 반입·한글/PDF 내보내기에서 그림이 모두 빠졌다(12-09 캡스톤 표지 휘장)
        files = [("hwpj", ("hwpj.data", j["json"].encode("utf-8")))] + _images(http, base, j)
        try:
            s = http.post(f"{base}/webhwpctrl/save", headers={"AJAX": "true"},
                          files=files,
                          data={"id": j["id"], "filename": out_name, "format": out_format, "args": ""}, timeout=240)
            s.raise_for_status()
            sj = s.json()
        except httpx.HTTPError as e:
            raise RuntimeError(f"한글 변환 서버가 응답하지 않습니다({type(e).__name__}) — 잠시 뒤 다시 하거나 관리자에게 알립니다") from e
        if not sj.get("result"):
            raise RuntimeError(f"기안기가 {out_format} 로 저장하지 못했습니다")
        try:
            g = http.get(f"{base}/filterserver/get/{j['id']}/{sj['fileName']}", timeout=120)
            g.raise_for_status()
        except httpx.HTTPError as e:
            raise RuntimeError(f"변환한 파일을 받지 못했습니다({type(e).__name__})") from e
        return g.content
    finally:
        if own:
            http.close()


_MAX_IMAGES = 200
_SR_OK = re.compile(r"[A-Za-z0-9_-]{1,64}\.[A-Za-z0-9]{1,8}")
_ID_OK = re.compile(r"[A-Za-z0-9-]{1,64}")
_MAX_IMAGE_BYTES = 64 * 1024 * 1024


def _images(http, base: str, j: dict) -> list:
    """열기 결과(j)의 그림 목록(bi)마다 기안기에서 그림을 받아 save 의 「images」 항목으로. 못 받은 그림은 건너뛴다."""
    import json as _json
    try:
        doc = _json.loads(j.get("json") or "{}")
    except ValueError:
        return []
    doc_id = str(j.get("id") or "")
    if not _ID_OK.fullmatch(doc_id):
        return []
    out, total = [], 0
    for b in (doc.get("bi") or [])[:_MAX_IMAGES]:
        sr = str((b or {}).get("sr") or "")
        if not _SR_OK.fullmatch(sr):                      # 기안기가 짓는 꼴(영숫자 이름.확장자)만 — 경로·쿼리 글자 거절
            continue
        try:
            g = http.get(f"{base}/webhwpctrl/jsonimage/{quote(doc_id, safe='')}/{quote(sr, safe='')}", timeout=60)
        except Exception:
            continue
        if g.status_code != 200 or not g.content:
            continue
        total += len(g.content)
        if total > _MAX_IMAGE_BYTES:
            break
        out.append(("images", (sr, g.content, "application/octet-stream")))
    return out


def to_hwpx(data: bytes, ext: str, http=None) -> bytes:
    """hwpx 는 그대로, hwp 는 기안기 서버로 — open(파일→문서 데이터) → save(HWPX) → 받기."""
    ext = (ext or "").lower()
    if ext == ".hwpx" or data[:2] == b"PK":
        return data
    out = convert(data, "HWP", "HWPX", "x.hwpx", http)
    if out[:2] != b"PK":
        raise RuntimeError("변환 결과가 hwpx 가 아닙니다")
    # 변환이 잃은 쪽 첫머리(빈 줄로 민 쪽·표지 표 뒤 쪽)를 원본 hwp 의 줄 배치에서 되살린다(webhwp_breaks, 12-09 캡스톤)
    try:
        from zzaimy.app import webhwp_breaks
        out, _n = webhwp_breaks.restore_breaks(data, out)
    except Exception:
        pass
    # 변환이 그림 칸의 연결을 비운 그림(캡스톤 표지 학교 휘장)은 원본 hwp 의 그림을 크기로 짝지어 붙인다(webhwp_bins, 12-09)
    try:
        from zzaimy.app import webhwp_bins
        out, _k = webhwp_bins.relink(data, out)
    except Exception:
        pass
    return out


def work_form(data: bytes, ext: str, http=None, blank: bool = False, report: dict | None = None,
              clean: bool = False, facts: dict | None = None) -> tuple[bytes, list[dict]]:
    """한글 파일 → (필드를 박은 hwpx, 필드 목록).
    blank: 값이 채워진 완성본(지난 문서)이면 표 칸의 값을 비운 사본으로(form_blank — 옛 값이 새 문서에 남지 않게).
    clean: 사업이 준 작성 서식을 제출본 꼴로 — 견본 값(「예) …」)을 비우고, 서식 설명 쪽·작성방법 상자·서식 번호 머리·안내 줄을 뺀다
    (webhwp_fields.clear_samples·submission_clean, 11-10). 뺀 안내는 report["guides"]({다음 쓸 자리: 글}), 뺀 덩어리는 report["removed"].
    report 를 주면 비운 칸 수를 report["blanked"] 에 적는다. facts(institution.facts)를 주면 견본 기관 이름·서명 자리를 그 값으로."""
    from zzaimy.app import webhwp_fields
    hx = to_hwpx(data, ext, http)
    hx, split = webhwp_fields.split_lead_tables(hx)      # 워드에서 바꾼 양식 — 제목 문단에 붙은 앞 표를 떼어 제목이 절로 잡히게
    if report is not None and split:
        report["split_tables"] = split
    if blank:
        from zzaimy.app import form_blank
        if form_blank.looks_filled(hx):
            if report is not None:                          # 비우기 전 수 칸 — 끝 다시 읽기가 「지난 문서에서는 두 표 합이 같았다」 를 보인다(doc_review.start_totals)
                try:
                    from zzaimy.app.webhwp_edit_ops import number_cells
                    report["past_cells"] = number_cells(hx)
                    from zzaimy.app.doc_review import past_lines
                    report["past_lines"] = past_lines(hx)       # 표 밖 수 든 줄 — 올해 문서에서 빠졌는지(doc_review.missing_past_lines)
                except Exception:
                    pass
            hx, n = form_blank.blank_values(hx)
            if report is not None:
                report["blanked"] = n
    if not clean:
        return webhwp_fields.fieldize(hx)
    hx, samples = webhwp_fields.clear_samples(hx, facts)
    hx, fields = webhwp_fields.fieldize(hx)
    if any(f.get("kind") == "기존" for f in fields):
        return hx, fields                                   # 이미 필드를 박은 작업본 — 다시 정리하지 않는다
    hx, guides, removed = webhwp_fields.submission_clean(hx)
    if report is not None:
        report.update(samples=samples, guides=guides, removed=removed)
    return hx, fields
