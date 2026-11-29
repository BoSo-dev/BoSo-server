# 주기적 정책 수집·분석 (5단계)

기준: 2026-11-29에 fetch한 develop `78d7cf6`, 4단계 PR #17 병합 확인. 작업 브랜치는 `feat/policy-collection-scheduler`, 별도 worktree `../BoSo-server-scheduler`다. 기존 작업 폴더의 미커밋 문서·정책 JSON·PDF·PNG는 이동하거나 수정하지 않았다. AI 의존성은 develop의 고정 커밋 `173050d5826fb4e62e83a9da04462f48dd92a08f`와 기존 v1 계약을 사용한다.

## 실행 구조와 선택 이유

FastAPI와 분리된 단일 Python worker가 30초마다 KST 시각을 확인한다. 기존 Docker 이미지에 포함된 모듈을 실행하므로 Redis·Celery·추가 패키지가 필요 없다. API worker/reload 횟수와 무관하며 API 시작 시 예약 작업을 실행하지 않는다. Compose에는 선택적 `scheduler` profile을 추가했다. 서버가 계속 실행되는 현재 Compose 구조에 맞춘 방식이며, 프로세스가 없는 동안의 정확한 시각 실행은 보장하지 않는다.

- 기본 수집 시각: 매일 **06:00 Asia/Seoul**. 해당 시각 이후 첫 tick에 당일 1회 실행한다.
- 날짜 반영: 자정 이후 첫 tick에 게시된 정책의 현재 유효 버전·시행·만료를 처리한다. 기본 지연은 최대 poll 30초 + 앞선 실행/DB 대기 시간이다.
- 중지 후 재시작: 당일 미실행 슬롯을 처리한다. 지나간 날짜의 수집을 소급 실행하지 않는다. 당일 시각을 바꿔도 이미 실행한 수집을 반복하지 않는다.
- `POLICY_SCHEDULER_ENABLED=false`가 기본값이다. worker/tick은 DB 연결 없이 종료한다. 수동 run/reconcile은 비활성 상태에서도 실행한다.
- 환경변수는 프로세스 시작 시 읽는다. 설정 변경 후 worker를 재시작한다.

## 자동 흐름과 실패 처리

각 실행은 전용 PostgreSQL 세션의 advisory lock `426050017`을 먼저 얻는다. 자동 수집·수동 수집·날짜 반영은 같은 잠금을 사용한다. 다른 실행 중이면 `busy`로 종료하며 수집·AI를 호출하지 않는다. DB 연결은 실행 전체 동안 물리적 세션을 유지하는 **Direct 또는 Session 연결**이어야 한다. Transaction pooler는 지원하지 않으며 알려진 port 6543은 거부한다. CLI는 기존 `MIGRATION_DATABASE_URL`(없으면 `DATABASE_URL`)을 사용한다. 운영 사용 시 테이블 접근 권한이 있는 서버 계정을 사용하고 사용자 클라이언트에 연결 문자열을 전달하지 않는다.

1. 기존 `impact_service.reconcile()`을 독립 트랜잭션으로 실행한다. 수집 API/AI가 실패해도 이미 게시된 정책의 날짜 반영은 commit된다. 사용자 반영 실패 시 그 트랜잭션 전체가 rollback되며 수집·분석은 계속할 수 있다.
2. 기존 `collect()`로 Gov24 목록·상세·조건을 수집한다. HTTP 429/5xx, timeout, 연결 실패만 요청당 최대 3회, 1초·2초 간격으로 재시도한다. 인증/권한 등 다른 HTTP 오류, 잘못된 JSON, 구조 오류는 재시도하지 않는다. 호출당 timeout은 기존 15초다. 수집 전체가 성공한 뒤에만 DB 비교를 시작하므로 페이지 중간 실패로 일부 정책만 적용하지 않는다.
3. 기존 `detect_changes()`의 정규화·해시·신규/변경/동일 판정을 사용한다. 비공개 후보와 비교 커서, 실행 이력의 비교 결과를 한 트랜잭션으로 저장한다. 기존 게시 정책에 비교 원본이 없다면 기존 `POLICY_COLLECTION_BASELINE_REQUIRED`를 유지한다. 과거 원본의 명시적 baseline 준비가 필요하다.
4. 현재 커서가 가리키는 신규·변경 후보 중 **한 번도 분석을 시도하지 않은 후보**만 기존 `analyze_candidate()`에 전달한다. 동일 관측은 분석을 생략한다. 감지 commit 후 프로세스가 중단된 경우, 다음 실행에서 동일 관측이어도 아직 미분석인 기존 신규·변경 후보의 분석을 재개한다. 과거에 시도한 분석은 재발행하지 않는다.
5. 기존 AI 계약이 retryable로 판정한 일시 실패만 2초·8초 대기 후 최대 총 3회 시도한다. 성공·불명확한 running claim·비일시 오류는 자동 재시도하지 않는다. partial/failed 분석의 수동 복구는 기존 분석 CLI의 명시적 `--retry` 계약을 따른다. 분석 결과·attempt·lease·패킷은 기존 `policy_analysis_runs`에 보존한다.
6. 자동 승인/게시는 없다. 후보는 기존 `pending`, AI 결과는 비공개 분석 이력에 머문다. 기존 검수 승인→게시 CLI를 사람이 실행해야 공개 정책이 된다.

