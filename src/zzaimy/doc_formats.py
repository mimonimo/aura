"""문서 형식 한 곳 — 원본 처리 대상 형식(DOC_EXT)·사진·압축 형식, 확장자로 형식을 알 수 없는 파일의 실제 형식 판별.

원본 관리 화면·반입 점검(scripts/175)·DGX 목록(165)·DGX 처리(167)·VM 동기화(170)가 모두 여기서 가져간다.
앱 의존이 없어 DGX 의 가벼운 가상환경에서도 불러온다(olefile 이 없으면 옛 오피스·한글 이진 판별만 빠진다).
"""
from __future__ import annotations

from pathlib import Path

# 처리 대상 문서 형식 — 반입 처리기(app/pipeline)가 본문 글자를 읽을 수 있는 형식
#   한글·PDF·오피스: hwp hwpx pdf docx xlsx pptx / 옛 오피스(LibreOffice 로 새 형식으로): xls doc ppt
#   매크로·서식 파일: xlsm(openpyxl) pptm(python-pptx) xlt(옛 엑셀 서식, LibreOffice)
#   열린 문서·서식 있는 글: ods rtf(LibreOffice) / 글: csv txt / 웹 문서: html htm mht(태그 뺀 본문) / 메일: eml(제목·본문)
DOC_EXT = ("hwp", "hwpx", "pdf", "docx", "xlsx", "pptx", "xls", "doc", "ppt",
           "xlsm", "pptm", "xlt", "ods", "rtf", "csv", "txt", "html", "htm", "mht", "eml")
IMAGE_EXT = ("jpg", "jpeg", "png", "bmp", "gif", "tif", "tiff", "heic", "webp")
ARCHIVE_EXT = ("zip", "7z", "rar", "egg", "alz")

# 브라우저가 내려받다 만 파일·웹 페이지 저장 부속은 이름 끝이 「다운로드」다(예: 「보고서.pdf다운로드」, 「x.js.다운로드」)
DOWNLOAD_TAIL = "다운로드"

# 학교 원본 문서가 아닌 부산물 폴더 — 「<문서 이름><접미>/」 아래 파일. 원본 장부에는 남기되 처리(DGX 167)·처리 대상 집계(175)·
# 원본 관리 목록에서 뺀다(app/archive_state 가 같은 값을 쓴다)
# 1. 우리 변환기가 문서 옆에 만든 출력 — 접미는 변환기 코드의 출력 이름과 같다:
#    _imgs(app/pipeline·ingest/parsers/hwpx 추출 그림), _hwp5_out(parsers/hwp5), _mineru_out(parsers/mineru), _kordoc(parsers/kordoc)
CONVERTER_DIR_SUFFIXES = ("_imgs", "_hwp5_out", "_mineru_out", "_kordoc")
# 2. 웹 페이지를 「다른 이름으로 저장」할 때 페이지 옆에 생기는 자료 폴더 — 브라우저는 「<이름>_files/」, 오피스(엑셀·워드를
#    웹 페이지로 저장)는 「<이름>.files/」. 안의 htm(sheet001.htm·tabstrip.htm, 프레임 outer·channel·inner 등)은 본문 페이지의
#    부속이라 따로 문서가 아니다 — 본문은 폴더 옆 <이름>.htm(l) 이 갖는다
WEB_SAVE_DIR_SUFFIXES = ("_files", ".files")
BYPRODUCT_DIR_SUFFIXES = CONVERTER_DIR_SUFFIXES + WEB_SAVE_DIR_SUFFIXES


def empty_reason(name: str) -> str:
    """처리는 됐지만 글(조각)이 없는 문서의 사유 — 처리기(app/pipeline)가 글 없는 문서를 오류로 낼 때와 같은 글.
    DGX 처리(167)·반입(168)이 오류 글 없이 빈 채로 끝난 문서에도 같은 사유를 남겨, 실패 장부·학교 원본에 사유가 비지 않게 한다."""
    ext = file_ext(name).upper() or "확장자 없음"
    return f"문서 판독 실패 (글이 없는 문서 — {ext})"


def is_byproduct(rel: str) -> bool:
    """원본 경로가 부산물 폴더(변환기 출력·웹 페이지 저장 자료) 아래에 있는가. 파일 이름 자체는 보지 않는다."""
    return any(p.endswith(BYPRODUCT_DIR_SUFFIXES) for p in (rel or "").split("/")[:-1])


# 파일 머리로 판별한 실제 형식 가운데 문서인 것 → 원본 장부의 형식. 글 파일(.txt 판별)은 넣지 않는다 — 확장자 없는
# 글 파일은 웹 페이지 부속(스크립트·스타일)과 구별할 수 없다
SNIFF_DOC = {".pdf": "pdf", ".hwp": "hwp", ".hwp3": "hwp", ".hml": "hwp", ".hwpx": "hwpx", ".docx": "docx",
             ".xlsx": "xlsx", ".pptx": "pptx", ".xls": "xls", ".doc": "doc", ".ppt": "ppt"}

_OLE = b"\xd0\xcf\x11\xe0"


def file_ext(name: str) -> str:
    """파일 이름의 확장자(소문자, 점 없이). 없으면 빈 값."""
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def needs_sniff(name: str, ext: str | None = None) -> bool:
    """확장자로 형식을 알 수 없는 파일 — 확장자 없음·이름 끝 「다운로드」. 파일 머리로 실제 형식을 봐야 한다."""
    e = file_ext(name) if ext is None else (ext or "").lower().lstrip(".")
    return not e or name.endswith(DOWNLOAD_TAIL)


