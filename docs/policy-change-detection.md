# 정책 식별·신규 및 변경 감지 — 1단계

## 범위와 선행 작업

통합 기준은 서버 `origin/develop=aca3c14`다. 공공데이터 수집 선행 커밋 `7e03351`은 PR #12로 develop에 병합됐다. 별도 `feat/policy-change-detection-review` worktree에서 이번 변경만 추가한다. 기존 `feat/public-policy-collection`의 미커밋 문서·검수 파일·35건 후보는 수정하지 않는다. 운영 마이그레이션과 정책 게시·배포는 이번 범위가 아니다.

AI develop은 `3f22a935d908f95ceee14907e9dd9351650f8fb9`를 읽기 확인했다. 현재 서버가 설치하는 AI는 `10a3c21476939c670a9df3bcec4af8d121abe55b`로 고정되어 있다. 이번 단계에서는 이 고정 의존성을 변경하거나 AI를 호출하지 않는다.

수집 → **비공개 원본 비교·검수 후보 저장**까지 구현한다. AI 분석·승인·정책 게시·개인화·할 일·알림·예약 실행은 포함하지 않는다. 기존 `scripts/import_policies.py`와 공개 버전 등록 규칙은 변경하지 않는다.

## 식별·보존 원칙

- 현재 지원 출처는 Gov24 하나다. 안정적인 `source_system=gov24`와 고정 공식 `source_url`, 외부 `서비스ID`를 사용한다. 지원하지 않는 출처는 거부한다.
- `policy_sources.url + external_id`를 기존 모든 공개 버전에서 찾아 원래 `policy_id`, `policy_key`와 연결한다. 제목·AI 제안 키·새 `gov24-*` 키로 기존 정책을 교체하지 않는다.
- 같은 외부 ID가 서로 다른 공개 정책에 연결되어 있으면 `POLICY_COLLECTION_IDENTITY_CONFLICT`로 배치 전체를 롤백한다. 같은 정책의 여러 버전에 반복된 출처는 정상이다.
- 새 자료는 비공개 `policy_candidates`에만 저장한다. 공개 `policies`, `policy_versions`, 사용자·검수 데이터는 생성·수정하지 않는다.
- 수집 파일에서 같은 ID가 두 번 나오면 동일 내용이어도 거부한다. 수집기의 여러 검색어가 같은 행을 찾은 경우에는 한 번만 수집하고, 내용이 다른 중복 행은 고정 오류로 중단한다.

## 해시와 분류

정규화 버전은 1이다. 입력의 `listing`, `detail`, `support_conditions`만 비교한다. 수집기가 생성한 `draft`는 정책 사실이 아니므로 비교·후보에서 제외한다.

문자열은 Unicode NFC·연속 공백/줄바꿈을 정리하고 지원조건 행은 순서와 무관하게 비교한다. 다른 배열의 순서는 보존한다. 숫자·부정문·혜택·지역·예외 조건·기한은 제거하지 않는다. 알 수 없는 새 필드는 실제 변경으로 취급한다.

비교에서 제외하는 명시적 메타데이터 키는 `수집일`, `수집일시`, `검수일`, `검수일시`, `수정일`, `수정일시`, `등록일시`, `조회수`, `collected_on`, `collected_at`, `reviewed_on`, `reviewed_at`, `updated_at`, `created_at`이다. 실제 적용 기간이나 신청 기한은 제외하지 않는다.

| 결과 | 처리 |
| --- | --- |
| new | 이전 비교 원본·기존 후보·공개 정책이 없는 새 ID. pending 후보 1건 생성 |
| changed | 직전 정규화 내용과 다름. 변경 전후 원본·내용 해시·변경 구간을 가진 pending 후보 생성 |
| unchanged | 정규화 내용 동일. 확인 원본·수집일만 갱신, 후보·공개 버전 증가 없음 |

`metadata_only=true`는 내용은 같지만 원본의 메타데이터/표현 또는 수집일이 바뀐 경우다. 완전히 동일한 재실행은 false다. 원본 해시와 정규화 해시는 별개다. 원본 JSON과 과거 후보는 그대로 보존한다.