예외 메시지·HTTP 응답 본문·연결 문자열을 이력/표준 출력에 저장하지 않는다. 기존 공개 HTTP API와 오류 계약은 변경하지 않았다. 수동 실행은 서버 운영자 CLI로 제공하며 인증되지 않은 수집 실행 HTTP API를 추가하지 않았다.

## 실행 이력과 복구

revision `20261129_0170`(부모 `20261129_0160`)은 **`policy_automation_runs` 1개 테이블**을 추가한다. ID, 실행 종류, 자동/수동 구분, 일별 slot, 시작/종료, 상태, 설정 요약·수집 요청/재시도 횟수·신규/변경/동일 수·후보 참조·분석 참조/결과·To-Do/알림 통계·오류 코드를 저장한다. 기존 원본/분석 JSON을 이 테이블에 다시 복사하지 않는다. slot 유일 제약과 시작 시각 인덱스, 상태 CHECK를 둔다. PostgreSQL RLS 활성화, PUBLIC/anon/authenticated/service_role 권한 회수로 비공개를 유지하며 사용자용 RLS 정책은 만들지 않는다. 기존 정책·버전·완료 이력을 변경하는 migration은 없다.

상태는 `running / success / partial / failed / interrupted`다. 종료되지 않은 실행은 다음 잠금 획득 시 `interrupted`로 표시한다. 단계별 commit 결과는 보존한다. 실행 전체를 하나의 트랜잭션으로 묶지 않는다. 외부 호출 중 업무 행 잠금은 없으며 전용 advisory lock 연결 1개는 유지한다. 이 연결이 끊기면 다음 단계 전 중단한다.

당일 예약 슬롯은 실패/중단된 경우에도 자동 반복하지 않는다. API/AI 내부의 제한적 재시도 후에도 실패하면 이력을 확인하고 **수동 `run` 또는 `reconcile`**로 복구한다. 실행에 실패했지만 이미 시도한 AI는 수동 재시도 명령으로 별도 복구한다. 무제한 유료 호출을 막기 위한 기준이다. 잠금 충돌의 `busy`와 이미 처리된 슬롯의 `already_run`은 새 실행 행을 만들지 않으며 worker/CLI 결과로 확인한다. DB 장애로 이력 저장 자체가 불가능하면 표준 출력의 정제된 오류 코드를 운영 로그에서 확인한다.

## 실행 방법

아래는 **명시적으로 지정한 폐기 가능한 로컬 DB**에서만 실행한다. 사용자 `.env`의 운영 DB를 그대로 사용하지 않는다. 이번 작업에서는 운영 Supabase migration·배포를 하지 않았다.

