# 문서 작성 시험 묶음

빈 양식·근거·시험 요청·정답을 한 폴더에 넣어 두면 운영 플랫폼에서 문서 작성을 처음부터 끝까지 돌리고 정답과 견준다(11-10). 정답에서 빈 양식과 시험 요청을 만드는 일은 담당자가 하고, 이 도구는 돌리기와 견주기만 한다.

## 폴더

`data/eval_sets/<이름>/` (data/ 는 git 에 올라가지 않는다. 틀은 scripts/eval_set_template)

- `blank.hwpx` 빈 양식
- `evidence/` 근거 파일(공고·기본계획 등), 빈 양식과 함께 새 프로젝트에 올린다
- `prompts.txt` 한 줄에 한 요청, 차례대로 같은 대화에 보낸다. `#` 줄은 메모, 앞에 `[꼼꼼]` 이면 답변 깊이 꼼꼼하게
- 또는 `prompts/` 폴더: 파일 하나(.txt·.md, 이름 차례)가 요청 하나다. 표·여러 줄이 든 긴 요청에 쓴다(있으면 prompts.txt 보다 먼저)
- `answer.hwpx` 또는 `answer.pdf` 정답
- `meta.json` (선택) `{"project": "프로젝트 이름", "sector": "grant"}`

## 명령

```
python scripts/225_eval_set_run.py data/eval_sets/특성화2026 --init
AURA_EVAL_PW=… python scripts/225_eval_set_run.py data/eval_sets/특성화2026 --user <시험 계정> --compare --episodes-ssh <계정>@<운영 서버>
```

계정은 시연 계정 말고 시험 계정을 쓴다. 비밀번호는 환경 변수로만 준다(인자·기록·저장소에 남기지 않는다). 새 프로젝트를 만들어 쓰므로 기존 문서는 건드리지 않는다. 나눠 돌리기: `--steps 1-4`(그 차례만), `--project-id N --session M`(만든 프로젝트·대화에 이어서), `--snapshots`(요청마다 작업본 사본 turn_NN.hwpx). 비교만 다시 하려면 `python scripts/226_eval_set_compare.py data/eval_sets/특성화2026`.

## 결과 읽기

`runs/<시각>/` 에 result.hwpx(대화의 지금 작업본), run.json(요청마다 걸린 시간·시간 초과·답 머리), messages.json, episodes.jsonl(걸음 기록), report.md·score.json.

report.md 는 정답 절마다 결과 절을 제목 열쇠(번호·기호 뗀 글자)로 맞춰 이렇게 센다. 모두 기계 산출이고 모델 채점은 없다.

- 채움: 「확인 필요」를 뺀 본문이 30자 이상인 절
- 수치 맞음: 정답 절의 수치(금액·인원·비율·연도, 단위째) 가운데 결과 같은 절에 나온 것
- 근거 밖 수치: 결과에만 있고 정답·근거 어디에도 없는 수치(지어낸 수치 의심, 눈으로 확인)
- 확인 필요: 결과 절의 「확인 필요」 수
- 글 겹침: 정답 절 글의 3글자 묶음이 결과 절에 나온 비율
- 표 칸: 머리줄을 뺀 표 칸 가운데 글이 있고 「확인 필요」가 아닌 칸

## 되풀이된 실패 유형과 막는 장치

결과보고서 시험(41~48차)에서 같은 꼴로 되풀이된 실패다. 유형마다 막는 장치와 회귀 시험을 둔다. 새 실패가 나오면 여기에 한 줄 더하고 시험부터 만든다.