def sniff_suffix(file_path: Path) -> str | None:
    """파일 머리로 실제 형식(확장자)을 판별한다 — 모르면 None. 확장자와 내용이 다른 원본을
    「형식이 아닙니다」로 버리지 않고 실제 형식으로 읽기 위해."""
    try:
        with Path(file_path).open("rb") as fh:
            head = fh.read(2048)
    except OSError:
        return None
    if not head.strip(b"\x00 \r\n\t"):
        return ".empty"
    if b"%PDF-" in head[:1024]:
        return ".pdf"
    if head.startswith(b"HWP Document File"):
        return ".hwp3"                                   # 한글 3.0(옛 이진 형식)
    body = head.lstrip(b"\xef\xbb\xbf \r\n\t")
    if body.startswith(b"<?xml") and b"<HWPML" in head:
        return ".hml"
    if head.startswith(b"PK"):
        import zipfile
        try:
            with zipfile.ZipFile(file_path) as zf:
                names = zf.namelist()
                mime = zf.read("mimetype").decode("ascii", "ignore") if "mimetype" in names else ""
        except (zipfile.BadZipFile, OSError, KeyError):
            return None
        if "hwp" in mime or any(n.startswith("Contents/") for n in names):
            return ".hwpx"
        for prefix, ext in (("word/", ".docx"), ("xl/", ".xlsx"), ("ppt/", ".pptx")):
            if any(n.startswith(prefix) for n in names):
                return ext
        return None
    if head.startswith(_OLE):
        try:
            import olefile
            with olefile.OleFileIO(str(file_path)) as ole:
                streams = {"/".join(e) for e in ole.listdir()}
        except Exception:
            return None
        if streams & {"EncryptionInfo", "EncryptedPackage"}:
            return ".encrypted"
        if "FileHeader" in streams:
            return ".hwp"
        if streams & {"Workbook", "Book"}:
            return ".xls"
        if "WordDocument" in streams:
            return ".doc"
        if "PowerPoint Document" in streams:
            return ".ppt"
        return None
    if b"\x00" not in head and not body.lower().startswith((b"<!doctype", b"<html", b"<?xml")):
        try:
            head.decode("utf-8")
            return ".txt"                                # 글 파일에 한글·오피스 확장자를 붙인 것
        except UnicodeDecodeError:
            pass
    return None


def sniff_doc_ext(file_path: Path) -> str:
    """확장자로 알 수 없는 파일의 실제 문서 형식(원본 장부의 형식 값) — 문서가 아니면 빈 값."""
    return SNIFF_DOC.get(sniff_suffix(file_path) or "", "")


# 그림 파일 머리 — PNG·JPEG·GIF·TIFF(두 바이트 순서)·BMP·WEBP(RIFF....WEBP)
_IMAGE_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"II*\x00", b"MM\x00*", b"BM")


def is_image_source(*names: str, mime: str | None = None, path: Path | str | None = None) -> bool:
    """원본이 그림(사진·도식·스크린샷)인가 — 이름들의 확장자(IMAGE_EXT), MIME(image/…), 파일 머리 가운데 하나라도 그림이면 참.
    문서함 이름은 본문 제목으로 바뀌어 확장자가 없을 수 있어 원래 이름·저장 경로를 함께 넘긴다. 특정 파일 이름은 보지 않는다."""
    import mimetypes

    if (mime or "").lower().startswith("image/"):
        return True
    for n in names:
        n = str(n or "").strip()
        if not n:
            continue
        if file_ext(n.rsplit("/", 1)[-1]) in IMAGE_EXT:
            return True
        guess = mimetypes.guess_type(n)[0] or ""
        if guess.startswith("image/"):
            return True
    if path:
        try:
            with Path(path).open("rb") as fh:
                head = fh.read(16)
        except (OSError, ValueError):
            return False
        if head.startswith(_IMAGE_MAGIC) or (head[:4] == b"RIFF" and head[8:12] == b"WEBP"):
            return True
    return False


# 그림처럼 읽는 서류 갈래(app/doc_routing.KINDS 의 값) — 도면은 서식 문서가 아니라 그림이다
FIGURE_KINDS = frozenset({"drawing"})


def is_image_doc(doc: dict | None, file_path: Path | str | None = None, sniff: bool = True) -> bool:
    """문서함 문서(documents 행) 원본이 그림인가 — 서류 갈래, 올린 이름(identity.original_filename)·저장 경로·화면 이름의 확장자,
    MIME, sniff 면 파일 머리까지. 문서함 이름은 본문 제목으로 바뀌어 확장자가 없을 수 있어 여러 이름을 함께 본다."""
    import json

    doc = doc or {}
    if (doc.get("kind") or "") in FIGURE_KINDS:
        return True
    ident = doc.get("identity")
    try:
        ident = json.loads(ident) if isinstance(ident, str) else (ident or {})
        original = str((ident or {}).get("original_filename") or "")
    except (ValueError, TypeError, AttributeError):
        original = ""
    stored = str(doc.get("stored_path") or "")
    local = file_path or (stored if sniff and stored and not stored.startswith("dgx://") else None)
    return is_image_source(str(file_path or ""), stored, original, str(doc.get("filename") or ""),
                           mime=doc.get("mime") or doc.get("content_type"), path=local)
