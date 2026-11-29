# AI 분석·검수 승인·정책 게시

4단계 게시 후 사용자 반영·알림·복구는 [정책 사용자 영향](policy-user-impact.md)을 따른다. 실제 새 버전 게시 시 같은 트랜잭션에서 실행한다.

## 행동 식별자 검수 규칙

- 같은 신청·등록·갱신 행동의 설명·기한·URL만 바뀌면 기존 action_key를 유지한다. 버전 번호·날짜·문구 변경을 이유로 새 키를 만들지 않는다.
- 행동의 실제 목적과 수행 내용이 별개인 새 행동에만 새 키를 부여한다. 삭제한 행동의 키를 다른 의미의 행동에 재사용하지 않는다.
- 기존 완료 행동은 같은 키의 정책 버전 변경만으로 재수행하지 않는다. 재수행 회차 관리 기능은 이번 범위가 아니다. 같은 행동에 새 키를 주면 새 To-Do가 생길 수 있으므로 검수자가 이전 공개 행동과 비교해야 한다.
- action_sources는 AI 후보 키와 검수 후 공개 키의 대응이다. 검수자는 기존 공개 키를 유지하도록 매핑할 수 있다. confirmation을 신청 행동으로 바꿔 공개하지 않는다.

정책 변경 감지의 고정 원본을 AI에 전달하고, 독립 검증된 분석을 비공개로 저장한다. 검수 승인과 실제 정책 게시는 별도 CLI 명령이다. AI 결과 자체는 공개 정책이 아니다.

## 현재 통합 상태

