# 웹 기안기 단독 설치본 설계

AURA 의 웹 한글 기안기 부분(문서함·기안기 편집·칸 단위 공동 편집·에이전트 편집 도구)을 AURA 없이 따로 설치해 쓰게 하는 구조를 적는다.
대상은 세 경우다. 웹 기안기와 에이전트 편집만 쓰려는 사람, 다른 플랫폼에 웹 기안기만 붙이려는 기관, MCP 로 문서함과 편집 도구를 부르려는 도구(Claude Code 등).

## 한컴 웹기안기 사용 허가

편집 엔진(webhwpctrl: 한컴 필터·편집기 서버와 `/webhwpctrl/` 아래 스크립트)은 한컴의 제품이다. 단독 설치본에는 한컴 파일을 넣지 않는다.
설치본은 우리 코드만 담고, 설치하는 기관이 따로 사용 허가를 받은 한컴 웹기안기 서버의 주소를 설정에 적는다.
한컴 웹기안기 사용 허가는 설치하는 기관이 따로 확인한다. 묶음 만들기(아래 「묶음」)는 `webhwpctrl` 이름이 든 경로와 `data/` 를 넣지 않는다.

## 지금 코드의 구성

모듈 목록은 import 를 읽어 정했다(함수 안에서 늦게 부르는 import 포함). 모두 `src/zzaimy/app/` 아래다.

| 묶음 | 모듈 | 하는 일 |
|---|---|---|
| 저장·권한 | webhwp | 문서함 디렉터리(`documents/기안기/<부서>/<폴더>`), 파일 장부(files 표 kind=webhwp, 설정 `webhwp_meta:<id>`), 저장할 때 앞 판 `.판/` 에 남기기(10분 간격, 30개), 휴지통, 구조 잠금, 기안기 서버 주소(`ZZAIMY_WEBHWP_URL`) |
| 화면·프록시 | webhwp_routes, webhwp_export_routes, webhwp_live_routes, webhwp_static_cache | 문서함 화면(/hwp), 편집 화면(/webhwpctrl/aura-edit), 올리기·내려받기·폴더·복사·지우기, 다른 형식 내려받기, 기안기 서버 프록시(/webhwpctrl/), 편집기 정적 파일 캐시 |
| 공동 편집 | webhwp_coedit, webhwp_coedit_routes, webhwp_paras | 칸(누름틀)마다 임대·판 번호·충돌 사본·알림 줄(SSE), 칸 밖 문단을 칸으로 감싸기 |
| 문서 구조 읽기·쓰기 | webhwp_fields, webhwp_write, webhwp_flow, webhwp_style, webhwp_blocks, webhwp_breaks, webhwp_merge, webhwp_native, webhwp_bins, webhwp_dress, webhwp_profile, webhwp_lint, level_ladder, diagram, table_sums, table_styles | 필드 목록·값 넣기, 마크다운 본문을 한글 문단·표로, 표 모양, 도식 그림, 표 합계 셈, 품질 점검 |
| 편집 도구 | webhwp_edit_ops | 표 만들기·고치기·페이지 설정·쪽 번호·글 바꾸기 등 파일 도구 목록(TOOLS)과 실행부 EditTools, 구조 보기(form_map, table_view, list_tables) |
| 에이전트 | webhwp_agent (HwpTools), doc_agent | 작업본 하나 위에서 도는 쓰기 도구(hwp_fields·hwp_fill·hwp_write·hwp_tables·hwp_style)와 수치 관문(numbers_gate·gate), 에이전트 걸음 루프 |
| 변환·양식 | webhwp_convert, webhwp_export, webhwp_templates, webhwp_form_create, webhwp_drive | hwp → hwpx(기안기 필터 서버), 다른 형식 내려받기, 공통 양식, 양식 만들기, 구글 드라이브 잇기 |