직전 상태와 비교하며 누적 변경 번호 `revision`을 사용한다. `A → B → A`는 각각 new/changed/changed이고 마지막 A도 별도 후보가 된다. 여기서 revision은 **수집 내용 전환 번호**이지 공개 정책 버전 번호가 아니다.

기존 35건과 같은 held 후보가 있으면 가장 최근 수집일·생성시각 순 후보를 비교 기준으로 연결한다. 기존 후보의 ID·해시·원문·보류 사유·pending 상태는 변경하지 않는다. 동일 자료는 추가 후보 없이 unchanged가 된다.

과거 날짜 입력으로 최신 상태를 되돌리지 않도록 `POLICY_COLLECTION_STALE_INPUT`을 반환한다. 현재 수집 파일은 날짜 단위이므로 같은 날 서로 다른 파일의 선후관계는 실행 순서를 따른다. 같은 날의 과거 파일 재전송과 진짜 복원은 원본에 시각 정보가 없으면 자동 구별할 수 없다. 자동 예약·고도화 단계에서 수집 시각/실행 식별자를 추가할 수 있다.

## 이미 공개된 정책의 최초 기준 원본

공개 정책의 사람이 작성한 요약을 Gov24 원본처럼 비교하지 않는다. 대응하는 held 후보나 비교 상태가 없는 기존 공개 정책은 `POLICY_COLLECTION_BASELINE_REQUIRED`로 중단한다.

이 경우 **당시 검수에 사용한 기존 수집 파일**을 `--baseline`으로 등록한 뒤 새 수집 파일을 비교한다. 기준 원본 등록은 후보·공개 버전을 생성하지 않는다. `mode=baseline`, `comparison_kind=baseline`으로 구분하며 counts의 unchanged는 비교 결과가 아니라 초기화 건수다. 실제로 같은 내용이라고 검증했다는 뜻이 아니다.

이미 기준이 있으면 다른 내용으로 다시 초기화할 수 없다(`POLICY_COLLECTION_BASELINE_CONFLICT`). 기준 원본을 잃었다면 현재 원본을 과거 사실로 가정하지 말고 수동 검수를 먼저 진행한다. 초기화 파일을 잘못 선택하면 최초 변경을 놓칠 수 있으므로 운영 적용 전 검수자가 출처·외부 ID와 파일 시점을 확인해야 한다.

## DB 변경

`20261129_0140`은 `20261129_0130` 다음에 비공개 `policy_collection_states` **한 테이블만** 추가한다. 출처/외부 ID 유일 제약, 공개 정책 연결, 직전 원본·정규화 해시·수집일·변경 번호·마지막 후보 ID를 보관한다. PostgreSQL에서 RLS 활성화, PUBLIC/anon/authenticated/service_role 직접 권한 회수를 적용한다.

동일 ID의 동시 실행은 conflict-safe INSERT 후 행 잠금으로 직렬화한다. 여러 ID는 정렬하여 잠근다. 호출자가 한 트랜잭션에서 전체 배치를 commit/rollback한다. 비교 상태와 후보를 별도 commit하지 않는다. 후보는 기존 `CandidateInput`/`import_candidates`를 재사용하고 `payload.change_detection`에 변경 전후를 함께 저장한다. 기존 후보 테이블·버전 해시·제약은 바꾸지 않는다.

down revision으로 내리면 새 비교 상태만 제거되며 기존 공개 정책·held 후보는 유지된다. 이 단계에서 생성한 검수 후보도 후보 테이블에 남는다. 운영 downgrade·재적용은 별도 검토 대상이다.

## 실행 — Windows Git Bash

먼저 별도 로컬 테스트 DB를 지정한다. 기본 `.env`의 운영 DB를 사용하지 않는다. 런타임·마이그레이션 연결은 같은 테스트 DB여야 한다. 이 worktree에는 운영 `.env`를 복사하지 않았다.

```bash
# 이 PR의 브랜치를 체크아웃한 저장소에서 실행
uv sync --locked --extra dev
# DATABASE_URL, MIGRATION_DATABASE_URL은 폐기 가능한 로컬 DB로 직접 지정
uv run alembic upgrade head
```

