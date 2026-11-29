# 미검수 정책 AI 분석 출력 계약 v1

작성일: 2026-11-29. **이 문서와 JSON Schema를 백엔드·AI의 출력 계약 v1로 사용한다.** 입력은 기존 [정책 변경 감지 입력 v1](policy-change-detection.md#ai-저장소-전달-계약-v1)을 그대로 사용한다. 출력은 검수 자료이며 공개 정책·개인별 To-Do·자격 판정 결과가 아니다.

확인 기준: 서버 develop `76d8a69`(PR #13 병합), BoSo-Ai develop `3f22a935d908f95ceee14907e9dd9351650f8fb9`. 서버 설치 AI는 `10a3c21476939c670a9df3bcec4af8d121abe55b`로 고정되어 있으므로 실제 연동 때 새 계약 구현 커밋으로 별도 갱신해야 한다. 이번 작업은 문서·스키마·가상 예시만 작성한다. 실행 함수·DB·의존성·AI 저장소는 변경하지 않는다.

## 1. 바로 구현할 경계

1. 백엔드는 비공개 후보의 **고정된 원래 변경 패킷**을 선택한다.
2. AI의 신규 `analyze_collected_policy`가 입력 검증 후 요약과 구조화 추출을 각각 실행한다.
3. 각 작업 결과의 구조·근거를 검사하고 아래 출력 객체를 반환한다.
4. 백엔드는 같은 검사를 독립적으로 수행한 뒤 비공개로 저장한다. 검수자가 승인하기 전에는 게시·개인화에 사용하지 않는다.

기존 `analyze_policy`, `summarize_policy`, `extract_policy_todos`의 공개된 함수 계약은 유지한다. 공통 GeminiClient·오류 변환·프롬프트 작성 방식·조건 코드·기존 행동 필드·근거 검사 로직을 재사용하되, 미검수 원본에 가짜 시행일·공개 정책 UUID·`reuse_confirmed=true`를 채워 기존 PolicySnapshot으로 변환하지 않는다.

### 자료 파일

- [출력 JSON Schema](contracts/policy-ai-analysis-output-v1.schema.json): JSON Schema Draft 2020-12. 모든 객체는 추가 필드를 금지한다.
- [입력·출력 예시 7건](contracts/policy-ai-analysis-v1.examples.json): 아래 본문과 동일한 전체 JSON, 실제 해시 포함.
- 본문의 함수·검증 기준은 **앞으로 구현할 계약**이다. 스키마 파일이 서버 런타임에 이미 연결됐다는 뜻이 아니다.

## 2. 공통 표현 규칙

**명세에 나오는 모든 키는 필수**다. 값이 없어도 키를 생략하지 않는다. null은 미확인/불명/실패 자료 없음이고, 빈 문자열은 허용하지 않는다. 빈 배열은 추출된 항목 없음이다. 이를 무조건 “조건 없음·모두 지원·기한 없음”으로 해석하지 않는다. 불확실한 이유는 `additional_checks`에 남긴다.

- 날짜: 실제 달력상 유효한 `YYYY-MM-DD`. 날짜 전용이며 UTC 변환하지 않는다.
- UUID: 표준 UUID 문자열. 후보/정책/버전 ID를 모델이 만들지 않는다.
- 해시: 소문자 SHA-256 64자리. 숫자·boolean 문자열로의 암묵 변환 금지.
- 일반 텍스트: 1~10,000자, 공백만 있는 문자열 금지. 항목별 작은 제한은 표에 명시한다.
- 사용자 ID·생년월일·이메일·카드 개인정보·토큰·API 키·개인별 완료 상태는 입력/출력에 없다.
- `needs_review=true`인 최상위 값은 **항상 사람 검수 필요**를 뜻한다. 전체 성공·행동의 `needs_review=false`도 게시 승인이 아니다.
- 미지원 계약 버전·정규화 버전을 추정해서 처리하지 않는다. `AI_INVALID_INPUT`으로 반환한다.

## 3. 전체 출력 필드 명세

각 행의 필수 여부는 모두 **필수**다. nullable 표시는 값에만 적용한다.

| 경로 | 타입 | null | 의미·규칙 |
| --- | --- | --- | --- |
| `contract_version` | integer, const 1 | 불가 | 이 출력 계약 버전 |
| `candidate_id` | UUID string | 조건부 | 선택한 입력 item의 candidate_id. 잘못된 입력에서 정상 ID를 읽을 수 없을 때만 null |
| `normalization_version` | integer, const 1 | 조건부 | 입력 값을 그대로 반환. 잘못된 입력에서 읽을 수 없거나 미지원이면 null |
| `input_hashes` | Hashes object | 불가 | 아래 네 입력 해시의 복사 |
| `status` | `success` / `partial` / `failed` | 불가 | 두 분석 작업의 최종 상태 |
| `model` | string, 1~100자 | 조건부 | 실제 client 설정의 모델. 모델 설정을 얻지 못한 전역 실패 때만 null |
| `prompt_version` | string, 1~100자 | 조건부 | 호출 인자의 프롬프트 버전, 기본 `collected-policy-v1`. 잘못된 인자를 정상화할 수 없을 때만 null |
| `needs_review` | boolean, const true | 불가 | 미검수 자료임을 고정 표시 |
| `summary` | SummaryTask object | 불가 | 요약 작업의 상태·자료·근거·오류 |
| `extraction` | ExtractionTask object | 불가 | 대상·혜택·기간·방법·변경·행동 추출 |
| `error` | Error object | 허용 | 입력/공통 설정 실패 등 작업 시작 전 전역 오류. 개별 작업 오류면 null |

### Hashes

| 경로 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `input_hashes.before_hash` | SHA-256 string | 허용 | 입력 item.before_hash. 신규 원본이면 null |
| `input_hashes.after_hash` | SHA-256 string | 조건부 | 입력 item.after_hash. 정상 입력에서는 반드시 값 있음 |
| `input_hashes.before_raw_hash` | SHA-256 string | 허용 | 입력 item.before_raw_hash. 신규 원본이면 null |
| `input_hashes.after_raw_hash` | SHA-256 string | 조건부 | 입력 item.after_raw_hash. 정상 입력에서는 반드시 값 있음 |

입력 오류로 원래 해시를 읽을 수 없으면 해당 값만 null이다. 모양은 맞지만 일치하지 않는 해시는 입력 그대로 식별용으로 반환할 수 있으나 절대 분석하지 않는다. 누락 값을 가짜 SHA-256으로 채우지 않는다.

### 공통 작업 객체: SummaryTask / ExtractionTask

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `status` | `success` / `failed` / `not_run` | 불가 | 해당 작업 상태 |
| `data` | SummaryData 또는 ExtractionData | 허용 | 작업 성공일 때만 객체. 실패/미실행이면 null |
| `evidence` | Evidence[] | 불가 | summary 최대 20개, extraction 최대 90개. 실패/미실행은 [] |
| `error` | Error | 허용 | 실패일 때만 객체. 성공/미실행이면 null |

`summary.status=success`에는 근거가 최소 1개 있어야 한다. extraction은 정보 부족을 올바르게 반환한 경우 근거 []가 가능하다. 유효하지 않은 자료를 일부 남겨 `data`에 섞지 않는다.

## 4. 요약·대상·혜택·기간·변경 명세

### SummaryData

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `summary` | string, 1~1,000자 | 불가 | after 원본으로 뒷받침되는 현재 정책 설명 |
| `change_summary` | string, 1~2,000자 | 허용 | before/after 비교 설명. 신규·비교 불가이면 null |
| `additional_checks` | string[] | 불가 | 최대 20개, 각 1~10,000자. 비교 불확실·원문 부족 등을 표시 |

### ExtractionData

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `target_description` | string | 허용 | 원문 지원 대상·조건의 설명. 개인 적격 판정 아님 |
| `eligibility` | Eligibility object | 불가 | 기존 정책 조건 코드와 호환되는 **후보** |
| `benefits` | string | 허용 | 지원 혜택 설명. 금액·단위·횟수·예외를 원문대로 보존 |
| `effective_period` | Period object | 불가 | 정책 적용/사업 기간 |
| `application_period` | Period object | 불가 | 신청 접수 기간. 적용 기간과 구분 |
| `application_method` | string | 허용 | 원문에 있는 신청 방법 |
| `changes` | Change[] | 불가 | 최대 30개. 신규 입력에서는 [] |
| `actions` | Action[] | 불가 | 최대 30개. 근거가 없으면 [] |
| `additional_checks` | string[] | 불가 | 최대 20개. 표현 불가 조건·미확인 사실·상충 사항 |

혜택을 별도의 계산식/개인 환급액 구조로 만들지 않는다. 이 단계에서는 원문에 근거한 텍스트 하나로 충분하다. 기존 DB content/summary와 검수 자료로 연결하고 실제 지급 계산은 하지 않는다.

### Eligibility — 기존 AI/백엔드 조건 모델 재사용

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `age_min`, `age_max` | integer 0~150 | 허용 | 명시된 최소·최대 연령. 둘 다 있으면 min ≤ max |
| `region_codes` | RegionCode[] | 불가 | 중복 없이 최대 17개 |
| `transport_cards` | (`k_pass` / `climate_card`)[] | 불가 | 중복 없이 최대 2개. `other_or_none`으로 자격을 추정하지 않음 |
| `transport_modes` | (`bus` / `subway`)[] | 불가 | 중복 없이 최대 2개 |
| `additional_requirements` | string[] | 불가 | 최대 20개. 거주 기간·소득·가구·가입 상태 등 기존 코드로 표현 불가한 조건 |
| `requires_confirmation` | boolean | 불가 | 미확인·표현 불가 조건이 있으면 true |

RegionCode: `seoul`, `busan`, `daegu`, `incheon`, `gwangju`, `daejeon`, `ulsan`, `sejong`, `gyeonggi`, `gangwon`, `chungbuk`, `chungnam`, `jeonbuk`, `jeonnam`, `gyeongbuk`, `gyeongnam`, `jeju`.

같은 배열 안의 조건은 OR, 서로 다른 필드는 AND다. 이 방식으로 원문 논리를 표현할 수 없으면 임의 단순화하지 않고 additional_requirements/additional_checks에 보존한다. 세부 시군을 광역 지역 하나로만 바꿔 적용 범위를 넓히지 않는다. 원문 조건을 모두 코드로 표현했고 모순이 없을 때만 requires_confirmation=false 후보가 가능하다. `climate_card`가 있거나 추가 조건이 있거나 조건 전체가 비어 있으면 반드시 true다. false도 자격 확정·검수 승인이 아니다.

### Period — 두 기간 객체에 동일 적용

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `start_date` | date string | 허용 | 명시된 시작일 |
| `end_date` | date string | 허용 | 명시된 종료일 |
| `text` | string, 1~2,000자 | 허용 | 원문의 기간 표현. “상시”, “예산 소진 시”도 그대로 보존 |

정확한 날짜 토큰 `YYYY-MM-DD`가 해당 기간의 근거 문장에 있을 때만 날짜 필드를 채운다. “12월 말”, “올해”, “2026.12.10” 등은 v1에서 임의 날짜 변환 없이 text와 additional_checks로 남긴다. 두 날짜가 있으면 start ≤ end다. 상시는 start/end=null이며 text="상시"로 표현한다. null은 무기한 보장이 아니다.

### Change

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `field` | enum | 불가 | `target_description`, `eligibility`, `benefits`, `effective_period`, `application_period`, `application_method`, `actions`, `other` |
| `change_type` | `added` / `modified` / `removed` | 불가 | 확인된 변경 종류 |
| `before` | string | 조건부 | 이전 내용. added일 때만 null |
| `after` | string | 조건부 | 현재 내용. removed일 때만 null |
| `description` | string, 1~2,000자 | 불가 | 차이 설명 |

modified는 양쪽 값이 모두 있어야 한다. before/after 인용을 각각 연결한다. 삭제/추가는 입력 필드의 존재·누락도 함께 검증하며, 누락된 쪽에 가짜 인용문을 만들지 않는다. 데이터 수집 누락인지 정책 삭제인지 불확실하면 changes에 확정 변화로 넣지 않고 additional_checks로 남긴다. 신규는 이전 정책과 비교하지 않는다. 변경 감지의 changed_fields는 원본 구간이므로 이 출력 field enum과 직접 동일 비교하지 않는다.

## 5. 행동 후보 계약

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `kind` | `application` / `confirmation` | 불가 | 신청·등록·갱신 등 실행 행동 / 조건·가능 여부 확인 행동 |
| `action_key` | string, `^[a-z][a-z0-9_-]{0,63}$` | 불가 | **행동 식별자 제안**. 현재 출력 안에서 유일. 최종 키는 백엔드 검수자가 확정 |
| `title` | string, 1~200자 | 불가 | 행동 제목 |
| `description` | string, 1~10,000자 | 불가 | 필요한 절차·조건 설명 |
| `due_date` | date string | 허용 | 이 행동의 명시적 신청/확인 마감일. kind별 별도 deadline 필드를 만들지 않음 |
| `url` | HTTPS URL string, 최대 2,048자 | 허용 | after 원본에 실제 있는 공식 서비스 URL 후보 |
| `evidence_ids` | string[] | 불가 | extraction.evidence의 ID 1~10개, 중복 없음 |
| `needs_review` | boolean | 불가 | **추가 불확실성** 유무. 일반적인 사람 검수 의무는 최상위 true로 별도 고정 |
| `review_reasons` | string[] | 불가 | 최대 20개. needs_review=true면 최소 1개, false면 [] |

행동마다 after 근거가 최소 하나 있어야 한다. 제목·설명·종류가 인용의 의미와 맞는지 검수한다. due_date가 있으면 **그 행동의 마감일**을 명시한 직접 인용에 날짜 토큰이 있어야 한다. 신청 마감일을 확인 행동의 마감일로 복사하지 않는다. 확인 기한이 원문에 없으면 null이다. 기한 없음 자체만으로 자동 실패하거나 추가 검수 사유를 강제하지는 않는다. 단, 원문에 상대 날짜·연도 불명 등 모호한 기한이 있다면 due_date=null, needs_review=true와 해당 review_reasons를 반환한다.

확인 행동도 원문 근거가 필요하다. 자료가 부족하다는 이유만으로 매번 “공식 홈페이지 확인”을 만들어 넣지 않는다. 원문에 확인 절차 지시가 있으면 confirmation 후보, 없으면 actions=[]와 additional_checks를 반환한다. 확인 행동 완료는 eligible 확정이 아니다.

url은 허용된 원본 문자열 필드의 **전체 값**과 일치해야 한다. HTTPS·인증정보 없음·포트 없음/443·query/fragment 없음 등 기존 `public_url()` 규칙을 지킨다. 원문 URL에 query가 필요하면 잘라서 다른 URL을 만들지 않는다. url=null, needs_review=true로 남기고 원래 URL 인용과 review_reasons를 보존한다. 원본에 URL이 있다고 그 사이트의 공식성·재이용 권한이 자동 승인되는 것은 아니다.

### 기존 모델로의 연결

`action_key/title/description/due_date/url`은 기존 ActionCandidate·PolicyActionInput과 이름/범위를 맞췄다. kind/evidence_ids/검수 표시는 검수 후보에 추가된 필드이므로 기존 `extra=forbid` 모델에 객체 전체를 그대로 넣지 않는다. 승인 후 허용 필드만 명시적으로 매핑한다.

단, **현재 공개 행동 모델·To-Do에는 kind가 없다.** confirmation을 기존 모델에 넣으면서 kind를 버리는 방식은 금지한다. 이후 확인 행동 저장·unknown 처리 지원이 구현될 때까지 confirmation은 비공개 후보에만 유지한다. 이 계약은 공개 모델 migration·회차 관리·사용자 완료 처리를 추가하지 않는다.

## 6. 출처·근거 계약

Evidence는 각 작업의 evidence 배열 안에 있다. evidence_id의 유일 범위는 해당 작업 하나다.

| 필드 | 타입 | null | 의미 |
| --- | --- | --- | --- |
| `evidence_id` | Key string | 불가 | 작업 내 유일한 근거 ID |
| `source_key` | string, const `gov24` | 불가 | 입력 source_system에 대응하는 고정 출처 코드. 공개 버전의 source_key를 새로 확정하는 값 아님 |
| `source_url` | string, const 공식 Gov24 API 안내 URL | 불가 | 입력 root.source_url과 같아야 함 |
| `side` | `before` / `after` | 불가 | 인용할 원본 스냅샷 |
| `field_path` | JSON Pointer string, 최대 512자 | 불가 | 선택한 side 객체 안의 문자열 필드. 예: `/detail/지원내용`, `/support_conditions/0/지원대상` |
| `quote` | string, 1~1,000자 | 불가 | 해당 문자열 필드에 그대로 존재하는 연속 부분 문자열 |
| `targets` | JSON Pointer string[] | 불가 | 같은 작업의 data를 기준으로 뒷받침하는 결과 필드 1~30개. 예: `/benefits`, `/actions/0/due_date` |

공식 source_url은 `https://www.data.go.kr/data/15113968/openapi.do`다. 이는 원본 API의 제공 출처이며 개별 정책 신청 페이지를 의미하지 않는다. 신청 URL은 action.url과 그 근거로 따로 관리한다. 추가 출처를 모델이 인터넷에서 찾아 등록하거나 주소를 만들어 넣지 않는다.

field_path는 `/listing`, `/detail`, `/support_conditions` 중 하나 아래에서 시작하고 **문자열 leaf**로 해석돼야 한다. quote 비교는 저장된 원문 그대로 수행한다. 원본에 Unicode/공백 정규화를 적용해 인용이 있는 것처럼 만들지 않는다. 정규화 해시는 변경 비교용이고 인용 검사는 raw 원본용이다. 키의 `~`는 `~0`, `/`는 `~1`로 escape한다. JSON Pointer 표준은 [RFC 6901](https://www.rfc-editor.org/rfc/rfc6901)을 따른다.

### 결과별 근거 범위

- 현재 summary, 대상, 혜택, 기간, 방법, 행동: after 근거만 허용한다.
- change_summary, changes: before/after를 각각 연결한다. 신규에서 before 근거는 금지한다.
- null·빈 배열·제어 플래그·생성된 action_key·검토 사유는 직접 사실 인용이 없어도 된다. 단, 사실이 포함된 추가 조건은 반드시 근거를 연결한다.
- 값이 있는 날짜·조건 코드·설명은 자기 필드 또는 해당 데이터 묶음 전체를 지지하는 근거가 필요하다. `/eligibility` 같은 부모 target을 사용하면 그 하위 모든 채워진 조건을 인용들이 함께 지지해야 한다.
- action.evidence_ids의 근거에는 해당 action의 targets가 있어야 한다. 다른 행동의 인용을 빌려 근거를 충족했다고 판단하지 않는다.
- 날짜·URL에는 해당 정확한 leaf target을 명시해야 한다. 부모 target만으로 이 검사를 생략하지 않는다.
- 근거 없음: 사실 필드는 null, 배열은 [], requires_confirmation=true 및 추가 확인 사유. 생성형 추측으로 채우지 않는다.

인용 존재·숫자/날짜·URL 일치는 자동 검사하지만 **인용이 그 조건/행동을 의미적으로 뒷받침하는지**는 별도 사람 검수 대상이다. 출처 일치를 사실성 보증으로 표시하지 않는다.

## 7. 성공·부분 실패·전체 실패와 오류 코드

### 상태 조합 — 이것만 허용

| 최상위 status | summary.status | extraction.status | 최상위 error |
| --- | --- | --- | --- |
| success | success | success | null |
| partial | success | failed | null |
| partial | failed | success | null |
| failed | failed | failed | null; 각 작업 error에 원인 |
| failed | not_run | not_run | 전역 Error 객체 |

정보 부족을 제대로 표현한 결과는 실패가 아니라 success가 가능하다. 부분 실패는 정상 작업의 자료만 보존한다. partial을 완성된 분석 자료로 승인·게시하지 않는다. 두 작업은 동일한 고정 원본으로 독립 실행하므로 요약 실패만으로 추출을 생략하지 않는다. 키/모델 설정 실패·잘못된 입력·사전 크기 초과는 둘 다 not_run이다.

### Error — 모든 키 필수, null 불가

| 필드 | 타입 | 의미 |
| --- | --- | --- |
| `code` | 아래 enum string | 안정적인 분기 기준 |
| `message` | string, 1~200자 | 코드별 고정 안전 문구. 질문·원문·키·드라이버·제공자 원문 포함 금지 |
| `retryable` | boolean | 같은 입력/설정의 자동 재시도가 가능한 일시 오류인지 |

| code | 원인·기존 LLM 오류 연결 | retryable | message |
| --- | --- | --- | --- |
| `AI_INVALID_INPUT` | 사전 입력 계약·후보 선택·해시 불일치 | false | 분석 입력 계약을 확인하세요. |
| `AI_INPUT_TOO_LARGE` | 선택한 before+after 원본 합계 256 KiB 초과 | false | 분석 입력 크기 제한을 초과했습니다. |
| `AI_NOT_CONFIGURED` | LLM_NOT_CONFIGURED | false | 모델 설정을 확인하세요. |
| `AI_PROVIDER_AUTH_ERROR` | LLM_AUTH_ERROR | false | 모델 접근 권한을 확인하세요. |
| `AI_PROVIDER_REQUEST_REJECTED` | LLM_REQUEST_REJECTED | false | 모델 호출 설정을 확인하세요. |
| `AI_PROVIDER_RATE_LIMITED` | LLM_RATE_LIMITED | true | 모델 호출 한도에 도달했습니다. |
| `AI_PROVIDER_TIMEOUT` | LLM_TIMEOUT | true | 모델 호출 제한 시간을 초과했습니다. |
| `AI_PROVIDER_UNAVAILABLE` | LLM_UNAVAILABLE | true | 모델에 연결하지 못했습니다. |
| `AI_PROVIDER_BLOCKED` | LLM_BLOCKED | false | 모델의 안전 정책으로 분석을 완료하지 못했습니다. |
| `AI_RESPONSE_INVALID` | 잘못된 JSON·출력 타입·잘린 응답 등 LLM_INVALID_RESPONSE의 형식 실패 | false | 분석 응답 형식을 확인할 수 없습니다. |
| `AI_EVIDENCE_INVALID` | 존재하지 않는 인용·출처·근거 대상·추측 기한/URL | false | 분석 결과의 근거를 확인할 수 없습니다. |
| `AI_INTERNAL_ERROR` | 예상하지 못한 일반 실행 예외 | false | 분석을 완료하지 못했습니다. |

retryable=false도 운영자가 원인 해결·입력 수정·프롬프트 변경 후 새 실행을 요청할 수 있다. 같은 조건으로 무한 재시도하지 않는다는 뜻이다. JSON Schema는 코드별 retryable 값을 강제한다. message는 문서의 고정 매핑을 wrapper가 생성한다.

최상위 error에는 INVALID_INPUT/INPUT_TOO_LARGE/NOT_CONFIGURED/INTERNAL_ERROR만 허용한다. 나머지는 해당 작업 error에 둔다. 정상 입력 이후 공통 실행 실패로 두 작업을 시작하지 못했으면 최상위 INTERNAL_ERROR를 사용한다. 시스템 종료·사용자 취소 같은 제어 예외를 성공/부분 성공으로 바꾸지 않는다.

기존 AI의 LLM_INVALID_RESPONSE가 형식·근거 실패를 함께 나타내는 지점은 이 신규 진입점에서 구분해야 한다. 구조 파싱 실패는 RESPONSE_INVALID, 파싱 후 근거 검증 실패는 EVIDENCE_INVALID다. LLM_INVALID_INPUT도 원본의 사전 검증에서 발생했을 때만 전역 INVALID_INPUT으로 연결한다. 정상 원본 검증 후 wrapper가 잘못된 모델 요청을 구성해 발생한 오류는 해당 작업의 INTERNAL_ERROR로 처리한다. 기존 챗봇 오류 코드는 바꾸지 않는다. 이 결과는 내부 Python 반환 계약이며 새 HTTP 상태 코드를 정하는 문서가 아니다.

## 8. AI 함수 호출 계약

다음은 **AI 저장소에서 구현해야 하는 신규 함수**다. 현재 존재하는 함수라고 호출하지 않는다.

```python
from boso_ai.backend import analyze_collected_policy  # 다음 AI 구현에서 제공

result = analyze_collected_policy(
    client=client,  # 기존 GeminiClient, max_attempts=1로 구성
    packet=change_packet,  # 기존 입력 v1 전체 envelope. 형태 변경 없음
    candidate_id="11111111-1111-4111-8111-000000000001",
    prompt_version="collected-policy-v1",
)
output = result.model_dump(mode="json")
```

함수 시그니처:

```python
def analyze_collected_policy(
    *,
    client: GeminiClient,
    packet: Mapping,
    candidate_id: str,
    prompt_version: str = "collected-policy-v1",
) -> CollectedPolicyAnalysis: ...
```

- 한 번 호출에 후보 한 개를 분석한다. packet의 items가 여러 개여도 candidate_id로 정확히 한 item을 선택한다.
- envelope version=1, normalization=1, source_system/source_url, review_required=true, mode=detect 및 counts/중복 ID 등 입력 일관성을 검사한다.
- 선택한 item은 status=new/changed, comparison_kind=source_comparison, metadata_only=false여야 한다. unchanged/baseline은 AI_INVALID_INPUT이며 외부 호출하지 않는다.
- before·hash null 조합, after 필수, 서비스 ID 연결, raw/content hash 재계산을 검사한다. changed도 아직 공개 전이면 policy_id/policy_key=null일 수 있다. 공개 식별자 둘은 함께 null이거나 함께 값이 있어야 한다.
- UUID·해시를 wrapper가 입력에서 복사한다. 모델이 반환한 ID·모델명·성공 여부를 신뢰해 최상위 메타데이터로 사용하지 않는다.
- 선택한 원본 `before`, `after` 각각을 기존 digest용 JSON 직렬화로 UTF-8 인코딩한 byte 수의 합이 256 KiB 이하면 분석한다(null은 0 bytes). 초과하면 INPUT_TOO_LARGE이며 내용을 자르거나 일부만 성공으로 바꾸지 않는다.
- 입력을 검증·깊은 복사한 후 두 작업에 동일 원본을 사용한다. 기준일이 필요하면 입력 collected_on을 사용하되 상대 날짜의 연도를 추정하는 근거로 삼지 않는다.
- 두 작업의 모델 호출은 각각 최대 1회다. 백엔드는 분석용 client를 max_attempts=1로 구성한다. 전달된 client.settings.max_attempts가 1이 아니면 wrapper는 전역 AI_NOT_CONFIGURED로 거부하고 외부 호출하지 않는다. 공유 client를 몰래 변경하거나 기존 챗봇의 설정을 바꾸지 않는다. 실제 model·제한 시간·출력 토큰은 전달된 client 설정만 사용하며 AI 저장소 `.env`로 덮어쓰지 않는다.
- 두 작업이 하나의 외부 요청에서 함께 생성됐다고 가정하지 않는다. 기존 요약/행동 추출 작업을 미검수 입력에 맞춘 두 호출로 재사용한다. 출력 budget 부족으로 잘렸으면 RESPONSE_INVALID로 처리하고 가짜 완성 결과를 만들지 않는다.
- 예상 가능한 입력·제공자·검증 오류는 위 구조화 결과로 반환한다. 키·입력·제공자 응답을 담은 예외를 그대로 전달하지 않는다. 원문을 임의로 로그에 남기지 않는다.

### 모델 응답과 최종 wrapper 출력의 구분

공유 출력 Schema 전체를 Gemini `responseSchema`로 그대로 보내지 않는다. 공유 Schema는 wrapper가 만든 **최종 반환값**의 검증용이며 if/then/oneOf와 실패 응답까지 포함한다. 제공자의 지원 범위에 맞는 각 작업 전용 구조화 출력 모델을 별도로 사용한다.

각 모델 호출은 다음 두 키만 생성한다. 추가 키는 형식 오류다.

```text
summary 호출:    {data: SummaryData,    evidence: ModelEvidence[]}
extraction 호출: {data: ExtractionData, evidence: ModelEvidence[]}
```

ModelEvidence는 최종 Evidence의 `evidence_id`, `side`, `field_path`, `quote`, `targets`만 갖는다. wrapper가 검증된 입력에서 `source_key=gov24`, `source_url=packet.source_url`을 추가한다. 모델에 출처 URL·후보 ID·해시·실행 상태·오류 문구 생성을 맡기지 않는다. 이 추가 과정은 새로운 근거를 만드는 과정이 아니며 side/path/quote/targets를 바꾸거나 잘못된 인용을 고치지 않는다. 모델이 임의로 source_key/source_url을 덧붙인 응답도 추가 키로 거부한다.

기존 재사용 경계는 다음과 같다.

| 기존 요소 | 신규 계약에서 재사용 | 그대로 사용하면 안 되는 부분 |
| --- | --- | --- |
| GeminiClient / LLMSettings / LLMError | 네트워크·시간 제한·호출 구성·고정 오류 분류 | 중첩 재시도, 다른 `.env`로 설정 대체 |
| SummaryCandidate | summary/change_summary의 필드·길이 제한 | 확정 PolicyContext를 요구하는 기존 함수에 원본을 억지 변환 |
| EligibilityCandidate / EligibilityRules | 코드·연령·중복·추가 확인 검증 | 개인별 eligible 판정으로 해석 |
| ActionCandidate / PolicyActionInput | action_key/title/description/due_date/url 타입·길이 검증 | kind·근거를 버리고 confirmation을 공개 등록 |
| 기존 validate_grounding | 직접 인용·기한·허용 출처 검사의 원칙과 작은 검증 함수 | 원문이 content 한 문자열이라고 가정하는 검증 그대로 사용 |

### 해시를 재계산하는 정확한 규칙

서버 기존 `candidate_service.digest`와 `detection_service.business_payload`가 기준이다. JCS나 compact separators로 바꾸면 다른 해시가 되므로 사용하지 않는다.

```python
hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
```

raw hash는 before/after 객체 전체, content hash는 metadata 제외·NFC/공백 정리·지원조건 행 정렬을 적용한 business_payload 대상이다. 이 정규화 v1의 metadata 목록·정렬 규칙은 입력 문서와 서버 구현을 그대로 공유한다. 프롬프트 텍스트를 해시해 입력 해시라고 부르지 않는다. AI 저장소의 순수 입력 어댑터에서 동일 함수를 구현하고 예시 파일로 교차 확인한다.

### DB 후보에서 다시 구성할 때

반복 수집의 unchanged 출력으로 원래 변경 분석을 덮어쓰지 않는다. 백엔드는 `candidate.payload.change_detection`의 고정 before/after/hash를 사용하고 candidate_id는 DB 행 ID를 덧붙인다. source_system/source_url·mode·counts·items envelope는 같은 입력 v1으로 구성한다. 현재 state의 최신 원본으로 예전 후보의 해시를 바꾸지 않는다. 후속 변경으로 낡아진 후보는 검수·게시 시 최신성 검사로 처리한다.

## 9. 백엔드의 결과 검증 기준

검사는 아래 순서로 수행한다. 모델/AI wrapper가 success라고 보고해도 독립적으로 확인한다.

1. JSON Schema: Draft202012Validator와 date/uuid/uri FormatChecker를 함께 사용. 추가 키·누락·타입 변환·불가능한 날짜·상태 조합 거부.
2. 요청 연결: candidate_id, normalization version, 네 입력 해시, 실제 요청 모델·prompt_version이 고정 요청과 일치. before/after hash null 짝 검사. 실패 결과의 식별 정보도 가능한 범위에서 연결.
3. 원본 검증: 입력 원본 해시 재계산, ID 연결·출처 확인. 정상 출력의 before가 없는 요청에서 before evidence/change_summary/changes를 거부.
4. 근거 검증: 작업별 evidence_id 유일, side 존재, JSON Pointer 해석, 문자열 leaf, quote 원문 연속 부분 문자열. targets가 같은 data에 존재하며 같은 작업만 가리키는지 확인.
5. 범위 검증: 현재 사실에 before 근거만 쓰지 못하게 하고, 변경 비교는 양쪽 근거를 확인. non-null 사실·채워진 조건·행동에 근거가 연결되어 있는지 확인.
6. 날짜/URL 검증: 날짜 leaf target의 관련 after quote에 `(?<!\d)YYYY-MM-DD(?!\d)`가 존재. 기간 순서와 **해당 행동/기간을 뜻하는지** 확인. URL은 문자열 leaf 전체와 일치하고 기존 public_url 규칙 통과. raw query를 잘라 새 URL로 만들면 거부.
7. 조건/행동 검증: 기존 EligibilityRules의 연령 범위·중복·코드·추가 확인 제약과 AI의 더 엄격한 불확실 조건 규칙 확인. action_key 유일, evidence_ids 해석, kind와 행동 의미·review flag 일관성 확인.
8. 변경 비교: modified는 before/after가 실제로 다름. added/removed는 누락 쪽 필드의 부재와 존재 쪽 원문을 확인. 원본에 차이는 있어도 정책 의미 차이가 불확실하면 확정 변화로 승인하지 않음.
9. 결과 처리: 검증 실패한 작업 data/evidence는 사용하지 않는다. 검증한 작업만 남겨 partial 또는 failed로 기록하고 해당 작업을 AI_EVIDENCE_INVALID/AI_RESPONSE_INVALID로 분류. AI가 보낸 원래 결과는 비공개 감사 자료로 분리할 수 있지만 게시 자료로 사용하지 않음.

Schema만으로 원문 인용·입력 해시 일치·배열 ID 중복·의미적 사실성을 검증할 수 없다. 스키마 통과를 근거 검수 통과로 표시하지 않는다. JSON Schema의 format 검증 활성화는 [공식 validation 명세](https://json-schema.org/draft/2020-12/json-schema-validation)를 따른다.

## 10. 저장·중복 분석·재시도 책임

| 작업 | AI | 백엔드 |
| --- | --- | --- |
| 수집/기존 정책 식별·변경 감지 | 수행 안 함 | 담당 |
| 원본 입력 검증·요약·조건/행동 후보·근거 반환 | 담당 | 입력/결과를 다시 검증 |
| DB 연결·분석 결과 저장·후보 최신성 | 수행 안 함 | 담당 |
| 동일 입력의 분석 잠금·캐시·재시도 | client 재시도 1회로 제한 | 담당 |
| 공식 출처 재검수·승인·버전 등록 | 수행 안 함 | 담당 |
| 사용자별 적용 판단·To-Do·알림 | 수행 안 함 | 담당 |

백엔드의 중복 키는 `(candidate_id, contract_version, normalization_version, before_hash, after_hash, before_raw_hash, after_raw_hash, model, prompt_version, AI 구현 커밋/패키지 버전)`이다. null도 동일한 직렬화 규칙으로 포함한다. after_hash만으로 캐시하면 복원·이전 내용 비교가 누락되므로 금지한다. model은 wrapper가 client 설정에서 복사한 실제 요청 모델명이다. alias를 사용했다면 원래 요청명을 그대로 기록하고, 제공자 모델 버전을 알 수 있을 때 비공개 시도 기록에 추가한다. alias가 가리키는 모델 변경 시 캐시 갱신 정책은 백엔드 운영 책임이다.

- 검증된 success만 정상 캐시로 재사용한다. partial/failed를 성공 캐시로 반환하지 않는다.
- 동일 키의 동시 요청은 백엔드가 실행 중 하나로 묶는다. 실패해도 후보 ID를 새로 만들지 않고 시도 이력을 분리한다.
- 각 시도의 입력·성공 자료·오류·실행 시각·실제 AI 구현 버전을 비공개로 보존한다. 일부 성공도 삭제하지 않는다.
- v1은 재시도 인터페이스를 단순하게 유지하기 위해 **후보 전체를 다시 분석**한다. 서로 다른 시도의 두 작업을 자동 합쳐 성공으로 만들지 않는다.
- retryable=true인 실패가 있으면 최초 포함 최대 3회 시도, 예를 들어 2초·8초와 소량 지터로 재시도한다. AI 자체 중첩 재시도를 하지 않는다. 후보당 최대 6회 모델 호출이 가능하며 timeout 후 이미 처리된 외부 과금까지 취소/중복 방지한다고 보장하지 않는다.
- 형식·근거 오류는 자동 반복하지 않고 검수·프롬프트 수정 대상으로 남긴다. 결과 저장 실패 시 원래 시도와 연결해 복구하고 외부 호출을 무조건 반복하지 않는다.
- 저장 테이블·스케줄러·승인 CLI의 실제 추가는 다음 백엔드 단계다. 이번 계약으로 DB 스키마를 추가하지 않는다.

## 11. 전체 JSON 예시

**아래는 실제 정책이 아닌 가상 계약 예시이며 Gemini 실제 응답이 아니다.** 임의 금액·기간을 실제 정책 안내나 운영 후보에 등록하지 않는다. www.gov.kr 주소도 예시 원본 문자열일 뿐 이 가상 정책의 실제 신청 페이지를 뜻하지 않는다. 모든 해시는 서버 정규화 v1으로 계산했다.

### 11.1 new_policy: 신규 정책, 신청·확인 행동 동시 추출

입력 packet:

```json
{
  "contract_version": 1,
  "normalization_version": 1,
  "source_system": "gov24",
  "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
  "review_required": true,
  "mode": "detect",
  "counts": {
    "new": 1,
    "changed": 0,
    "unchanged": 0
  },
  "items": [
    {
      "external_id": "EXAMPLE_001",
      "policy_id": null,
      "policy_key": null,
      "status": "new",
      "comparison_kind": "source_comparison",
      "collected_on": "2026-11-29",
      "revision": 1,
      "candidate_id": "11111111-1111-4111-8111-000000000001",
      "before_hash": null,
      "after_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
      "before_raw_hash": null,
      "after_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
      "metadata_only": false,
      "before": null,
      "after": {
        "listing": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원"
        },
        "detail": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원",
          "지원대상": "서울 거주 만 19세 이상입니다.",
          "지원내용": "월 10,000원을 지원합니다.",
          "사업기간": "2026-12-01부터 2026-12-31까지 적용합니다.",
          "신청기한": "2026-11-29부터 2026-12-10까지 신청합니다.",
          "신청방법": "공식 누리집에서 온라인 신청합니다.",
          "신청행동": "2026-12-10까지 공식 누리집에서 신청하세요.",
          "확인행동": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
          "온라인신청사이트URL": "https://www.gov.kr"
        },
        "support_conditions": []
      },
      "changed_fields": [
        "listing",
        "detail",
        "support_conditions"
      ]
    }
  ]
}
```

출력 JSON:

```json
{
  "contract_version": 1,
  "candidate_id": "11111111-1111-4111-8111-000000000001",
  "normalization_version": 1,
  "input_hashes": {
    "before_hash": null,
    "after_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
    "before_raw_hash": null,
    "after_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5"
  },
  "status": "success",
  "model": "gemini-3.5-flash-lite",
  "prompt_version": "collected-policy-v1",
  "needs_review": true,
  "summary": {
    "status": "success",
    "data": {
      "summary": "서울 거주 만 19세 이상입니다. 월 10,000원을 지원합니다. 공식 누리집에서 온라인 신청합니다.",
      "change_summary": null,
      "additional_checks": []
    },
    "evidence": [
      {
        "evidence_id": "s_target",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원대상",
        "quote": "서울 거주 만 19세 이상입니다.",
        "targets": [
          "/summary"
        ]
      },
      {
        "evidence_id": "s_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "월 10,000원을 지원합니다.",
        "targets": [
          "/summary"
        ]
      },
      {
        "evidence_id": "s_method",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청방법",
        "quote": "공식 누리집에서 온라인 신청합니다.",
        "targets": [
          "/summary"
        ]
      }
    ],
    "error": null
  },
  "extraction": {
    "status": "success",
    "data": {
      "target_description": "서울 거주 만 19세 이상입니다.",
      "eligibility": {
        "age_min": 19,
        "age_max": null,
        "region_codes": [
          "seoul"
        ],
        "transport_cards": [],
        "transport_modes": [],
        "additional_requirements": [],
        "requires_confirmation": false
      },
      "benefits": "월 10,000원을 지원합니다.",
      "effective_period": {
        "start_date": "2026-12-01",
        "end_date": "2026-12-31",
        "text": "2026-12-01부터 2026-12-31까지 적용합니다."
      },
      "application_period": {
        "start_date": "2026-11-29",
        "end_date": "2026-12-10",
        "text": "2026-11-29부터 2026-12-10까지 신청합니다."
      },
      "application_method": "공식 누리집에서 온라인 신청합니다.",
      "changes": [],
      "actions": [
        {
          "kind": "application",
          "action_key": "apply-transport-support",
          "title": "공식 누리집에서 신청",
          "description": "2026-12-10까지 공식 누리집에서 신청하세요.",
          "due_date": "2026-12-10",
          "url": "https://www.gov.kr",
          "evidence_ids": [
            "x_apply",
            "x_url"
          ],
          "needs_review": false,
          "review_reasons": []
        },
        {
          "kind": "confirmation",
          "action_key": "check-residence-condition",
          "title": "공식 누리집에서 거주지 조건 확인",
          "description": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
          "due_date": null,
          "url": "https://www.gov.kr",
          "evidence_ids": [
            "x_check",
            "x_url"
          ],
          "needs_review": false,
          "review_reasons": []
        }
      ],
      "additional_checks": []
    },
    "evidence": [
      {
        "evidence_id": "x_target",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원대상",
        "quote": "서울 거주 만 19세 이상입니다.",
        "targets": [
          "/target_description",
          "/eligibility/age_min",
          "/eligibility/region_codes/0"
        ]
      },
      {
        "evidence_id": "x_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "월 10,000원을 지원합니다.",
        "targets": [
          "/benefits"
        ]
      },
      {
        "evidence_id": "x_effective",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/사업기간",
        "quote": "2026-12-01부터 2026-12-31까지 적용합니다.",
        "targets": [
          "/effective_period/start_date",
          "/effective_period/end_date",
          "/effective_period/text"
        ]
      },
      {
        "evidence_id": "x_application",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청기한",
        "quote": "2026-11-29부터 2026-12-10까지 신청합니다.",
        "targets": [
          "/application_period/start_date",
          "/application_period/end_date",
          "/application_period/text"
        ]
      },
      {
        "evidence_id": "x_method",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청방법",
        "quote": "공식 누리집에서 온라인 신청합니다.",
        "targets": [
          "/application_method"
        ]
      },
      {
        "evidence_id": "x_apply",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청행동",
        "quote": "2026-12-10까지 공식 누리집에서 신청하세요.",
        "targets": [
          "/actions/0/title",
          "/actions/0/description",
          "/actions/0/due_date"
        ]
      },
      {
        "evidence_id": "x_check",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/확인행동",
        "quote": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
        "targets": [
          "/actions/1/title",
          "/actions/1/description"
        ]
      },
      {
        "evidence_id": "x_url",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/온라인신청사이트URL",
        "quote": "https://www.gov.kr",
        "targets": [
          "/actions/0/url",
          "/actions/1/url"
        ]
      }
    ],
    "error": null
  },
  "error": null
}
```

### 11.2 changed_policy: 혜택·신청 마감일 변경

입력 packet:

```json
{
  "contract_version": 1,
  "normalization_version": 1,
  "source_system": "gov24",
  "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
  "review_required": true,
  "mode": "detect",
  "counts": {
    "new": 0,
    "changed": 1,
    "unchanged": 0
  },
  "items": [
    {
      "external_id": "EXAMPLE_001",
      "policy_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
      "policy_key": "gov24-example_001",
      "status": "changed",
      "comparison_kind": "source_comparison",
      "collected_on": "2026-11-29",
      "revision": 2,
      "candidate_id": "11111111-1111-4111-8111-000000000002",
      "before_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
      "after_hash": "7e337d3821f35cf43144f466b20f58056e8c13e746bf93960d08ea031bf8c925",
      "before_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
      "after_raw_hash": "7e337d3821f35cf43144f466b20f58056e8c13e746bf93960d08ea031bf8c925",
      "metadata_only": false,
      "before": {
        "listing": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원"
        },
        "detail": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원",
          "지원대상": "서울 거주 만 19세 이상입니다.",
          "지원내용": "월 10,000원을 지원합니다.",
          "사업기간": "2026-12-01부터 2026-12-31까지 적용합니다.",
          "신청기한": "2026-11-29부터 2026-12-10까지 신청합니다.",
          "신청방법": "공식 누리집에서 온라인 신청합니다.",
          "신청행동": "2026-12-10까지 공식 누리집에서 신청하세요.",
          "확인행동": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
          "온라인신청사이트URL": "https://www.gov.kr"
        },
        "support_conditions": []
      },
      "after": {
        "listing": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원"
        },
        "detail": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원",
          "지원대상": "서울 거주 만 19세 이상입니다.",
          "지원내용": "월 20,000원을 지원합니다.",
          "사업기간": "2026-12-01부터 2026-12-31까지 적용합니다.",
          "신청기한": "2026-11-29부터 2026-12-15까지 신청합니다.",
          "신청방법": "공식 누리집에서 온라인 신청합니다.",
          "신청행동": "2026-12-15까지 공식 누리집에서 신청하세요.",
          "확인행동": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
          "온라인신청사이트URL": "https://www.gov.kr"
        },
        "support_conditions": []
      },
      "changed_fields": [
        "detail"
      ]
    }
  ]
}
```

출력 JSON:

```json
{
  "contract_version": 1,
  "candidate_id": "11111111-1111-4111-8111-000000000002",
  "normalization_version": 1,
  "input_hashes": {
    "before_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
    "after_hash": "7e337d3821f35cf43144f466b20f58056e8c13e746bf93960d08ea031bf8c925",
    "before_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
    "after_raw_hash": "7e337d3821f35cf43144f466b20f58056e8c13e746bf93960d08ea031bf8c925"
  },
  "status": "success",
  "model": "gemini-3.5-flash-lite",
  "prompt_version": "collected-policy-v1",
  "needs_review": true,
  "summary": {
    "status": "success",
    "data": {
      "summary": "서울 거주 만 19세 이상입니다. 월 20,000원을 지원합니다. 공식 누리집에서 온라인 신청합니다.",
      "change_summary": "지원 금액과 신청 마감일이 변경되었습니다.",
      "additional_checks": []
    },
    "evidence": [
      {
        "evidence_id": "s_target",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원대상",
        "quote": "서울 거주 만 19세 이상입니다.",
        "targets": [
          "/summary"
        ]
      },
      {
        "evidence_id": "s_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "월 20,000원을 지원합니다.",
        "targets": [
          "/summary"
        ]
      },
      {
        "evidence_id": "s_method",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청방법",
        "quote": "공식 누리집에서 온라인 신청합니다.",
        "targets": [
          "/summary"
        ]
      },
      {
        "evidence_id": "s_old_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "before",
        "field_path": "/detail/지원내용",
        "quote": "월 10,000원을 지원합니다.",
        "targets": [
          "/change_summary"
        ]
      },
      {
        "evidence_id": "s_new_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "월 20,000원을 지원합니다.",
        "targets": [
          "/change_summary"
        ]
      },
      {
        "evidence_id": "s_old_period",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "before",
        "field_path": "/detail/신청기한",
        "quote": "2026-11-29부터 2026-12-10까지 신청합니다.",
        "targets": [
          "/change_summary"
        ]
      },
      {
        "evidence_id": "s_new_period",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청기한",
        "quote": "2026-11-29부터 2026-12-15까지 신청합니다.",
        "targets": [
          "/change_summary"
        ]
      }
    ],
    "error": null
  },
  "extraction": {
    "status": "success",
    "data": {
      "target_description": "서울 거주 만 19세 이상입니다.",
      "eligibility": {
        "age_min": 19,
        "age_max": null,
        "region_codes": [
          "seoul"
        ],
        "transport_cards": [],
        "transport_modes": [],
        "additional_requirements": [],
        "requires_confirmation": false
      },
      "benefits": "월 20,000원을 지원합니다.",
      "effective_period": {
        "start_date": "2026-12-01",
        "end_date": "2026-12-31",
        "text": "2026-12-01부터 2026-12-31까지 적용합니다."
      },
      "application_period": {
        "start_date": "2026-11-29",
        "end_date": "2026-12-15",
        "text": "2026-11-29부터 2026-12-15까지 신청합니다."
      },
      "application_method": "공식 누리집에서 온라인 신청합니다.",
      "changes": [
        {
          "field": "benefits",
          "change_type": "modified",
          "before": "월 10,000원을 지원합니다.",
          "after": "월 20,000원을 지원합니다.",
          "description": "월 지원 금액 변경"
        },
        {
          "field": "application_period",
          "change_type": "modified",
          "before": "2026-11-29부터 2026-12-10까지 신청합니다.",
          "after": "2026-11-29부터 2026-12-15까지 신청합니다.",
          "description": "신청 마감일 변경"
        }
      ],
      "actions": [
        {
          "kind": "application",
          "action_key": "apply-transport-support",
          "title": "공식 누리집에서 신청",
          "description": "2026-12-15까지 공식 누리집에서 신청하세요.",
          "due_date": "2026-12-15",
          "url": "https://www.gov.kr",
          "evidence_ids": [
            "x_apply",
            "x_url"
          ],
          "needs_review": false,
          "review_reasons": []
        },
        {
          "kind": "confirmation",
          "action_key": "check-residence-condition",
          "title": "공식 누리집에서 거주지 조건 확인",
          "description": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
          "due_date": null,
          "url": "https://www.gov.kr",
          "evidence_ids": [
            "x_check",
            "x_url"
          ],
          "needs_review": false,
          "review_reasons": []
        }
      ],
      "additional_checks": []
    },
    "evidence": [
      {
        "evidence_id": "x_target",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원대상",
        "quote": "서울 거주 만 19세 이상입니다.",
        "targets": [
          "/target_description",
          "/eligibility/age_min",
          "/eligibility/region_codes/0"
        ]
      },
      {
        "evidence_id": "x_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "월 20,000원을 지원합니다.",
        "targets": [
          "/benefits"
        ]
      },
      {
        "evidence_id": "x_effective",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/사업기간",
        "quote": "2026-12-01부터 2026-12-31까지 적용합니다.",
        "targets": [
          "/effective_period/start_date",
          "/effective_period/end_date",
          "/effective_period/text"
        ]
      },
      {
        "evidence_id": "x_application",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청기한",
        "quote": "2026-11-29부터 2026-12-15까지 신청합니다.",
        "targets": [
          "/application_period/start_date",
          "/application_period/end_date",
          "/application_period/text"
        ]
      },
      {
        "evidence_id": "x_method",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청방법",
        "quote": "공식 누리집에서 온라인 신청합니다.",
        "targets": [
          "/application_method"
        ]
      },
      {
        "evidence_id": "x_apply",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청행동",
        "quote": "2026-12-15까지 공식 누리집에서 신청하세요.",
        "targets": [
          "/actions/0/title",
          "/actions/0/description",
          "/actions/0/due_date"
        ]
      },
      {
        "evidence_id": "x_check",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/확인행동",
        "quote": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
        "targets": [
          "/actions/1/title",
          "/actions/1/description"
        ]
      },
      {
        "evidence_id": "x_url",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/온라인신청사이트URL",
        "quote": "https://www.gov.kr",
        "targets": [
          "/actions/0/url",
          "/actions/1/url"
        ]
      },
      {
        "evidence_id": "x_before_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "before",
        "field_path": "/detail/지원내용",
        "quote": "월 10,000원을 지원합니다.",
        "targets": [
          "/changes/0/before",
          "/changes/0/description"
        ]
      },
      {
        "evidence_id": "x_after_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "월 20,000원을 지원합니다.",
        "targets": [
          "/changes/0/after",
          "/changes/0/description"
        ]
      },
      {
        "evidence_id": "x_before_application",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "before",
        "field_path": "/detail/신청기한",
        "quote": "2026-11-29부터 2026-12-10까지 신청합니다.",
        "targets": [
          "/changes/1/before",
          "/changes/1/description"
        ]
      },
      {
        "evidence_id": "x_after_application",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청기한",
        "quote": "2026-11-29부터 2026-12-15까지 신청합니다.",
        "targets": [
          "/changes/1/after",
          "/changes/1/description"
        ]
      }
    ],
    "error": null
  },
  "error": null
}
```

### 11.3 insufficient_information: 정보 부족을 정상적으로 표현

입력 packet:

```json
{
  "contract_version": 1,
  "normalization_version": 1,
  "source_system": "gov24",
  "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
  "review_required": true,
  "mode": "detect",
  "counts": {
    "new": 1,
    "changed": 0,
    "unchanged": 0
  },
  "items": [
    {
      "external_id": "EXAMPLE_001",
      "policy_id": null,
      "policy_key": null,
      "status": "new",
      "comparison_kind": "source_comparison",
      "collected_on": "2026-11-29",
      "revision": 1,
      "candidate_id": "11111111-1111-4111-8111-000000000003",
      "before_hash": null,
      "after_hash": "3ff1d03617b94f89ddce7a2478b13ce512222a4d00f67ea9836a9b2e12697461",
      "before_raw_hash": null,
      "after_raw_hash": "3ff1d03617b94f89ddce7a2478b13ce512222a4d00f67ea9836a9b2e12697461",
      "metadata_only": false,
      "before": null,
      "after": {
        "listing": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 정보 부족 안내"
        },
        "detail": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 정보 부족 안내",
          "지원내용": "세부 지원 조건과 금액은 추후 안내합니다."
        },
        "support_conditions": []
      },
      "changed_fields": [
        "listing",
        "detail",
        "support_conditions"
      ]
    }
  ]
}
```

출력 JSON:

```json
{
  "contract_version": 1,
  "candidate_id": "11111111-1111-4111-8111-000000000003",
  "normalization_version": 1,
  "input_hashes": {
    "before_hash": null,
    "after_hash": "3ff1d03617b94f89ddce7a2478b13ce512222a4d00f67ea9836a9b2e12697461",
    "before_raw_hash": null,
    "after_raw_hash": "3ff1d03617b94f89ddce7a2478b13ce512222a4d00f67ea9836a9b2e12697461"
  },
  "status": "success",
  "model": "gemini-3.5-flash-lite",
  "prompt_version": "collected-policy-v1",
  "needs_review": true,
  "summary": {
    "status": "success",
    "data": {
      "summary": "세부 지원 조건과 금액은 추후 안내 예정입니다.",
      "change_summary": null,
      "additional_checks": [
        "지원 대상·금액·기간·신청 방법 확인 필요"
      ]
    },
    "evidence": [
      {
        "evidence_id": "s_missing",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "세부 지원 조건과 금액은 추후 안내합니다.",
        "targets": [
          "/summary"
        ]
      }
    ],
    "error": null
  },
  "extraction": {
    "status": "success",
    "data": {
      "target_description": null,
      "eligibility": {
        "age_min": null,
        "age_max": null,
        "region_codes": [],
        "transport_cards": [],
        "transport_modes": [],
        "additional_requirements": [],
        "requires_confirmation": true
      },
      "benefits": null,
      "effective_period": {
        "start_date": null,
        "end_date": null,
        "text": null
      },
      "application_period": {
        "start_date": null,
        "end_date": null,
        "text": null
      },
      "application_method": null,
      "changes": [],
      "actions": [],
      "additional_checks": [
        "지원 대상·금액·적용 기간·신청 기간·방법의 공식 근거가 필요합니다.",
        "원문에 확인 행동 지시도 없어 행동을 생성하지 않았습니다."
      ]
    },
    "evidence": [],
    "error": null
  },
  "error": null
}
```

### 11.4 partial_failure: 요약 성공·추출 timeout

입력은 11.1의 신규 정책 packet과 동일하다.

출력 JSON:

```json
{
  "contract_version": 1,
  "candidate_id": "11111111-1111-4111-8111-000000000001",
  "normalization_version": 1,
  "input_hashes": {
    "before_hash": null,
    "after_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
    "before_raw_hash": null,
    "after_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5"
  },
  "status": "partial",
  "model": "gemini-3.5-flash-lite",
  "prompt_version": "collected-policy-v1",
  "needs_review": true,
  "summary": {
    "status": "success",
    "data": {
      "summary": "서울 거주 만 19세 이상입니다. 월 10,000원을 지원합니다. 공식 누리집에서 온라인 신청합니다.",
      "change_summary": null,
      "additional_checks": []
    },
    "evidence": [
      {
        "evidence_id": "s_target",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원대상",
        "quote": "서울 거주 만 19세 이상입니다.",
        "targets": [
          "/summary"
        ]
      },
      {
        "evidence_id": "s_benefit",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/지원내용",
        "quote": "월 10,000원을 지원합니다.",
        "targets": [
          "/summary"
        ]
      },
      {
        "evidence_id": "s_method",
        "source_key": "gov24",
        "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
        "side": "after",
        "field_path": "/detail/신청방법",
        "quote": "공식 누리집에서 온라인 신청합니다.",
        "targets": [
          "/summary"
        ]
      }
    ],
    "error": null
  },
  "extraction": {
    "status": "failed",
    "data": null,
    "evidence": [],
    "error": {
      "code": "AI_PROVIDER_TIMEOUT",
      "message": "모델 호출 제한 시간을 초과했습니다.",
      "retryable": true
    }
  },
  "error": null
}
```

### 11.5 total_failure: 두 작업 모두 제공자 실패

입력은 11.1의 신규 정책 packet과 동일하다.

출력 JSON:

```json
{
  "contract_version": 1,
  "candidate_id": "11111111-1111-4111-8111-000000000001",
  "normalization_version": 1,
  "input_hashes": {
    "before_hash": null,
    "after_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
    "before_raw_hash": null,
    "after_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5"
  },
  "status": "failed",
  "model": "gemini-3.5-flash-lite",
  "prompt_version": "collected-policy-v1",
  "needs_review": true,
  "summary": {
    "status": "failed",
    "data": null,
    "evidence": [],
    "error": {
      "code": "AI_PROVIDER_UNAVAILABLE",
      "message": "모델에 연결하지 못했습니다.",
      "retryable": true
    }
  },
  "extraction": {
    "status": "failed",
    "data": null,
    "evidence": [],
    "error": {
      "code": "AI_PROVIDER_UNAVAILABLE",
      "message": "모델에 연결하지 못했습니다.",
      "retryable": true
    }
  },
  "error": null
}
```

### 11.6 invalid_input: unchanged 후보 분석 요청 거부

입력 packet:

```json
{
  "contract_version": 1,
  "normalization_version": 1,
  "source_system": "gov24",
  "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
  "review_required": true,
  "mode": "detect",
  "counts": {
    "new": 1,
    "changed": 0,
    "unchanged": 0
  },
  "items": [
    {
      "external_id": "EXAMPLE_001",
      "policy_id": null,
      "policy_key": null,
      "status": "unchanged",
      "comparison_kind": "source_comparison",
      "collected_on": "2026-11-29",
      "revision": 1,
      "candidate_id": "11111111-1111-4111-8111-000000000001",
      "before_hash": null,
      "after_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
      "before_raw_hash": null,
      "after_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
      "metadata_only": false,
      "before": null,
      "after": {
        "listing": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원"
        },
        "detail": {
          "서비스ID": "EXAMPLE_001",
          "서비스명": "검증용 가상 교통비 지원",
          "지원대상": "서울 거주 만 19세 이상입니다.",
          "지원내용": "월 10,000원을 지원합니다.",
          "사업기간": "2026-12-01부터 2026-12-31까지 적용합니다.",
          "신청기한": "2026-11-29부터 2026-12-10까지 신청합니다.",
          "신청방법": "공식 누리집에서 온라인 신청합니다.",
          "신청행동": "2026-12-10까지 공식 누리집에서 신청하세요.",
          "확인행동": "신청 전에 공식 누리집에서 거주지 조건을 확인하세요.",
          "온라인신청사이트URL": "https://www.gov.kr"
        },
        "support_conditions": []
      },
      "changed_fields": [
        "listing",
        "detail",
        "support_conditions"
      ]
    }
  ]
}
```

출력 JSON:

```json
{
  "contract_version": 1,
  "candidate_id": "11111111-1111-4111-8111-000000000001",
  "normalization_version": 1,
  "input_hashes": {
    "before_hash": null,
    "after_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
    "before_raw_hash": null,
    "after_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5"
  },
  "status": "failed",
  "model": "gemini-3.5-flash-lite",
  "prompt_version": "collected-policy-v1",
  "needs_review": true,
  "summary": {
    "status": "not_run",
    "data": null,
    "evidence": [],
    "error": null
  },
  "extraction": {
    "status": "not_run",
    "data": null,
    "evidence": [],
    "error": null
  },
  "error": {
    "code": "AI_INVALID_INPUT",
    "message": "분석 입력 계약을 확인하세요.",
    "retryable": false
  }
}
```

### 11.7 evidence_failure: 두 작업의 근거 검증 실패

입력은 11.1의 신규 정책 packet과 동일하다.

출력 JSON:

```json
{
  "contract_version": 1,
  "candidate_id": "11111111-1111-4111-8111-000000000001",
  "normalization_version": 1,
  "input_hashes": {
    "before_hash": null,
    "after_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5",
    "before_raw_hash": null,
    "after_raw_hash": "010e1a3e310c7c92cad38bb6476aa119eb82d017029141297f3800ce75b63fd5"
  },
  "status": "failed",
  "model": "gemini-3.5-flash-lite",
  "prompt_version": "collected-policy-v1",
  "needs_review": true,
  "summary": {
    "status": "failed",
    "data": null,
    "evidence": [],
    "error": {
      "code": "AI_EVIDENCE_INVALID",
      "message": "분석 결과의 근거를 확인할 수 없습니다.",
      "retryable": false
    }
  },
  "extraction": {
    "status": "failed",
    "data": null,
    "evidence": [],
    "error": {
      "code": "AI_EVIDENCE_INVALID",
      "message": "분석 결과의 근거를 확인할 수 없습니다.",
      "retryable": false
    }
  },
  "error": null
}
```


## 12. 양쪽 구현의 완료 기준

- AI: 기존 함수/챗봇 회귀 유지, 신규 함수의 입력 검증·7개 예시 구조·근거 검사·오류 매핑·재시도 1회 제한을 대역으로 검증. 금액/기한·before 참조·원문 속 명령·가짜 URL·없는 quote 음성 사례 포함.
- 백엔드: 공유 스키마와 독립 근거 검사, 요청 해시 연결, 비공개 저장·동시 중복 방지·시도 이력·CLI 검수 연결. confirmation 공개는 행동 종류 지원 전까지 차단.
- 문서 예시 전체를 Schema + FormatChecker로 검증하고 원본 해시·인용·target·날짜/URL 연결을 교차 검증한다.
- 실제 Gemini 품질·실제 DB 연동·운영 정책 승인·게시·프론트 연결은 별도 검증으로 기록한다. 계약 작성만으로 완료라고 표시하지 않는다.

## 13. 이번 계약 자료의 검증 결과

- 출력 Schema의 Draft 2020-12 메타 스키마 검사 통과.
- 전체 예시 7건에 Schema + FormatChecker 검증 통과.
- 예시의 원본/정규화 해시, 후보 ID 연결, 인용·JSON Pointer·target·기한·URL·상태 조합을 별도 임시 검증 도구로 대조하여 통과.
- 누락 필드·추가 필드·잘못된 상태·불가능한 날짜·알 수 없는 행동 종류·잘못된 해시·요약 근거 누락·retryable 불일치 등 스키마 오류와 가짜 인용·포인터·해시·기한·URL·근거 ID·before 오용을 합한 오류 예시 15건 거부 확인.
- 문서 내 JSON 코드 블록은 예시 파일과 동일한 자료다. 가상 예시 작성·검증이며 실제 Gemini 호출 결과가 아니다.
- 선행 수집 PR #12와 변경 감지 PR #13의 develop 병합 및 ancestor 관계를 확인했다. 기준 커밋은 `76d8a691562384a4243dc28066ecd9cfb0176fb1`이며, 구현 코드는 이 기준에 이미 포함되어 중복 추가하지 않는다.
- 이 기준과 계약 문서를 함께 둔 환경에서 `uv sync --locked --extra dev` 후 `uv run python scripts/check.py`를 재실행해 **504개 통과, 실패 0개, 제외 0개**를 확인했다. Ruff lint·문서 Python 예시를 포함한 format·Git 공백 검사도 통과했다.
- PostgreSQL 17 전용 폐기용 컨테이너를 사용하고 runtime/migration/test DB 연결을 모두 격리했다. 마이그레이션·RLS·동시성 검사를 포함했으며 검증 후 컨테이너를 제거했다. 기존 SQLite 표현식 인덱스 관련 경고 4개가 있었다.
- 검사 로그는 `.backups/policy-ai-contract-validation/regression.log`에 보관하며 Git에서 제외한다. 애플리케이션·DB 스키마·의존성·기존 35건 검수 자료는 변경하지 않았고 운영 DB·배포·PR 병합은 수행하지 않았다.

양쪽 저장소에서 출력 예시의 형태를 확인하는 최소 Python 코드는 다음과 같다. jsonschema는 검증 도구 환경에 설치하며 이 문서 작업에서 서버 의존성에 추가하지 않았다. 원문 검증 9단계는 별도 구현해야 한다.

```python
import json
from pathlib import Path
from jsonschema import Draft202012Validator, FormatChecker

base = Path("docs/contracts")
schema = json.loads((base / "policy-ai-analysis-output-v1.schema.json").read_text(encoding="utf-8"))
examples = json.loads((base / "policy-ai-analysis-v1.examples.json").read_text(encoding="utf-8"))
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema, format_checker=FormatChecker())
for example in examples["examples"]:
    validator.validate(example["output"])
```
