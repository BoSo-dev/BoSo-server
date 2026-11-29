# BoSo Server

교통카드 정책 변화를 요약하고, 사용자 조건에 맞는 해야 할 일과 마감일을 안내하는 **BoSo**의 백엔드입니다.

회원 인증부터 정책 조회, 개인별 To-Do, 정책 상담, 알림을 제공하며, 공공 정책 수집·변경 감지·AI 분석·검수 승인·예약 실행을 연결합니다.

## 주요 기능

| 영역 | 구현 내용 | 상세 문서 |
| --- | --- | --- |
| 회원 인증 | 이메일 가입·로그인, JWT Access Token, Refresh 쿠키 교체, CSRF, 세션 로그아웃 | [인증 설계](docs/auth-design.md) |
| 내 정보 | 거주 지역·생년월일·교통카드·이용 수단 조회·수정, 입력 선택지 | [프로필 API](docs/user-profile.md) |
| 정책 조회 | 목록·검색·카테고리·상세·공식 출처·버전·변경 비교·본인 맞춤 판정 | [정책 API](docs/policy-api.md) |
| 개인별 To-Do | 조건별 생성·동기화, 마감일, 완료·취소, 보관·복원, 완료 이력 보존 | [To-Do API](docs/personalized-todos.md) |
| 정책 상담 | Gemini 기반 답변, 정책 근거·관련 할 일 연결, 본인 대화 저장·중복 요청 처리 | [챗봇](docs/policy-chatbot.md) |
| 알림 | 새 할 일·마감 임박 알림, 별도 정책 변경 알림함, 미읽음 수·읽음 처리 | [기본 알림](docs/in-app-notifications.md) · [정책 알림](docs/policy-user-impact.md) |
| 정책 데이터 운영 | 검수 자료·비공개 후보 보관, 원본 변경 감지, AI 분석, 승인 후 정책 버전 게시 | [변경 감지](docs/policy-change-detection.md) · [검수·게시](docs/policy-review-publication.md) |
| 예약 작업 | KST 기준 주기적 수집·분석, 시행·만료에 따른 사용자 반영, 실행 이력·복구 | [스케줄러](docs/policy-scheduler.md) |

정책 대상 여부와 마감일은 서버 규칙으로 판단합니다. AI 분석 결과는 비공개로 보관하며, 사람이 공식 출처를 검수·승인한 뒤 게시합니다.

## 기술 구성