명령 기본값은 파일 형식 검사만 하며 DB에 접속하지 않는다. 이 결과는 실제 신규/변경 판정이 아니다.

```bash
uv run python -m scripts.detect_policy_changes /path/to/collection.json
```

기존 공개 정책의 기준 원본이 필요한 경우에만 먼저 실행한다.

```bash
uv run python -m scripts.detect_policy_changes /path/to/historical-collection.json --baseline --apply --output /path/to/baseline-result.json
```

신규 수집 파일을 비교하여 비공개 검수 후보를 만든다. 입력은 기존 `collect_policies`의 출력이다. 기존 검수 판정 파일을 다시 쓰지 않는다.

```bash
uv run python -m scripts.detect_policy_changes /path/to/current-collection.json --apply --output /path/to/change-packet.json
```

출력 파일은 새 이름만 허용하며 기존 파일을 덮어쓰지 않는다. 실패 시 현재 실행에서 만든 파일은 제거하고 DB를 롤백한다. 프로세스 강제 종료 시 파일이 남을 수 있으므로 성공 종료 메시지와 DB 후보를 기준으로 확인한다. DB와 파일 시스템 사이의 완전한 원자성은 보장하지 않는다. 재실행은 새 출력 이름을 쓰며 추가 후보를 만들지 않는다.

후보의 비교 전후는 DB에도 보존한다. 반복 실행의 unchanged 항목은 최신 확인 원본을 나타낸다. 원래 검수해야 할 변경의 before/after는 `candidate_id`에 대응하는 `policy_candidates.payload.change_detection`을 사용한다.

공개 등록은 기존 검수·CLI 절차를 별도로 거친다. 변경 감지 출력은 `PolicyImportFile`이 아니며 직접 게시할 수 없다.

## AI 저장소 전달 계약 v1

현재 AI `analyze_policy` 입력에 직접 전달하지 않는다. 현재 AI 입력은 시행일·정책 버전·이용 확인된 출처를 전제하므로, 원본에 없는 값을 채우는 어댑터는 금지한다. AI 다음 작업은 아래 미검수 원본 계약을 받을 별도 입력 검증과 분석 진입점이다.

```json
{
  "contract_version": 1,
  "normalization_version": 1,
  "source_system": "gov24",
  "source_url": "https://www.data.go.kr/data/15113968/openapi.do",
  "review_required": true,
  "mode": "detect",
  "counts": {"new": 0, "changed": 1, "unchanged": 0},
  "items": [{
    "external_id": "EXTERNAL_SERVICE_ID",
    "policy_id": "existing-policy-uuid-or-null",
    "policy_key": "existing-key-or-null",
    "status": "changed",
    "comparison_kind": "source_comparison",
    "collected_on": "YYYY-MM-DD",
    "revision": 2,
    "candidate_id": "pending-candidate-uuid",
    "before_hash": "normalized-before-sha256",
    "after_hash": "normalized-after-sha256",
    "before_raw_hash": "raw-before-sha256",
    "after_raw_hash": "raw-after-sha256",
    "metadata_only": false,
    "before": {"listing": {}, "detail": {}, "support_conditions": []},
    "after": {"listing": {}, "detail": {}, "support_conditions": []},
    "changed_fields": ["detail"]
  }]
}
```

위 예시는 형태 설명용이다. 실제 신규 정책의 `policy_id`, `policy_key`, `before`, `before_hash`, `before_raw_hash`는 JSON null이다. 확인되지 않은 정책 ID·시행일·공개 버전·공식 출처를 만들어 넣지 않는다. raw hash는 저장 원본 객체의 JSON 해시이지 원래 HTTP 응답 바이트 해시가 아니다. `changed_fields`는 listing/detail/support_conditions 단위이며 세부 차이는 before/after를 대조한다.

AI는 `mode=detect`이고 status가 new/changed인 후보만 분석한다. 같은 candidate ID·입력 해시·프롬프트 버전의 반복 분석을 막는 것은 다음 AI 연동 단계에서 구현한다. unknown이나 승인 여부를 이 단계에서 판단하지 않는다.