- 기준 백엔드: `develop`의 `12e3991`(계약 PR #14 및 검수 자료 공유 PR #15 병합).
- AI PR #13의 develop 병합 커밋 `173050d5826fb4e62e83a9da04462f48dd92a08f`로 `pyproject.toml`·`uv.lock`을 고정했다. 초기 `49c6e08` 격리 검증 후 병합된 최종 패키지로 다시 검사한다. 설치된 패키지의 신규 함수를 직접 호출한다.
- 실제 모델의 의미적 품질 승인은 별도다. 병합·자동화 통과를 실정책 승인으로 해석하지 않는다.
- 기존 챗봇 API와 설정은 유지한다. 새로운 분석 설정만 추가한다.

설치(Windows Git Bash, 현재 작업 브랜치에서):

```bash
uv sync --locked --extra dev
uv run python -c 'from boso_ai.backend import analyze_collected_policy; print(callable(analyze_collected_policy))'
```

## 처리 흐름과 저장

`detect_changes` → `analyze_detection` 또는 후보별 `analyze_candidate` → `policy_analysis_runs` → 검수 파일 작성 → `policy_reviews` 승인 → 기존 정책 import 서비스로 게시.

- `new`·`changed`만 분석한다. `unchanged`는 외부 호출하지 않는다. 기존 35건 후보를 자동 변환·승인하지 않는다. 고정 `payload.change_detection`이 있는 최신 후보만 처리한다.
- 요청 당시 후보의 최초 원본과 네 가지 해시를 동결한다. 현재 수집 상태가 바뀐 후보는 `POLICY_CANDIDATE_STALE`로 차단한다.
- 분석 키: 후보 ID, 입력 해시, 계약·정규화 버전, 프롬프트, 모델, 설치 AI SHA, 출력 토큰·시간 제한, 공개 기준 버전. 같은 키의 성공 결과는 재사용한다.
- 후보·수집 상태 잠금으로 실행권을 짧게 획득하고 commit 후 외부 호출한다. Gemini 호출 중 DB 세션·잠금을 유지하지 않는다. 실행 이력에는 원본·설정·상태·결과·오류·시간을 저장하며 키는 저장하지 않는다.
- 실행 lease는 5분이다. 프로세스 장애 후 만료된 실행은 실패로 기록하고 유료 요청을 자동 재발행하지 않는다.
- `success`만 승인 가능하다. `partial`·`failed`는 저장하되 정상 완료로 취급하지 않는다. timeout/rate-limit/unavailable만 명시적 `--retry` 허용, 총 3회 이하, 최소 2초·8초 간격이다. `GeminiClient` 자체는 `max_attempts=1`이다. 비정상 형식·근거·입력 오류는 자동 재시도하지 않는다.

## 독립 검증

[공유 출력 계약](policy-ai-analysis-v1.md), [JSON Schema](contracts/policy-ai-analysis-output-v1.schema.json), [합성 예시](contracts/policy-ai-analysis-v1.examples.json)를 사용한다. 런타임 스키마는 패키지 리소스로 포함하고 문서 및 AI 패키지 스키마와 일치하는지 검사한다.

백엔드는 후보 ID·해시·모델·프롬프트, raw JSON pointer, 직접 인용, before/after, 모든 출력 사실에 연결된 근거, 수치 토큰, 날짜·기간 순서, URL·신청 행동·조건을 별도로 검증한다. 근거 오류를 임의로 수정하지 않는다. 승인 시에도 저장 결과를 다시 검증한다. 검증은 출처 내용과 일치하는지 확인하는 장치이며 실제 정책의 법적·운영상 정확성은 검수자가 공식 자료와 대조한다.

## 실행: 분석 → 승인 → 게시

아래 DB 명령은 **폐기 가능한 로컬 PostgreSQL**에서 실행한다. 이 작업에서 운영 마이그레이션은 수행하지 않는다. 환경변수 `DATABASE_URL`, `MIGRATION_DATABASE_URL`이 동일한 격리 DB인지 먼저 확인한다. 테스트에는 `_test`로 끝나는 DB의 `TEST_DATABASE_URL`을 별도로 지정한다. 연결 문자열·키를 출력하지 않는다.

`.env` 또는 프로세스 환경에 `GEMINI_API_KEY`, `GEMINI_MODEL`을 비공개로 설정한다. 선택 설정은 `POLICY_ANALYSIS_TIMEOUT_SECONDS=30`(1~30), `POLICY_ANALYSIS_MAX_OUTPUT_TOKENS=4096`(128~8192)이다. AI 모듈의 전체 태스크 수에 따라 한 분석에서 여러 Gemini 요청이 발생할 수 있다.

```bash
uv run alembic upgrade head
# 기본 명령은 DB·네트워크를 사용하지 않는 dry run
uv run python -m scripts.analyze_policy_candidates "$CANDIDATE_ID"
uv run python -m scripts.analyze_policy_candidates "$CANDIDATE_ID" --apply --output private-analysis.json
# 재시도 가능한 실패만 운영자가 시간 간격을 두고 실행
uv run python -m scripts.analyze_policy_candidates "$CANDIDATE_ID" --apply --retry --output private-retry.json
```

`--output`은 원본·결과·비밀값을 제외한 설정·공개 기준 버전을 담는 비공개 검수용 파일이다. 기존 파일을 덮어쓰지 않는다. stdout은 식별자·상태만 출력한다. partial/failed의 종료 코드는 1이며 승인하면 안 된다.

검수자는 `private-analysis.json`과 공식 사이트를 대조하여 `review.json`을 작성한다. AI 출력 자체를 import 파일로 사용하지 않는다. 전체 정책 필드는 기존 [정책 등록 계약](policy-data.md)의 `PolicyVersionInput`을 그대로 사용한다. 새 정책은 version 1, 기존 정책은 현재 version + 1 및 기존 policy_key를 사용한다.

```json
{
  "schema_version": 1,
  "analysis_id": "분석 결과의 analysis_id UUID",
  "policy": "기존 PolicyVersionInput 객체로 교체: 출처·조건·혜택·기간·검수자·행동 포함",
  "action_sources": {"공개할 action_key": "AI application 후보의 action_key"},
  "checks": {
    "official_sources": true,
    "conditions": true,
    "benefits": true,
    "periods": true,
    "actions": true
  },
  "reviewer_notes": "공식 출처를 대조한 근거와 수정 판단"
}
```

위 JSON은 필드 안내이며 실행 가능한 정책 예시가 아니다. `policy`에는 객체가 필요하다. 실제 실행 가능한 합성 검수 파일 생성·승인·게시 흐름은 `tests/test_policy_review_publication.py`의 `approval_for`와 `test_operator_cli_export_approval_publication`에 있다. 실정책으로 오인하지 않도록 테스트용 DB에서만 사용한다.

- `checks`는 위 다섯 키가 모두 boolean true여야 한다. `"true"`, false, 누락은 거부한다.
- `policy.is_example=false`, `reviewed_on`, `reviewed_by`, 확인된 출처·재사용 확인을 기존 등록 규칙대로 기입한다. 공공데이터 출처 URL·외부 ID를 반드시 보존한다.
- `action_sources`는 공개할 행동과 AI 신청 후보의 일대일 대응이다. 검수자는 제목·설명·날짜 등을 공식 자료로 수정할 수 있다. confirmation 후보는 비공개 분석 JSON에만 남는다. 공개 행동이 없으면 actions=[] 및 action_sources={}를 사용한다.
- 확인 불가능한 조건을 eligible로 강제하지 않는다. 검수 조건의 불확실성은 기존 `requires_confirmation` 규칙을 유지한다.

```bash
uv run python -m scripts.review_policy_candidate review.json
uv run python -m scripts.review_policy_candidate review.json --approve --apply
# 출력 approval_id를 보관한다. 승인만으로 공개되지 않는다.
# publication.json: {"schema_version":1,"policies":[review.json의 policy 객체]}
uv run python -m scripts.import_policies publication.json --approval "$APPROVAL_ID" --apply
```

실정책 CLI 게시에는 승인 ID가 필수이며 승인 파일과 정확히 일치해야 한다. 예전 로컬 예시 데이터 경로는 유지하지만 원격·운영 예시 등록 금지도 유지한다. 내부 `import_policies` 서비스는 신뢰된 업무 코드용이며 사용자에게 직접 노출하지 않는다.

승인·게시 시 분석 기준 공개 버전이 바뀌면 `POLICY_REVIEW_BASE_CHANGED`를 반환한다. 최신 기준으로 분석·검수를 다시 수행한다. 정책 ID·과거 버전·완료 이력은 보존한다. 검수일·요약 문구만 달라지고 실질 공개 내용이 같으면 `unchanged` 처리하고 새 버전을 만들지 않는다. 승인 및 게시 재실행은 멱등적이며 트랜잭션 실패 시 게시·승인 상태 모두 rollback된다.

## DB 변경·범위

revision `20261129_0150`, 기존 `0140` 다음에 비공개 `policy_analysis_runs`, `policy_reviews` 두 테이블을 추가한다. 실행 이력과 승인된 불변 payload를 기존 수집 후보와 분리한다. 기존 정책·사용자 테이블은 변경하지 않는다. RLS를 켜고 PUBLIC·anon·authenticated·service_role 권한을 철회한다. 서버 전용 DB 연결로만 처리한다. 브라우저용 API는 추가하지 않는다.

이번 단계는 개인별 To-Do 재계산, confirmation 공개 모델, 알림, 예약 수집, 관리자 웹을 구현하지 않는다. 기존 CLI로 준비된 35건 검수 자료는 원본 작업 디렉터리에 보존하며 이 기능으로 자동 게시하지 않는다.

## 검증

```bash
# TEST_DATABASE_URL은 격리 PostgreSQL만 지정
uv run python -m pytest tests/test_policy_review_publication.py -q
uv run python scripts/check.py
```

새 테스트는 실제 PostgreSQL의 migration·RLS·동시 실행과 AI 호출 중 잠금 해제, 후보 원본 동결, 동일 분석 재사용, 부정확한 응답 거부, partial/failed 승인 차단, 승인과 게시 분리, 동일 내용 버전 방지, 완료 이력 보존, CLI 및 rollback을 검증한다. AI 대역과 합성 정책을 사용한 성공 검증은 실제 Gemini 품질 승인과 구분한다. 실제 Gov24·Gemini 실행은 별도 격리 DB에서 소규모로 진행하고 미검수 결과를 공개하지 않는다.

2026-11-29 실제 소규모 검증: Gov24의 K-패스 서비스 `161300000104`를 목록·상세·조건 API에서 조회하고, 병합 AI SHA `173050d5` 및 `gemini-3.5-flash-lite`로 분석했다. 실제 Gemini 작업 요청 2회 중 요약은 success, 행동 추출은 `AI_RESPONSE_INVALID`로 failed여서 전체 partial이었다. 백엔드는 `POLICY_ANALYSIS_NOT_SUCCESSFUL`로 승인 진입을 차단했다. 공개 정책 버전은 0개이며 같은 후보 재실행·unchanged 재수집 후에도 총 호출 수는 2회다. 임의 응답 수정·근거 완화·재시도는 수행하지 않았다. 이 결과는 모델 품질 승인이나 실정책 게시 성공을 의미하지 않는다.
