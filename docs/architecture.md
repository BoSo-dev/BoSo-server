# BoSo 공통 서버 구조

수집 원본의 식별·비공개 신규/변경 감지는 [정책 변경 감지](policy-change-detection.md)를 따른다. 정책 모듈의 비교 상태 한 테이블과 기존 검수 후보 저장 서비스를 사용하며, 공개 정책·개인화 조회 경로는 변경하지 않는다.

## 구성과 현재 상태

하나의 FastAPI 서버 안에서 기능별 모듈을 나누는 구조다. 모든 기능이 설정·DB 세션·오류 처리·테스트·CI를 공유한다. 현재 인증·내 정보·정책 조회·To-Do·챗봇·알림 API와 정책 데이터 내부 서비스를 구현했다. 정책 HTTP 계약은 [정책 API](policy-api.md)에 정리했고 실제 외부 운영 환경은 별도 검증한다.

| 모듈 | 책임 | 기본 API prefix |
| --- | --- | --- |
| `auth` | 가입·로그인·토큰 갱신·로그아웃 | `/api/v1/auth` |
| `users` | 내 정보·개인화 조건·보유 교통카드 | `/api/v1/me` |
| `policies` | 정책·버전·출처·대상 조건·변경사항 | `/api/v1/policies` |
| `todos` | 개인별 할 일·체크리스트·진행 상태 | `/api/v1/todos` |
| `chat` | 정책 기반 상담·대화·근거 연결 | `/api/v1/chat` |
| `notifications` | 알림 생성·조회·읽음 처리 | `/api/v1/notifications` |

위 prefix는 라우터 연결을 위한 공통 기본값이다. `/health/live`, `/health/ready`와 `/api/v1/auth/*` 및 내 정보 `/api/v1/me`가 구현돼 있다. 인증·내 정보 API 실행에는 별도 인증 키와 적용된 인증·프로필 스키마가 필요하다. 추가 도메인·별도 경로가 필요하면 제공 모듈과 API 연결 파일을 함께 갱신한다.

## 코드 배치

```text
app/
  main.py                    # 앱 구성, 공통 미들웨어
  api/
    health.py                # 상태 확인
    v1/router.py             # 전체 도메인 라우터 조립
  core/
    config.py                # 환경변수·설정
    db.py                    # Base·엔진·요청 세션
    dependencies.py          # 응답 전 트랜잭션을 마치는 DbSession
    errors.py                # AppError·공통 오류 응답
  models/__init__.py         # 전체 ORM 모델 등록 지점
  modules/
    auth/
    users/
    policies/
    todos/
    chat/
    notifications/
alembic/                     # DB 스키마 이력
tests/                       # 공통·도메인·통합 검증
```

각 모듈의 `__init__.py`와 `router.py`는 생성되어 있다. 기능 구현 시 같은 모듈에 `schemas.py`(입출력), `service.py`(업무 규칙), `repository.py`(DB 조회), `models.py`(ORM)를 필요에 맞게 추가한다. 외부 API 클라이언트는 사용하는 모듈 안에 둔다.

요청 처리는 `router → service → repository → DB`로 이어진다. 라우터는 입력·인증 의존성·응답 변환을, 서비스는 업무 규칙과 다른 서비스 연결을, repository는 조회·저장을 담당한다. 트랜잭션의 성공·실패 기준은 서비스에서 정하고 요청 DB 의존성은 공통 `DbSession`을 사용한다. 비동기 라우터에서 동기 DB·외부 클라이언트를 직접 실행해 이벤트 루프를 막지 않는다.