```powershell
uv sync --locked --extra dev
$env:DATABASE_URL = 'postgresql+psycopg://boso:scheduler-test-only@127.0.0.1:55435/boso_scheduler_test'
$env:MIGRATION_DATABASE_URL = $env:DATABASE_URL
uv run alembic upgrade head

# PUBLIC_DATA_API_KEY, GEMINI_API_KEY, GEMINI_MODEL은 비밀 저장소/개인 .env에 설정
$env:POLICY_SCHEDULER_ENABLED = 'true'
$env:POLICY_SCHEDULER_TIME = '06:00'
uv run python -m app.modules.policies.scheduler worker

# 수동: 활성화 설정과 무관, 사용자 날짜 반영 후 수집·감지·분석
uv run python -m app.modules.policies.scheduler run
# 게시된 정책의 날짜 반영만 실행 (외부 API·AI 없음)
uv run python -m app.modules.policies.scheduler reconcile
# 당일 예약 판단 1회 (외부 cron에서도 사용 가능)
uv run python -m app.modules.policies.scheduler tick
# 최근 20회 이력, 또는 특정 실행 상세 JSON
uv run python -m app.modules.policies.scheduler history
uv run python -m app.modules.policies.scheduler history --run-id <UUID>
```

`run/reconcile`은 success이면 종료 코드 0, partial/failed/busy이면 1이다. `tick`은 partial/failed가 있으면 1이며 already_run/busy는 다음 poll에서 판단한다. `worker`는 결과 JSON을 commit 이후 출력하고 SIGINT/SIGTERM에서 현재 작업을 마친 뒤 루프를 종료한다. 강제 종료 시 다음 실행에서 위 복구 규칙을 적용한다. 외부 운영 감시는 실행 이력과 stdout을 사용한다. 예시 컨테이너의 API HTTP healthcheck는 worker에서 비활성화한다.

Compose 로컬 DB의 migration을 먼저 완료한 후, 설정을 검토하고 아래 선택적 profile을 실행할 수 있다. Compose worker는 local `db`에 연결하도록 두 URL을 고정한다. `.env`의 공공 API/Gemini/스케줄러 설정을 읽는다. 실제 서비스 배포는 이번 범위에 포함하지 않는다.

```powershell
docker compose --profile scheduler up -d --build policy-worker
docker compose logs -f policy-worker
```

수집 키워드는 JSON 배열 `POLICY_COLLECTION_KEYWORDS`, 최대 페이지/정책은 `POLICY_COLLECTION_MAX_PAGES`(1~100), `POLICY_COLLECTION_MAX_POLICIES`(1~100), 요청당 시도 한도는 `POLICY_COLLECTION_MAX_ATTEMPTS`(1~3)로 설정한다. 상한 초과는 오류로 기록하며 잘린 수집을 정상 처리하지 않는다.

## 시행·만료와 보존 범위

게시된 실정책의 유효 버전 선택과 사용자별 조건 판정·To-Do 보관/복원·신규/마감 알림 생성은 기존 4단계 reconcile을 재사용한다. `effective_until`은 포함하는 날짜이므로 다음 날 만료된다. 미래 시행 전에는 To-Do를 만들지 않는다. 완료된 To-Do의 ID/행동 참조/내용/완료 시각과 기존 알림의 읽음 상태를 유지한다. 기존 정책 버전은 삭제하지 않는다. 정책·행동 키와 기존 알림 이벤트 키로 중복을 방지한다.

기존 알림 계약대로 새 To-Do/마감 알림을 생성하며, 만료된 미완료 To-Do는 보관하여 이후 알림 생성 대상에서 제외한다. 이미 생성한 알림을 삭제하거나 읽음 처리하지 않는다. 시행·만료를 `policy_changed` 게시 이벤트로 소급 생성하지 않는다. 별도 만료 알림 종류/프론트 변경은 포함하지 않는다.

## 검증과 남은 작업

검증 로그 및 발표용 근거는 [검증 보고서](evidence/policy-scheduler-20261129/README.md)를 따른다. 대역 Gov24/AI + 실제 격리 PostgreSQL 회귀와 실제 Gov24 HTTP probe는 별도 파일에 기록한다. 실제 Gemini 유료 호출 및 운영 Supabase/배포 검증은 하지 않는다.

전체 사용자 reconcile은 기존 4단계의 한 트랜잭션·사용자별 잠금을 유지한다. 대량 사용자 환경에서는 긴 실행이 API를 지연시킬 수 있다. worker 복제는 중복 방지 목적만 제공하며 처리량을 늘리지 않는다. 운영 활성화 전 공식 원본 baseline, API 권한/쿼터, 실제 AI 모델 접근, 예상 최대 사용자 수의 처리 시간, 지속 실행·장애 감시를 확인해야 한다. 여러 날 중단 후에는 당일 현재 상태만 복구하며 놓친 과거 마감 알림을 소급 생성하지 않는다.