| 유형 | 본 차수 | 원인 | 막는 장치 | 회귀 시험 |
|---|---|---|---|---|
| 근거 행이 장부에서 비워짐 | 43·44 | 근거 금액을 단위 바꿔(2,100) 또는 글꼴만 달리(2,100,000원) 적으면 문서에 그대로 없다고 비움 | 수로 읽어 인용 줄의 같은 수 글자로 둠(단위 항목은 단위만큼 곱한 수도) | test_fact_ledger: keeps_value_converted_to_item_unit, keeps_same_number_written_differently |
| 다른 항목 값이 섞임 | 45 | 「지역 기관 1곳」 이 집행액(천원) 으로 모임 → 합계 51,600,001 | 항목 괄호 단위와 값 단위 갈래가 다르면 비움 | test_fact_ledger: blanks_value_with_other_unit_kind |
| 두 표 합이 다른데 둘 다 맞다고 둠 | 41~45 | 분기별 표에 운영위원회 15명이 섞임. 에이전트가 「다른 대상」 으로 판단 | 차이를 만드는 기록 묶음·거르기 인자, 지난 문서에서 두 표 합이 같았다는 알림(비우기 전 수 칸 past_cells) | test_review_total_mismatch |
| 채운 칸을 덮어씀 | 45 | 행 이름 칸 필드는 그 행 첫 값 칸이라 달성치·구성비가 목표치·집행액을 덮음 | 값이 든 칸은 hwp_fill 로 덮지 않고 같은 행 빈 열의 set_cells 인자를 보임, 덮은 값은 관찰에 적음 | test_report_round45 |
| 되돌리기가 관문에 막힘 | 45 | 앞 요청에서 넣은 값이 이번 요청 근거에 없음 | 요청 시작 때 작업본 글을 수치 관문 근거에 넣음(같은 작업본일 때만) | test_report_round45 |
| 다른 행을 고치고 몰랐음 | 45 | set_cells start 를 한 행 잘못 짚음, 결과는 「칸 1개에 값을 넣었다」 뿐 | 4칸 이하 고침은 행 이름·열 머리·옛 값→새 값을 결과에 | test_webhwp_edit_ops: set_cells_reports_row_label_of_changed_cell |
| 후보를 보고도 넘어감 | 45 | 다시 읽기 후보 여럿 가운데 다른 것만 고치고 마침 | 앞 다시 읽기와 같은 후보에 표시 — 고치거나 finish 글에 그대로 둔 까닭을 적게 함 | test_report_round45: repeated_review_issue_is_marked |
| 지난해 표 밖 줄이 빠짐 | 41~45 | 절을 맡겨 막힌 뒤 표만 남기고 마쳐 「총 집행액은 …원으로 집행률은 …%이다」 가 없음 | 지난 문서 수 든 줄(past_lines)을 적어 두고 그 제목 아래 글이 비었고 수 앞 이름이 문서에 없으면 후보로 보임 | test_report_round45: missing_past_line_is_named |
| 단위 열에 원 금액 | 41 | 집행액(천원) 열에 11,400,000 | 넣은 자리 알림에 그 열 단위로 고친 인자 | test_review_total_mismatch: fill_into_thousand_won_column_offers_fix |
| 양식 설계가 갈래 표준 꼴을 빠뜨림 | 양식 시나리오 1128f | 기안문을 자유롭게 설계해 관련·붙임·끝 빠짐(기준 절 2~3/5) | 같은 갈래 학교 공통 양식(OFFICIAL·GRANT)의 절 차례·작성 규칙을 설계 재료에 참고로 | test_report_round45: common_skeleton_for_draft_request |
| 값 항목 없이 검색 몇 건을 손으로 더함 | 46 | 「성과」(지표 이름)만 모아 「실적」 열에 맞는 수 항목이 장부에 없자 검색에 걸린 두 문서 값을 더해(49+38=87) 넣음 | 행 이름은 장부 값과 맞는데 열 머리에 맞는 수 항목이 없으면 collect_facts {items:[행 머리, 값 열]}·aggregate_facts 권유(모은 뒤·확인 필요 넣을 때) | test_fact_ledger: rows_match_but_value_item_missing_suggests_collect |
| 표끼리 합 어긋남을 끝에야 봄 | 46 | 분기 표를 쓰는 걸음엔 몰랐고 끝 다시 읽기 후보는 넘어감 | set_cells 결과에 머리가 같은 다른 표와의 합 어긋남(거르기 인자 포함)을 붙임 | test_report_round46: table_total_issue_names_written_table |
| 쓰지 않은 값을 채웠다고 보고 | 46 | 「합계 51,600천원을 채웠다」 고 마쳤지만 작업본엔 없음 | finish 글의 쉼표·소수점 수가 작업본에 없으면 한 번 돌려보냄(천원·만원 환산 허용) | test_report_round46: finish_figure_not_in_doc_is_named |
| 다른 항목 이름의 한 낱말로 값을 비움 | 47·48 | 48차 B 기본은 「운영일 | 2026년 11월 10일」 의 「운영」 을 「운영 횟수」 로 보아 날짜를 모두 비움(분기 참석자 0). 47차는 지출 표 「지역 역사 탐방 강좌 | 850000」 의 「지역」 을 다른 항목 「지역 기관 연계」 로 보아 홍보비 850,000 을 비움 → 9,800→8,950 | 여러 낱말 항목은 낱말이 모두 값 앞에 있어야 그 항목 이름으로 봄(_label_clash) | test_review_total_mismatch: label_clash_needs_all_words_of_other_item, label_clash_keeps_date_after_unit_label_sharing_one_word |
| 손셈 비율이 막히자 확인 필요로 남김 | 48 | 후속 요청에서 「집행률 42.3%」(50,750÷120,000)를 손으로 셈해 관문에 막히고 「확인 필요」 로 끝냄 | 막힌 비율이 같은 줄 근거 수 ÷ 근거 총액과 같으면 aggregate_facts base 인자를 관찰에 보임 | test_report_round46: ratio_hint_names_aggregate_base_for_hand_computed_rate |
| 앞 표 칸 글자를 다른 항목 이름으로 봄 | 49 | 지출 표 「학습 설계 상담 주간 · 2100000」 의 「상담」 을 앞서 모은 항목 「상담 건수」 로 보아 운영비·홍보비 두 행 금액을 비움(세목 합 22,700→20,600·9,800→6,500) | 이름 맞부딪침은 표 칸이면 그 칸 안 글만 본다(앞 칸은 다른 열의 자료) | test_review_total_mismatch: label_clash_ignores_previous_table_cell |
| 단위가 다른 열에 들어간 값 | 49 | 분야별 표 칸 필드가 「활동 수」 열이라 참여 인원 24명·183명이 그 열에 들어가고 「참여 인원(명)」 열은 빔(넣은 자리는 보였으나 고치지 않음) | 값 단위가 열 머리에 없고 같은 행 빈 열 머리 괄호에 그 단위가 하나 있으면 옮길 set_cells 인자를 관찰에 보임 | test_report_round46: unit_column_move_suggests_column_with_same_unit |
| 한 문서의 같은 실적을 두 번 더함 | 50 | 결과서가 「상담 44건을 진행하였다」·「달성치에 44건으로 반영한다」 두 문장에 적어 두 기록이 되고 학습 상담 153건(정답 109) | 같은 문서의 다른 기록에 값이 모두 들어 있는 기록(부분집합)은 한 번만 더함, 표 행 근거는 제외 | test_fact_ledger: subset_record_from_same_document_counts_once |
| 달 행에 기록 하나의 값만 | 51 | 월별 표 10월에 매칭 데이 52명만 적어 경진대회 33·박람회 2 가 빠짐(정답 87) — 값이 근거에 있어 관문이 못 잡음. 「10월」 을 0월로 읽던 달 읽기 버그도 함께 | 표를 넣은 뒤 달 행 값이 그 달 기록 하나와 같고 달 합이 더 크면 달로 묶는 부르기와 합을 보임 · _mnum 두 자리 달 | test_fact_ledger: partial_month_row_points_to_month_sum |

아직 막지 못한 것:
- 공동 편집 중 새 문단이 칸으로 감싸지며 커서가 튀는 문제(11-26 시연 ②) — 편집기 화면 시험(tests/coedit_view_browser.mjs)으로 재현부터.
- 알림을 받고도 분기별 표를 고치지 않고 끝내는 판단(45차 B 한번에·짧게) — 되풀이 표시를 넣었다. 47차에서 효과를 본다.

시험을 돌리는 쪽의 규칙:
- 배경 실행은 띄운 뒤 1분 안에 로그 첫 줄(배포 시도)이 생겼는지 본다. 맥에는 setsid 가 없다(11-29: 46차가 30분 동안 시작되지 않음).
- 운영 DB 읽기는 경로가 있는지 먼저 확인하고 읽기 전용으로 연다. 없는 경로를 주면 sqlite 가 빈 파일을 만들어 다음 배포가 「커밋하지 않은 변경」 으로 멈춘다(11-29: 저장소에 생긴 「None」).
