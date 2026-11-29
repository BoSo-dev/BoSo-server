# 5단계 구현·검증 보고서

아래 Git 작업 상태는 구현 검증 완료 시점의 기록이다. 이후 사용자 요청으로 기능별 커밋·일괄 push·develop 대상 PR 게시를 진행하며, 게시 이후 상태는 Git 이력과 GitHub PR을 기준으로 확인한다.

검증일: 2026-11-29(KST). 기준 develop `78d7cf6`(PR #17로 4단계 병합), 작업 `feat/policy-collection-scheduler`, Python 3.12.15, PostgreSQL 17-alpine의 전용 Docker 컨테이너 `boso-scheduler-test`, loopback port 55435. 테스트 fixture는 이 컨테이너에 UUID 이름의 DB를 만들고 테스트 후 제거한다. 실제 수집 검증도 이 컨테이너의 별도 폐기 가능한 DB만 사용했다. 기존 사용자 DB·운영 Supabase·AI/프론트 저장소는 변경하지 않았다. 커밋·push·PR·배포는 수행하지 않았다. 검증 종료 후 전용 컨테이너를 제거했으며 로그와 통계는 보존했다.

## 결과와 증거

| 검증 | 결과 | 증거 |
| --- | --- | --- |
| 신규 자동화 테스트 | 27통과, 0실패, 0제외 | [상세 로그](scheduler.log), [JUnit](scheduler.junit.xml) |
| 전체 회귀 | 671통과, 0실패, 0제외 (기존 644 + 추가 27) | [최종 통합 로그](full-check.log), [JUnit](full-suite.junit.xml) |
| 린트·포맷·Git 공백 | scripts/check.py 최종 실행 결과 참조 | [통합 로그](full-check.log) |
| PostgreSQL migration | 0170까지 upgrade, 모델과 DB 차이 없음; 테스트에서 downgrade→upgrade 및 RLS/권한 검증 | [migration 로그](migration.log) |
| 실제 Gov24 목록 probe | 1회 요청 성공, K-패스 조회 1건 | [실제 probe JSON](real-gov24-probe.json) |
| 실제 Gov24 전체 수집 + 감지 | 115회 요청, 재시도 0, 후보 56건; 첫 감지 신규 56, 재감지 동일 56 | [실제 수집 JSON](real-gov24-collection.json) |
| 실제 Gemini | 미실행. AI 경로는 고정 패키지 계약/검증기와 대역으로 테스트 | 대역 테스트 로그와 아래 구분 |
| 로컬 Docker 이미지 | `boso:policy-scheduler-review` 빌드 성공 | [빌드 로그](docker-build.log) |
| 컨테이너 worker | 비활성 기본 설정에서 DB 연결 없이 disabled 종료 | [smoke 로그](docker-worker-smoke.log) |
| Compose | `docker compose --profile scheduler config --quiet` 성공 | 최종 확인 명령/종료 코드 기록 |

최종 `scripts/check.py` 종료 코드는 **0**, 전체 테스트 시간은 **146.01초**다. 구조화한 [최종 확인 결과](final-verification.json)와 [실데이터 DB 통계](real-data-invariants.log)도 보존한다. 실제 후보 56건에 대해 AI 시도/공개 정책/버전/To-Do/알림은 모두 0행이었다. PowerShell이 Git의 CRLF→LF 경고를 NativeCommandError 형태로 표시한 부분은 종료 코드 0인 Git 경고이며 검사 실패와 구분한다. 로그 파일은 검토 가능한 UTF-8로 정리했다.

기존 SQLite 표현식 인덱스 reflection 경고 6건이 있다. PostgreSQL 검증을 생략하거나 실패한 결과가 아니다. 최초 통합 검사에서는 671건 통과 후 문서 EOF 공백 3건으로 `git diff --check`가 실패했다. 이를 수정했으며 최초 결과는 [초기 로그](full-check-initial.log)에 보존했다. 최종 로그와 구분한다.

초기 실제 probe는 PowerShell에서 한글을 stdin으로 전달한 요청에서 정제된 요청 오류가 발생했다. Unicode escape로 같은 한글 쿼리를 전달한 목록 probe와 전체 수집은 성공했다. 초기 실패 메타데이터도 [별도 JSON](real-gov24-probe-initial.json)에 보존한다. 이 실패를 인증 실패로 단정하거나 성공 테스트에 포함하지 않는다.

## 요구사항별 검증 범위

| 요구사항 | 검증 내용 |
| --- | --- |
| 신규·변경·동일 | 실제 collector + synthetic Gov24 page 대역 + 실제 detector/AI 계약 검증기. new→unchanged→changed에서 AI 호출 1→1→2, 후보/분석 각각 2행 |
| 자동·수동 중복 | 실제 PostgreSQL advisory lock. 자동 실행을 AI 대역에서 멈춘 동안 수동 실행 busy, AI 추가 호출/실행 행 없음. 종료 후 재실행 가능 |
| 중복 분석·복구 | 동일 관측 분석 제외, 이미 실패한 분석 자동 재발행 차단. 감지 commit 후 SystemExit 모의 중단→interrupted 이력 유지→아직 시도하지 않은 분석만 다음 실행에서 복구 |
| API 재시도 | HTTP 429/503, timeout, 연결 오류에서 최대 3회 및 1·2초 backoff. 401/403/잘못된 JSON은 재시도 없음. 첫 503 후 성공 시 collector→감지 연결 |
| AI 재시도 | 기존 계약의 retryable failed 대역을 실제 analyzer에 연결. 2·8초 backoff 및 최대 3회, 회복/소진 모두 검증. 테스트에서는 DB의 종료 시각만 이동하여 실제 대기/유료 호출을 생략 |
| 검수 전 게시 차단 | AI success 후 공개 Policy/Review/To-Do/Notification 0행. 기존 명시적 approve 후에도 Policy 0, publish를 호출한 뒤에만 새 정책 1행 |
| KST 스케줄 | UTC 14:59→15:00의 KST 날짜 변경, UTC 21:00의 06:00, 재시작·같은 날 시각 변경·비활성화 |
| 시행·만료 | 시행 전 생성 없음→시행일 생성→만료일 당일 유효→다음 날 미완료 보관. 완료 ID/내용/행동 FK/완료 시각과 읽음 이력 유지 |
| To-Do/알림 중복 | 재실행 시 신규 행 없음, 만료 반복 시 추가 보관 없음. 기존 중복 키/서비스와 전체 회귀로 확인 |
| 오류 격리 | API 수집 실패에도 사용자 reconcile commit; reconcile 중간 실패 시 모든 사용자 변경 rollback 후 비공개 수집·분석 진행 |
| DB 보호 | RLS 활성화 및 클라이언트 role 권한 회수, Alembic upgrade/downgrade/upgrade/check, 잠금 연결 유실 시 중단 |
| CLI | 비활성 worker의 DB 미접속, 수동 실행의 오류 종료 코드, run-id별 history 출력, 컨테이너 모듈 실행 |

대역 테스트는 실제 Gov24 서버의 장애/429/인증 오류나 실제 Gemini 응답을 발생시킨 테스트가 아니다. 실제 수집 결과는 공식 API의 원본 56건을 수집·감지한 결과이며, 그 원본의 AI 품질·공식 정책 내용 검수·게시 완료를 의미하지 않는다. 실데이터는 테스트 DB의 비공개 후보에만 저장했고 Git에는 건수·결과 메타데이터만 남긴다.

## 변경 파일과 DB 변경

- `app/modules/policies/scheduler.py`: 운영자 CLI, 별도 worker/1회 tick/수동 수집/날짜 반영/이력 조회, 신호 종료와 정제된 로그.
- `scheduler_service.py`: 기존 서비스 흐름 연결, 전용 세션 잠금, 당일 slot, 분석 제외/복구, 단계별 commit/rollback·결과 기록.
- `scheduler_settings.py`, `scheduler_models.py`: 환경설정 검증과 실행 이력 ORM.
- `collector.py`: 기존 요청의 제한적 일시 실패 재시도 및 호출·재시도 횟수. 기존 CLI 기본 시도 횟수 1은 유지.
- `app/models/__init__.py`, `alembic/versions/20261129_0170_create_policy_automation_runs.py`: 신규 비공개 테이블 등록/migration. 기존 정책·To-Do 테이블 변경 없음.
- `.env.example`, `compose.yaml`: 기본 비활성 설정과 선택적 local worker profile. Dockerfile/API startup 변경 없음.
- `tests/test_policy_scheduler.py`: 위 추가 테스트 27건.
- `README.md`, `docs/architecture.md`, `docs/implementation-plan.md`, `docs/harness.md`, `docs/policy-scheduler.md` 및 본 evidence 디렉터리: 실행/설계/검증 지침.

새 테이블 `policy_automation_runs`의 일별 slot 유일 제약은 프로세스 재시작 후에도 예약 실행 중복을 차단한다. 전용 PostgreSQL advisory lock은 여러 worker 및 수동 CLI 간 겹침을 차단한다. 원본·분석·승인·게시 버전·완료된 To-Do는 기존 테이블을 재사용하고 보존한다.

## 재현 명령

비밀번호는 아래처럼 폐기 가능한 로컬 컨테이너 전용 값을 사용한다. 테스트 명령은 저장소 루트에서 `python -m pytest`로 실행한다. Windows에서 `localhost`의 IPv6 우회 대기로 연결 시간이 늘어나 이 검증에서는 `127.0.0.1`을 명시했다. 환경변수 원문/운영 연결 문자열을 로그에 출력하지 않는다.

```powershell
docker run --detach --name boso-scheduler-test --publish 127.0.0.1:55435:5432 --env POSTGRES_USER=boso --env POSTGRES_PASSWORD=scheduler-test-only --env POSTGRES_DB=boso_scheduler_test postgres:17-alpine
uv sync --locked --extra dev
$env:TEST_DATABASE_URL = 'postgresql+psycopg://boso:scheduler-test-only@127.0.0.1:55435/boso_scheduler_test'
$env:PYTHONIOENCODING = 'utf-8'
uv run python -m pytest tests/test_policy_scheduler.py -v --junitxml=docs/evidence/policy-scheduler-20261129/scheduler.junit.xml
$env:PYTEST_ADDOPTS = '--junitxml=docs/evidence/policy-scheduler-20261129/full-suite.junit.xml'
uv run python scripts/check.py
docker compose --profile scheduler config --quiet
docker build -t boso:policy-scheduler-review .
docker run --rm boso:policy-scheduler-review python -m app.modules.policies.scheduler worker
```

실제 API 검증은 기존 작업 폴더의 `.env`에서 **공공데이터 키 하나만 메모리로 읽어** 3개 키워드(교통비/대중교통/K-패스), max_pages=20, max_policies=100, max_attempts=3으로 기존 collect를 호출했다. 새 worktree로 `.env`를 복사하지 않았다. JSON 결과의 실제 호출 시각·건수·재시도 수와 테스트 로그의 대역 실행을 구분한다. 폐기 DB의 0170 upgrade/check를 먼저 수행하고, 수집 반환값으로 detect_changes를 두 번 commit했다. 실제 API/Gemini에 대한 테스트 자동 실행이나 CI의 비밀키 사용은 추가하지 않았다.

## 발표용 결과와 남은 작업

발표 시 **“매일 KST 예약 및 수동 실행을 같은 중복 방지 흐름으로 연결했고, 비공개 검수·승인 절차를 유지했다. 격리 PostgreSQL에서 전체 671건 통과, 실제 Gov24 56건 수집·재감지 동일 판정을 확인했다”**로 설명할 수 있다. 실제 Gemini 품질 검증·운영 서비스 가용성·실제 사용자 데이터 반영 완료로 확대해서 설명하지 않는다.

운영 도입 전 남은 작업은 공식 원본 baseline 확인, 사용할 AI 모델/키의 실호출 검증, 예상 최대 사용자 수의 reconcile 잠금 시간 측정, 계속 실행될 worker와 오류 감시 설정, 사람 검수 후 활성화/배포다. 당일 실패 슬롯은 무한 자동 재시도하지 않고 수동 run/reconcile로 복구하며, 시도한 AI의 추가 재시도는 기존 명시적 retry CLI를 사용한다. 실행/설정 예시는 [지침](../../policy-scheduler.md)을 따른다. 커밋·push·PR은 이후 사용자 요청 범위에 따라 수행한다.