정적 파일은 `static/` 의 hwp-box.js·hwp-box.css·aura-finder.*·aura-session.js·editor-cache.js·webhwp-wrapper.js·webhwp-collab.*·webhwp-agent-runner.js·paper-toc.js,
화면 틀은 `templates/hwp.html`·`hwp_edit.html` 이다. webhwp-wrapper.js 는 한컴 API 를 부르는 우리 어댑터이고 한컴 파일이 아니다.

## AURA 본체에 기대는 곳

| 기대는 것 | 쓰는 곳 | 단독 설치본에서 |
|---|---|---|
| db.Database(설정 표·files 표·projects 표, SETTING_HOOKS) | 거의 모든 모듈 | 같은 클래스를 저장 폴더의 SQLite 파일로 연다. 문서 반입(documents) 표는 비어 있다 |
| 계정 표(accounts.json, role·dept·pw_hash·salt) | webhwp_routes._depts, access_policy.extra_depts, people.display_name | 같은 꼴의 accounts.json 을 저장 폴더에 둔다. role 은 `dev`(관리자)·`staff`(사용자) 둘만 |
| 요청 상태(request.state.user·role·dept) | webhwp_routes 의 모든 권한 검사 | 단독 앱의 로그인 단계가 같은 이름으로 채운다 |
| app.state.templates·ctx·data_dir·accounts | webhwp_routes 화면 | 단독 앱이 같은 이름으로 둔다. 화면 틀 base.html 만 단독 앱 것으로 바꿔 끼운다(템플릿 찾는 순서) |
| access_policy·project_access(프로젝트 공유) | webhwp_routes._access·work_projects | 그대로 둔다. 단독 설치본에는 프로젝트가 없어 부서·내 폴더 규칙만 남는다 |
| user_admin.known_depts, rag_spaces | 관리자의 부서 목록 | 계정 표의 부서에서 나온다 |
| generate.client(VllmClient), llm_budget, delegate | 에이전트·양식 만들기 | OpenAI 호환 서버 주소를 설정에서 받는다 |
| claude_bridge(내 Claude 구독 연결) | 모델 호출 감싸개 | 같은 모듈과 경로(/api/claude-bridge/next·result)를 그대로 쓴다 |
| verify.numbers(수치 대조) | 수치 관문 | 그대로 쓴다 |
| ingest.gdrive*, archive, past_forms | 드라이브 잇기·문서함 원본·지난 서식 | 모듈은 함께 실리지만 단독 설치본 화면에서는 구글 드라이브 칸을 감춘다 |

## 이음매

단독으로 돌리려면 세 자리를 바꿔 끼울 수 있어야 한다. 이번 단계에서는 코드를 쪼개지 않고 AURA 와 같은 이름의 자리를 단독 앱이 채우는 방식으로 했다.

- 저장: `webhwp.add/save/browse/trash` 는 `data_dir` 와 Database 하나만 받는다. 단독 앱은 저장 폴더를 data_dir 로 넘긴다. 문서는 `<저장 폴더>/documents/기안기/<부서>/...`.
- 인증: webhwp_routes 는 `request.state.user·role·dept` 만 본다. 단독 앱은 세션 쿠키(이름 zz_session, 기안기 서버로 넘기지 않는 이름)로 이 셋을 채운다.
  MCP 는 계정마다 만든 열쇠(서버에는 해시만)로 같은 셋을 채운다.
- LLM: 에이전트는 `doc_agent.run(client, …)` 에 연결을 받는다. 단독 앱은 설정의 OpenAI 호환 주소·모델로 VllmClient 를 만들고,
  요청한 사람이 내 Claude 연결을 켰으면 `claude_bridge.acting_as` 로 감싸 그 사람의 Claude Code 로 보낸다.

## 단독 앱

`src/zzaimy/webhwp_standalone/` 에 둔다. 기존 라우터(webhwp_routes·webhwp_coedit_routes·webhwp_live_routes·webhwp_export_routes·claude_bridge_routes)를 그대로 붙이고 새로 만드는 것은 다음뿐이다.

