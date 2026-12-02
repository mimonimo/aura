"""한글 원본은 PDF/OCR 경로에 진입하지 않는다. 실제 파서 품질 검사는 별도다."""

import pytest

from zzaimy.app import pipeline


@pytest.mark.parametrize("suffix,method", [
    (".hwp", "_parse_hwp_structured"),
    (".HWP", "_parse_hwp_structured"),
    (".hwpx", "_parse_hwpx_structured"),
    (".HWPX", "_parse_hwpx_structured"),
])
def test_hangul_uses_native_parser_before_ocr(monkeypatch, tmp_path, suffix, method):
    processor = pipeline.DocumentProcessor()
    path = tmp_path / f"원본{suffix}"
    # 형식 검증이 아닌 라우팅 검사이며 실제 문서나 외부 엔진을 사용하지 않는다.
    monkeypatch.setattr(pipeline, "_format_mismatch", lambda _: None)
    calls = []

    def native(source):
        calls.append(source)
        return "사업 목표 1,200명"

    def unexpected(*args, **kwargs):
        pytest.fail("한글 원본이 PDF/OCR 경로에 진입함")

    monkeypatch.setattr(processor, method, native)
    monkeypatch.setattr(processor, "_parse_mineru", unexpected)
    monkeypatch.setattr(processor, "_read_text_layer", unexpected)
    monkeypatch.setattr(pipeline, "_vision_available", unexpected)
    assert processor._parse_inner(path) == "사업 목표 1,200명"
    assert calls == [path]
    assert processor._ocr_used is False


def test_short_word_memo_is_not_reread_as_scan(tmp_path, monkeypatch):
    # 300자 남짓 워드 메모가 「글이 짧다」고 MinerU OCR 로 다시 읽혀 제목만 남았다(12-02 실사용 시나리오 D) — 워드는 스캔본이 아니다
    import docx
    from zzaimy.app import pipeline
    p = tmp_path / "캠프메모.docx"
    d = docx.Document()
    d.add_heading("AI 기초 캠프 운영 메모", 1)
    for t in ["행사명: 2026 AI 기초 캠프", "대상: 재학생 40명 신청, 36명 수료", "예산: 집행 4,200,000원"]:
        d.add_paragraph(t, style="List Bullet")
    d.save(p)
    processor = pipeline.DocumentProcessor()
    monkeypatch.setattr(processor, "_parse_mineru", lambda *a, **k: pytest.fail("짧은 워드 메모를 OCR 로 다시 읽음"))
    text = processor._parse_inner(p)
    assert "36명 수료" in text and "4,200,000원" in text