- Python 3.12 기준, FastAPI, Pydantic, SQLAlchemy, Alembic
- PostgreSQL / Supabase PostgreSQL
- JWT, Argon2 비밀번호 해시, Refresh 쿠키·CSRF 검증
- Gemini 및 Git 커밋으로 고정한 [BoSo-Ai](https://github.com/BoSo-dev/BoSo-Ai) 패키지
- uv·`uv.lock`, Ruff, pytest, GitHub Actions, Docker Compose

설치 기준은 `.python-version`, `pyproject.toml`, `uv.lock`입니다. CI에서는 Python 3.12·3.14 검사와 PostgreSQL·Docker 검증을 수행합니다.

## 로컬 실행

Git, [uv](https://docs.astral.sh/uv/getting-started/installation/), 실행 중인 Docker 엔진이 필요합니다. 아래 PowerShell 예시는 **기본 설정의 개발용 로컬 PostgreSQL**을 사용하는 방법입니다.

### 1. 설치

새로 내려받는 경우 `develop`을 기준으로 합니다. 기존 저장소에서는 clone 단계를 생략합니다.

```powershell
git clone --branch develop https://github.com/BoSo-dev/BoSo-server.git
cd BoSo-server
uv sync --locked --extra dev
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

`.env`는 저장소 루트에 두고 기존 파일은 덮어쓰지 않습니다. macOS/Linux에서는 `.env`가 없을 때만 `cp .env.example .env`를 사용합니다.

### 2. 로컬 DB·인증 설정

```powershell
docker compose up -d db

# 이 PowerShell 세션은 로컬 DB를 사용합니다.
$env:APP_ENV = 'development'
$env:DATABASE_URL = 'postgresql+psycopg://boso:boso-local@127.0.0.1:5432/boso'
$env:MIGRATION_DATABASE_URL = $env:DATABASE_URL

# 서로 다른 임시 개발 키를 생성합니다. 값은 터미널에 표시하지 않습니다.
$env:AUTH_JWT_KEY = uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
$env:AUTH_CSRF_KEY = uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
$env:CORS_ORIGINS = '["http://localhost:3000","http://localhost:5173","http://localhost:8000"]'
```

DB 주소는 Compose 기본값과 일치해야 합니다. `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, 포트를 바꿨다면 연결 주소도 맞춥니다.

위 인증 키는 현재 터미널 세션용입니다. 키를 다시 생성하면 기존 토큰 검증에 영향을 주므로 지속 사용 시 개인 `.env` 또는 배포 비밀 저장소에서 동일한 키를 관리합니다. 키·연결 문자열은 Git·로그·이슈·PR에 포함하지 않습니다.

### 3. 스키마 적용·서버 실행

DB가 준비된 후 같은 터미널에서 실행합니다.

```powershell
uv run python scripts/migrate.py
uv run uvicorn app.main:app --reload --no-access-log
```

`migrate.py`는 설정된 마이그레이션 DB를 **변경**합니다. 성공(`status=ok`)을 확인한 후 서버를 실행합니다. 서버 시작과 Compose 실행 자체는 스키마를 자동 생성하거나 갱신하지 않습니다.

| 주소 | 용도 |
| --- | --- |
| <http://localhost:8000/docs> | 개발용 Swagger / OpenAPI |
| `GET /health/live` | 서버 프로세스 상태 |
| `GET /health/ready` | DB 연결 상태 |

`/health/ready` 성공은 테이블 적용·정책 데이터 등록까지 보장하지 않습니다. 빈 DB의 정책 목록은 비어 있으며, 예시 정책은 공개 목록·챗봇 근거에서 제외됩니다. 실제 정책 반영은 아래 검수·게시 절차를 사용합니다.

## 환경변수와 Supabase

전체 기본값과 설정 예시는 [`.env.example`](.env.example)을 참고합니다.

| 설정 | 용도 |
| --- | --- |
| `APP_ENV` | `development` / `test` / `production` |
| `DATABASE_URL` | API·일반 운영 명령의 DB 연결 |
| `MIGRATION_DATABASE_URL` | Alembic 및 정책 worker의 Direct/Session 연결. 생략 시 `DATABASE_URL` 사용 |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW` | 프로세스별 기본·추가 연결 수. 기본 `5`, `0` |
| `DB_CONNECT_TIMEOUT`, `DB_POOL_TIMEOUT` | 연결·풀 대기 제한. 기본 `5`, `10`초 |
| `AUTH_JWT_KEY`, `AUTH_CSRF_KEY` | 각각 독립적으로 생성한 최소 32바이트 비밀 |
| `AUTH_JWT_ISSUER`, `AUTH_JWT_AUDIENCE` | 기본 `boso-api`, `boso-web` |
| `CORS_ORIGINS` | 허용할 정확한 Origin의 JSON 배열 |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | 챗봇·정책 AI 분석에 사용할 키와 모델. 기본값 없음 |
| `GEMINI_TIMEOUT_SECONDS`, `GEMINI_MAX_OUTPUT_TOKENS` | 챗봇 요청 제한. 기본 `10`초, `1024`토큰 |
| `POLICY_ANALYSIS_TIMEOUT_SECONDS`, `POLICY_ANALYSIS_MAX_OUTPUT_TOKENS` | 정책 분석 제한. 기본 `30`초, `4096`토큰 |
| `PUBLIC_DATA_API_KEY` | Gov24 정책 수집용 공공데이터 API 키. 수집 사용 시 개인 `.env`에 추가 |
| `POLICY_SCHEDULER_ENABLED` | worker/tick 활성화. 기본 `false` |
| `POLICY_SCHEDULER_TIME`, `POLICY_SCHEDULER_POLL_SECONDS` | 기본 KST `06:00`, 확인 간격 `30`초 |
| `POLICY_COLLECTION_KEYWORDS` | 기본 `["교통비","대중교통","K-패스"]` |
| `POLICY_COLLECTION_MAX_PAGES`, `POLICY_COLLECTION_MAX_POLICIES`, `POLICY_COLLECTION_MAX_ATTEMPTS` | 기본 `20`, `100`, `3` |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB` | 로컬 Compose DB 설정 |
| `TEST_DATABASE_URL` | 폐기 가능한 로컬/CI PostgreSQL 테스트 클러스터. 테스트 프로세스에 별도 지정 |

Supabase는 PostgreSQL 저장소로 사용하고, 회원 인증은 FastAPI에서 처리합니다. Dashboard의 **Connect**에서 DB 연결 문자열을 가져와 설정합니다. 프로젝트 URL이나 anon key는 PostgreSQL 연결 주소를 대신하지 않습니다.

- `postgres://`, `postgresql://`는 `postgresql+psycopg://`로 정규화합니다.
- 원격 PostgreSQL은 SSL 옵션이 없으면 `sslmode=require`를 적용합니다. `disable`·`allow`·`prefer`는 거부합니다.
- 비밀번호의 예약 문자는 URL 인코딩합니다. 접속 대상은 URI 본문에 지정하며 `host`·`hostaddr`·`port` 쿼리 옵션은 거부합니다.
- 마이그레이션·정책 worker는 물리적 세션을 유지하는 Direct 또는 Session pooler 연결을 사용합니다. 알려진 transaction pooler 포트 `6543`은 이 용도로 거부합니다.
- 운영에서는 실행 계정과 마이그레이션 계정을 분리하고 테이블별 권한·RLS를 확인합니다. `sslmode=require`의 암호화와 `verify-full`의 서버 신원 검증은 구분합니다.

접속 설정을 선택한 별도 터미널에서 다음 읽기 전용 검사를 사용할 수 있습니다.

```powershell
uv run python scripts/check_db.py
uv run python scripts/check_db.py --migration
uv run alembic current
uv run alembic heads
```

연결·권한 검사 성공과 운영 스키마 적용은 별개입니다. `scripts/migrate.py`와 `alembic upgrade head`는 대상 DB를 변경하므로 실제 Supabase에 적용할 때는 접속 대상과 팀의 적용 계획을 확인합니다.

## API와 프론트엔드 연동

아래 경로에는 공통으로 `/api/v1`을 붙입니다. 전체 요청·응답·오류 스키마는 개발 서버의 `/docs`, 세부 동작은 기능 문서가 기준입니다.

| 영역 | 주요 경로 |
| --- | --- |
| 인증 | `POST /auth/signup`, `POST /auth/login`, `GET /auth/me`, `POST /auth/csrf`, `POST /auth/refresh`, `POST /auth/logout` |
| 내 정보 | `GET /me`, `PATCH /me`, `GET /me/options` |
| 정책 | `GET /policies`, `GET /policies/categories`, `GET /policies/for-me`, `GET /policies/{policy_id}`, `GET /policies/{policy_id}/changes` |
| To-Do | `POST /todos/sync`, `GET /todos`, `GET /todos/summary`, `GET /todos/{todo_id}`, `PATCH /todos/{todo_id}` |
| 챗봇 | `POST /chat/conversations`, `GET /chat/conversations`, `GET /chat/conversations/{conversation_id}/messages`, `POST /chat/conversations/{conversation_id}/messages` |
| 기본 알림 | `POST /notifications/sync`, `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/{notification_id}/read`, `POST /notifications/read-all` |
| 정책 알림 | `GET /notifications/policy-events`, `GET /notifications/policy-events/unread-count`, `POST /notifications/policy-events/{notification_id}/read` |

일반 정책 조회는 공개이며 `/policies/for-me`와 개인 데이터 API는 Bearer 인증이 필요합니다. 인증·개인 데이터 응답에는 `Cache-Control: no-store`를 적용합니다.

브라우저 인증 연동 시:

1. 가입·로그인은 `email`, `password` JSON을 보냅니다. 비밀번호는 15~128자이며 가입 후 별도 로그인이 필요합니다.
2. 인증 POST는 허용된 정확한 `Origin`과 `Content-Type: application/json`을 요구합니다. Swagger에서 사용할 API Origin도 개발용 CORS 목록에 넣습니다.
3. Access Token은 `Authorization: Bearer ...`로, Refresh 쿠키는 `credentials: "include"`로 전달합니다. 갱신·로그아웃에는 `X-CSRF-Token`이 필요합니다.
4. 새로고침 후 `/auth/csrf` → `/auth/refresh` 순서로 세션을 복구하고 갱신 요청은 다중 탭까지 직렬화합니다.
5. 내 정보 저장 후 필요에 따라 `/todos/sync` 또는 To-Do 재계산을 포함하는 `/notifications/sync`를 호출합니다. GET 조회는 동기화를 실행하지 않습니다.

운영 쿠키는 HTTPS를 사용하며 `SameSite=Lax`입니다. 서로 다른 사이트 간 프론트·API 배포는 쿠키 정책을 추가 설계해야 합니다. 공통 오류 형식은 `code`, `message`, `details`, `request_id`이며 `X-Request-ID`로 요청을 추적할 수 있습니다.

## 정책 데이터 처리

```text
Gov24 수집 → 신규·변경·동일 판정 → 비공개 AI 분석
→ 공식 출처 검수·명시적 승인 → 정책 버전 게시 → 개인별 To-Do·정책 알림 반영
```

수집·분석 성공만으로 정책을 공개하지 않습니다. 검수 전 원본과 분석 결과는 비공개이며, 게시 시 정책 버전과 사용자 반영을 같은 트랜잭션으로 처리합니다.

| 작업 | 진입점·문서 |
| --- | --- |
| 공식 출처·등록 자료 확인 | [데이터 기준](데이터.md) · [검수 기록](docs/policy-data-review.md) · `data/policies/` |
| 정책 JSON 검증·등록 | `scripts.import_policies` · [정책 데이터](docs/policy-data.md) |
| 검수 대기 후보 저장 | `scripts.import_policy_candidates` |
| Gov24 수집 | `scripts.collect_policies` · [변경 감지 안내](docs/policy-change-detection.md) |
| 원본 변경 비교·AI 전달 자료 생성 | `scripts.detect_policy_changes` · [변경 감지](docs/policy-change-detection.md) |
| 비공개 AI 분석·검수 승인 | `scripts.analyze_policy_candidates`, `scripts.review_policy_candidate` · [검수·게시](docs/policy-review-publication.md) |
| 사용자별 정책 반영 복구 | `scripts.reconcile_policy_impact` · [사용자 반영](docs/policy-user-impact.md) |
| 할 일·마감 알림 동기화 | `scripts.sync_notifications` · [알림 운영](docs/in-app-notifications.md) |

다음 파일 검증은 DB에 접속하지 않습니다.

```powershell
uv run python -m scripts.import_policies examples/policies.example.json
```

예시 자료는 로컬에서만 등록할 수 있고 공개·맞춤·상담 근거에서 제외됩니다. 실정책은 검수 승인 후 `--apply --approval <승인 UUID>`로 게시합니다. 예전 검수 기록의 `--apply` 단독 예시는 현재 실정책 게시 승인 절차로 대체됐으며, 최신 [검수·게시 문서](docs/policy-review-publication.md)를 따릅니다.

JSON 검증·후보 등록·변경 감지·AI 분석·기본 알림 동기화 CLI는 기본 검증과 실제 적용 옵션을 구분합니다. `collect_policies`는 외부 API를 호출해 파일을 만들며, 예약 작업의 수동 `run`·`reconcile`은 `--apply` 없이도 실행되므로 아래 안내를 확인합니다.

## 예약 실행과 Docker

정책 스케줄러는 FastAPI와 분리된 worker이며 기본 비활성입니다. 활성화하면 KST 06:00 이후 당일 수집을 한 번 실행하고, 자정 이후 첫 확인에서 게시된 정책의 시행·만료를 반영합니다. 기본 확인 간격은 30초입니다.

로컬 Compose DB에 스키마를 적용하고 공공 API·Gemini·스케줄러 설정을 준비한 뒤 선택적 profile을 실행합니다.

```powershell
docker compose --profile scheduler up -d --build policy-worker
docker compose logs -f policy-worker
```

`POLICY_SCHEDULER_ENABLED=true`가 필요합니다. Compose worker는 `.env`의 외부 API·예약 설정을 읽고 DB 주소는 로컬 `db` 서비스로 고정합니다. 일반 API 프로세스는 예약 작업을 자동 시작하지 않습니다.

수동 명령은 다음과 같습니다. 실제 적용 전에 대상 DB·권한·baseline을 확인합니다.

| 명령 | 동작 |
| --- | --- |
| `uv run python -m app.modules.policies.scheduler history` | 최근 실행 이력 조회 |
| `uv run python -m app.modules.policies.scheduler worker` | 활성화된 경우 반복 예약 실행 |
| `uv run python -m app.modules.policies.scheduler tick` | 활성화된 경우 예약 판단 1회 |
| `uv run python -m app.modules.policies.scheduler run` | 활성화 설정과 무관하게 사용자 반영·수집·감지·분석 실행 |
| `uv run python -m app.modules.policies.scheduler reconcile` | 활성화 설정과 무관하게 게시 정책의 날짜·사용자 반영 실행 |

실행 이력·잠금·중복 방지·실패 복구는 [스케줄러 문서](docs/policy-scheduler.md)를 참고합니다. worker도 AI 결과를 자동 승인·게시하지 않습니다.

`docker compose up --build`는 로컬 DB·API를 실행합니다. 기본 API 서비스는 인증 키·Gemini 설정을 자동 전달하지 않으므로 컨테이너에서 해당 기능을 사용할 때 실행 환경으로 별도 주입합니다. 데이터는 볼륨에 보존되며 `docker compose down`으로 서비스를 중지할 수 있습니다.

## 검증

```powershell
uv run python scripts/check.py
```

통합 명령은 Ruff lint·format, pytest, Git 공백 검사를 실행합니다. 개별 검사는 다음과 같습니다.

```powershell
uv run ruff check .
uv run ruff format --check .
uv run python -m pytest -q
```

`TEST_DATABASE_URL`은 `.env`에 적는 것만으로 활성화되지 않으며 테스트 프로세스 환경변수로 지정합니다. 실제 Supabase가 아닌, 테스트 전용 로컬/CI PostgreSQL superuser 클러스터와 `_test`로 끝나는 접속 DB를 사용합니다. fixture는 별도 임시 DB·역할을 생성·정리합니다. PostgreSQL 연결이 없으면 관련 테스트가 제외되므로 통과 수와 제외 수를 함께 확인합니다.

저장소에 남긴 2026-11-29 검증 기록은 다음과 같습니다. 이번 README 수정에서 새로 실행한 결과와 구분합니다.

| 검증 기록 | 결과·근거 |
| --- | --- |
| 전체 회귀·DB·Docker | [671개 통과, 제외 0개, PostgreSQL migration·Docker 빌드·비활성 worker 검사](docs/evidence/policy-scheduler-20261129/README.md) |
| 실제 Gov24 수집·비교 | 같은 기록에서 후보 56건 수집, 재감지 시 동일 56건 확인 |
| 실제 AI 분석 | [소규모 호출에서 partial 결과와 승인 차단 확인](docs/policy-review-publication.md). 모델 품질·실정책 게시 성공을 의미하지 않음 |
| 사용자 기능 연결 | [인증·프로필·정책·To-Do·알림·챗봇 통합 검증](docs/backend-integration-verification.md) |

운영 Supabase의 전체 스키마·최소 권한·RLS·TLS, 실제 모델 품질, 브라우저 연동, 지속 실행·배포 상태는 각 환경에서 별도로 확인합니다. 코드·테스트의 구현 완료와 운영 환경 검증은 구분합니다.

## 프로젝트 구조·협업

```text
app/
  api/                  # health 및 /api/v1 라우터 조립
  core/                 # 설정·DB 연결·공통 의존성·오류
  models/               # 전체 ORM 모델 등록
  modules/
    auth/               # 회원·토큰·세션
    users/              # 프로필·개인화 조건
    policies/           # 정책·수집·분석·검수·게시·worker
    todos/              # 개인별 할 일
    chat/               # 정책 상담·대화
    notifications/      # 기본 알림·정책 변경 알림
alembic/versions/       # DB migration 이력
data/policies/          # 검수·공유 정책 자료
docs/                   # 기능 계약·운영 안내·검증 기록
scripts/                # 검증·수집·검수·복구 CLI
tests/                  # 단위·API·PostgreSQL·통합 테스트
.github/workflows/      # CI
.agents/skills/         # 커밋·PR 작업 절차
```

작업 브랜치는 최신 `develop`에서 만들고 PR은 `develop`으로 통합합니다. 배포 시 `develop → main` PR을 사용합니다.

- [에이전트 작업 지침](AGENTS.md)
- [전체 구조와 모듈 경계](docs/architecture.md)
- [전체 구현 계획](docs/implementation-plan.md)
- [브랜치·커밋·PR 규칙](docs/branch-strategy.md)
- [작업 하네스](docs/harness.md)
- [AI 출력 계약](docs/policy-ai-analysis-v1.md)
