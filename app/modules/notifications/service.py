import hashlib
from datetime import UTC, datetime

from app.core.errors import AppError
from app.modules.notifications import repository
from app.modules.notifications.models import Notification
from app.modules.notifications.schemas import (
    NotificationItem,
    NotificationPage,
    NotificationSyncResult,
    PolicyEventItem,
    PolicyEventPage,
)
from app.modules.policies.service import today_kst
from app.modules.todos import service as todos


def item(row):
    return NotificationItem(**{name: getattr(row, name) for name in NotificationItem.model_fields})


def list_notifications(db, user_id, unread=None, limit=20, offset=0):
    rows, total = repository.page(db, user_id, unread, limit, offset)
    return NotificationPage(
        items=[item(row) for row in rows], total=total, limit=limit, offset=offset
    )


def mark_read(db, user_id, notification_id):
    row = repository.owned(db, user_id, notification_id, lock=True)
    if row is None:
        raise AppError(404, "NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다.")
    if row.read_at is None:
        row.read_at = datetime.now(UTC)
        db.flush()
    return item(row)


def unread_count(db, user_id):
    return repository.unread_count(db, user_id)


def mark_all_read(db, user_id):
    return repository.mark_all_read(db, user_id, datetime.now(UTC))


def synchronize(db, user_id):
    # The To-Do service locks the user and refreshes policy/profile eligibility
    # before notifications are created in this same transaction.
    today = today_kst()
    result = todos.synchronize(db, user_id, reference_date=today)
    count = generate_todo_events(db, user_id, today=today)
    return NotificationSyncResult(
        created=count, todo_created=result.created, todo_archived=result.archived
    )


def generate_todo_events(db, user_id, *, today, policy_ids=None):
    """Caller owns the user lock. Same keys as the legacy sync endpoint."""
    known = repository.event_keys(db, user_id)
    count = 0
    for todo in todos.pending_todos(db, user_id, policy_ids):
        events = [("new_todo", None)]
        if todo.due_date is not None and 0 <= (todo.due_date - today).days <= 3:
            events.append(("due_soon", todo.due_date))
        for kind, deadline in events:
            key = hashlib.sha256(f"{kind}:{todo.id}:{deadline or ''}".encode()).hexdigest()
            if key in known:
                continue
            known.add(key)
            title = "새 할 일이 있어요" if kind == "new_todo" else "할 일의 마감이 가까워요"
            body = (
                todo.title if deadline is None else f"{todo.title} · 마감일 {deadline.isoformat()}"
            )
            db.add(
                Notification(
                    user_id=user_id,
                    todo_id=todo.id,
                    event_key=key,
                    kind=kind,
                    title=title,
                    body=body,
                    due_date=deadline,
                )
            )
            count += 1
    db.flush()
    return count


def generate_policy_event(db, user_id, context, *, before_state, after_state, counts):
    key = hashlib.sha256(f"policy_changed:{user_id}:{context.version_id}".encode()).hexdigest()
    if key in repository.event_keys(db, user_id):
        return 0
    # Reviewer-approved text and conservative status wording; never an application guarantee.
    labels = {
        "eligible": "대상 조건을 충족합니다",
        "unknown": "추가 조건 확인이 필요합니다",
        "not_eligible": "현재 적용 대상이 아니거나 정책이 종료되었습니다",
    }
    action_note = (
        "할 일 목록이 갱신되었습니다."
        if counts.created or counts.updated or counts.archived
        else "공식 출처에서 상세 내용을 확인해주세요."
    )
    db.add(
        Notification(
            user_id=user_id,
            todo_id=None,
            policy_version_id=context.version_id,
            event_key=key,
            kind="policy_changed",
            title="관련 정책 안내가 있어요",
            body=(
                f"{context.title} · {context.change_summary} · {labels[after_state]}. {action_note}"
            ),
        )
    )
    db.flush()
    return 1


def policy_event_item(db, row):
    from app.modules.policies.service import get_version_context

    context = get_version_context(db, row.policy_version_id)
    return PolicyEventItem(
        **{name: getattr(row, name) for name in NotificationItem.model_fields},
        policy_version_id=row.policy_version_id,
        policy_id=context.policy_id,
    )


def list_policy_events(db, user_id, unread=None, limit=20, offset=0):
    rows, total = repository.page(db, user_id, unread, limit, offset, policy_events=True)
    return PolicyEventPage(
        items=[policy_event_item(db, row) for row in rows], total=total, limit=limit, offset=offset
    )


def policy_unread_count(db, user_id):
    return repository.unread_count(db, user_id, policy_events=True)


def mark_policy_event_read(db, user_id, notification_id):
    row = repository.owned(db, user_id, notification_id, lock=True, policy_events=True)
    if row is None:
        raise AppError(404, "NOTIFICATION_NOT_FOUND", "알림을 찾을 수 없습니다.")
    if row.read_at is None:
        row.read_at = datetime.now(UTC)
        db.flush()
    return policy_event_item(db, row)
