"""플랫폼 저장 계층 — SQLite.

문서 접수 이력, 처리 상태, 모델 검토 의견, 담당자 의견을 담는다.
인풋 문서의 본문은 개인정보 처리 설정(ADR-0044)을 거친 것을 저장한다. 기준(regulation)
문서는 판단 근거이고 개인 문서가 아니므로 원문 그대로 저장한다.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from .database_backend import connect, table_names, column_names, lock_session, install_functions

_SCHEMA = """
CREATE TABLE IF NOT EXISTS chunk_questions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  chunk_id INTEGER NOT NULL,
  question TEXT NOT NULL,
  model TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chunk_questions_chunk ON chunk_questions(chunk_id);
CREATE TABLE IF NOT EXISTS documents (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  filename     TEXT NOT NULL,
  stored_path  TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'received',
  -- received → processing → reviewed | failed
  series       TEXT,
  masked_text  TEXT,
  ai_review    TEXT,
  error        TEXT,
  created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id     INTEGER NOT NULL REFERENCES documents(id),
  opinion    TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_sessions (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  title      TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat_messages (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER,
  role       TEXT NOT NULL,      -- user | assistant
  content    TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS library_folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    dept TEXT NOT NULL DEFAULT '공통',
    created_at TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS doc_folders (
    doc_id INTEGER PRIMARY KEY,
    folder_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS archive_cleanup (
    rel TEXT PRIMARY KEY,
    category TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL DEFAULT '',
    by_user TEXT NOT NULL DEFAULT ''
);
-- 정리 「남기기」 — 처리하지 않는 원본이지만 담당자가 그대로 두기로 한 것. 정리 목록에서만 빠지고 보관소에는 그대로 보인다
CREATE TABLE IF NOT EXISTS archive_keep (
    rel TEXT PRIMARY KEY,
    category TEXT NOT NULL DEFAULT '',
    at TEXT NOT NULL DEFAULT '',
    by_user TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS projects (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  sector     TEXT NOT NULL,
  name       TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_notes (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  content    TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS project_criteria (
  project_id      INTEGER NOT NULL REFERENCES projects(id),
  criteria_doc_id INTEGER NOT NULL REFERENCES documents(id),
  PRIMARY KEY (project_id, criteria_doc_id)
);
-- 인풋 문서의 파싱 결과 구조화 저장 (마스킹본 기준) — 문서 간 연관성 분석과
-- 초안 작성 시 재료 인출의 원천. kind: text | table
CREATE TABLE IF NOT EXISTS doc_chunks (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id   INTEGER NOT NULL REFERENCES documents(id),
  seq      INTEGER NOT NULL,
  kind     TEXT NOT NULL DEFAULT 'text',
  page_no  INTEGER,
  content  TEXT NOT NULL
);
-- 문서에서 추출된 그림 — 파일은 assets 디렉터리에, 여기엔 경로만.
-- 원본과 같은 장비 안에만 머문다 (마스킹 대상 아님, 열람은 인증 뒤에서만)
CREATE TABLE IF NOT EXISTS files (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  kind       TEXT NOT NULL,                 -- intake · attachment · generated · report
  path       TEXT NOT NULL UNIQUE,
  name       TEXT NOT NULL DEFAULT '',
  doc_id     INTEGER,
  session_id INTEGER,
  size       INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS doc_assets (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id   INTEGER NOT NULL REFERENCES documents(id),
  kind     TEXT NOT NULL DEFAULT 'image',
  page_no  INTEGER,
  path     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS regulation_chunks (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id     INTEGER NOT NULL REFERENCES documents(id),
  reg_title  TEXT NOT NULL,
  heading    TEXT NOT NULL,
  content    TEXT NOT NULL
);
-- 개체 계층 (지식 그래프 2단계, ADR-0010) — 문서에서 추출된 사업·기관·연도
-- 개체와 문서-개체 언급 관계. 결정론 추출기가 채우고 재실행 시 교체된다
CREATE TABLE IF NOT EXISTS entities (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  name       TEXT NOT NULL,
  kind       TEXT NOT NULL,        -- program | org | year
  created_at TEXT NOT NULL,
  UNIQUE (name, kind)
);
CREATE TABLE IF NOT EXISTS doc_entities (
  doc_id     INTEGER NOT NULL REFERENCES documents(id),
  entity_id  INTEGER NOT NULL REFERENCES entities(id),
  n_mentions INTEGER NOT NULL DEFAULT 1,
  PRIMARY KEY (doc_id, entity_id)
);
-- 학습 데이터셋 대장 (데이터 공방) — 언제 어떤 소스로 몇 쌍을 만들었고
-- 정제(수치 검증)에서 몇 쌍이 탈락했는지. 논문 방법론의 원재료
CREATE TABLE IF NOT EXISTS datasets (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  name              TEXT NOT NULL,
  sources           TEXT NOT NULL,   -- review,draft,chat
  path              TEXT NOT NULL,   -- data/interim/sft/*.jsonl
  n_pairs           INTEGER NOT NULL,
  n_dropped_numbers INTEGER NOT NULL DEFAULT 0,
  n_dropped_short   INTEGER NOT NULL DEFAULT 0,
  created_at        TEXT NOT NULL
);
-- 추출 품질 신고 (품질 체계 5계층, docs/quality-system.md) — 담당자가 화면에서
-- 발견한 추출 문제를 남기고, /dev 백로그로 집계한다
CREATE TABLE IF NOT EXISTS quality_reports (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id      INTEGER NOT NULL REFERENCES documents(id),
  kind        TEXT NOT NULL,        -- table | typo | layout | other
  note        TEXT NOT NULL DEFAULT '',
  reporter    TEXT NOT NULL,
  status      TEXT NOT NULL DEFAULT 'open',  -- open | done
  fix_note    TEXT,                 -- 어느 계층에서 어떻게 막았는지
  resolved_by TEXT,
  resolved_at TEXT,
  created_at  TEXT NOT NULL
);
-- 외부 참조 감사 기록 (ADR-0008) — 외부로 나가는 모든 질의는 이 테이블을
-- 거친다. original은 감사용으로만 보관하고 절대 외부로 나가지 않는다.
CREATE TABLE IF NOT EXISTS egress_requests (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at  TEXT NOT NULL,
  requester   TEXT NOT NULL,
  source      TEXT NOT NULL DEFAULT 'manual',  -- manual | chat | draft
  original    TEXT NOT NULL,
  scrubbed    TEXT NOT NULL,
  removed     TEXT NOT NULL DEFAULT '[]',      -- 제거·치환 내역 (JSON 배열)
  verdict     TEXT NOT NULL,                   -- safe | review | blocked
  status      TEXT NOT NULL,
  -- blocked(차단) | queued(승인 대기) | denied(거부) | held(전송 대기)
  -- | approved(승인·전송 대기) | answered(응답 수신) | failed(전송 실패)
  decided_by  TEXT,
  decided_at  TEXT,
  response    TEXT,
  sent_at     TEXT,
  error       TEXT
);
CREATE TABLE IF NOT EXISTS draft_history (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id     INTEGER NOT NULL,   -- 어느 문서의 초안인지
  draft      TEXT NOT NULL,      -- 재작성으로 대체되기 전의 초안(=DPO rejected 후보)
  created_at TEXT NOT NULL
);
-- 개인정보 마스킹 기록 (절대 규칙 3 감사) — 마스킹이 돌 때마다 문서별·유형별
-- 건수를 남긴다. 원문 값은 절대 담지 않는다. context는 마스킹이 끝난 본문에서
-- 뜬 짧은 문맥(치환 토큰 주변). entity_type 'NONE'·n 0은 '돌았지만 0건'.
CREATE TABLE IF NOT EXISTS answer_feedback (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  message_id  INTEGER NOT NULL,
  session_id  INTEGER NOT NULL,
  owner       TEXT NOT NULL,
  verdict     TEXT NOT NULL,
  reasons     TEXT NOT NULL DEFAULT '[]',
  note        TEXT NOT NULL DEFAULT '',
  created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS answer_runs (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  message_id  INTEGER NOT NULL,
  session_id  INTEGER NOT NULL,
  owner       TEXT NOT NULL DEFAULT '',
  kind        TEXT NOT NULL DEFAULT '',
  model       TEXT NOT NULL DEFAULT '{}',
  timing      TEXT NOT NULL DEFAULT '{}',
  sources     TEXT NOT NULL DEFAULT '[]',
  steps       TEXT NOT NULL DEFAULT '[]',
  flagged     INTEGER NOT NULL DEFAULT 0,
  created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mask_events (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  doc_id      INTEGER NOT NULL REFERENCES documents(id),
  entity_type TEXT NOT NULL,
  n           INTEGER NOT NULL DEFAULT 0,
  context     TEXT,
  created_at  TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")




def _no_nul(v):
    """PostgreSQL 글자 칸은 NUL(0x00)을 받지 않는다 — 판독 결과에 섞인 NUL 하나로 반입 전체가 멈추지 않게 뗀다."""
    return v.replace("\x00", "") if isinstance(v, str) else v


def _like_prefix(prefix: str) -> str:
    """LIKE 앞부분 일치 패턴 — 글자 그대로의 \\ % _ 를 이스케이프한다(ESCAPE '\\' 와 함께)."""
    return prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


# 설정을 쓰거나 지운 뒤 부르는 갈고리 (db, key, value 또는 None) — 요청 안에서 한 번에 읽어 둔 값(webhwp.meta)을 쓰기와 맞춘다
SETTING_HOOKS: list = []

# 목록·알림용 열 — 본문(masked_text)·검토 초안(ai_review)을 뺀다. 모든 화면 머리(알림)가 이 둘까지 읽느라 0.1초씩 더 걸렸다(12-15 표본 측정)
_LIGHT_DOC_COLS = ("id", "filename", "stored_path", "status", "series", "error", "created_at", "doc_type", "owner", "coverage",
                   "decision", "content_sha256", "sector", "dept", "access_level", "family", "version_of", "kind",
                   "related_criteria_id", "receipt_no", "project_id", "parse_note", "identity", "audience")
_LIGHT_SELECT = ", ".join(_LIGHT_DOC_COLS)


class Database:
    # 스키마 추가분 — 기존 DB에 없으면 붙인다 (개발 단계 간이 마이그레이션)
    _MIGRATIONS = [
        "ALTER TABLE documents ADD COLUMN doc_type TEXT NOT NULL DEFAULT 'auto'",
        "ALTER TABLE documents ADD COLUMN draft TEXT",
        "ALTER TABLE documents ADD COLUMN draft_spec TEXT",
        "ALTER TABLE documents ADD COLUMN owner TEXT NOT NULL DEFAULT 'zzaimy'",
        "ALTER TABLE projects ADD COLUMN owner TEXT NOT NULL DEFAULT 'zzaimy'",
        "ALTER TABLE chat_sessions ADD COLUMN owner TEXT NOT NULL DEFAULT 'zzaimy'",
        "ALTER TABLE documents ADD COLUMN coverage TEXT",
        "ALTER TABLE documents ADD COLUMN decision TEXT NOT NULL DEFAULT 'pending'",
        "ALTER TABLE documents ADD COLUMN content_sha256 TEXT",
        "ALTER TABLE regulation_chunks ADD COLUMN sector TEXT NOT NULL DEFAULT 'common'",
        "ALTER TABLE documents ADD COLUMN sector TEXT NOT NULL DEFAULT 'common'",
        # 부서 축(기획처·복지처 등) — RAG·그래프를 부서별로 스코프한다.
        # sector(업무영역)와 별개 축. 기본 '공통'은 전 부서 공용 기준.
        "ALTER TABLE documents ADD COLUMN dept TEXT NOT NULL DEFAULT '공통'",
        "ALTER TABLE regulation_chunks ADD COLUMN dept TEXT NOT NULL DEFAULT '공통'",
        # 열람 등급 — 반입 때 정한다(access_policy). 조각은 문서의 값을 물려받아 검색 SQL 이 바로 거른다.
        "ALTER TABLE documents ADD COLUMN access_level TEXT NOT NULL DEFAULT 'public'",
        # 초안 검증 결과(JSON) — 배점 반영·수치 검증·예산 검산을 기계가 읽는 형태로. 베이스라인·개선폭 측정의 원천
        "ALTER TABLE documents ADD COLUMN draft_audit TEXT",
        "ALTER TABLE regulation_chunks ADD COLUMN access_level TEXT NOT NULL DEFAULT 'public'",
        # 판본 묶음(제목 정규화 열쇠)·첫 판본·서류 갈래(공고/양식/계획서/…) — doc_family · doc_routing.guess_kind
        "ALTER TABLE documents ADD COLUMN family TEXT",
        "ALTER TABLE documents ADD COLUMN version_of INTEGER",
        "ALTER TABLE documents ADD COLUMN kind TEXT",
        "ALTER TABLE documents ADD COLUMN related_criteria_id INTEGER",
        "ALTER TABLE documents ADD COLUMN receipt_no TEXT",
        "ALTER TABLE chat_messages ADD COLUMN session_id INTEGER",
        "ALTER TABLE chat_messages ADD COLUMN mode TEXT",
        "ALTER TABLE documents ADD COLUMN project_id INTEGER",
        "ALTER TABLE projects ADD COLUMN instructions TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE projects ADD COLUMN memo TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE chat_sessions ADD COLUMN project_id INTEGER",
        "ALTER TABLE projects ADD COLUMN due_date TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE documents ADD COLUMN parse_note TEXT",
        "ALTER TABLE doc_chunks ADD COLUMN bbox TEXT",
        "ALTER TABLE doc_assets ADD COLUMN bbox TEXT",
        "ALTER TABLE documents ADD COLUMN suggested_criteria TEXT",
        "ALTER TABLE documents ADD COLUMN identity TEXT",
        # 보관(과거 사업 묶음 — 사이드바·목록에서 빠지고, 보관된 사업 목록에서 불러온다)과 묶음의 사업(분류 id)
        "ALTER TABLE projects ADD COLUMN archived INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE projects ADD COLUMN program TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE projects ADD COLUMN archive_source TEXT NOT NULL DEFAULT ''",
        # 사업단 — 담당자가 프로젝트를 만들 때 고른다(링크·앵커·산단 …, 원본 최상위 폴더와 같은 이름)
        "ALTER TABLE projects ADD COLUMN unit TEXT NOT NULL DEFAULT ''",
        # 공개 대상 — staff(교직원, 기본) · student(학생에게도 공개하는 학사 규정). 학생 검색은 student 규정만(ADR-0052)
        "ALTER TABLE documents ADD COLUMN audience TEXT NOT NULL DEFAULT 'staff'",
        # 대화 갈래 — chat(에이전트 대화: 문서 작성·업무) · helper(옆 패널의 플랫폼 업무 도우미). 사이드바는 chat 만
        "ALTER TABLE chat_sessions ADD COLUMN channel TEXT NOT NULL DEFAULT 'chat'",
        # 비공개 — 프로젝트 대화는 같은 부서 동료가 읽기 전용으로 본다. 만든 사람이 비공개로 고르면 본인만
        "ALTER TABLE chat_sessions ADD COLUMN is_private INTEGER NOT NULL DEFAULT 0",
        # 테스트 보기 칸 — 개발자가 「테스트 보기」(학생·교직원·부서)로 만든 대화는 그 보기에서만 목록에 보인다. 평소 대화는 빈 값
        "ALTER TABLE chat_sessions ADD COLUMN view_key TEXT NOT NULL DEFAULT ''",
    ]

    # 문서 번호·갈래로 찾는 표의 색인 — PostgreSQL 이전 때 기본 키만 옮겨져 문서 조각(182만 줄)을 문서 하나 찾을 때마다
    # 처음부터 훑었다(한 번 0.2초, 하루 수백만 번 — 10-28 화면 측정). 운영에는 CONCURRENTLY 로 먼저 만들고, 여기서는 없을 때만 만든다
    _INDEXES = (
        ("doc_chunks_doc", "doc_chunks (doc_id, seq)"),
        ("regulation_chunks_doc", "regulation_chunks (doc_id)"),
        ("doc_assets_doc", "doc_assets (doc_id)"),
        ("reviews_doc", "reviews (doc_id)"),
        ("quality_reports_doc", "quality_reports (doc_id)"),
        ("draft_history_doc", "draft_history (doc_id)"),
        ("mask_events_doc", "mask_events (doc_id)"),
        ("documents_project", "documents (project_id)"),
        ("documents_status", "documents (status)"),
    )

    # 계정의 지금 테스트 보기 칸(main 이 채운다) — 새 대화에 적고 대화 목록이 같은 칸만 보인다
    view_key_of = staticmethod(lambda owner: "")

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as conn:
            conn.executescript(_SCHEMA)
            have: set[tuple[str, str]] = set()
            if getattr(conn, 'dialect', '') == 'postgres':
                # 이미 있는 칸은 ALTER 를 아예 보내지 않는다 — IF NOT EXISTS 라도 표에 배타 잠금을 잡아,
                # 여러 작업자(반입 작업자·외부 결과 들이기 등)가 동시에 연결하면 교착이 난다
                have = {(str(r[0]), str(r[1])) for r in conn.execute(
                    "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = current_schema()").fetchall()}
            for stmt in self._MIGRATIONS:
                if getattr(conn, 'dialect', '') == 'postgres':
                    m = re.match(r"ALTER TABLE (\w+) ADD COLUMN (\w+)", stmt)
                    if m and (m.group(1), m.group(2)) in have:
                        continue
                    conn.execute(stmt.replace('ADD COLUMN ', 'ADD COLUMN IF NOT EXISTS '))
                    continue
                try:
                    conn.execute(stmt)
                except sqlite3.OperationalError:
                    pass  # 이미 있는 컬럼
            idx_have: set[str] = set()
            if getattr(conn, 'dialect', '') == 'postgres':      # 있는 색인은 다시 보내지 않는다(IF NOT EXISTS 라도 잠금을 잡는다)
                idx_have = {str(r[0]) for r in conn.execute(
                    "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()").fetchall()}
            for name, target in self._INDEXES:
                if name not in idx_have:
                    conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")
            if getattr(conn, 'dialect', '') == 'postgres':
                install_functions(conn)

    def _conn(self) -> sqlite3.Connection:
        return connect(self.path)

    _TYPE_CODES = {
        "grant": "국고", "recruit": "채용", "admission": "입학",
        "auto": "행정", "regulation": "기준", "ocr": "추출",
    }

    def add_document(
        self,
        filename: str,
        stored_path: str,
        doc_type: str = "auto",
        sector: str = "common",
        related_criteria_id: int | None = None,
        project_id: int | None = None,
        owner: str = "zzaimy",
        dept: str | None = None,
        access_level: str | None = None,
    ) -> int:
        from zzaimy.app.access_policy import classify
        from zzaimy.app.doc_family import family_key

        filename = unicodedata.normalize("NFC", filename or "")   # 맥에서 올린 이름은 자모로 풀린 꼴(NFD) — 음절로 맞춰 둔다(잘라 보일 때 낱자 갈림)
        dept, access_level = classify(doc_type, owner=owner, dept=dept, access_level=access_level)
        family = family_key(filename) or None
        now = _now()
        year = now[:4]
        code = self._TYPE_CODES.get(doc_type, "문서")
        with self._conn() as conn:
            # 접수번호 = 연도-유형코드-일련번호(4자리). 일련번호는 그해·그 유형의 기존 최대값+1.
            if getattr(conn, 'dialect', '') == 'postgres':
                conn.execute('SELECT pg_advisory_xact_lock(26092901)')
            # COUNT+1 은 문서를 지우면 번호가 겹친다 — 번호는 한 번 쓰면 다시 쓰지 않는다
            prefix = f"{year}-{code}-"
            row = conn.execute(
                "SELECT receipt_no FROM documents WHERE receipt_no LIKE ?"
                # 글자 순서만으로 고르면 '…-9999' 가 '…-10000' 보다 커서 1만 번째부터 번호가 겹친다 — 길이 먼저
                " ORDER BY LENGTH(receipt_no) DESC, receipt_no DESC LIMIT 1",
                (prefix + "%",),
            ).fetchone()
            try:
                seq = int((row[0] or "").rsplit("-", 1)[1]) + 1 if row else 1
            except (ValueError, IndexError):
                seq = 1
            receipt_no = f"{prefix}{seq:04d}"
            cur = conn.execute(
                "INSERT INTO documents (filename, stored_path, doc_type, sector,"
                " related_criteria_id, project_id, receipt_no, created_at, owner, dept, access_level, family)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (filename, stored_path, doc_type, sector, related_criteria_id,
                 project_id, receipt_no, now, owner, dept, access_level, family),
            )
            return int(cur.lastrowid or 0)

    def update_document(self, doc_id: int, **fields: str | None) -> None:
        allowed = {
            "status", "series", "masked_text", "ai_review",
            "error", "draft", "draft_spec", "coverage", "decision", "parse_note", "draft_audit",
            "suggested_criteria",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"허용되지 않은 필드: {unknown}")
        sets = ", ".join(f"{k} = ?" for k in fields)
        with self._conn() as conn:
            conn.execute(
                f"UPDATE documents SET {sets} WHERE id = ?", (*(_no_nul(v) for v in fields.values()), doc_id)
            )

    def rename_from_text(self, doc_id: int, text: str = "", overwrite: bool = False,
                         ask=None, prefer_file: bool = False) -> str:
        """반입 단계에서 문서 이름을 본문의 제목으로 바꾼다 — 뒷단계는 그 이름으로 흐른다.

        파싱이 끝나 본문이 손에 들어온 시점에 부른다. 돌려주는 값은 바뀐 문서 이름이다.
        """
        ident = self.fill_identity_from_text(doc_id, overwrite=overwrite, text=text, ask=ask, prefer_file=prefer_file)
        doc = self.get_document(doc_id)
        return (doc or {}).get("filename", "") if ident else (doc or {}).get("filename", "")

    def fill_identity_from_text(self, doc_id: int, overwrite: bool = False,
                                text: str = "", ask=None, prefer_file: bool = False) -> dict:
        """문서 본문과 올라온 파일 이름으로 문서 이름을 정한다(규칙은 app/doc_naming 한 곳).

        파일 이름은 'test.pdf'·'05_…_ver.1' 처럼 아무것이나 될 수 있고 같은 이름이 여럿 들어올 수도 있다.
        본문 제목이 검사를 통과하면 그것, 아니면 군더더기를 걷어 낸 파일 이름, 둘 다 빈약하면 「갈래 · 사업 연도」.
        올라온 파일 이름은 정체에 `original_filename` 으로, 이름을 정한 근거는 `name_source` 로 남긴다.
        파일 자체(stored_path)와 접수번호는 건드리지 않는다. 담당자가 붙인 이름(name_source=user)은 바꾸지 않는다.
        """
        from zzaimy.app.doc_naming import USER_SOURCE, choose_name, naming_meta
        from zzaimy.app.doc_title import meaningless_filename

        doc = self.get_document(doc_id)
        if doc is None:
            return {}
        have = self.get_doc_identity(doc_id)
        if have.get("name_source") == USER_SOURCE:
            return have
        if not overwrite and have.get("title"):
            return have                      # 본문 제목을 이미 찾았다 — 파일 이름·대체 이름이면 새 본문으로 다시 본다
        # 올라온 파일 이름 — 정체에 남긴 것, DGX 보관 문서는 원본 경로의 파일 이름, 아니면 지금 이름
        sp = str(doc.get("stored_path") or "")
        original = (have.get("original_filename") or (sp[6:].rsplit("/", 1)[-1] if sp.startswith("dgx://") else "")
                    or doc.get("filename") or "").strip()
        body = self.naming_text(doc_id, text or doc.get("masked_text") or "")
        meta = naming_meta(self, doc)
        got = choose_name(original, body, meta, ask=ask, prefer_file=prefer_file)
        if got["source"] == "body" and self._body_name_collides(got["name"], original, doc_id):
            # 본문 제목이 파일 이름이 다른 문서의 이름과 같다 — 서로 다른 문서가 한 이름으로 겹치지 않게 파일 이름으로
            got = choose_name(original, body, meta, ask=ask, prefer_file=True)
        name = unicodedata.normalize("NFC", got["name"] or "")
        original = unicodedata.normalize("NFC", original or "")
        if got["title"] and got["date"]:
            name = f"{got['title']} · {got['date']}"
        if not name or meaningless_filename(name):
            # 규칙도 모델도 제목을 못 찾았고 파일 이름은 URL·사람 이름뿐이다 — 그 사실을 이름으로 말한다
            name = f"제목 없음 · {doc.get('receipt_no') or doc_id}"
        ident = {k: v for k, v in have.items() if k not in ("title", "date")}
        ident["original_filename"] = original
        ident["name_source"] = got["source"]
        for k in ("title", "date"):
            if got.get(k):
                ident[k] = got[k]
        # 화면 이름은 고유할 필요가 없다 — 같은 제목의 문서는 문서함이 판본으로 묶고 접수번호를 따로 보인다.
        # 고유해야 하는 곳(문서 폴더 '<접수번호> <제목>')은 접수번호로 가른다
        name = unicodedata.normalize("NFC", name)
        with self._conn() as conn:
            conn.execute("UPDATE documents SET identity = ?, filename = ? WHERE id = ?",
                         (json.dumps(ident, ensure_ascii=False), name, doc_id))
            # 인용에 쓰는 기준명도 같은 이름을 본다 — 이름이 바뀌었는데 인용만 옛 이름이면 안 된다
            conn.execute("UPDATE regulation_chunks SET reg_title = ? WHERE doc_id = ?", (name, doc_id))
        return ident

    def naming_text(self, doc_id: int, text: str = "") -> str:
        """이름을 정할 때 볼 본문 첫머리 — 본문이 없으면(규정 등록처럼 조각으로만 둔 문서) 앞 조각을 잇는다."""
        if text:
            return text
        with self._conn() as conn:
            rows = conn.execute("SELECT content FROM doc_chunks WHERE doc_id = ? ORDER BY seq LIMIT 20", (doc_id,)).fetchall()
            if not rows:
                rows = conn.execute("SELECT content FROM regulation_chunks WHERE doc_id = ? ORDER BY id LIMIT 20",
                                    (doc_id,)).fetchall()
        return "\n".join(str(r[0] or "") for r in rows)

    def _body_name_collides(self, name: str, original: str, doc_id: int) -> bool:
        """다른 문서가 이미 이 이름(또는 '이름 · 구분 말')을 쓰는데 그 문서의 걷어 낸 파일 이름은 우리와 다른지."""
        from zzaimy.app.doc_naming import clean_filename

        with self._conn() as conn:
            rows = conn.execute("SELECT filename, identity FROM documents WHERE (filename = ? OR filename LIKE ?) AND id <> ?",
                                (name, f"{name} · %", doc_id)).fetchall()
        mine = clean_filename(original)
        for fn, ident in rows:
            try:
                theirs = (json.loads(ident or "{}") or {}).get("original_filename") or fn
            except ValueError:
                theirs = fn
            if clean_filename(theirs) != mine:
                return True
        return False

    def get_document(self, doc_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
            return dict(row) if row else None

    def list_documents(
        self,
        doc_type: str | None = None,
        q: str | None = None,
        project_id: int | None = None,
        owner: str | None = None,
        light: bool = False,
    ) -> list[dict]:
        # light: 목록용 — 본문(masked_text)·초안 열을 뺀다. 수만 건 목록에서 본문까지 읽으면 수 초씩 걸린다
        cols = "d.*" if not light else ", ".join("d." + c for c in _LIGHT_DOC_COLS)
        sql = (
            f"SELECT {cols}, p.name AS project_name FROM documents d"
            " LEFT JOIN projects p ON p.id = d.project_id"
        )
        cond: list[str] = []
        params: list[str | int] = []
        if doc_type:
            cond.append("d.doc_type = ?")
            params.append(doc_type)
        if q:
            cond.append("d.filename LIKE ?")
            params.append(f"%{q}%")
        if project_id:
            cond.append("d.project_id = ?")
            params.append(project_id)
        if owner:
            cond.append("d.owner = ?")
            params.append(owner)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY d.id DESC"
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def pending_documents(self, limit: int = 8, owner: str | None = None) -> list[dict]:
        """판정 대기 — 검토는 끝났는데 담당자 판정이 없는 문서."""
        sql = (
            f"SELECT {_LIGHT_SELECT} FROM documents WHERE status = 'reviewed' AND decision = 'pending'"
            " AND doc_type NOT IN ('regulation', 'ocr')"
        )
        params: list = []
        if owner:
            sql += " AND owner = ?"
            params.append(owner)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def chunks_for_docs(self, doc_ids: list[int]) -> list[dict]:
        if not doc_ids:
            return []
        marks = ",".join("?" for _ in doc_ids)
        with self._conn() as conn:
            rows = conn.execute(
                f"SELECT * FROM regulation_chunks WHERE doc_id IN ({marks}) ORDER BY id",
                doc_ids,
            ).fetchall()
            return [dict(r) for r in rows]

    def failed_documents(self, limit: int = 5, owner: str | None = None) -> list[dict]:
        # 같은 내용을 다시 올린 반입은 실패가 아니라 기존 문서와 연결된 것이라 「읽지 못한 문서」 알림에 넣지 않는다(read_failure.twin_of)
        sql = f"SELECT {_LIGHT_SELECT} FROM documents WHERE status = 'failed' AND COALESCE(error, '') NOT LIKE '%같은 내용%'"
        params: list = []
        if owner:
            sql += " AND owner = ?"
            params.append(owner)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def reviewed_documents(self, owner: str, limit: int = 5) -> list[dict]:
        """최근 접수된 검토 완료 문서. 읽지 않은 알림 개수가 아니다."""
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(
                f"SELECT {_LIGHT_SELECT} FROM documents WHERE owner = ? AND status = 'reviewed' "
                "AND doc_type NOT IN ('regulation', 'ocr') ORDER BY id DESC LIMIT ?",
                (owner, limit),
            ).fetchall()]

    def create_chat_session(
        self, title: str, project_id: int | None = None, owner: str = "zzaimy", channel: str = "chat"
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO chat_sessions (title, created_at, project_id, owner, channel, view_key)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (title[:60], _now(), project_id, owner, "helper" if channel == "helper" else "chat",
                 self.view_key_of(owner)),
            )
            return int(cur.lastrowid or 0)

    def set_chat_project(self, session_id: int, project_id: int | None) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE chat_sessions SET project_id = ? WHERE id = ?", (project_id, session_id))

    def delete_chat_session(self, session_id: int) -> bool:
        """대화와 딸린 것(메시지·문맥·수정 이력·설정·근거·문서 연결 설정)을 지운다. 첨부 문서는 문서함에 남는다."""
        with self._conn() as conn:
            lock_session(conn, session_id)
            if conn.execute("SELECT 1 FROM chat_sessions WHERE id = ?", (session_id,)).fetchone() is None:
                return False
            names = table_names(conn)
            # 메시지마다 남긴 설정(문맥 사용량 chat_ctx_msg·앞 단계 추론 chat_cot·작업 내역 chat_steps·질문의 RAG 선택 chat_msg_rag·chat_msg_rags·답변 깊이 chat_msg_effort)은
            # 메시지를 지우기 전에 id 를 모아 함께 지운다
            mids = [int(r[0]) for r in conn.execute("SELECT id FROM chat_messages WHERE session_id = ?", (session_id,)).fetchall()]
            keys = [f"{p}:{m}" for m in mids for p in ("chat_ctx_msg", "chat_cot", "chat_steps", "chat_msg_rag", "chat_msg_rags", "chat_msg_effort")]
            keys += [f"chat_ctx:{int(session_id)}", f"chat_summary:{int(session_id)}"]
            for i in range(0, len(keys), 500):
                part = keys[i:i + 500]
                conn.execute(f"DELETE FROM settings WHERE key IN ({','.join('?' * len(part))})", tuple(part))
            for t in ("chat_messages", "chat_message_context", "chat_revisions", "chat_session_preferences", "chat_sources"):
                if t in names:
                    cols = column_names(conn, t)
                    if "session_id" in cols:
                        conn.execute(f"DELETE FROM {t} WHERE session_id = ?", (session_id,))
            conn.execute("DELETE FROM settings WHERE key LIKE ?", (f"chat_google_doc%:{session_id}",))
            conn.execute("DELETE FROM chat_sessions WHERE id = ?", (session_id,))
        return True

    def rename_chat_session(self, session_id: int, title: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE chat_sessions SET title = ? WHERE id = ?", ((title or "").strip()[:60] or "대화", session_id))

    def get_chat_sessions(self, ids) -> dict[int, dict]:
        """대화 여럿을 한 번에 — {id: 줄}. 목록 화면이 줄마다 get_chat_session 을 부르지 않게(12-14 문서함)."""
        ids = sorted({int(i) for i in ids or []})
        out: dict[int, dict] = {}
        with self._conn() as conn:
            for k in range(0, len(ids), 500):
                part = ids[k:k + 500]
                for row in conn.execute("SELECT * FROM chat_sessions WHERE id IN (" + ",".join("?" * len(part)) + ")", tuple(part)).fetchall():
                    out[int(dict(row)["id"])] = dict(row)
        return out

    def get_chat_session(self, session_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM chat_sessions WHERE id = ?", (session_id,)
            ).fetchone()
            return dict(row) if row else None

    # ---- 베타 수집 — 답 평가·답 실행 기록(docs/notes/2026-10-17-beta-collection.md) ----
    def add_answer_run(self, message_id: int, session_id: int, user: str, kind: str, model: dict | None = None,
                       timing: dict | None = None, sources: list | None = None, steps: list | None = None, flagged: int = 0) -> None:
        import json as _j
        with self._conn() as conn:
            conn.execute("INSERT INTO answer_runs (message_id, session_id, owner, kind, model, timing, sources, steps, flagged, created_at)"
                         " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (int(message_id), int(session_id), user or "", kind or "", _j.dumps(model or {}, ensure_ascii=False),
                          _j.dumps(timing or {}, ensure_ascii=False), _j.dumps(sources or [], ensure_ascii=False),
                          _j.dumps(steps or [], ensure_ascii=False), int(flagged or 0), _now()))

    def set_answer_feedback(self, message_id: int, session_id: int, user: str, verdict: str, reasons: list[str] | None = None,
                            note: str = "") -> None:
        """답 평가 — 같은 사람이 같은 답을 다시 누르면 바꾼다(한 사람 한 답에 하나). verdict 가 빈 값이면 지운다."""
        import json as _j
        with self._conn() as conn:
            conn.execute("DELETE FROM answer_feedback WHERE message_id = ? AND owner = ?", (int(message_id), user))
            if verdict:
                conn.execute("INSERT INTO answer_feedback (message_id, session_id, owner, verdict, reasons, note, created_at)"
                             " VALUES (?, ?, ?, ?, ?, ?, ?)",
                             (int(message_id), int(session_id), user, verdict, _j.dumps(reasons or [], ensure_ascii=False),
                              (note or "")[:500], _now()))

    def answer_feedback_for(self, session_id: int, user: str) -> dict[int, dict]:
        import json as _j
        with self._conn() as conn:
            rows = conn.execute("SELECT message_id, verdict, reasons, note FROM answer_feedback WHERE session_id = ? AND owner = ?",
                                (int(session_id), user)).fetchall()
        return {int(r[0]): {"verdict": r[1], "reasons": _j.loads(r[2] or "[]"), "note": r[3] or ""} for r in rows}

    def set_chat_private(self, session_id: int, private: bool) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE chat_sessions SET is_private = ? WHERE id = ?", (1 if private else 0, session_id))

    def list_project_chat_sessions(self, project_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_sessions WHERE project_id = ? ORDER BY id DESC LIMIT 8",
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_chat_sessions(self, limit: int = 12, owner: str | None = None) -> list[dict]:
        sql = "SELECT * FROM chat_sessions"
        params: list = []
        if owner:
            sql += " WHERE owner = ?"
            params.append(owner)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def add_chat(self, session_id: int, role: str, content: str, mode: str | None = None) -> int:
        if mode not in (None, 'document', 'model', 'web'):
            raise ValueError('Invalid chat mode')
        if role == 'assistant':          # 답 글 — 예외 이름을 빼고 되풀이된 문장을 한 번만(korean_text.tidy_reply)
            from zzaimy.app.korean_text import tidy_reply
            content = tidy_reply(content)
        with self._conn() as conn:
            lock_session(conn, session_id)
            cur = conn.execute(
                "INSERT INTO chat_messages (session_id, role, content, created_at, mode)"
                " VALUES (?, ?, ?, ?, ?)",
                (session_id, role, content, _now(), mode),
            )
            return int(getattr(cur, "lastrowid", 0) or 0)

    def append_chat_line(self, message_id: int, line: str) -> None:
        """글 끝에 한 줄 덧붙이기 — 에이전트가 작성 원칙을 저장했을 때 그 요청의 답에 알림 한 줄(project_rules.saved_line)."""
        with self._conn() as conn:
            row = conn.execute("SELECT content FROM chat_messages WHERE id = ?", (message_id,)).fetchone()
            if row is None:
                return
            cur = str(dict(row).get("content") or "")
            conn.execute("UPDATE chat_messages SET content = ? WHERE id = ?",
                         ((cur.rstrip() + "\n\n" + line) if cur.strip() else line, message_id))

    def delete_chat_message(self, message_id: int) -> None:
        """대화 한 줄 삭제 — 답변 다시 받기에서 직전 답변을 지울 때 쓴다."""
        with self._conn() as conn:
            conn.execute("DELETE FROM chat_messages WHERE id = ?", (message_id,))

    def last_chat_id(self, session_id: int) -> int:
        """이 대화의 마지막 글 번호(없으면 0) — 「이번에 답을 남겼나」 는 이 값이 커졌는지로 본다.
        글 수(len(list_chats))로 보면 list_chats 의 100개 한도에 걸려 긴 대화에서 늘 「안 남겼다」 로 읽혔다(11-12 특성화 재현, 대화 199)."""
        with self._conn() as conn:
            row = conn.execute("SELECT MAX(id) AS m FROM chat_messages WHERE session_id = ?", (session_id,)).fetchone()
            return int((dict(row).get("m") if row is not None else 0) or 0)

    def list_chats(self, session_id: int, limit: int = 100) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM chat_messages WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, limit),
            ).fetchall()
            return [dict(r) for r in reversed(rows)]

    def create_project(
        self, sector: str, name: str, due_date: str = "", owner: str = "zzaimy",
        archived: bool = False, program: str = "", archive_source: str = "", unit: str = "",
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO projects (sector, name, created_at, due_date, owner, archived, program, archive_source, unit)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sector, name[:80], _now(), due_date[:10], owner, 1 if archived else 0, program, archive_source, unit[:40]),
            )
            return int(cur.lastrowid or 0)

    def set_project_archived(self, project_id: int, archived: bool) -> None:
        """보관(사이드바·목록에서 뺌) / 불러오기(다시 띄움). 문서·대화·메모는 그대로."""
        with self._conn() as conn:
            conn.execute("UPDATE projects SET archived = ? WHERE id = ?", (1 if archived else 0, project_id))

    def list_archived_projects(self, owner: str | None = None) -> list[dict]:
        """보관된 사업 묶음 — 불러오기 화면용(문서 수 포함, 사업 이름순)."""
        sql = ("SELECT p.*, (SELECT COUNT(*) FROM documents d WHERE d.project_id = p.id) AS n_docs"
               " FROM projects p WHERE p.archived = 1")
        params: list = []
        if owner:
            sql += " AND p.owner = ?"
            params.append(owner)
        sql += " ORDER BY p.name"
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def record_content_hash(self, doc_id: int, sha256: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE documents SET content_sha256 = ? WHERE id = ?", (sha256, doc_id))

    def find_same_content(self, sha256: str, exclude_id: int) -> dict | None:
        """같은 내용의 문서가 이미 있으면 그것 — 실패한 것은 빼고, 먼저 들어온 것을 준다."""
        if not sha256:
            return None
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id, filename, status FROM documents WHERE content_sha256 = ? AND id <> ? "
                "AND status <> 'failed' ORDER BY id LIMIT 1", (sha256, exclude_id)).fetchone()
            return dict(row) if row else None

    def set_document_type(self, doc_id: int, doc_type: str) -> None:
        """문서 갈래를 바꾼다 — 반입 때 스스로 정하거나 담당자가 고칠 때 쓴다."""
        with self._conn() as conn:
            conn.execute("UPDATE documents SET doc_type = ? WHERE id = ?",
                         (doc_type, doc_id))

    # ---- 파일 장부(files) — 디스크의 모든 파일은 여기 있어야 한다(ADR-0030) ----

    def set_stored_path(self, doc_id: int, path: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE documents SET stored_path = ? WHERE id = ?", (path, doc_id))

    def add_file(self, kind: str, path: str, *, name: str = "", doc_id: int | None = None,
                 session_id: int | None = None, size: int = 0) -> int:
        with self._conn() as conn:
            conn.execute("DELETE FROM files WHERE path = ?", (path,))
            cur = conn.execute(
                "INSERT INTO files (kind, path, name, doc_id, session_id, size, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (kind, path, name, doc_id, session_id, int(size or 0), _now()))
            return int(cur.lastrowid or 0)

    def list_files(self, *, kind: str | None = None, doc_id: int | None = None, session_id: int | None = None,
                   limit: int = 200) -> list[dict]:
        sql, params = "SELECT * FROM files", []
        cond = []
        if kind:
            cond.append("kind = ?"); params.append(kind)
        if doc_id is not None:
            cond.append("doc_id = ?"); params.append(doc_id)
        if session_id is not None:
            cond.append("session_id = ?"); params.append(session_id)
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY id DESC LIMIT ?"; params.append(limit)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def remove_files(self, *, doc_id: int | None = None, path: str | None = None) -> None:
        with self._conn() as conn:
            if doc_id is not None:
                conn.execute("DELETE FROM files WHERE doc_id = ?", (doc_id,))
            if path:
                conn.execute("DELETE FROM files WHERE path = ?", (path,))

    def remove_files_under(self, folder: str) -> int:
        """한 폴더 아래 파일 장부 줄을 지운다(폴더째 지운 문서) — 이름의 _·% 는 글자 그대로."""
        prefix = folder.rstrip("/") + "/"
        with self._conn() as conn:
            rows = [r for r in conn.execute("SELECT id, path FROM files WHERE path LIKE ? ESCAPE '\\'", (_like_prefix(prefix),)).fetchall()
                    if str(r[1]).startswith(prefix)]
            for r in rows:
                conn.execute("DELETE FROM files WHERE id = ?", (r[0],))
        return len(rows)

    def repath_files(self, old_prefix: str, new_prefix: str) -> None:
        """폴더 이름이 바뀌면 그 아래 파일 경로를 함께 바꾼다."""
        with self._conn() as conn:
            for r in conn.execute("SELECT id, path FROM files WHERE path LIKE ? ESCAPE '\\'", (_like_prefix(old_prefix),)).fetchall():
                if str(r[1]).startswith(old_prefix):         # 이름의 _·% 가 와일드카드로 남의 경로를 잡지 않게 한 번 더
                    conn.execute("UPDATE files SET path = ? WHERE id = ?", (new_prefix + r[1][len(old_prefix):], r[0]))

    def repath_assets(self, doc_id: int, old_prefix: str, new_prefix: str) -> None:
        with self._conn() as conn:
            for r in conn.execute("SELECT id, path FROM doc_assets WHERE doc_id = ? AND path LIKE ? ESCAPE '\\'",
                                  (doc_id, _like_prefix(old_prefix))).fetchall():
                if str(r[1]).startswith(old_prefix):
                    conn.execute("UPDATE doc_assets SET path = ? WHERE id = ?", (new_prefix + r[1][len(old_prefix):], r[0]))

    def file_counts(self) -> dict[str, int]:
        with self._conn() as conn:
            return {r[0]: r[1] for r in conn.execute("SELECT kind, COUNT(*) FROM files GROUP BY kind").fetchall()}

    PROFILE_KEYS = ("name", "call_me", "instructions")

    def profile_for(self, user: str | None) -> dict:
        """계정별 프로필(이름·호칭·응답 지침) — 설정 user:<계정>:<키>. 없으면 플랫폼 공통 값.
        계정마다 따로 두어야 한 사람이 바꾼 이름·응답 지침이 다른 계정에 번지지 않는다."""
        out = {k: self.get_setting(k, "") or "" for k in self.PROFILE_KEYS}
        if user:
            for k in self.PROFILE_KEYS:
                v = self.get_setting(f"user:{user}:{k}", None)
                if v is not None:
                    out[k] = v
        return out

    def set_profile(self, user: str, **fields: str) -> None:
        for k, v in fields.items():
            if k in self.PROFILE_KEYS:
                self.set_setting(f"user:{user}:{k}", (v or "").strip()[:4000])

    def set_receipt_no(self, doc_id: int, receipt_no: str) -> None:
        """접수번호를 바꾼다. 다른 문서가 쓰는 번호면 ValueError."""
        with self._conn() as conn:
            row = conn.execute("SELECT id FROM documents WHERE receipt_no = ? AND id != ?", (receipt_no, doc_id)).fetchone()
            if row:
                raise ValueError(f"접수번호 {receipt_no} 는 문서 {row[0]} 이 쓰고 있습니다")
            conn.execute("UPDATE documents SET receipt_no = ? WHERE id = ?", (receipt_no, doc_id))

    def set_document_audience(self, doc_id: int, audience: str) -> None:
        """공개 대상 — staff(교직원) 또는 student(학생에게도 공개하는 학사 규정, 규정 문서만)."""
        if audience not in ("staff", "student"):
            raise ValueError(f"공개 대상은 staff·student 중 하나: {audience}")
        with self._conn() as conn:
            conn.execute("UPDATE documents SET audience = ? WHERE id = ? AND (? = 'staff' OR doc_type = 'regulation')",
                         (audience, doc_id, audience))

    def set_document_kind(self, doc_id: int, kind: str | None) -> None:
        """서류 갈래(공고·양식·계획서 …)를 적는다 — 반입 때 스스로 정하거나 담당자가 고칠 때."""
        with self._conn() as conn:
            conn.execute("UPDATE documents SET kind = ? WHERE id = ?", (kind or None, doc_id))

    def set_document_family(self, doc_id: int, family: str | None, version_of: int | None = None,
                            related_criteria_id: int | None = None) -> None:
        """판본 묶음 열쇠와 첫 판본, 딸린 공고(related_criteria_id)를 적는다. None 인 값은 건드리지 않는다."""
        sets, vals = ["family = ?"], [family or None]
        if version_of is not None:
            sets.append("version_of = ?"); vals.append(version_of)
        if related_criteria_id is not None:
            sets.append("related_criteria_id = ?"); vals.append(related_criteria_id)
        with self._conn() as conn:
            conn.execute(f"UPDATE documents SET {', '.join(sets)} WHERE id = ?", (*vals, doc_id))

    def same_family(self, family: str, exclude_id: int, doc_type: str | None = None) -> list[dict]:
        """같은 판본 묶음의 다른 문서들(실패 제외, 오래된 순) — 본문(masked_text)을 함께 준다."""
        if not family:
            return []
        sql = ("SELECT id, filename, doc_type, status, created_at, version_of, masked_text FROM documents"
               " WHERE family = ? AND id <> ? AND status <> 'failed'")
        params: list = [family, exclude_id]
        if doc_type:
            sql += " AND doc_type = ?"; params.append(doc_type)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql + " ORDER BY id", params).fetchall()]

    def family_counts(self, doc_type: str | None = None) -> dict[str, int]:
        """판본 묶음별 문서 수 — 목록에서 '판 3' 같은 표시에 쓴다."""
        sql = "SELECT family, COUNT(*) FROM documents WHERE family IS NOT NULL AND status <> 'failed'"
        params: list = []
        if doc_type:
            sql += " AND doc_type = ?"; params.append(doc_type)
        with self._conn() as conn:
            return {r[0]: r[1] for r in conn.execute(sql + " GROUP BY family", params).fetchall()}

    def set_document_sector(self, doc_id: int, sector: str) -> None:
        """문서가 놓일 업무 영역을 바꾼다."""
        with self._conn() as conn:
            conn.execute("UPDATE documents SET sector = ? WHERE id = ?",
                         (sector, doc_id))

    def set_document_project(self, doc_id: int, project_id: int | None) -> None:
        """문서를 프로젝트에 붙이거나 뗀다."""
        with self._conn() as conn:
            conn.execute("UPDATE documents SET project_id = ? WHERE id = ?",
                         (project_id, doc_id))

    def list_projects(self, sector: str) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT p.*, (SELECT COUNT(*) FROM documents d WHERE d.project_id = p.id)"
                " AS n_docs FROM projects p WHERE p.sector = ? AND p.archived = 0 ORDER BY p.id DESC",
                (sector,),
            ).fetchall()
            return [dict(r) for r in rows]

    def append_doc_chunks(self, doc_id: int, chunks: list[dict], replace_pages: list[int] | None = None) -> int:
        """조각을 뒤에 덧붙인다(그림 쪽 판독). replace_pages 의 쪽에 이미 있던 '판독' 조각(bbox='vision')은 먼저 지운다."""
        with self._conn() as conn:
            if replace_pages:
                conn.executemany("DELETE FROM doc_chunks WHERE doc_id = ? AND page_no = ? AND bbox = 'vision'",
                                 [(doc_id, p) for p in replace_pages])
            row = conn.execute("SELECT COALESCE(MAX(seq), -1) FROM doc_chunks WHERE doc_id = ?", (doc_id,)).fetchone()
            seq = int(row[0]) + 1
            conn.executemany(
                "INSERT INTO doc_chunks (doc_id, seq, kind, page_no, content, bbox) VALUES (?, ?, ?, ?, ?, ?)",
                [(doc_id, seq + i, c.get("kind", "text"), c.get("page_no"), _no_nul(c["content"]), c.get("bbox") or "vision")
                 for i, c in enumerate(chunks)])
        return len(chunks)

    def vision_pages(self, doc_id: int) -> list[int]:
        """이미 판독한 쪽 번호(bbox='vision' 조각이 있는 쪽)."""
        with self._conn() as conn:
            rows = conn.execute("SELECT DISTINCT page_no FROM doc_chunks WHERE doc_id = ? AND bbox = 'vision' AND page_no IS NOT NULL",
                                (doc_id,)).fetchall()
        return sorted(int(r[0]) for r in rows)

    def replace_doc_chunks(self, doc_id: int, chunks: list[dict]) -> None:
        """파싱 산출 조각 교체 저장 — {kind, page_no, content} 목록."""
        with self._conn() as conn:
            conn.execute("DELETE FROM doc_chunks WHERE doc_id = ?", (doc_id,))
            conn.executemany(
                "INSERT INTO doc_chunks (doc_id, seq, kind, page_no, content, bbox)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (doc_id, i, c.get("kind", "text"), c.get("page_no"),
                     _no_nul(c["content"]), c.get("bbox"))
                    for i, c in enumerate(chunks)
                ],
            )

    def list_doc_chunks(self, doc_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM doc_chunks WHERE doc_id = ? ORDER BY seq", (doc_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def replace_doc_assets(self, doc_id: int, assets: list[dict]) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM doc_assets WHERE doc_id = ?", (doc_id,))
            conn.executemany(
                "INSERT INTO doc_assets (doc_id, kind, page_no, path) VALUES (?, ?, ?, ?)",
                [
                    (doc_id, a.get("kind", "image"), a.get("page_no"), a["path"])
                    for a in assets
                ],
            )

    def list_doc_assets(self, doc_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM doc_assets WHERE doc_id = ? ORDER BY id", (doc_id,)
            ).fetchall()
            return [dict(r) for r in rows]

    def referencing_documents(self, criteria_id: int) -> list[dict]:
        """이 기준 문서를 참조하는 접수 문서들 — 지정·자동 연결·프로젝트 경유.

        문서-규정 연관 그래프의 1단계 간선이다.
        """
        like_a = f'%"id": {criteria_id},%'
        like_b = f'%"id": {criteria_id}}}%'
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT d.* FROM documents d
                WHERE d.doc_type NOT IN ('regulation', 'ocr') AND (
                    d.related_criteria_id = ?
                    OR d.suggested_criteria LIKE ?
                    OR d.suggested_criteria LIKE ?
                    OR d.project_id IN (
                        SELECT project_id FROM project_criteria
                        WHERE criteria_doc_id = ?
                    )
                )
                ORDER BY d.id DESC LIMIT 30
                """,
                (criteria_id, like_a, like_b, criteria_id),
            ).fetchall()
            return [dict(r) for r in rows]

    def recent_activity(self, limit: int = 12) -> list[dict]:
        """대시보드 최근 활동 — 접수·기준 등록·추출·채팅을 시간 역순으로 합친다."""
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM (
                  SELECT created_at, filename AS title, id AS ref_id,
                         CASE doc_type WHEN 'regulation' THEN 'criteria'
                              WHEN 'ocr' THEN 'ocr' ELSE 'intake' END AS kind
                  FROM documents
                  UNION ALL
                  SELECT created_at, title, id AS ref_id, 'chat' AS kind
                  FROM chat_sessions
                ) AS activity ORDER BY created_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def set_setting(self, key: str, value: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
        for hook in SETTING_HOOKS:
            hook(self, key, value)

    def delete_setting(self, key: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM settings WHERE key = ?", (key,))
        for hook in SETTING_HOOKS:
            hook(self, key, None)

    def get_setting(self, key: str, default: str = "") -> str:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT value FROM settings WHERE key = ?", (key,)
            ).fetchone()
            return row["value"] if row else default

    def settings_with_prefix(self, prefix: str) -> dict[str, str]:
        """앞머리가 같은 설정 전부를 한 번에 — 파일마다 따로 읽으면(천여 번) 화면이 느려졌다(10-27 문서함)."""
        with self._conn() as conn:
            rows = conn.execute("SELECT key, value FROM settings WHERE key LIKE ? ESCAPE '\\'", (_like_prefix(prefix),)).fetchall()
            return {r["key"]: r["value"] for r in rows if str(r["key"]).startswith(prefix)}

    def settings_prefixed(self, *prefixes: str) -> dict[str, str]:
        """앞부분이 같은 설정만 — 설정 표에는 편집기 문서 정보·대화 기록 같은 큰 값이 수만 줄 쌓여 표 전체(all_settings)를 읽으면
        수십 초가 걸렸다(12-10 문서함 /hwp 24~41초: 부서 목록이 google_… 몇 줄을 찾으려고 표 전체를 읽음)."""
        if not prefixes:
            return {}
        conds, args = [], []
        for pre in prefixes:
            conds.append("key LIKE ? ESCAPE '\\'")
            args.append(pre.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%")
        with self._conn() as conn:
            rows = conn.execute(f"SELECT key, value FROM settings WHERE {' OR '.join(conds)}", args).fetchall()
            return {r["key"]: r["value"] for r in rows}

    def all_settings(self) -> dict[str, str]:
        with self._conn() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    def list_all_projects(self, owner: str | None = None) -> list[dict]:
        """사이드바용 — 섹터 구분 없이 전체 프로젝트 (문서 수 포함)."""
        sql = (
            "SELECT p.*, (SELECT COUNT(*) FROM documents d WHERE d.project_id = p.id)"
            " AS n_docs FROM projects p WHERE p.archived = 0"
        )
        params: list = []
        if owner:
            sql += " AND p.owner = ?"
            params.append(owner)
        sql += " ORDER BY p.id DESC LIMIT 20"
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def update_project_meta(
        self,
        project_id: int,
        instructions: str | None = None,
        memo: str | None = None,
        due_date: str | None = None,
    ) -> None:
        with self._conn() as conn:
            if due_date is not None:
                conn.execute(
                    "UPDATE projects SET due_date = ? WHERE id = ?",
                    (due_date[:10], project_id),
                )
            if instructions is not None:
                conn.execute(
                    "UPDATE projects SET instructions = ? WHERE id = ?",
                    (instructions[:4000], project_id),
                )
            if memo is not None:
                conn.execute(
                    "UPDATE projects SET memo = ? WHERE id = ?", (memo[:4000], project_id)
                )

    def set_project_criteria(self, project_id: int, criteria_doc_ids: list[int]) -> None:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM project_criteria WHERE project_id = ?", (project_id,)
            )
            conn.executemany(
                "INSERT INTO project_criteria (project_id, criteria_doc_id)"
                " VALUES (?, ?) ON CONFLICT(project_id, criteria_doc_id) DO NOTHING",
                [(project_id, cid) for cid in criteria_doc_ids],
            )

    def add_project_note(self, project_id: int, content: str) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO project_notes (project_id, content, created_at)"
                " VALUES (?, ?, ?)",
                (project_id, content[:2000], _now()),
            )
            return int(cur.lastrowid or 0)

    def list_project_notes(self, project_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM project_notes WHERE project_id = ? ORDER BY id DESC",
                (project_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def delete_project_note(self, project_id: int, note_id: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM project_notes WHERE project_id = ? AND id = ?",
                (project_id, note_id),
            )

    def add_project_criteria(self, project_id: int, criteria_doc_ids: list[int]) -> None:
        with self._conn() as conn:
            conn.executemany(
                "INSERT INTO project_criteria (project_id, criteria_doc_id)"
                " VALUES (?, ?) ON CONFLICT(project_id, criteria_doc_id) DO NOTHING",
                [(project_id, cid) for cid in criteria_doc_ids],
            )

    def remove_project_criterion(self, project_id: int, criteria_doc_id: int) -> None:
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM project_criteria WHERE project_id = ? AND criteria_doc_id = ?",
                (project_id, criteria_doc_id),
            )

    def get_project_criteria_ids(self, project_id: int) -> list[int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT criteria_doc_id FROM project_criteria WHERE project_id = ?",
                (project_id,),
            ).fetchall()
            return [r["criteria_doc_id"] for r in rows]

    def set_project_program(self, project_id: int, program: str) -> None:
        """프로젝트가 다루는 사업(program:…|연도) — 라이브러리 사업 목록·사업 그래프에 이 프로젝트 문서가 함께 선다."""
        with self._conn() as conn:
            conn.execute("UPDATE projects SET program = ? WHERE id = ?", (program[:200], project_id))

    def set_project_unit(self, project_id: int, unit: str) -> None:
        with self._conn() as conn:
            conn.execute("UPDATE projects SET unit = ? WHERE id = ?", (unit[:40], project_id))

    def rename_project(self, project_id: int, name: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE projects SET name = ? WHERE id = ?", (name[:80], project_id)
            )
            return cur.rowcount > 0

    def delete_project(self, project_id: int) -> bool:
        """프로젝트만 지운다 — 소속 문서는 연결 해제 후 그대로 남는다."""
        with self._conn() as conn:
            conn.execute(
                "UPDATE documents SET project_id = NULL WHERE project_id = ?",
                (project_id,),
            )
            conn.execute(
                "DELETE FROM project_criteria WHERE project_id = ?", (project_id,)
            )
            conn.execute(
                "DELETE FROM project_notes WHERE project_id = ?", (project_id,)
            )
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            return cur.rowcount > 0

    def get_project(self, project_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
            return dict(row) if row else None

    def delete_document(self, doc_id: int) -> None:
        """문서와 파생물(검토 의견·규정 조각)을 함께 지운다. 저장 파일은 호출부에서."""
        with self._conn() as conn:
            conn.execute("DELETE FROM reviews WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM chunk_questions WHERE chunk_id IN (SELECT id FROM regulation_chunks WHERE doc_id = ?)", (doc_id,))
            conn.execute("DELETE FROM regulation_chunks WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM doc_chunks WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM doc_assets WHERE doc_id = ?", (doc_id,))
            for table in ('doc_entities', 'mask_events', 'quality_reports', 'draft_history'):
                conn.execute(f"DELETE FROM {table} WHERE doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM project_criteria WHERE criteria_doc_id = ?", (doc_id,))
            conn.execute("DELETE FROM doc_folders WHERE doc_id = ?", (doc_id,))
            # 검색 색인(뜻·낱말) — 남겨 두면 지운 문서 조각이 후보 자리를 차지한다
            names = table_names(conn)
            for table in ('grant_vec', 'grant_lex'):
                if table in names:
                    conn.execute(f"DELETE FROM {table} WHERE doc_id = ?", (doc_id,))
            # Keep file registry and historical chat citations, but detach deleted IDs.
            conn.execute("UPDATE files SET doc_id = NULL WHERE doc_id = ?", (doc_id,))
            if 'archive_files' in table_names(conn):        # 원본 장부의 이음도 — 지운 문서를 「문서 연결됨」으로 세지 않게
                conn.execute("UPDATE archive_files SET doc_id = NULL WHERE doc_id = ?", (doc_id,))
            if 'chat_sources' in table_names(conn):
                conn.execute("UPDATE chat_sources SET doc_id = NULL WHERE doc_id = ?", (doc_id,))
            if 'kg_nodes' in table_names(conn):
                self._drop_doc_from_graph(conn, doc_id)
            conn.execute("UPDATE documents SET related_criteria_id = NULL WHERE related_criteria_id = ?", (doc_id,))
            conn.execute("UPDATE documents SET version_of = NULL WHERE version_of = ?", (doc_id,))
            conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))

    @staticmethod
    def _drop_doc_from_graph(conn, doc_id: int) -> None:
        """그래프에서 문서 노드와 그 관계를 지운다. 문서 때문에 생겼다가 이제 문서가 하나도 안 걸린 연차, 그리고
        문서·연차가 하나도 안 걸린 사업도 함께 지운다 — 다른 문서가 걸린 노드는 그대로다."""
        nodes = [r[0] for r in conn.execute("SELECT id FROM kg_nodes WHERE doc_id = ?", (doc_id,)).fetchall()]
        # 차례: 문서 → 문서가 안 남은 연차 → 문서·연차가 안 남은 사업. (다음에 볼 갈래, 그 갈래를 붙잡아 두는 이웃 갈래)
        for kind, hold in (("year", ("doc",)), ("program", ("doc", "year")), (None, ())):
            if not nodes:
                return
            marks = ",".join("?" * len(nodes))
            near = {n for r in conn.execute(
                f"SELECT src, dst FROM kg_edges WHERE src IN ({marks}) OR dst IN ({marks})", (*nodes, *nodes)).fetchall()
                for n in r} - set(nodes)
            conn.execute(f"DELETE FROM kg_edges WHERE src IN ({marks}) OR dst IN ({marks})", (*nodes, *nodes))
            conn.execute(f"DELETE FROM kg_nodes WHERE id IN ({marks})", tuple(nodes))
            if kind is None:
                return
            tm = ",".join("?" * len(hold))
            nodes = [n for n in near if n.startswith(kind + ":") and not conn.execute(
                "SELECT 1 FROM kg_edges e JOIN kg_nodes o ON o.id = CASE WHEN e.src = ? THEN e.dst ELSE e.src END"
                f" WHERE (e.src = ? OR e.dst = ?) AND o.type IN ({tm}) LIMIT 1", (n, n, n, *hold)).fetchone()]

    def add_regulation_chunks(
        self, doc_id: int, reg_title: str, chunks,
        sector: str = "common", dept: str | None = None, access_level: str | None = None,
    ) -> None:
        """조각의 부서·등급은 문서의 값을 물려받는다 — 따로 주지 않으면 documents 에서 읽는다."""
        with self._conn() as conn:
            if dept is None or access_level is None:
                row = conn.execute("SELECT dept, access_level FROM documents WHERE id = ?", (doc_id,)).fetchone()
                dept = dept if dept is not None else ((row[0] if row else None) or "공통")
                access_level = access_level if access_level is not None else ((row[1] if row else None) or "public")
            conn.execute("DELETE FROM regulation_chunks WHERE doc_id = ?", (doc_id,))
            conn.executemany(
                "INSERT INTO regulation_chunks"
                " (doc_id, reg_title, heading, content, sector, dept, access_level)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(doc_id, reg_title, c.heading, c.content, sector, dept, access_level)
                 for c in chunks],
            )

    def set_document_scope(self, doc_id: int, dept: str | None = None, access_level: str | None = None) -> None:
        """문서의 부서·등급을 바꾸고 조각에도 그대로 옮긴다 — 재색인 없이 검색 범위가 따라간다."""
        from zzaimy.app.access_policy import LEVELS

        with self._conn() as conn:
            if dept is not None:
                conn.execute("UPDATE documents SET dept = ? WHERE id = ?", (dept, doc_id))
                conn.execute("UPDATE regulation_chunks SET dept = ? WHERE doc_id = ?", (dept, doc_id))
            if access_level is not None and access_level in LEVELS:
                conn.execute("UPDATE documents SET access_level = ? WHERE id = ?", (access_level, doc_id))
                conn.execute("UPDATE regulation_chunks SET access_level = ? WHERE doc_id = ?", (access_level, doc_id))

    def set_doc_identity(self, doc_id: int, identity: dict) -> None:
        """문서가 어떤 사업에 관한 것인지 — 본문에서 확인된 값만 들어온다."""
        import json as _json

        with self._conn() as conn:
            # 첫 쪽에서 결정론적으로 찾은 이름·날짜(doc_title.py)는 모델 재읽기로 지우지 않는다
            row = conn.execute("SELECT identity FROM documents WHERE id = ?", (doc_id,)).fetchone()
            try:
                old = _json.loads((row[0] if row else None) or "{}")
            except ValueError:
                old = {}
            # 올릴 때 이름(original_filename)·이름 출처도 남긴다 — 지우면 이름이 본문 제목으로 바뀐 문서를 올린 이름으로 찾지 못했다(11-13 그림 이름)
            merged = {k: old[k] for k in ("title", "date", "original_filename", "name_source") if old.get(k)}
            merged.update(identity)
            conn.execute("UPDATE documents SET identity = ? WHERE id = ?",
                         (_json.dumps(merged, ensure_ascii=False), doc_id))

    def get_doc_identity(self, doc_id: int) -> dict:
        import json as _json

        with self._conn() as conn:
            row = conn.execute("SELECT identity FROM documents WHERE id = ?",
                               (doc_id,)).fetchone()
        if not row or not row["identity"]:
            return {}
        try:
            got = _json.loads(row["identity"])
        except ValueError:
            return {}
        return got if isinstance(got, dict) else {}

    def docs_sharing_program(self, doc_id: int) -> list[dict]:
        """같은 사업을 다루는 다른 문서 — 낱말이 겹쳐서가 아니라 정체가 같아서 잇는다."""
        from zzaimy.app.doc_identity import signature

        key = signature(self.get_doc_identity(doc_id))
        if not key:
            return []
        out = []
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT id, filename, identity FROM documents"
                " WHERE identity IS NOT NULL AND id != ?", (doc_id,)
            ).fetchall()
        import json as _json

        for r in rows:
            try:
                other = _json.loads(r["identity"])
            except ValueError:
                continue
            if isinstance(other, dict) and signature(other) == key:
                out.append({"id": r["id"], "filename": r["filename"],
                            "program": other.get("program", ""),
                            "year": other.get("year", "")})
        return out

    def department_counts(self) -> list[dict]:
        """실제 자료에 있는 부서 목록과 분량 — 담당자 소속 부서를 고를 때 근거가 된다."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT dept,"
                " (SELECT COUNT(*) FROM documents d WHERE d.dept = x.dept) AS n_docs,"
                " COUNT(*) AS n_chunks"
                " FROM regulation_chunks x GROUP BY dept ORDER BY n_chunks DESC"
            ).fetchall()
            out = [dict(r) for r in rows]
            known = {r["dept"] for r in out}
            extra = conn.execute(
                "SELECT dept, COUNT(*) AS n_docs FROM documents GROUP BY dept"
            ).fetchall()
            for r in extra:
                if r["dept"] not in known:
                    out.append({"dept": r["dept"], "n_docs": r["n_docs"], "n_chunks": 0})
        return out

    def regulation_chunk_counts(self) -> dict[int, int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT doc_id, COUNT(*) FROM regulation_chunks GROUP BY doc_id"
            ).fetchall()
            return {r[0]: r[1] for r in rows}

    def list_regulation_chunks(
        self, sector: str | None = None, dept: str | None = None,
        user: str | None = None, levels: tuple[str, ...] | None = None,
    ) -> list[dict]:
        """규정 조각 후보. sector·dept가 주어지면 각 전용 + 공통만 남긴다.

        부서별 RAG: dept를 주면 그 부서 문서 + 공통 규정만 검색
        후보가 된다 — 컨텍스트 예산 안에 관련 근거만 담고 타 부서를 배제.
        열람 등급(access_policy)은 dept·user·levels 가 하나라도 있을 때 건다 —
        public 은 누구나, dept 는 그 부서(와 공통), owner 는 올린 사람(user)만. levels 를 주면 그 등급만
        (학생 = ('public',)). 아무 범위도 없으면 전체(관리자·측정·재색인).
        """
        cond, params = [], []
        if sector:
            cond.append("sector IN (?, 'common')")
            params.append(sector)
        if dept:
            # dept 는 부서 하나 또는 목록(소속 부서 + 겸직·열어 받은 부서)
            ds = [dept] if isinstance(dept, str) else [x for x in dept if x]
            cond.append(f"dept IN ({','.join('?' * len(ds))}, '공통')")
            params.extend(ds)
        if levels and "student" in levels:
            # 학생용 말뭉치 — 학생 공개로 지정된 규정 문서의 공개 조각만(교직원 자료는 후보에도 들지 않는다, ADR-0052)
            cond.append("access_level = 'public' AND doc_id IN (SELECT id FROM documents WHERE audience = 'student'"
                        " AND doc_type = 'regulation')")
        elif levels:
            cond.append("access_level IN (%s)" % ",".join("?" for _ in levels))
            params.extend(levels)
        elif dept or user:
            cond.append("(access_level IN ('public', 'dept')"
                        " OR (access_level = 'owner' AND doc_id IN (SELECT id FROM documents WHERE owner = ?)))")
            params.append(user or "")
        sql = "SELECT * FROM regulation_chunks"
        if cond:
            sql += " WHERE " + " AND ".join(cond)
        sql += " ORDER BY id"
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def replace_doc_entities(
        self, doc_id: int, mentions: list[tuple[str, str, int]]
    ) -> None:
        """문서의 개체 언급을 교체 저장 — (이름, 유형, 횟수) 목록."""
        with self._conn() as conn:
            conn.execute("DELETE FROM doc_entities WHERE doc_id = ?", (doc_id,))
            for name, kind, count in mentions:
                cur = conn.execute(
                    "INSERT INTO entities (name, kind, created_at) VALUES (?, ?, ?)"
                    " ON CONFLICT(name, kind) DO UPDATE SET name = excluded.name"
                    " RETURNING id",
                    (name[:80], kind, _now()),
                )
                entity_id = cur.fetchone()[0]
                conn.execute(
                    "INSERT INTO doc_entities"
                    " (doc_id, entity_id, n_mentions) VALUES (?, ?, ?)"
                    " ON CONFLICT(doc_id, entity_id) DO UPDATE SET n_mentions=excluded.n_mentions",
                    (doc_id, entity_id, count),
                )
            # 어느 문서에서도 언급되지 않는 고아 개체 정리
            conn.execute(
                "DELETE FROM entities WHERE id NOT IN"
                " (SELECT DISTINCT entity_id FROM doc_entities)"
            )

    def graph_entities(self, min_docs: int = 2) -> list[dict]:
        """그래프용 개체 — 문서 min_docs건 이상을 잇는 개체와 언급 간선."""
        with self._conn() as conn:
            ents = [dict(r) for r in conn.execute(
                """
                SELECT e.id, e.name, e.kind, COUNT(DISTINCT de.doc_id) AS n_docs
                FROM entities e JOIN doc_entities de ON de.entity_id = e.id
                GROUP BY e.id HAVING COUNT(DISTINCT de.doc_id) >= ?
                """,
                (min_docs,),
            ).fetchall()]
            ids = [e["id"] for e in ents]
            links: list[dict] = []
            if ids:
                marks = ",".join("?" for _ in ids)
                links = [dict(r) for r in conn.execute(
                    f"SELECT doc_id, entity_id, n_mentions FROM doc_entities"
                    f" WHERE entity_id IN ({marks})",
                    ids,
                ).fetchall()]
            return {"entities": ents, "links": links}

    def add_dataset(
        self, name: str, sources: str, path: str,
        n_pairs: int, n_dropped_numbers: int = 0, n_dropped_short: int = 0,
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO datasets (name, sources, path, n_pairs,"
                " n_dropped_numbers, n_dropped_short, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (name[:80], sources, path, n_pairs,
                 n_dropped_numbers, n_dropped_short, _now()),
            )
            return int(cur.lastrowid or 0)

    def get_dataset(self, dataset_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM datasets WHERE id = ?", (dataset_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_datasets(self, limit: int = 30, offset: int = 0) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM datasets ORDER BY id DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
            return [dict(r) for r in rows]

    def count_datasets(self) -> int:
        with self._conn() as conn:
            return int(conn.execute("SELECT COUNT(*) FROM datasets").fetchone()[0])

    # ---- 초안 재작성 이력 (DPO 선호쌍 원천 — 덮어쓰기 전 이전본 보존) ----
    def add_draft_history(self, doc_id: int, draft: str) -> None:
        if not (draft or "").strip():
            return
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO draft_history (doc_id, draft, created_at) VALUES (?, ?, ?)",
                (doc_id, draft, _now()))



    def add_quality_report(
        self, doc_id: int, kind: str, note: str, reporter: str
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO quality_reports (doc_id, kind, note, reporter, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (doc_id, kind, note[:1000], reporter, _now()),
            )
            return int(cur.lastrowid or 0)

    def list_quality_reports(
        self, status: str = "open", limit: int = 30
    ) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT q.*, d.filename FROM quality_reports q"
                " JOIN documents d ON d.id = q.doc_id"
                " WHERE q.status = ? ORDER BY q.id DESC LIMIT ?",
                (status, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    def resolve_quality_report(
        self, report_id: int, resolved_by: str, fix_note: str = ""
    ) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "UPDATE quality_reports SET status = 'done', resolved_by = ?,"
                " fix_note = ?, resolved_at = ? WHERE id = ? AND status = 'open'",
                (resolved_by, fix_note[:1000], _now(), report_id),
            )
            return cur.rowcount > 0

    def quality_report_stats(self) -> dict[str, int]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT kind, COUNT(*) FROM quality_reports WHERE status = 'open'"
                " GROUP BY kind"
            ).fetchall()
            open_by_kind = {r[0]: int(r[1]) for r in rows}
            done = conn.execute(
                "SELECT COUNT(*) FROM quality_reports WHERE status = 'done'"
            ).fetchone()[0]
        return {"open": sum(open_by_kind.values()), "done": int(done), **open_by_kind}

    def add_egress_request(
        self,
        requester: str,
        source: str,
        original: str,
        scrubbed: str,
        removed: str,
        verdict: str,
        status: str,
    ) -> int:
        with self._conn() as conn:
            cur = conn.execute(
                "INSERT INTO egress_requests (created_at, requester, source,"
                " original, scrubbed, removed, verdict, status)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (_now(), requester, source, original, scrubbed, removed,
                 verdict, status),
            )
            return int(cur.lastrowid or 0)


    def get_egress_request(self, req_id: int) -> dict | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM egress_requests WHERE id = ?", (req_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_egress_requests(
        self, status: str | None = None, limit: int = 50
    ) -> list[dict]:
        sql = "SELECT * FROM egress_requests"
        params: list = []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        with self._conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def egress_stats(self) -> dict[str, int]:
        """판정·상태별 건수 — /dev 이그레스 모니터링의 집계 원천."""
        with self._conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM egress_requests").fetchone()[0]
            by_status = {
                r[0]: r[1]
                for r in conn.execute(
                    "SELECT status, COUNT(*) FROM egress_requests GROUP BY status"
                ).fetchall()
            }
        return {"total": int(total), **{k: int(v) for k, v in by_status.items()}}

    # ---- 개인정보 마스킹 기록 (절대 규칙 3 감사, pii_audit) ----

    def replace_mask_events(self, doc_id: int, rows: list[dict]) -> None:
        """마스킹 기록 교체 저장 — {entity_type, n, context} 목록.

        원문 값은 받지 않는다(호출자 pii_audit.record_mask_events가 마스킹본
        문맥만 만든다). 빈 목록은 '돌았지만 0건'을 뜻하는 NONE 행 하나로 남겨
        기록 자체가 없는 문서(기능 도입 전 처리분)와 구별한다.
        """
        now = _now()
        if not rows:
            rows = [{"entity_type": "NONE", "n": 0, "context": None}]
        with self._conn() as conn:
            conn.execute("DELETE FROM mask_events WHERE doc_id = ?", (doc_id,))
            conn.executemany(
                "INSERT INTO mask_events (doc_id, entity_type, n, context, created_at)"
                " VALUES (?, ?, ?, ?, ?)",
                [
                    (doc_id, r["entity_type"], int(r.get("n", 0)),
                     (r.get("context") or None), now)
                    for r in rows
                ],
            )

    def list_mask_events(self, doc_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM mask_events WHERE doc_id = ? ORDER BY n DESC, entity_type",
                (doc_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def mask_event_stats(self) -> dict:
        """기록 있는 문서 수·총 치환 건수·유형별 건수·마지막 기록 시각."""
        with self._conn() as conn:
            docs = conn.execute(
                "SELECT COUNT(DISTINCT doc_id) FROM mask_events"
            ).fetchone()[0]
            total = conn.execute(
                "SELECT COALESCE(SUM(n), 0) FROM mask_events"
            ).fetchone()[0]
            by_type = {
                r[0]: int(r[1])
                for r in conn.execute(
                    "SELECT entity_type, SUM(n) FROM mask_events WHERE n > 0"
                    " GROUP BY entity_type ORDER BY 2 DESC"
                ).fetchall()
            }
            last = conn.execute("SELECT MAX(created_at) FROM mask_events").fetchone()[0]
        return {"docs": int(docs), "total": int(total), "by_type": by_type, "last_at": last}

    def mask_events_by_doc(self, limit: int = 300) -> list[dict]:
        """문서별 마스킹 기록 — 유형별 건수·문맥 표본을 문서 하나로 접는다."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT m.doc_id, d.filename, d.doc_type, d.owner, m.entity_type, m.n,"
                " m.context, m.created_at FROM mask_events m"
                " JOIN documents d ON d.id = m.doc_id"
                " ORDER BY m.doc_id DESC, m.n DESC, m.entity_type"
            ).fetchall()
        out: dict[int, dict] = {}
        for r in rows:
            d = out.get(r["doc_id"])
            if d is None:
                if len(out) >= limit:
                    continue
                d = out[r["doc_id"]] = {
                    "doc_id": r["doc_id"], "filename": r["filename"],
                    "doc_type": r["doc_type"], "owner": r["owner"],
                    "by_type": {}, "total": 0, "contexts": [],
                    "created_at": r["created_at"],
                }
            if r["n"] > 0:
                d["by_type"][r["entity_type"]] = int(r["n"])
                d["total"] += int(r["n"])
                if r["context"]:
                    d["contexts"].append(
                        {"entity_type": r["entity_type"], "context": r["context"]}
                    )
        return list(out.values())

    def add_review(self, doc_id: int, opinion: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "INSERT INTO reviews (doc_id, opinion, created_at) VALUES (?, ?, ?)",
                (doc_id, opinion, _now()),
            )

    def get_reviews(self, doc_id: int) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM reviews WHERE doc_id = ? ORDER BY id", (doc_id,)
            ).fetchall()
            return [dict(r) for r in rows]
