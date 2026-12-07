"""채팅 화면 스크립트의 단위 시험(node) — 대화 칸 고정(chat-scroll.js)과 JS 문법을 pytest 에서 함께 돌린다."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_chat_scroll_unit():
    r = subprocess.run([NODE, "--test", str(ROOT / "tests/chat_scroll.test.cjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.skipif(NODE is None, reason="node 없음")
@pytest.mark.parametrize("name", ["chat-scroll.js", "chat-workspace.js", "chat-documents.js"])
def test_chat_scripts_parse(name):
    r = subprocess.run([NODE, "--check", str(ROOT / "src/zzaimy/app/static" / name)], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr


@pytest.mark.skipif(NODE is None, reason="node 없음")
def test_streaming_answer_uses_same_blocks_as_final():
    """쓰는 중인 답도 최종 답처럼 문단·목록 태그로 — 줄바꿈 글자에 기대면 답 칸에서 목록이 한 문단에 붙었다(11-30)."""
    js = ("const s=require('fs').readFileSync(process.argv[1],'utf8');"
          "eval(s.slice(s.indexOf('  function lightMarkdown'),s.indexOf('  // 코드 블록 복사 단추')));"
          "process.stdout.write(lightMarkdown('기준이 다릅니다.\\n\\n- **HiVE**: 3만 원\\n- **RISE(앵커'))")
    r = subprocess.run([NODE, "-e", js, str(ROOT / "src/zzaimy/app/static/chat-workspace.js")], capture_output=True, text=True, timeout=30)
    out = r.stdout
    assert out.count("<li") == 2 and "<ul" in out and "<p " in out
    assert "<b>HiVE</b>" in out and "**" not in out


def test_hwp_and_office_attachments_open_own_preview_not_google():
    # 구글 미리보기는 제3자 쿠키를 막은 브라우저에서 「쿠키 허용」 화면만 떴다(12-02 zzdev) — 한글·오피스 원본은 /doc/{id}/original
    from pathlib import Path
    js = Path("src/zzaimy/app/static/chat-documents.js").read_text(encoding="utf-8")
    i = js.index("hwpx?|docx?|xlsx?|pptx?")
    # 문서 목록·말풍선 첨부가 같이 쓰는 openPlatformDoc 안에서 — ownView 가 /doc/{id}/original 을 연다(12-07)
    body = js[js.index("async function openPlatformDoc"):i + 200]
    assert "const own='/doc/'+encodeURIComponent(d.id)+'/original'" in body and "ownView=()=>showViewer({title:d.name,embed_url:own" in body
    assert "{ownView();return;}" in js[i:i + 60] and i < js.index("api('/api/doc/'+d.id+'/google')")


def test_chat_attach_accepts_many_files_and_formats_and_keeps_mode():
    # 여러 파일 첨부·끌어다 놓기(첫 파일 하나만 붙던 것), 반입이 읽는 형식 전부, 파일을 붙여도 「일반」 을 RAG 로 바꾸지 않음(12-03)
    from pathlib import Path
    from zzaimy.app.main import ALLOWED_EXTENSIONS
    from zzaimy.app.pipeline import LEGACY, READABLE, _IMAGE_SUFFIX
    html = Path("src/zzaimy/app/templates/chat_workspace.html").read_text(encoding="utf-8")
    tag = html[html.index('id="chatFile"') - 80:html.index('id="chatFile"') + 400]
    assert " multiple " in tag and ".pptx" in tag and ".csv" in tag
    assert (READABLE | set(LEGACY) | _IMAGE_SUFFIX) <= ALLOWED_EXTENSIONS
    assert "e.dataTransfer.files[0]" not in html and "addFiles(e.dataTransfer.files)" in html
    assert 'setMode("rag", false); });' not in html
