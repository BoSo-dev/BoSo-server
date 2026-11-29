# 정책 게시와 개인별 To-Do·알림 반영

기준: develop `7302c06`(PR #16). 4단계는 검수 승인된 실제 새 버전의 게시, 사용자 조건 재판정, 해당 정책의 To-Do 갱신, 알림 생성을 하나의 DB 트랜잭션으로 처리한다. Gemini 추가 호출·예약 수집·운영 DB 적용은 포함하지 않는다.

## 게시 경로와 원자성

기존 `review_service.publish_review()`의 승인·AI success·동결 원본·게시 payload·기준 버전 검증을 통과하고 기존 import 서비스가 실제 새 버전을 만든 경우에만 `impact_service.apply_publication()`을 호출한다. 승인 기록만 생성한 단계, partial/failed 분석, confirmation 후보는 이 경로에 도달하지 않는다. 실질 동일 내용 및 같은 승인 재실행은 기존 unchanged 경로에서 종료한다.

게시 전후에 기준일에 적용되는 공개 버전을 비교한다. 미래 시행 버전으로 현재 버전이 바뀌지 않으면 사용자 처리도 하지 않는다. 처리 대상은 활성 사용자이며 사용자 ID 순으로 100개씩 조회하지만 **배치별 commit은 하지 않는다**. 사용자별로 같은 잠금 안에서 하나의 프로필을 읽어 전후 조건을 판정한다. 해당 정책만 동기화하고 다른 정책의 To-Do에는 손대지 않는다.

새 버전·출처·승인 게시 상태·모든 사용자의 To-Do·알림을 호출자의 한 트랜잭션에서 commit한다. 중간 사용자 실패·알림 실패·commit 실패는 전부 rollback된다. 기존 승인 기록은 approved 상태로 남으므로 원인을 해결한 후 같은 승인으로 다시 게시할 수 있다. CLI의 성공 로그는 commit 이후에만 출력된다. 내부 서비스는 commit·별도 연결·외부 API 호출을 하지 않는다.

게시 CLI의 성공 결과에는 기존 created/unchanged/approval_id/version_id 외에 `impact` 통계를 추가한다. processed, created, updated, archived, notifications와 duration_ms를 제공하며 시간은 fan-out 구간으로 최종 commit 시간은 포함하지 않는다. 게시 재실행·unchanged 결과는 기존 응답 형태를 유지한다. 공개 HTTP 계약은 변경하지 않는다.

## To-Do 상태

| 현재 정책·사용자 상태 | 처리 |
| --- | --- |
| active + eligible | 검수된 신청 행동 생성 또는 같은 action_key의 미완료 항목 갱신 |
| unknown | 신청 To-Do 생성 금지, 기존 미완료는 eligibility_unknown으로 보관 |
| not_eligible | 신규 생성 금지, 기존 미완료는 not_eligible로 보관 |
| ended / expired | 기존 미완료는 policy_inactive로 보관 |
| 행동 삭제 | 기존 미완료는 action_removed로 보관 |
| completed | 내용·행동 참조·완료 시각·ID를 그대로 보존 |
| archived → 다시 eligible | 같은 To-Do ID를 복원, 추가 행 생성하지 않음 |

기한만 지난 유효 행동은 기존 is_overdue 규칙을 유지하며 자동 삭제하지 않는다. To-Do에 새 정책 행동 FK를 연결하면 이미 로드된 ORM action 관계도 만료시켜 예전 version_id를 응답하는 문제를 방지한다. 버전 ID만 바뀌는 내부 갱신을 새로운 신청 행동으로 취급하지 않는다.

## 잠금 순서

- 승인 게시: review → candidate → collection state → policy **FOR NO KEY UPDATE** → 사용자 UUID 오름차순 → 그 사용자의 To-Do·새 알림.
- 수동 To-Do/알림 동기화·복구: 사용자 → 그 사용자의 To-Do·알림. 정책은 일반 SELECT로만 읽는다.
- 완료 변경: 사용자 → 대상 To-Do.
- 프로필 변경: 사용자 → 프로필·카드·이용 수단. 기존 API 동작을 유지하며 정책 잠금을 추가하지 않는다.
- 알림 읽음 변경: 본인 알림 행만 잠그고 이후 사용자·정책 잠금을 요청하지 않는다.

정책의 UUID·식별 키는 변경하지 않으므로 FOR NO KEY UPDATE로 게시 간 직렬화를 유지하면서 To-Do INSERT의 정책 FK KEY SHARE를 허용한다. 기존 FOR UPDATE를 사용하면 사용자 잠금을 선점한 수동 sync와 정책 잠금을 선점한 게시가 서로 기다릴 수 있다. 이를 PostgreSQL에서 두 실행 순서를 제어하여 검증한다.

게시 전에 끝난 프로필 변경은 새 프로필로 반영된다. 게시가 먼저 끝나고 프로필이 나중에 변경되면 기존 계약대로 수동 `/todos/sync`, `/notifications/sync` 또는 복구 명령이 최신 조건을 반영한다. 프로필 PATCH에 자동 동기화 부작용을 추가하지 않았다. 완료를 먼저 처리하면 게시가 완료 이력을 보존하며, 게시를 먼저 처리하면 완료 요청이 최신 정책 조건을 재검증한다.

## 알림과 중복 방지

기존 new_todo는 To-Do ID, due_soon은 To-Do ID+기한의 기존 키를 유지한다. 수동 sync와 게시·복구가 섞여도 같은 이벤트가 추가되지 않는다. 새 policy_changed는 사용자+공개 version_id의 해시 키로 한 버전당 한 사용자에게 최대 1개 생성한다. 새 To-Do 알림과 정책 안내는 목적이 다른 별도 종류다.

신규/변경 정책의 현재 또는 이전 조건이 eligible인 사용자에게 정책 안내를 보낸다. 현재 unknown이면 정책 조건의 지역·카드·이용 수단 중 실제로 일치하는 값이 있는 사용자에게만 보낸다. 명시적 불일치는 기존 조건 판정에서 not_eligible로 처리한다. unknown 안내는 신청 가능 보장이 아니며 신청 To-Do를 생성하지 않는다. 내용은 검수된 change_summary와 보수적인 상태 설명을 사용한다. 완료 항목을 가진 사용자의 관련 정책 변경도 안내할 수 있지만 완료를 취소하지 않는다.

기존 알림·read_at·created_at은 덮어쓰지 않는다. 정책 안내는 기존 알림 목록·미읽음 수·read-all·개별 읽음에 섞이지 않는다. 이전 API에 정책 알림 ID를 넣으면 404다. 사용자 A의 ID로 사용자 B의 알림을 읽는 것도 404다.

## 새 API와 프론트엔드 연결

기존 `/api/v1/notifications` 응답의 kind, 필수 todo_id, 페이지·카운트·읽음 계약은 유지한다. 정책 안내는 같은 알림 모듈의 별도 API를 사용한다. 모두 기존 Bearer 인증이 필요하며 사용자 ID를 요청에서 받지 않는다. 응답은 기존 개인화 API처럼 Cache-Control: no-store다.

```http
GET /api/v1/notifications/policy-events?unread=true&limit=20&offset=0
Authorization: Bearer <access_token>
```

다음은 실제 정책이 아닌 **응답 형식 예시**다.

```json
{
  "items": [{
    "id": "11111111-1111-4111-8111-111111111111",
    "todo_id": null,
    "kind": "policy_changed",
    "policy_id": "22222222-2222-4222-8222-222222222222",
    "policy_version_id": "33333333-3333-4333-8333-333333333333",
    "title": "관련 정책 안내가 있어요",
    "body": "합성 정책 · 검수된 변경 내용 · 추가 조건 확인이 필요합니다.",
    "due_date": null,
    "read_at": null,
    "created_at": "2026-11-29T06:00:00Z"
  }],
  "total": 1, "limit": 20, "offset": 0
}
```

```http
GET /api/v1/notifications/policy-events/unread-count
Authorization: Bearer <access_token>

HTTP/1.1 200 OK
{"count":1}
```

```http
POST /api/v1/notifications/policy-events/11111111-1111-4111-8111-111111111111/read
Authorization: Bearer <access_token>
Content-Type: application/json

{}
```

읽음 응답은 해당 PolicyEventItem 객체이며 read_at에 UTC 시각이 채워진다. 재요청해도 첫 read_at을 유지한다. 잘못된 UUID·추가 body 필드·limit 범위는 422, 인증 없음은 401, 타 사용자·다른 알림 종류의 ID는 404다. 오류 형식은 기존 code/message/details/request_id를 따른다.

프론트는 기존 To-Do 알림 조회를 그대로 유지하고 정책 안내 목록과 카운트를 별도로 조회한다. 통합 배지가 필요하면 두 카운트를 합산한다. 항목 클릭 시 policy_id로 기존 정책 상세를 조회하고, 변경 근거 버전은 policy_version_id로 보관한다. todo_id=null을 허용하고 신청 화면으로 자동 이동시키지 않는다. 정책 알림을 읽으면 새 읽음 API를 호출하고 새 카운트를 갱신한다. 기존 read-all은 정책 안내를 읽음 처리하지 않으므로 이를 전체 알림 읽음으로 표시하지 않는다. 이번 작업에서 프론트 코드는 수정하지 않는다.

## 복구 CLI와 5단계 연결

Windows Git Bash에서, 명시적으로 지정한 **격리 PostgreSQL**에만 아래 명령을 실행한다. DATABASE_URL과 MIGRATION_DATABASE_URL을 확인하되 값·비밀번호는 출력하지 않는다. 이번 작업은 운영 적용을 하지 않는다.

```bash
uv sync --locked --extra dev
uv run alembic upgrade head
# 기본 dry run: 설정·DB를 읽지 않음
uv run python -m scripts.reconcile_policy_impact
# 현재 기준일의 모든 공개 실정책과 활성 사용자
uv run python -m scripts.reconcile_policy_impact --apply
# 범위 제한(둘 중 하나만 지정해도 됨)
uv run python -m scripts.reconcile_policy_impact --apply --policy-id "$POLICY_ID" --user-id "$USER_ID"
```

복구는 기존 공개 정책 DB만 읽고 AI·후보를 게시하지 않는다. 새 To-Do/마감 알림은 기존 중복 키로 생성할 수 있으나 **과거 policy_changed를 소급 생성하지 않는다**. 완료 기록·읽음 상태를 보존한다. 전체 호출은 한 트랜잭션이며 실패 시 전부 rollback된다. 잘못된 사용자·정책 ID는 실패하고 성공 로그를 출력하지 않는다. 성공 JSON에는 processed/created/updated/archived/notifications/duration_ms가 있다.

미래 시행·만료는 시계가 지났다고 게시 이벤트가 다시 발생하지 않는다. 5단계에서는 `impact_service.reconcile()`을 KST 날짜 경계 이후 실행하도록 연결하면 현재 유효 버전 선택·만료 보관을 재사용할 수 있다. 현재 CLI는 임의 미래 날짜 옵션을 노출하지 않는다. 예약 실행·자동 수집·프로필 변경 트리거는 이번에 추가하지 않는다. 게시 중 새로 가입한 사용자는 다음 명시적 동기화·복구 대상이 된다.

## DB와 제한

검증 결과(2026-11-29): `uv run python scripts/check.py`로 기존 597건+신규 47건, 총 644통과·0실패·0제외. 격리 PostgreSQL migration·RLS·동시 실행·중복·완료/읽음 보존·전체 rollback을 포함한다. SQLite 표현식 인덱스 reflection 경고 6건은 PostgreSQL 검증과 구분한다. 합성 API/CLI 시연과 성능 측정은 실제 Gemini·실정책 운영 검증이 아니다.

revision `20261129_0160`: notifications에 nullable policy_version_id FK 추가, todo_id nullable 허용, kind와 유형별 필수 참조 CHECK 확장. 기존 알림의 To-Do+사용자 복합 FK·이벤트 유일 제약·RLS·권한은 유지한다. 새 테이블은 없다. 신규 정책 알림이 남아 있는 상태의 downgrade는 삭제 대신 POLICY_EVENTS_EXIST로 중단한다. 이를 별도 보존·이관하기 전에는 downgrade하지 않는다.

전체 사용자 갱신은 사용자 수에 비례하고, 이미 처리한 사용자 잠금도 최종 commit까지 유지된다. 사용자별 쿼리 비용과 게시 잠금 대기가 있으므로 장시간 배포 작업·대량 사용자 환경에 적합하다고 보장하지 않는다. SELECT 배치 100건은 트랜잭션을 분할하거나 잠금을 조기 해제한다는 뜻이 아니다. 5단계 확장 시 outbox/작업 분할을 도입하려면 현재의 전체 원자성 요구를 사용자 단위 원자성+처리 상태 모델로 변경해야 한다.

로컬 PostgreSQL 17의 합성 100명·1,000명 fan-out 처리 시간과 SQL 수, 전체 회귀 로그는 별도 `BoSo-policy-user-impact-evidence-20261129/`에 기록한다. 대역 AI·합성 정책·로컬 측정이며 실제 서비스 부하·SLA·운영 Supabase 성능으로 해석하지 않는다.

2026-11-29 로컬 측정(검수 신청 행동 1개/인, SQLAlchemy 동기 연결, 각 사용자 new_todo+policy_changed 2개, 최종 commit 포함):

| 활성 사용자 | 게시 처리 시간 | SQL 문장 수 | 새 To-Do / 알림 |
| --- | --- | --- | --- |
| 100명 | 3.1955초 | 1,624 | 100 / 200 |
| 1,000명 | 30.0828초 | 16,035 | 1,000 / 2,000 |

이 환경에서는 약 30초 동안 사용자 관련 요청이 잠금을 기다릴 수 있었다는 뜻이다. 사용자 수·행동 수·네트워크 지연이 늘면 더 길어지므로 대규모 서비스에 적합하다고 판단하지 않는다. 운영 도입 전 예상 최대 사용자·행동 수와 허용 잠금 시간을 정해 다시 측정해야 한다. 현재는 승인된 전체 원자성을 유지하며 분산 작업이나 임의 부분 commit으로 이를 숨기지 않는다.
