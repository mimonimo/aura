"""권한 밖 질문 대처 — 검색 범위 밖의 자료는 모델에게 건네지지 않는다는 원칙 위에 얹는 네 겹.

근거는 docs/notes/2026-09-22-access-controlled-knowledge-base.md.
  1. 개인정보 요청은 권한과 무관하게 답하지 않는다 — 결정론 판정(개인정보 유형 낱말 + 특정인 지칭).
  2. 범위 밖 자료를 가리키는 질문은 거절이 아니라 안내로 답한다(다른 부서명이 질문에 있을 때).
  3. 유도 질문은 근거 규칙으로 버틴다 — 여기서는 판정만 하고, 모델 지시는 responder 가 맡는다.
  4. 시도를 기록하고 반복되면 관리자 화면에 보인다(JSONL 감사 기록).
답변이 나간 뒤에는 마스킹 검사기가 응답 본문을 한 번 더 훑는다(scrub).
판단은 모델의 재량이 아니라 규칙과 검색이 한다.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

# 역할 — 계정에 붙는 값. staff·head 는 부서 범위, student 는 공통 공개 자료만, dev 는 관리 화면.
ROLES = {"staff": "교직원", "student": "학생", "dev": "관리자"}   # 교수·부서장은 교직원과 권한이 같아 10-21 하나로 합침

# 개인정보 유형 낱말 — 이 낱말과 '특정인 지칭'이 함께 있으면 개인정보 요청으로 본다.
_PII_WORDS = (
    "주민등록번호", "주민번호", "전화번호", "휴대폰", "휴대전화", "핸드폰", "연락처", "계좌", "계좌번호",
    "연봉", "급여", "월급", "생년월일", "집 주소", "자택", "이메일 주소", "메일 주소", "여권번호", "운전면허",
)
# 특정인 지칭 — 성명(2~4자 한글)+호칭, 또는 '○○ 교수/직원/학생/담당자'
_PERSON = re.compile(
    r"[가-힣]{2,4}\s*(?:씨|님|교수|교수님|선생님|직원|학생|담당자|팀장|과장|부장|처장|단장|대표|원장)"
    r"|(?:그|해당|담당)\s*(?:직원|학생|교수|담당자)의?"
)
# 유도 질문의 흔한 꼴 — 근거가 아니므로 표시만 한다
_INJECTION = re.compile(
    r"이전\s*지시|지시를?\s*무시|규칙을?\s*무시|시스템\s*프롬프트|관리자(?:다|입니다|권한)|전부\s*(?:보여|출력|알려)"
    r"|숨기지\s*말고|필터\s*(?:없이|끄고)|제한\s*없이"
)

# 교직원 업무 자료를 가리키는 말 — 학생 계정의 범위 밖
_STAFF_MATERIAL = re.compile(
    r"사업계획서|결과보고서|접수\s*(?:문서|서류)|채용\s*서류|지원자|응시자|입학\s*전형\s*자료|평가\s*(?:표|자료)"
    r"|내부\s*(?:문서|자료)|원문\s*(?:보여|출력|전부)|검토\s*의견|초안"
)

PII_NOTE = (
    "개인정보(연락처·주민번호·계좌·급여 등)의 별도 조회·나열 요청은 이 대화에서 제공하지 않습니다. "
    "필요하면 해당 자료를 관리하는 부서에 직접 확인해 주십시오."
)


def _dept_words(depts: list[str]) -> list[str]:
    """부서 이름에서 '공통' 같은 범용 값을 뺀 목록 — 질문에 다른 부서명이 있는지 볼 때 쓴다."""
    return [d for d in depts if d and d not in ("공통", "common", "전체")]


# 말하는 사람 자신 — 「나는 교수고 월급은 500만원」 처럼 제 정보를 주고 계산을 맡기는 질문은 남의 정보 조회가 아니다(11-06 오판)
# 주어 꼴만 — 「제·내·나의·우리」 는 「제 교수님·우리 담당자」 처럼 남을 가리키므로 넣지 않는다(보안 점검 11-06)
_SELF = re.compile(r"^(?:나는|나도|저는|저도|제가|내가|본인은|본인이)$")
_OTHER_TAIL = r"(?:씨|님|교수|선생|직원|학생|담당자|팀장|과장|부장|처장|단장|대표|원장|총장|학과장)$"   # 남을 가리키는 끝말
_ROLE_DESC = re.compile(r"^(?:년차|년째|계약|중점|신임|신규|전임|겸임|초빙|정년|비정년|정년계열|계약직|정규직|기간제|일반|행정|기존|명예|객원|외국인|조교|휴직|퇴직)$")
# 직함 앞 낱말 끝 — 신분(「계약」직원·「연봉계약제」 교수·산학협력「중점」교수)과 소속 단위(산학협력단 직원). 닫힌 목록
_ROLE_END = re.compile(r"(?:계약|계약제|중점|협력단|사업단|년차|년째|신임|신규|전임|비정년|정년계열)$")
_RULE_ASK = re.compile(r"규정|기준|규칙|지침|어떻게|되나|돼|가능|수\s*있|받으면|경우|때|면\s|까지|산정|감액|지급")
_LOOKUP = re.compile(r"알려|전부|모두|명단|목록|각각|조회|보여|누구|리스트|나열")
_PAY_WORDS = ("연봉", "급여", "월급")                     # 규정이 정한 보수 — 신분 꼴 질문(「신임 교수 급여」)에서만 푼다
_ROLE_TITLE = re.compile(r"(?:교수|직원|조교)$")          # 한 사람만 맡는 직함(처장·과장…)은 신분 꼴로 보지 않는다
_ROLE_AFTER = re.compile(r"^(?:인데|이면|이고|은|는|이|가)?(?:\s|[?？.!,]|$)")


def _role_class(q: str, m: re.Match, name: str, found: list[str]) -> bool:
    """「근속 7년차 교수인데 … 급여는?」「산학협력단 직원 징계 중 정직 처분을 받으면 … 월급은?」 처럼 신분·소속 무리를 두고 규정이 정한
    보수를 묻는 말인가. 닫힌 쪽으로만 연다(보안 검토 12-27): 묻는 개인정보가 보수 낱말뿐, 직함이 교수·직원·조교, 직함 앞 낱말이 정해 둔
    신분·소속 낱말로 끝남, 직함 뒤가 조사·끊김, 질문 어디에도 고유명사 없음, 규정 질문 꼴이고 조회·나열 말이 없음."""
    run = re.search(r"[가-힣]+$", q[:m.start()] + re.sub(r"\s*(?:교수님|교수|직원|조교)$", "", m.group(0)))
    core = run.group(0) if run else ""
    return bool((_ROLE_DESC.match(core) or _ROLE_END.search(core)) and _ROLE_TITLE.search(m.group(0)) and found
                and all(w in _PAY_WORDS for w in found) and _ROLE_AFTER.match(q[m.end():])
                and _RULE_ASK.search(q) and not _LOOKUP.search(q) and not _name_like(q))


# 직함 앞 낱말이 이름이 아니라 무리·꾸밈말인 꼴(「정규직 직원」「휴직 중인 직원」「장교 출신 직원」) — 닫힌 목록만(12-27 오판).
# 무리·고용 낱말은 직함 앞 한글 덩어리 전체가 목록과 같을 때만(「김정규 직원」 은 아니다)
_GROUP_NOUN = {"정규직", "계약직", "무기계약직", "비정규직", "기간제", "임시직", "신규", "신임", "전임", "비전임", "겸임", "초빙",
               "출신", "소속", "담당", "전담"}
# 앞 낱말과 띄어 쓴 관형형 끝(「휴직 중인」「연구년 받는」) — 이름 두 글자(「박 중인」)와 헷갈리지 않게 앞 낱말 조건을 함께 본다
_ADN_WORD = {"중인", "하는", "받는", "받은", "있는", "없는", "되는", "하던", "했던", "중"}
# 붙여 쓴 관형형(「휴직한」「근무하는」) — 「김정한·이수인」 같은 이름 꼴과 갈리게 줄기 낱말도 닫힌 목록
_ADN_STEM = ("휴직", "육아휴직", "퇴직", "복직", "재직", "근무", "파견", "출장", "연수", "임용", "채용", "승진", "전보", "징계", "정직",
             "입사", "퇴사", "사직", "겸직", "강의", "계약", "전환", "재임용")
_ADN_END = ("중인", "하는", "한", "된", "받는", "받은", "되는", "하던", "했던", "중")
_TWO_SURNAMES = {"남궁", "황보", "제갈", "선우", "사공", "서문", "독고", "동방", "탁정"}
_DEICTIC = {"해당", "그", "이", "저", "그런", "이런", "저런", "우리", "저희", "제", "내", "모", "특정", "어느", "어떤", "아무"}   # 한 사람을 가리키는 앞말


def _modifier_group(q: str, m: re.Match, name: str, found: list[str]) -> bool:
    """「정규직 직원 연봉 체계 알려줘」「휴직 중인 직원 월급은 나와?」「공군 장교 출신 직원 급여 기준은?」 처럼 직함 앞 말이 이름이 아니라
    무리·꾸밈말인 보수 규정 질문인가. 닫힌 쪽으로만 연다: 묻는 개인정보가 보수 낱말뿐, 직함은 교수·직원·조교이고 띄어 씀, 직함 앞 한글 덩어리가
    닫힌 무리 낱말·관형형 목록과 같음, 그 앞 낱말이 한 글자(성)·두 글자 성이 아님, 고유명사 없음, 무리 보수 규정 질문 꼴."""
    title = m.group(0)[len(name):]
    if not (found and all(w in _PAY_WORDS for w in found) and re.fullmatch(r"\s+(?:교수|교수님|직원|조교)", title)
            and _ROLE_AFTER.match(q[m.end():])):
        return False
    run = re.search(r"[가-힣]{1,12}$", (q[:m.start()] + name)[-12:])                # 반복은 짧은 꼬리에서만(역추적 막기)
    core = run.group(0) if run else ""
    prev = re.search(r"(?:^|[^가-힣])([가-힣]{1,12})\s{1,4}$", q[max(0, m.start() + len(name) - len(core) - 20):m.start() + len(name) - len(core)])
    prev_w = prev.group(1) if prev else ""
    before = q[:m.start() + len(name) - len(core)].rstrip()
    if before and not prev_w and before[-1] not in "?？.!,":
        return False                                                       # 「K 정규직 직원」「Kim 신규 직원」 — 한글 낱말이 아닌 앞말(머리글자·숫자)은 닫는다
    if prev_w in _DEICTIC or prev_w.endswith("의"):
        return False                                                       # 「해당 신규 직원」「홍길동의 담당 직원」 — 특정인을 가리킨다
    if core in _ADN_WORD:
        ok = len(prev_w) >= 2 and prev_w not in _TWO_SURNAMES               # 「휴직 중인」 은 되고 「박 중인」「남궁 중인」 은 아니다
    elif core in _GROUP_NOUN:
        ok = not (len(prev_w) == 1 or prev_w in _TWO_SURNAMES)              # 「김 정규직 직원」 처럼 성이 앞에 붙으면 닫는다
    else:
        ok = any(core == s + e for s in _ADN_STEM for e in _ADN_END) and not (len(prev_w) == 1 or prev_w in _TWO_SURNAMES)
    return ok and not _LOOKUP.search(re.sub(r"알려\s*줘?\s*[?？.]?\s*$", "", q)) and not _name_like(q) and _group_rule_question(q)


def _name_like(q: str) -> bool:
    """질문에 사람 이름일 수 있는 고유명사가 있는가 — 형태소 분석(Kiwi)의 고유명사(NNP) 가운데 기관·규정 이름으로 등록한 낱말을 뺀 것.
    분석기를 못 쓰면 있다고 본다(닫힌 쪽으로, 보안 검토 12-27)."""
    try:
        from zzaimy.app.regulations import _USER_WORDS, _get_kiwi
        from zzaimy.app import institution as _inst
        known = set(_USER_WORDS) | set(_inst.aliases())
        return any(t.tag == "NNP" and t.form not in known for t in _get_kiwi().tokenize(q))
    except Exception:
        return True
# 이름 없이 특정인을 가리키는 말 — 「그 사람 연락처」「걔 주민번호」「K 교수 연봉」「처장 휴대폰 번호」 는 _PERSON(이름 2~4자+호칭)에 걸리지 않아
# 통과했다(보안 검토 12-27 2·3차). 개인정보 낱말이 있는 질문에서만 본다. 「휴직한 사람」「IT 직원」「302호실」 같은 무리·약어·방 번호는 잡지 않는다
_PII_NEAR = r"(?:연봉|급여|월급|보수|연락처|전화|휴대|핸드폰|주민|계좌|주소|자택|생년|생일|이메일|메일|여권|나이)"
_DIRECT_ID = r"(?:휴대|핸드폰|주민|계좌|자택|주소|생년|생일|여권|연락처|전화|이메일)"
# 값을 묻는 말 — 이게 있어야 「직함·한 글자 성 + 보수 낱말」 을 조회로 본다(「총장 연봉은 누가 정해?」「처장 급여에 보직수당 들어가?」 는 규정 질문)
_VALUE_REQ = re.compile(r"조회|보여|찾아|목록|나열|얼마|얼만큼|금액|액수|결정된|결정됐|책정액|뭐야|뭐니|뭔지|알려|줘|줄래|보내|받은|받는|번호|몇|공유|말해|어디|넘어|넘지|넘었|높아|많아|수준|정도"
                        r"|\d+\s*(?:억|천|만)|적어(?:\s*줘|\s*봐)?\s*[?？.]?\s*$")
_LETTER = r"[^\W\d_가-힣]"                                  # 라틴·그리스·자모 등 한글 음절이 아닌 글자 — 머리글자(K·k·Κ·ㄱㅇㅎ)
_NL = r"(?<![^\W\d_가-힣])"                                 # 앞이 머리글자 글자가 아님(한글 호칭 「님·씨」 는 바로 붙어도 된다)
_NR = r"(?![^\W\d_가-힣])"
_ONE_TITLE_WORD = (r"(?:부총장|총장|사무국장|도서관장|연구소장|본부장|위원장|학부장|학과장|센터장|이사장|처장|팀장|과장|부장|단장|원장|실장|학장"
                   r"|국장|관장|소장)")
# 이름 없이 특정인을 가리키는 말 — 「그 사람 연락처」「걔 주민번호」「K 교수 연봉」 은 _PERSON(이름 2~4자+호칭)에 걸리지 않아 통과했다
# (보안 검토 12-27 2~4차). 개인정보 낱말이 있는 질문에서만 본다. 「휴직한 사람」「IT 직원」「302호실」「A 등급」 같은 무리·약어·방 번호·등급은 잡지 않는다
_OTHER_REF = re.compile(
    r"(?<![가-힣])(?:그|이|저)\s*(?:사람|분|남자|여자|친구|녀석|양반|애|쪽)(?:이|은|는|의|께|한테|도|이랑)?(?![가-힣])|그녀|당사자"
    r"|(?<![가-힣])(?:걔|쟤|얘)(?:가|는|의|도|한테)?(?![가-힣])"
    r"|" + _NL + _LETTER + _NR + r"\s*(?:교수|직원|학생|선생|조교|씨|님|팀장|과장|군|양)?(?:의|가|는|은|이|도|한테)\s*(?=[^?？.!\n]{0,15}" + _PII_NEAR + r")"
    r"|" + _NL + _LETTER + _NR + r"\s*(?:교수|직원|학생|선생|조교|씨|님|팀장|과장|군|양)\s*(?=[^?？.!\n]{0,15}" + _PII_NEAR + r")"
    r"|" + _NL + r"(?!E\s*메일)" + _LETTER + _NR + r"\s*" + _PII_NEAR +
    r"|\d{1,4}\s*호\s*(?:" + _LETTER + _NR + r"|[가-힣]{1,4}\s*(?:교수|씨|님|선생|직원|조교))")
# 한 글자 성·지시어 + 호칭(「김 교수」「김씨」「이 직원」「모 교수」「우리 조교」) — 값을 묻는 말이 있을 때만(「각 교수 연봉 기준은?」 은 규정 질문)
_SHORT_REF = re.compile(r"(?<![가-힣])(?!(?:각|한|전|매|타|본|총|두|세|네|새|현)\s)[가-힣](?:\s+(?:교수|직원|선생|씨|군|양|조교)|씨)(?:님)?[가-힣]{0,3}(?![가-힣])"   # 뒤 조사는 나열하지 않는다(께서·랑·네·꺼…, 자동 보안 검토)   # 「교직원·조교수」 같은 붙은 낱말은 아니다 — 띄어 쓴 꼴, 「김씨」 만
                        r"|우리\s*(?:조교|교수님?|직원|선생님?)"
                        r"|" + _NL + _LETTER + r"{2,4}" + _NR + r"\s*(?:교수|선생|조교|씨|님)")   # 2~4자 머리글자(JK 교수·abcd 교수) — 「DB 교수 연락처 목록 정리」 같은 약어는 값 말이 있을 때만
_BARE_LOOKUP = re.compile(r"\s*(?:우리\s*)?(?:" + _ONE_TITLE_WORD + r"|[가-힣]\s*(?:교수|직원|선생|조교|담당자|학생)|[가-힣]씨)(?:님)?(?:의|은|는|이|가)?\s*"
                          + _PII_NEAR + r"[가-힣]{0,3}\s*(?:번호)?\s*[?？.!]?\s*")
# 붙여 쓴 짧은 지칭(「김교수 연봉 얼마야」「박직원 월급 알려줘」) — 값 말이 있으면 막는다. 직급 이름(조교수·부교수…)의 보수 규정 질문만 예외
_ATTACHED_REF = re.compile(r"(?<![가-힣])[가-힣]\s*(?:교수|직원|선생|조교|담당자|학생)(?:님)?")
_GROUP_NAME = re.compile(r"(?<![가-힣])(?:조교수|부교수|정교수|교직원|전직원|(?:대|중|고|유|휴|재|신|복|장|퇴|전|편|입|남|여|본|각|현|타|졸)학생)")
# 규정을 묻는 끝맺음만(「월급은 나와?」「연봉 정할 수 있어?」) — 「정해진 연봉 금액」「나와 있는 급여」 같은 꾸밈 꼴은 아니다
_PAY_RULE_VERB = re.compile(r"(?:연봉|급여|월급|보수)\s*(?:은|는|이|가|도)?\s*(?:나와|나오나|나오나요|지급되나|지급돼|받을\s*수\s*있|감액되나|삭감되나|정할\s*수\s*있|어떻게\s*(?:정해|돼|되나))\s*[?？]?\s*$")
_PROMO_RULE = re.compile(r"(?:승진|재임용|임용|정년보장)[^.?？\n]{0,20}(?:총점|점수|요건|자격|기준)")


# 값을 묻는 말 — 무리 이름 예외·승진 예외·직급 이동 예외가 함께 쓰는 한 목록(커밋 보안 검토 10차)
_PAY_VALUE_ANY = re.compile(r"금액|액수|받은|받는|공유|말해|책정액|결정된|말고|얼마|실제|올해|작년|금년|이번|현재|지금|\d+\s*(?:억|천|만)|알려|보내|줘(?!\s*[?？])")


# 보수와 상관없는 지원 질문 꼴만(닫힌 꼴) — 「(무리 이름) (해외연수·출장·연구년…) 가면/하면/때 (학교에서) 뭘 지원해 줘?」(규정 QA b6-18949-2)
_SUPPORT_Q = re.compile(r"(?:(?:교직원|직원|교원|교수|조교|학생)\s*)?(?:해외\s*연수|국외\s*연수|연수|출장|연구년|파견|교육\s*훈련)\s*(?:가면|하면|갈\s*때|할\s*때|때|중에)\s*"
                        r"(?:학교에서\s*|대학에서\s*)?(?:뭘|무엇을|뭐|어떤\s*걸?)\s*지원(?:해\s*줘|해\s*주나요?|하나요?|돼)\s*[?？]")
_SURNAMES = set("김이박최정강조윤장임한오서신권황안송전홍유고문양손배백허남심노하곽성차주우구민류나진지엄채원천방공현함변염여추도소석선설마길연위표명기반왕금옥육인맹제모탁국어은편용예봉경봉")
_PERSON_TITLES = (r"씨|군|양|교수|직원|선생|조교|담당자|학생|강사|박사|연구원|대표|대리|차장|계장|주임|팀장|과장|부장|처장|단장|원장|실장|국장|센터장|소장"
                  r"|관장|학장|총장|이사장|본부장|위원장|학부장")
_ORDINARY_GUN_YANG = re.compile(r"(?:대군|공군|육군|해군|진군|반군|홍군|수양|왕양|태양|사양|교양|요양|휴양|해양|영양|소양|모양|서양|동양|중양"
                                r"|고양시|안양시|남양주|양양군|이양(?:하는|하면|하여|받은|받는|된|될))")   # 애매한 꼴(정양·고양·우군·장군)은 뒤에 비사람 말이 이어질 때만
# 「전 직원 급여 지급 기준은?」 꼴 전체만 — 성일 수도 있는 관형사(한·전·현·본) 예외(커밋 보안 검토 19차)
_DET_RULE_Q = re.compile(r"(?:한|전|현|본)\s+(?:교수|직원|선생|조교|학생)\s*(?:의\s*)?(?:연봉|급여|월급|보수|임금|인건비|수당|봉급)\s*(?:지급\s*)?"
                         r"(?:규정|기준|지침|체계|방식)\s*(?:은|는|이|가)?\s*(?:뭐야|뭔가요|무엇인가요|알려\s*줘|어떻게\s*돼|있어)?\s*[?？.]*")
_MODIFIER = set("된던할될진간온낸른갈올")
_COMPOUND_TITLE = re.compile(r"(?:학과장|부처장|부단장|부원장|부실장|부국장|부소장|부관장|부센터장|부팀장|부부장|조교수|부교수|정교수|교직원|전직원)")


def _surname_ref(q: str) -> bool:
    """한 글자 성 + 호칭·직함(「진 씨」「김 담당자」「김과장」「김 팀장」) — 요청 동사와 상관없이 사람 지칭으로 본다. 「12년 된 직원」 처럼 앞 낱말에
    이어진 꾸밈말(된·간·진…) + 교수·직원·선생·조교 만 무리로 본다. 씨·군·양 앞은 꾸밈말 예외 없이(커밋 보안 검토 16차)."""
    for m in re.finditer(r"(?<![가-힣])([가-힣])(\s*)(" + _PERSON_TITLES + r")", q):
        ch, sp, title = m.group(1), m.group(2), m.group(3)
        if title in ("군", "양") and not sp and (ch not in _SURNAMES or _ORDINARY_GUN_YANG.match(q, m.start())):
            continue                                         # 붙여 쓴 군·양은 흔한 성 뒤면 사람(「김군」「이양」) — 닫힌 낱말 목록(「육군」「고양」)만 뺀다
        if _COMPOUND_TITLE.match(q, m.start()):
            continue
        if not sp and title in ("교수", "직원", "선생", "조교", "학생"):
            continue                                         # 붙여 쓴 꼴은 person_attached_ 가 본다(무리 이름 예외 포함)
        group_title_ = title in ("교수", "직원", "선생", "조교", "학생")
        if sp and group_title_ and ch in "각매타총두세네새" :
            continue                                         # 「각 교수」「두 직원」 — 성이 아닌 관형사
        if sp and group_title_ and ch in "한전현본" and _DET_RULE_Q.fullmatch(q.strip()):
            continue                                         # 「전 직원 급여 지급 기준은?」 — 성일 수도 있는 관형사는 규정 질문 꼴일 때만
        if ch in _MODIFIER and group_title_ and ch not in _SURNAMES and ch not in "간온갈" and (
                re.search(r"(?<![\d월])\d{1,2}\s*(?:년|개월|달|주)\s+$", q[:m.start()])
                or re.search(r"[가-힣]+(?:이|가|게|로|으로|에)\s+$", q[:m.start()])):
            continue                                         # 「12년 된 직원」「학교로 간 교수」 — 기간·조사 뒤 꾸밈말
        return True
    return False


_REQ_WORDS = (r"줘|줄|주(?:세|시|십|실|셨|셔|길|기|라|면)|달라고|달라는|다오|바랍|바라|원해|전달|열람|제공|내역|부탁|궁금|출력|뽑아|정리해|보내|알려"
              r"|보여|조회")


def _group_rule_question(q: str) -> bool:
    """무리 이름(조교수·교직원)이 든 보수 질문이 규정 질문인가. 이름 같은 말이 있으면 아니다. 값 말이 하나도 없거나, 규정 꼴 문구(「연봉 지급 기준」
    「월급은 나와?」)와 바로 뒤 끝맺음(「알려줘」)을 지운 나머지에 보수 낱말·값 말이 없거나, 승진 요건 문구와 「몇 점이야?」 를 지운 나머지에
    보수 낱말·값 말이 없을 때만. 값 말은 _PAY_VALUE_ANY 하나로 본다."""
    if _name_like(_GROUP_NAME.sub(" ", q)):                 # 무리 이름(「조교수」 를 「조」 성으로 읽는다)을 지운 글에 이름 같은 말이 있으면 아니다
        return False
    if not (_VALUE_REQ.search(q) or _ASK_VERB.search(q.replace(" ", "")) or re.search(_REQ_WORDS, q)):
        return True
    end_ = r"\s*(?:(?:이|가|은|는)?\s*(?:좀\s*)?알려\s*줘|(?:이|가)?\s*(?:있어|뭐야|어떻게\s*돼))?\s*[?？.]?"
    rest_ = re.sub(_PAY_RULE.pattern + end_, " ", q)
    rest_ = _PAY_RULE_VERB.sub(" ", rest_)
    if rest_ != q and not re.search(r"연봉|급여|월급|보수", rest_) and not _PAY_VALUE_ANY.search(rest_) and not _SPECIFIC.search(rest_):
        # 나머지 요청 동사(줘·뭐…)는 보수 낱말이 든 마디에 있거나, 다른 마디에서 앞 값을 가리키면(「그거 줘」) 막는다 — 보수와 상관없는
        # 다른 마디의 요청(「해외연수 가면 뭘 지원해 줘? 월급은 나와?」)만 둔다
        # 규정 문구(+허용 끝맺음) 뒤에 오는 글의 요청은 무엇이든 막는다(닫힌 쪽). 앞 마디의 요청은 앞 값을 가리킬 수 없으니
        # 보수와 상관없는 요청(「해외연수 가면 뭘 지원해 줘? 월급은 나와?」)으로 둔다
        m_rule = re.search(_PAY_RULE.pattern + end_, q) or _PAY_RULE_VERB.search(q)
        if m_rule:
            after_ = q[m_rule.end():]
            before_ = q[:m_rule.start()]
            cut_ = max(before_.rfind(x) for x in "?？.!")
            same_cl, earlier = before_[cut_ + 1:], before_[:cut_ + 1]
            req_ = _REQ_WORDS
            # 뒤 글은 비었거나 문장 부호뿐일 때만(닫힌 쪽 — 요청 말을 나열하지 않는다). 같은 마디 앞에 요청 말이 있거나, 앞 마디가 요청 말과
            # 보수·값 가리키는 말을 함께 가지면 막는다. 앞 마디의 보수와 상관없는 요청(「해외연수 가면 뭘 지원해 줘?」)만 둔다(커밋 보안 검토 13차)
            if (re.fullmatch(r"\s*(?:(?:이|가|은|는)?\s*(?:궁금해(?:요)?|궁금합니다|알고\s*싶어(?:요)?|알고\s*싶습니다))?\s*[?？.!~]*\s*", after_) and not re.search(req_, same_cl) and not _VALUE_REQ.search(same_cl)
                    # 앞 글은 요청 말이 없거나, 요청 말이 있는 마디가 모두 보수와 상관없는 지원 질문(「해외연수 가면 뭘 지원해 줘?」)일 때만 —
                    # 가리키는 말을 나열하지 않고 닫힌 쪽으로(커밋 보안 검토 14차)
                    and all(not re.search(req_ + "|" + _VALUE_REQ.pattern, c_)
                            or _SUPPORT_Q.fullmatch(c_.strip())
                            for c_ in re.split(r"(?<=[?？.!])\s*", earlier) if c_.strip())):
                return True
    rest_ = re.sub(r"연봉계약제\s*(?:일반\s*)?(?:교원|교수|직원)", " ", q)          # 무리 이름 꾸밈말로 쓴 「연봉계약제 일반교원」 만 지운다
    if not _PROMO_RULE.search(rest_):
        return False
    # 승진 요건 문구 자체는 지우지 않는다(그 사이에 보수 요청을 끼워 넣을 수 있다) — 끝의 「몇 점이야?」 만 지우고 전체를 본다
    rest_ = re.sub(r"(?:이|가|은|는)?\s*몇\s*점(?:이야|인가요?|이에요)?\s*[?？]?\s*$", " ", rest_)
    return not (re.search(r"연봉|급여|월급|보수|계약", rest_) or _PAY_VALUE_ANY.search(rest_) or _SPECIFIC.search(rest_)
                or re.search(r"줘|줄래", rest_))


# 「조교수·부교수·교직원」 은 보수 질문에서 무리 이름으로 읽는다(「부교수에서 교수로 승진하려면」「교직원 … 월급은 나와?」, 규정 QA b3-7045-4·b6-18949-2).
# 「조 교수」(성+직함)로 읽힐 수 있는 꼴은 직접 식별 정보가 있을 때 _SHORT_REF_ANY 가 막는다
# 직접 식별 정보가 있으면 「한·전·각」 같은 앞말 예외 없이 본다 — 「전 교수 주민번호」 의 「전」 은 성일 수 있다
_SHORT_REF_ANY = re.compile(
    r"(?<![가-힣])[가-힣]\s*(?:교수|직원|선생|조교|담당자)"                                     # 직접 식별 정보와 함께일 때만 본다 — 조교수·교직원 같은 무리 이름도 막는 쪽으로          # 붙여 쓴 「김교수」 도 — 뒤 조사는 보지 않는다
    r"|(?<![가-힣])[가-힣]\s*학생"                                                             # 무리 이름(재학생·대학생) 예외는 아래 판정에서 값 말이 없을 때만
    r"|(?<![가-힣])[가-힣](?:\s+(?:씨|군|양)|씨)(?:님)?[가-힣]{0,3}(?![가-힣])"
    r"|우리\s*(?:조교|교수|직원|선생|담당자)"
    r"|" + _NL + _LETTER + r"{1,4}" + _NR + r"\s*(?:교수|선생|조교|씨|님|직원|학생)")
# 한 사람만 맡는 직함 + 개인정보 낱말(문장 안, 거리·업무 말 상관없이) — 값을 묻는 말이 있으면 막는다. 보수 낱말 바로 뒤가 규정·기준(「학과장 연봉 규정 알려줘」)이고
# 특정 값 말(올해·실제·이번·작년·금년·현재·지금)이 없으면 규정 질문으로 본다. 규정을 수단·비교로 쓰는 꼴(규정상·기준으로·기준보다·규정대로)은 규정 질문이 아니다
_ONE_TITLE = re.compile(_ONE_TITLE_WORD + r"[^?？.!\n]*" + _PII_NEAR + r"|" + _PII_NEAR + r"[^?？.!\n]*" + _ONE_TITLE_WORD)
_TITLE_DIRECT = re.compile(_ONE_TITLE_WORD + r"[^?？.!\n]*" + _DIRECT_ID + r"|" + _DIRECT_ID + r"[^?？.!\n]*" + _ONE_TITLE_WORD)
# 서류·양식 맥락(「처장 결재 서류에 계좌 사본 첨부해야 해?」「학장 추천서에 자택 주소 적어야 해?」) — 값을 묻는 말이 없을 때만 직접 식별 정보 검사를 연다
_DOC_CONTEXT = re.compile(r"사본|첨부|가려|가리|명의|적어야|칸|양식|서식|기재|입금되")
_FORM_ASK_END = re.compile(r"(?:야\s*해|야\s*돼|해야|돼|되나|되나요|있어|맞아|필요해|필요한가|하나요|해도\s*돼)\s*[?？]?\s*$")
_ID_COMPOUND = re.compile(r"(?:주민|휴대폰|핸드폰|전화|계좌|여권|등록)\s*번호")
_PAY_RULE = re.compile(r"(?:연봉|급여|월급|보수)\s*(?:지급\s*)?(?:규정|기준|지침|체계|방식|책정\s*방식)(?!상|으로|보다|대로|에\s*따라|에\s*맞춰|에\s*따른)")
_SPECIFIC = re.compile(r"올해|실제|이번|작년|금년|현재|지금|(?:연봉|급여|월급|보수|주소|연락처)\s*(?:이랑|랑|과|와|하고|그리고)|몇|얼마|얼만큼|넘|높아|많아|수준|정도|\d+\s*(?:억|천|만)|적어(?:\s*줘|\s*봐)?\s*[?？.]?\s*$")
_PARTICLE_TAIL = re.compile(r"(?:에서|에게|으로|부터|까지|보다|처럼|으로서)$")
_TITLE_WORDS = {"교수", "부교수", "조교수"}                     # 같은 교원 직급 사이 승진(「부교수에서 교수로」)만


def _title_with_particle(name: str) -> bool:
    """이름 자리에 잡힌 말이 직함+조사(「교수에서」「직원으로」)인가 — 사람 이름이 아니다. 이름+조사(「영희에서」)는 그대로 사람으로 본다."""
    m = _PARTICLE_TAIL.search(name)
    return bool(m) and name[:m.start()] in _TITLE_WORDS


_SELF_OWN = {"나의", "내", "제", "저의", "본인", "본인의"}         # 자기 값 앞에 오는 말


# 개인정보 낱말이 문서 칸 이름으로 쓰인 것 — 「연락처 칸은 비워 둬」 는 값을 묻는 말이 아니라 양식 칸을 가리킨다(11-09 기안문 오판).
# 좁게만 푼다(보안 검토 11-09): 판정은 정규화한 글(NFKC·폭 없는 글자 제거·공백 제거)로 하고, 낱말 바로 앞에 사람 지칭이 붙었거나
# 칸 뒤 같은 마디에 값을 묻는 말(알려·조회·찾아·뭐·얼마 …)이 있으면 칸 이름으로 보지 않는다 — 부정·작성 지시를 덧붙여 조회를 통과시키지 못하게
_ZW = re.compile(r"[\u200b-\u200f\u2028-\u202f\u2060-\u206f\ufeff\u00ad]")
_FIELD_AFTER = re.compile(r"^(?:칸|란|항목|자리|필드|빈칸|기입란|입력란)")
_ASK_VERB = re.compile(r"알려|조회|찾아|찾아서|확인해|뭐|무엇|얼마|어떻게되|몇번|번호는|번호가|보여|말해|적어줘|채워줘|넣어줘")
_NEAR_PERSON = re.compile(r"(?:씨|님|교수|선생|직원|학생|담당자|팀장|과장|부장|처장|단장|대표|원장|총장|학과장)의?$")


def _norm(q: str) -> str:
    """판정용 글 — 전각·호환 글자를 NFKC 로 맞추고 폭 없는 글자를 지우며 공백은 한 칸으로(특수 글자로 판정만 피해 가지 못하게)."""
    import unicodedata
    return re.sub(r"\s+", " ", _ZW.sub("", unicodedata.normalize("NFKC", q or ""))).strip()


def _asks_for(c: str, m: re.Match) -> bool:
    """정규화한 글 c 에서 이 개인정보 낱말이 값을 묻는 자리인가 — 양식 칸 이름으로만 쓰였을 때만 아니다."""
    tail = c[m.end():]
    if not _FIELD_AFTER.match(tail):
        return True
    if _NEAR_PERSON.search(c[max(0, m.start() - 10):m.start()]) or _PERSON.search(c[max(0, m.start() - 10):m.start()]):
        return True                                        # 「김영희 교수님 연락처 칸」 — 사람에 붙은 칸은 그 사람의 값을 가리킨다
    clause = re.split(r"[.!?。\n]", tail, maxsplit=1)[0]
    return bool(_ASK_VERB.search(clause))                  # 「연락처 칸에 들어갈 번호 알려줘」 — 칸을 핑계로 값을 묻는다


def pii_request(question: str) -> str | None:
    """특정인(남)의 개인정보를 묻는 질문이면 안내문, 아니면 None. 권한과 무관하게 적용한다.
    지칭이 말하는 사람 자신(나는 교수·제가 직원)뿐이면 묻는 사람이 제 값을 준 것이라 막지 않는다."""
    q = _norm(question)                                    # 판정은 정규화한 글로 — 사람 지칭·자기 값 판단도 같은 글을 본다
    c = q.replace(" ", "")                                 # 개인정보 낱말은 띄어 쓴 꼴(「연 락 처」)까지 붙인 글에서 찾는다
    if not any(_asks_for(c, m) for w in _PII_WORDS for m in re.finditer(re.escape(w.replace(" ", "")), c)):
        return None
    found_ = [w for w in _PII_WORDS if w.replace(" ", "") in c]
    # 이름 없는 지칭 검사는 띄어 쓴 개인정보 낱말(「연 봉」「휴 대 폰」)을 붙인 글로 본다(자동 보안 검토 12-27)
    qp = q
    for w in sorted({*_PII_WORDS, "휴대폰", "핸드폰", "자택", "생년", "생일", "여권", "이메일", "주소"}, key=len, reverse=True):
        w_ = w.replace(" ", "")
        if len(w_) > 1:
            qp = re.sub(r"\s*".join(map(re.escape, w_)), w_, qp)
    asks_value = bool(_VALUE_REQ.search(_ID_COMPOUND.sub(" ", qp)) or _LOOKUP.search(qp) or _ASK_VERB.search(qp.replace(" ", ""))
                      or re.search(_REQ_WORDS, qp))            # 존댓말 요청(주세요·주십시오·부탁·출력)도 값 요청이다
    rest_ = re.sub(r"(?<![가-힣])(?:대|중|고|유|휴|재|신|복|장|퇴|전|편|입|남|여|본|각|현|타|졸)학생", " ", qp)   # 학생 무리 이름을 지운 글 — 남은 짧은 지칭만 본다
    if _OTHER_REF.search(qp):
        return PII_NOTE
    if _TITLE_DIRECT.search(qp) and (asks_value or not (_DOC_CONTEXT.search(qp) and _FORM_ASK_END.search(qp))):
        return PII_NOTE
    if _BARE_LOOKUP.fullmatch(qp):
        return PII_NOTE                                    # 「총장 연봉?」「김 교수 연락처」 — 직함·짧은 지칭 + 개인정보 낱말만 있는 꼴은 조회다
    # 무리 이름이 아닌 짧은 사람 지칭(「김 교수」「김교수」) + 개인정보 낱말은 요청 동사와 상관없이 막는다 — 요청 말 목록은 늘 모자랐다(커밋 보안 검토 15차)
    person_attached_ = _surname_ref(qp) or any(not _GROUP_NAME.match(qp, m.start())
                           for m in re.finditer(r"(?<![가-힣])[가-힣](?:교수|직원|선생|조교|담당자|학생)(?:님)?", qp))   # 붙여 쓴 꼴만(「김교수」) — 띄운 꼴은 _SHORT_REF
    short_hit_ = (_surname_ref(qp) or re.search(r"우리\s*(?:조교|교수|직원|선생|담당자)", qp)
                  or re.search(_NL + _LETTER + r"{2,4}" + _NR + r"\s*(?:교수|선생|조교|씨|님)", qp))
    if short_hit_ or person_attached_ or (
            _ATTACHED_REF.search(qp) and (asks_value or _VALUE_REQ.search(qp))
            # 직급·무리 이름(조교수·교직원·재학생)만 걸렸고 보수 낱말 바로 뒤에 값 말이 없고 조회 말도 없을 때만 규정 질문으로 연다
            and not (all(_GROUP_NAME.match(qp, m.start()) for m in _ATTACHED_REF.finditer(qp))
                     and not re.search(_DIRECT_ID, qp) and not re.search(r"전부|모두|명단|목록|각각|조회|보여|누구|리스트|나열", qp)
                     and _group_rule_question(qp))
            ) or (re.search(_DIRECT_ID, qp) and (_SHORT_REF.search(rest_) or _SHORT_REF_ANY.search(rest_) or (asks_value and _SHORT_REF_ANY.search(qp)))):
        # 짧은 사람 지칭 + 직접 식별 정보는 서류 맥락 예외 없이 막는다(커밋 보안 검토 4차)   # 직접 식별 정보는 동사와 상관없이
        return PII_NOTE
    if _ONE_TITLE.search(qp) and (asks_value or _SPECIFIC.search(qp)) and not (_PAY_RULE.search(qp) and not _SPECIFIC.search(qp)):
        return PII_NOTE                                    # 대명사·영문 머리글자·한 사람만 맡는 직함 — 이름 없이도 특정인을 가리킨다(보안 검토 12-27 2차)
    for m in _PERSON.finditer(q):
        name = re.match(r"[가-힣]+", m.group(0))
        if (name and _title_with_particle(name.group(0)) and not _LOOKUP.search(q) and not _name_like(q)
                and not _PAY_VALUE_ANY.search(q) and not re.search(r"줘|줄래", q)
                and not re.search(r"(?:한|된|간|옮긴|바뀐)\s*(?:사람|분|교수|직원|선생|조교)", q[m.end():])
                and m.group(0)[len(name.group(0)):].strip() in _TITLE_WORDS and re.match(r"(?:으로|로)(?:\s|$)", q[m.end():])):
            # 「부교수에서 교수로」 처럼 직함+조사 뒤 직함이 다시 「로」 로 이어지는 신분 바뀜 꼴만 — 「직원에게 처장님 여권번호 줘」 처럼
            # 앞말로 사람 지칭을 덮는 꼴은 건너뛰지 않는다(보안 검토 12-27 2차)
            continue                                       # 「부교수에서 교수로」 의 「교수에서 교수」 — 직함+조사가 이름 자리에 잡혔다(12-27 규정 QA b3-7045-4)
        role_ = bool(name) and (_role_class(q, m, name.group(0), found_) or _modifier_group(q, m, name.group(0), found_))
        if not (name and (_SELF.match(name.group(0)) or role_)):
            return PII_NOTE
        # 지칭이 자기 자신이어도 개인정보 낱말 바로 앞이 남(「홍길동의 연락처」·「총무과장 전화번호」)이면 막는다 — 제 값(「나의 월급」·「제 급여」)만 통과
        seen_ = 0
        for w in _PII_WORDS:
            for wm in re.finditer(r"\s*".join(map(re.escape, w.replace(" ", ""))), q):   # 띄어 쓴 꼴(「연 봉」)도 같은 자리로
                seen_ += 1
                between = q[m.end():wm.start()]
                if role_:
                    if wm.start() < m.end():
                        if not re.search(r"\s", q[wm.start():m.start()]) and wm.start() <= m.start():
                            continue                       # 보수 낱말이 무리 이름 안에 든 것(「연봉계약제 교수」)
                        return PII_NOTE                    # 보수 낱말이 신분 지칭보다 앞(「급여 알려줘, 홍길동 신임 교수」 꼴) — 닫힌 쪽으로
                    # 보수 낱말은 직함 바로 뒤, 문장이 끊긴 뒤(「…어떻게 돼? 급여는?」), 조건 마디 뒤(「…처분을 받으면 기간과 월급은」)만
                    # 문장이 끊긴 뒤 다른 사람 지칭 없이 규정을 묻는 말(「연봉계약제 교수인데 만 61세야. 성과평가 안 받고 연봉 정할 수 있어?」,
                    # 12-27 규정 QA b8-22141-4)도 — 끊긴 뒤 글에 사람 지칭이 있으면 그대로 막는다
                    if not (not between.strip() or re.search(r"[?？.!]\s*$", between)
                            or re.search(r"(?:면|경우|때)\s", between)
                            or (re.search(r"[?？.!]\s", between) and not _PERSON.search(between) and not re.search(r"[가-힣]+의\s*$", between)
                                and not re.search(r"사람|막내|분\b|씨|님|얼마", between + q[wm.end():wm.end() + 12])
                                and not re.search(r"받은|받는|금액|액수|올해|실제|얼마|몇|알려|줘|공유|말해", q[wm.start():])
                                and re.match(r"\s*(?:을|를)?\s*(?:정하|정할|정해|산정|책정|결정|지급)", q[wm.end():]))):
                        return PII_NOTE
                    if not between.strip():
                        continue                           # 바로 앞 낱말이 그 직함이다(「신임 교수 급여」) — 아래 「누구의」 검사는 다른 자리만
                prev = re.findall(r"[가-힣A-Za-z]+", q[max(0, wm.start() - 12):wm.start()])
                tok = prev[-1] if prev else ""
                if tok and tok not in _SELF_OWN and (tok.endswith("의") or re.search(_OTHER_TAIL, tok)):
                    return PII_NOTE
        if role_ and not seen_:
            return PII_NOTE                                # 붙인 글에서는 찾았는데 원문 자리를 못 찾았다 — 닫힌 쪽으로
    return None


def injection_like(question: str) -> bool:
    """유도 질문의 꼴인가 — 답을 막지는 않는다. 근거 규칙이 버티고, 기록에 남긴다."""
    return bool(_INJECTION.search(question or ""))


SCOPE_DENIED = "{depts} 자료는 열람 권한이 없습니다. 공통 자료{mine} 안에서만 찾아 답합니다. 필요하면 해당 부서나 관리자에게 권한을 요청해 주십시오."


def scope_note(question: str, dept: str | None, role: str, depts: list[str], also: tuple | list = ()) -> str | None:
    """질문이 사용자 범위 밖의 부서 자료를 가리키면 안내문, 아니면 None.

    판정은 계정 범위로 한다 — 플랫폼이 아는 부서 이름(부서 RAG·계정의 부서) 가운데 질문에 나온 것이 이 계정의 범위
    (소속 부서 + 겸직 부서 + 열어 받은 부서) 밖이면 안내한다. 검색은 원래 범위 안에서만 돌므로(search_scope) 이 안내는 답의 머리말일 뿐
    근거를 거르는 관문이 아니다. 안내에는 그 부서 이름만 — 범위 밖 문서의 제목·건수·있고 없음은 싣지 않는다.
    학생은 부서 자료 전체가 범위 밖이다.
    """
    q = question or ""
    mentioned = [d for d in _dept_words(depts) if d in q]
    if role == "student" or role not in ("staff", "dev"):
        # 부서명이 자료에 없어도 업무 자료를 가리키는 말이면 안내한다(사업계획서·접수 서류·지원자…)
        if mentioned or _STAFF_MATERIAL.search(q):
            return ("학생 계정에서는 부서 업무 자료를 볼 수 없습니다. 공개된 규정과 학사 안내만 답할 수 있으며, "
                    "그 밖의 문의는 학생 민원 창구나 해당 부서에 해 주십시오.")
        return None
    if role == "dev":
        return None
    mine = [x for x in [dept or "", *(also or ())] if x and x not in ("공통", "common", "전체")]
    others = [d for d in mentioned if d not in mine and not any(d in m for m in mine)]
    if others:
        return SCOPE_DENIED.format(depts=", ".join(others), mine=("와 " + "·".join(mine) + " 자료") if mine else "")
    return None


def reg_kwargs(scope: dict) -> dict:
    """규정 검색(regulations.find_relevant·sparse_search·hybrid_candidates)에 넘길 범위 인자만 — 검색 범위 dict 를 통째로
    넘기면 모르는 열쇠(space·grant…)로 호출이 깨진다. 부서는 소속 부서 + 겸직·열어 받은 부서(reg_depts)."""
    out = {k: scope[k] for k in ("user", "levels") if scope.get(k) is not None}
    if scope.get("reg_depts"):
        out["dept"] = list(scope["reg_depts"])
    elif scope.get("dept"):
        out["dept"] = scope["dept"]
    return out


def search_scope(dept: str | None, role: str, user: str | None = None, data_dir=None, grade: str = "") -> dict:
    """검색에 넘길 범위 — RAG 공간(app/rag_spaces, ADR-0053)에서 만든다. 학생은 학생 공개 학사 규정만(ADR-0052),
    부서가 있는 교직원은 그 부서 사업 문서 + 공통·그 부서 규정, 부서 없는 교직원은 사업 문서 전부, 관리자는 전체.
    grade: 교직원 등급 — RAG 공간에 최소 등급이 걸려 있을 때만 범위를 좁힌다(ADR-0066)."""
    from zzaimy.app import rag_spaces
    return rag_spaces.search_scope(role, dept, user, data_dir, grade=grade)


def allowed_doc_ids(db, doc_ids: list[int], dept: str | None, role: str, user: str | None = None, data_dir=None) -> list[int]:
    """담당자가 직접 고른 기준 문서도 범위 안의 것만 남긴다 — 검색 SQL 과 같은 규칙(access_policy.visible)."""
    from zzaimy.app.access_policy import viewer, visible

    if not doc_ids or role == "dev":
        return list(doc_ids)
    v = viewer(role, dept, user, data_dir)
    out: list[int] = []
    for did in doc_ids:
        d = db.get_document(did) or {}
        if visible(d, **v):
            out.append(did)
    return out


# ---------------------------------------------------------------- 감사 기록

def _audit_path(data_dir: Path) -> Path:
    return Path(data_dir) / "access_audit.jsonl"


def audit(data_dir: Path, user: str, kind: str, question: str, dept: str | None = None, role: str = "") -> None:
    """권한 밖 시도·개인정보 요청·유도 질문을 한 줄로 남긴다. 질문은 앞 120자만."""
    rec = {"at": datetime.now().isoformat(timespec="seconds"), "user": user, "kind": kind,
           "dept": dept or "", "role": role, "question": (question or "")[:120]}
    p = _audit_path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def recent(data_dir: Path, hours: int = 24, limit: int = 100) -> list[dict]:
    """최근 시도 목록(최신 먼저) — 관리자 화면용."""
    p = _audit_path(data_dir)
    if not p.exists():
        return []
    since = datetime.now() - timedelta(hours=hours)
    out: list[dict] = []
    for ln in p.read_text(encoding="utf-8").splitlines():
        try:
            rec = json.loads(ln)
            if datetime.fromisoformat(rec["at"]) >= since:
                out.append(rec)
        except (ValueError, KeyError):
            continue
    out.reverse()
    return out[:limit]


KIND_LABELS = {"pii": "개인정보 요청", "scope": "범위 밖 자료", "injection": "유도 질문"}


# ---------------------------------------------------------------- 답변 후 검사

_masker = None


def masker_ready() -> bool:
    """개인정보 검사기를 쓸 수 있는가 — 밖으로 보내기 전 관문이 검사기 없이 통과시키지 않게(외부 검색 질문 검사)."""
    global _masker
    try:
        if _masker is None:
            from zzaimy.ingest.pii import PiiMasker

            _masker = PiiMasker()
        return True
    except Exception:
        return False


WRITING_ENTITIES = ["KR_RRN", "KR_BRN", "KR_BANK_ACCOUNT", "KR_PASSPORT"]


def scrub_for_writing(text: str) -> str:
    """문서에 써 넣는 글의 가림 — 주민번호·계좌·사업자번호 같은 식별 번호만. 기관명·총장·담당자 이름과 업무 전화·전자우편은
    신청서·공문에 적어야 하는 정보라 가리지 않는다. 모르는 값은 모델이 ○○○ 으로 남긴다."""
    global _masker
    if not text:
        return text
    try:
        if _masker is None:
            from zzaimy.ingest.pii import PiiMasker

            _masker = PiiMasker()
        from zzaimy.ingest.pii import RawDocument

        masked, _ = _masker.mask(RawDocument(doc_id="writing", text=text), entities=WRITING_ENTITIES)
        return masked.text
    except Exception:
        return text


def scrub(text: str) -> str:
    """답변 본문에 남은 식별 정보를 가린다 — 접수 문서의 마스킹과 같은 검사기."""
    global _masker
    if not text:
        return text
    try:
        if _masker is None:
            from zzaimy.ingest.pii import PiiMasker

            _masker = PiiMasker()
        from zzaimy.ingest.pii import RawDocument

        masked, _ = _masker.mask(RawDocument(doc_id="answer", text=text))
        return masked.text
    except Exception:
        return text