`DbSession`은 `get_db`를 `scope="function"`으로 연결해 성공 응답 전에 commit·rollback과 세션 종료를 완료한다. 이를 사용하는 인증 등 상위 의존성도 function scope로 선언한다. 스트리밍·백그라운드 작업은 종료된 요청 세션을 재사용하지 않고 필요한 값을 미리 조회하거나 별도 세션을 연다. [FastAPI의 의존성 종료 시점 안내](https://fastapi.tiangolo.com/tutorial/dependencies/dependencies-with-yield/#early-exit-and-scope)를 따른다.

도메인 모델은 공통 `Base`를 상속하고 `app/models/__init__.py`에서 import해 Alembic metadata에 등록한다. 같은 모델을 여러 모듈에 중복 정의하지 않는다. 도메인 서비스는 필요한 서비스를 명시적으로 호출하며 다른 라우터를 직접 호출하지 않는다. `core`는 도메인을 import하지 않는다.

## 기능 사이의 연결

- 회원 모듈은 인증된 사용자 식별자를 제공하고 내 정보 모듈의 `get_personalization_context`는 지역·나이·교통카드·이용 수단·미입력 항목을 제공한다. 불필요한 이메일·생년월일 원문은 이 내부 계약에서 제외한다. [내 정보 계약](user-profile.md)을 따른다.
- 정책 모듈은 출처가 있는 정책 버전·대상 조건·필요 행동을 제공한다. 정책 조회·할 일·챗봇이 이 정보를 공동 사용한다.
- To-Do 모듈은 조건 판정·할 일 생성·체크 상태의 기준을 소유한다. 챗봇은 관련 할 일을 연결하고 알림은 새 할 일·마감 상태를 참조한다.
- 알림 생성 시점과 재실행 방식은 To-Do·알림 기능에서 함께 정한다. 외부 발송·스케줄러 처리는 DB 반영 성공 여부와 중복 실행을 고려한다.
- 챗봇의 설명과 대상 여부 판정을 구분한다. 검수된 정책과 허용된 사용자 조건만 외부 AI에 전달한다.

현재 회원 인증과 교통 프로필의 ORM 모델·migration revision, 인증 API와 본인 정보 등록·조회·수정 API를 구현했다. 다른 모듈은 `app.modules.auth.dependencies.CurrentUser`에서 검증된 사용자를 받아 소유권을 제한한다. [인증 설계](auth-design.md)와 [내 정보 계약](user-profile.md)에 정책·API·DB 검증 경계를 기록했다. 정책 모듈은 [검수 파일 등록·버전 모델·내부 조회 서비스](policy-data.md)를 제공한다. [개인별 To-Do](personalized-todos.md)는 조건 판정·생성·재계산·완료 이력과 본인 조회·수정 API를 제공한다. [정책 상담](policy-chatbot.md)은 대화 저장·근거 검증·본인 관련 To-Do와 Gemini 클라이언트를 제공한다. [알림](in-app-notifications.md)은 새 할 일·마감 이벤트·읽음·예약 명령을 제공한다. [정책 HTTP 조회](policy-api.md)는 공개 목록·상세·이력·비교·공식 출처와 인증된 본인 맞춤 조회를 제공한다. 외부 API 수집·실제 Gemini 연결·운영 예약 및 실제 Supabase 적용은 별도 작업이다. 후속 PR은 제공할 ID·스키마·서비스 입출력과 오류 동작을 문서화해 연동한다.

## 공통 API·프론트엔드·검증

- 프론트엔드는 서버의 OpenAPI와 환경별 CORS 설정을 기준으로 연동한다. 이 저장소의 개인 작업 계획이 프론트엔드나 다른 팀원의 기능을 제한하지 않는다.
- 성공 응답은 기능별 Pydantic 모델, 오류 응답은 공통 `AppError` 형식을 사용한다. 토큰·DB 연결 정보·사용자 질문 원문을 로그에 남기지 않는다.
- 테스트는 `tests/test_<기능>.py` 또는 `tests/<기능>/`에 둔다. 공통 fixture를 재사용하고 사용자 간 접근, 정책 경계 조건, 외부 장애를 기능에 맞게 검증한다.
- 공통 기반 변경은 `uv run python scripts/check.py`, DB 변경은 PostgreSQL·Alembic 검사까지 수행한다. 실제 외부 연결이 없는 검증은 대역임을 기록한다.

라우터 조립 방식은 [FastAPI 공식 안내](https://fastapi.tiangolo.com/tutorial/bigger-applications/)를 참고했다. 도메인 목록·서비스 경계·파일 배치는 BoSo의 공통 개발 구조다.

# 비공개 정책 분석·승인

정책 모듈의 `analysis_service`는 고정 수집 후보를 외부 AI에 전달하고 DB 잠금 밖에서 분석한다. `analysis_validation`은 공유 Schema와 원본 근거를 독립 검증한다. `review_service`는 CLI의 검수 승인과 공개 정책 등록을 분리하며 기존 버전 import 서비스를 재사용한다. [구현·실행 범위](policy-review-publication.md)에 추가 두 비공개 테이블과 병합된 AI 패키지의 고정 SHA를 기록한다.

실제 새 버전 게시 시 `policies.impact_service`가 같은 DB 세션으로 `todos`·`notifications` 서비스 경계를 호출한다. 사용자별 잠금, 정책 범위 동기화, 별도 정책 이벤트 API와 복구 경로는 [4단계](policy-user-impact.md)에 기록한다. 기존 To-Do·알림 API는 유지한다.

## 5단계 자동 실행 연결

`app/modules/policies/scheduler.py`는 API와 별도 프로세스로 실행한다. `scheduler_service.py`가 기존 collector → detection_service → analysis_service의 비공개 후보 처리를 연결하고, impact_service.reconcile로 게시 정책의 날짜 변화를 반영한다. 전용 PostgreSQL 세션 advisory lock으로 자동·수동 실행을 직렬화하고 `policy_automation_runs`에 단계별 결과를 기록한다. 환경설정·트랜잭션·복구 경계는 [스케줄러](policy-scheduler.md)를 따른다. 자동 승인·게시 경로는 없다.