- 로그인·로그아웃, 계정 파일(accounts.json, AURA 와 같은 해시)
- 설정 화면(/settings): 기안기 서버 주소, 저장 폴더(읽기만, 시작 인자로 정함), 계정(관리자), LLM 연결(관리자: OpenAI 호환 주소·모델·열쇠), 내 연결(MCP 열쇠·내 Claude 구독 열쇠와 범위)
- 판 목록·내려받기(/api/hwp/{id}/versions, /hwp/{id}/version)
- 에이전트 요청(/api/hwp/{id}/agent): 작업본 하나에 HwpTools·EditTools 도구로 doc_agent 루프를 돌린다
- MCP(/mcp)

실행: `python -m zzaimy.webhwp_standalone --data <저장 폴더> --editor-url <한컴 웹기안기 서버 주소>`. 처음 실행하면 관리자 계정을 만들고 임시 비밀번호를 한 번 보인다.
설정은 `<저장 폴더>/webhwp.json`(열쇠 값은 화면에 다시 보이지 않는다).

## MCP

JSON-RPC 2.0 요청-응답 꼴(initialize·ping·tools/list·tools/call, 알림은 202). 계정 열쇠는 설정 화면에서 만들고 해시만 둔다.
도구는 `src/zzaimy/app/webhwp_mcp.py` 한 곳에 두고 단독 앱과 AURA 의 /mcp 가 함께 쓴다. 권한은 화면과 같은 함수(webhwp_routes._depts·_access·_writable)로 가린다.

| 도구 | 하는 일 |
|---|---|
| hwp_places | 내가 쓰는 부서 폴더·내 폴더 |
| hwp_browse | 폴더 하나의 하위 폴더·문서 |
| hwp_search | 이름으로 문서 찾기 |
| hwp_read | 문서 글, 필드(칸·절)와 채움 상태, 구조(절마다 표), 표 하나의 칸 |
| hwp_versions | 남은 앞 판 목록 |
| hwp_download / hwp_upload / hwp_make_folder | 파일 내려받기·올리기(base64), 폴더 만들기 |
| hwp_fill / hwp_write | 칸 값 넣기, 절 본문 쓰기(HwpTools.fill·write) |
| hwp_edit | 파일 편집 도구(EditTools.run: 표 만들기·고치기·페이지 설정·쪽 번호·글 바꾸기 등) |

쓰기 도구는 에이전트와 같은 실행부를 거친다. 수치 관문의 근거는 호출에 함께 준 `evidence` 글과 작업본 글이며, 근거에 없는 수치는 넣지 않고 까닭을 돌려준다.
고칠 수 없는 문서(잠긴 공통 양식, 읽기만 공유, 다른 사람이 구조 잠금을 쥔 문서)는 쓰기 도구가 거절한다.

## 묶음

개발 현황의 「배포」 탭이 묶음(zip)을 만든다. 시작 모듈(단독 앱·위 라우터·에이전트)에서 import 를 따라 닿는 우리 모듈만 담고,
화면 틀·정적 파일은 단독 앱이 쓰는 것만 담는다. `data/`·`.env*`·`webhwpctrl` 경로는 넣지 않는다. 모듈 목록은 요청 때마다 다시 센다.

## 남은 일

- AURA 본체 모듈(프로젝트·반입 등)이 import 로 함께 실린다. 진짜로 떼어 내려면 저장·인증·LLM 이음매를 함수 인자로 바꾸는 정리가 더 필요하다.
- 단독 설치본의 에이전트는 문서 하나에 대한 요청만 받는다. 근거 찾기(RAG)는 없고, 수치는 요청 글·작업본 글에서만 근거를 찾는다.
- 한컴 웹기안기 서버 설치·사용 허가는 설치하는 기관의 몫이다.