AI 출력 계약 v1의 필드·행동·출처·오류·호출·검증 규칙은 [미검수 정책 AI 분석 출력 계약 v1](policy-ai-analysis-v1.md)에 확정했다. [공유 JSON Schema](contracts/policy-ai-analysis-output-v1.schema.json)와 [입력·출력 예시](contracts/policy-ai-analysis-v1.examples.json)를 함께 사용한다. 아래는 역할 요약이며 실행 함수나 저장 기능이 이미 구현됐다는 뜻이 아니다.

- 입력 candidate ID, normalization version, before/after hash를 결과에 그대로 연결.
- 모델·프롬프트·분석 계약 버전 및 실행 성공/실패 상태.
- 요약·변경 설명·대상·혜택·기간·신청 조건·행동 후보.
- 각 추출 항목의 before/after 구분, 원본 필드와 인용, 허용된 출처 식별자.
- 모르는 수치·조건·날짜는 null/추가 검수 사유. 개인정보·완료 상태·개인별 To-Do는 입력하지 않음.
- `needs_review=false`도 승인·게시를 의미하지 않음. DB 저장·승인·게시·개인별 판정은 서버 책임.

## 테스트

`tests/test_policy_detection.py`는 SQLite 보조 검사와 폐기 가능한 PostgreSQL에서 반복·메타데이터·실제 변경·복원·외부 ID 중복·기준 원본·기존 후보 보존·공개 비노출·트랜잭션 롤백·동시 실행·RLS·migration을 검사한다. 수집기의 외부 ID 충돌은 `tests/test_policy_collection.py`에서 검사한다. 전체 검사는 기존 469개 테스트를 포함한 `uv run python scripts/check.py`를 사용한다. 실제 실행 건수는 아래 검증 기록으로 구분한다.

### 실행 결과 — 2026-11-29

- `uv sync --locked --extra dev` 성공. 기존 최신 develop의 잠금 파일·AI 고정 의존성은 변경하지 않았다.
- 새 기능 관련 검사: PostgreSQL 포함 **32개 통과, 실패 0개, 제외 0개**.
- `scripts/check.py`: **504개 통과, 실패 0개, 제외 0개**, Ruff lint·format·Git 공백 검사 통과.
- 이전 469개 기준에 최신 develop AI 통합의 검사 차이 3개가 포함된 472개 기준과 새 검사 32개다. 기존 테스트 파일은 이번 기능 때문에 삭제·완화하지 않았다.
- Python 3.12.15, PostgreSQL 17 폐기용 전용 컨테이너. 테스트 프로세스의 runtime/migration/test URL을 모두 격리했다. 운영 `.env`·Supabase를 읽거나 수정하지 않았다.
- 기존 SQLite 표현식 인덱스 reflection 관련 경고 4개. PostgreSQL migration upgrade/check/downgrade/re-upgrade, 클라이언트 권한 회수·RLS 및 동시 수집 검사를 실제 실행했다.
- 게시 전 `aca3c14` 기준 worktree에서도 전체 504개 통과·실패 0개·제외 0개를 재확인했다. 변경 감지 테스트 31개와 수집기 충돌 테스트 1개를 기능별 파일로 나눴다. 재검사 로그는 `.backups/policy-detection-validation/review-regression.log`이며 Git에서 제외한다. 각 전용 컨테이너는 검증 후 제거했다.
- 실제 공공데이터 API·Gemini 네트워크 호출은 실행하지 않았다. 수집 호출은 대역으로 검증하며 AI 입력 계약만 작성했다. 운영 마이그레이션·게시·배포는 미실행이다.

### 변경 파일 구분

이번 단계 추가: `detection_service.py`, `scripts/detect_policy_changes.py`, revision `20261129_0140`, `tests/test_policy_detection.py`, 이 문서.

이번 단계 수정: `app/modules/policies/models.py`, `app/models/__init__.py`, `collector.py`, `tests/test_policy_collection.py`, `README.md`, `docs/architecture.md`, `docs/implementation-plan.md`.

선행 9개 파일은 PR #12에 이미 포함되어 이 PR에서 다시 추가하지 않는다. 기존 작업 폴더의 미커밋 검수 자료는 가져오거나 변경하지 않았다. 모델·모델 등록·collector·수집 테스트만 기존 파일을 확장한다.
