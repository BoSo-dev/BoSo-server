"""Synthetic reviewed policies/provider doubles; isolated DBs, no Gemini/network calls."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Barrier, Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import MetaData, Table, inspect, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from test_auth_api import EMAIL
from test_auth_api import auth_api as auth_api
from test_auth_migrations import CLIENT_ROLES, migration_config
from test_auth_migrations import postgres_admin as postgres_admin
from test_auth_migrations import postgres_database as postgres_database
from test_policy_data import policy_item as policy_item
from test_policy_review_publication import (
    analyze,
    approval_for,
    approve,
    count,
    detect,
    publish,
)
from test_policy_review_publication import examples as examples
from test_policy_review_publication import settings as settings
from test_policy_review_publication import workflow_engine as workflow_engine
from test_todos import seed_user
from test_user_profile import profile_api as profile_api

from alembic import command
from app.core.errors import AppError
from app.models import (
    Notification,
    Policy,
    PolicyReview,
    PolicyVersion,
    User,
    UserProfile,
    UserTodo,
)
from app.modules.notifications import service as notifications
from app.modules.policies import impact_service as impact
from app.modules.policies import service as policy_service
from app.modules.policies.schemas import PolicyImportFile
from app.modules.todos import service as todos
from app.modules.users import service as profiles
from app.modules.users.schemas import ProfilePatch
from scripts import reconcile_policy_impact as cli

TODAY = date(2026, 12, 2)


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    for module in (policy_service, impact, todos, notifications, profiles):
        monkeypatch.setattr(module, "today_kst", lambda: TODAY)
    # The reused detection/approval helpers must share the frozen date too.
    monkeypatch.setattr("test_policy_review_publication.today_kst", lambda: TODAY)
    monkeypatch.setattr("app.modules.policies.detection_service.today_kst", lambda: TODAY)
    monkeypatch.setattr("app.modules.policies.candidate_service.today_kst", lambda: TODAY)


def prepared(engine, examples, settings, policy_item, index=0):
    result = analyze(engine, detect(engine, examples, index), examples, settings, [])
    approval = approval_for(result, policy_item, version=index + 1)
    if index:
        approval.policy.content += " (검수된 변경)"
    return approval


def owners(engine, *regions):
    result = []
    with Session(engine) as db, db.begin():
        for region in regions:
            owner = seed_user(db, f"{uuid4()}@example.invalid")
            db.get(UserProfile, owner).region_code = region
            result.append(owner)
    return result


def publish_input(engine, approval):
    return publish(engine, approve(engine, approval), approval)


def test_publish_fans_out_only_eligible_and_idempotently(
    workflow_engine, examples, settings, policy_item
):
    eligible, denied, unknown, inactive = owners(workflow_engine, "seoul", "busan", None, "seoul")
    with Session(workflow_engine) as db, db.begin():
        db.get(User, inactive).is_active = False
    approval = prepared(workflow_engine, examples, settings, policy_item)
    recorded = approve(workflow_engine, approval)
    assert count(workflow_engine, UserTodo) == 0
    first = publish(workflow_engine, recorded, approval)
    assert first["impact"]["processed"] == 3
    assert first["impact"]["created"] == 1
    with Session(workflow_engine) as db, db.begin():
        todo = db.scalar(select(UserTodo))
        assert todo.user_id == eligible and todo.status == "pending"
        assert notifications.unread_count(db, eligible) == 1
        assert notifications.policy_unread_count(db, eligible) == 1
        for owner in [denied, unknown, inactive]:
            assert (
                notifications.unread_count(db, owner)
                == notifications.policy_unread_count(db, owner)
                == 0
            )
        legacy = notifications.list_notifications(db, eligible).items[0]
        event = notifications.list_policy_events(db, eligible).items[0]
        notifications.mark_read(db, eligible, legacy.id)
        notifications.mark_policy_event_read(db, eligible, event.id)
        event_read = event.id
    assert publish(workflow_engine, recorded, approval)["created"] == 0
    with Session(workflow_engine) as db, db.begin():
        assert notifications.synchronize(db, eligible).created == 0
        assert db.get(Notification, event_read).read_at is not None
    assert count(workflow_engine, UserTodo) == 1 and count(workflow_engine, Notification) == 2


def test_changed_pending_and_completed_history(workflow_engine, examples, settings, policy_item):
    pending_owner, completed_owner = owners(workflow_engine, "seoul", "seoul")
    publish_input(workflow_engine, prepared(workflow_engine, examples, settings, policy_item))
    with Session(workflow_engine) as db, db.begin():
        completed = db.scalar(select(UserTodo).where(UserTodo.user_id == completed_owner))
        todos.change_completion(db, completed_owner, completed.id, True)
        original = (completed.id, completed.action_id, completed.title, completed.completed_at)
        pending = db.scalar(select(UserTodo).where(UserTodo.user_id == pending_owner))
        pending_id = pending.id
        old_action = pending.action_id
    changed = prepared(workflow_engine, examples, settings, policy_item, 1)
    changed.policy.actions[0].title = "변경된 검수 신청"
    changed.policy.actions[0].due_date = date(2026, 12, 3)
    publish_input(workflow_engine, changed)
    with Session(workflow_engine) as db:
        row = db.get(UserTodo, pending_id)
        assert row.action_id != old_action and row.due_date == date(2026, 12, 3)
        assert (
            row.title == "변경된 검수 신청"
            and todos.item(row).policy_version_id == row.action.version_id
        )
        row = db.get(UserTodo, original[0])
        assert (row.id, row.action_id, row.title) == original[:3]
        assert row.status == "completed"
        assert row.completed_at.replace(tzinfo=UTC) == original[3].replace(tzinfo=UTC)
        assert notifications.policy_unread_count(db, completed_owner) == 2
        assert notifications.unread_count(db, completed_owner) == 1
        assert notifications.unread_count(db, pending_owner) == 2  # new_todo + due_soon
    assert count(workflow_engine, PolicyVersion) == 2


@pytest.mark.parametrize("reason", ["unknown", "not_eligible", "ended", "expired", "removed"])
def test_inactive_or_removed_actions_archive_only_pending(
    workflow_engine, examples, settings, policy_item, reason
):
    (owner,) = owners(workflow_engine, "seoul")
    publish_input(workflow_engine, prepared(workflow_engine, examples, settings, policy_item))
    changed = prepared(workflow_engine, examples, settings, policy_item, 1)
    if reason == "unknown":
        changed.policy.eligibility.requires_confirmation = True
    elif reason == "not_eligible":
        changed.policy.eligibility.region_codes = ["busan"]
    elif reason in {"ended", "removed"}:
        changed.policy.actions = []
        changed.action_sources = {}
        if reason == "ended":
            changed.policy.lifecycle = "ended"
    else:
        changed.policy.effective_until = date(2026, 12, 1)
    publish_input(workflow_engine, changed)
    expected = {
        "unknown": "eligibility_unknown",
        "not_eligible": "not_eligible",
        "ended": "policy_inactive",
        "expired": "policy_inactive",
        "removed": "action_removed",
    }
    with Session(workflow_engine) as db:
        row = db.scalar(select(UserTodo).where(UserTodo.user_id == owner))
        assert row.status == "archived" and row.archived_reason == expected[reason]
        assert notifications.policy_unread_count(db, owner) == 2


def test_unknown_requires_explicit_relevance_and_no_application(
    workflow_engine, examples, settings, policy_item
):
    related, unrelated = owners(workflow_engine, "seoul", None)
    approval = prepared(workflow_engine, examples, settings, policy_item)
    approval.policy.eligibility.requires_confirmation = True
    publish_input(workflow_engine, approval)
    assert count(workflow_engine, UserTodo) == 0
    with Session(workflow_engine) as db:
        assert notifications.policy_unread_count(db, related) == 1
        assert notifications.policy_unread_count(db, unrelated) == 0


def test_future_publication_waits_for_explicit_time_boundary_reconcile(
    workflow_engine, examples, settings, policy_item
):
    (owner,) = owners(workflow_engine, "seoul")
    approval = prepared(workflow_engine, examples, settings, policy_item)
    approval.policy.effective_from = date(2026, 12, 5)
    result = publish_input(workflow_engine, approval)
    assert result["impact"]["processed"] == 0
    assert count(workflow_engine, UserTodo) == count(workflow_engine, Notification) == 0
    with Session(workflow_engine) as db, db.begin():
        assert impact.reconcile(db, reference_date=date(2026, 12, 5))["created"] == 1
        assert notifications.policy_unread_count(db, owner) == 0
    with Session(workflow_engine) as db, db.begin():
        assert impact.reconcile(db, reference_date=date(2027, 1, 1))["archived"] == 1
    with Session(workflow_engine) as db:
        assert db.scalar(select(UserTodo)).archived_reason == "policy_inactive"


def test_same_content_and_recovery_do_not_replay_policy_events(
    workflow_engine, examples, settings, policy_item
):
    (owner,) = owners(workflow_engine, "seoul")
    original = prepared(workflow_engine, examples, settings, policy_item)
    publish_input(workflow_engine, original)
    newer = prepared(workflow_engine, examples, settings, policy_item, 1)
    newer.policy = original.policy.model_copy(
        deep=True, update={"version": 2, "summary": "요약 표현만 변경"}
    )
    assert publish_input(workflow_engine, newer)["unchanged"] == 1
    with Session(workflow_engine) as db, db.begin():
        assert impact.reconcile(db)["created"] == 0
        assert impact.reconcile(db)["notifications"] == 0
        assert notifications.policy_unread_count(db, owner) == 1
    assert count(workflow_engine, PolicyVersion) == 1


@pytest.mark.parametrize("failure", ["fanout", "commit"])
def test_publication_entire_transaction_rolls_back(
    workflow_engine, examples, settings, policy_item, monkeypatch, failure
):
    owners(workflow_engine, "seoul", "seoul")
    approval = prepared(workflow_engine, examples, settings, policy_item)
    recorded = approve(workflow_engine, approval)
    original = notifications.generate_policy_event
    calls = []

    def injected(*args, **kwargs):
        result = original(*args, **kwargs)
        calls.append(result)
        if len(calls) == 2:
            raise RuntimeError("injected fanout failure")
        return result

    if failure == "fanout":
        monkeypatch.setattr(notifications, "generate_policy_event", injected)
    with pytest.raises(RuntimeError), Session(workflow_engine) as db, db.begin():
        from app.modules.policies.review_service import publish_review

        publish_review(
            db,
            UUID(recorded["approval_id"]),
            PolicyImportFile(schema_version=1, policies=[approval.policy]),
        )
        if failure == "commit":
            from sqlalchemy import event

            def fail_commit(session):
                raise RuntimeError("injected commit failure")

            event.listen(db, "before_commit", fail_commit, once=True)
    for model in [Policy, PolicyVersion, UserTodo, Notification]:
        assert count(workflow_engine, model) == 0
    with Session(workflow_engine) as db:
        assert db.get(PolicyReview, UUID(recorded["approval_id"])).status == "approved"
    monkeypatch.setattr(notifications, "generate_policy_event", original)
    assert publish(workflow_engine, recorded, approval)["created"] == 1


def test_recovery_cli_dry_run_scope_and_repeat(workflow_engine, policy_item, monkeypatch, capsys):
    monkeypatch.setattr(cli, "get_settings", lambda: pytest.fail("dry run must not read settings"))
    assert cli.main([]) == 0
    capsys.readouterr()
    from types import SimpleNamespace

    monkeypatch.setattr(
        cli, "get_settings", lambda: SimpleNamespace(get_database_url=lambda: workflow_engine.url)
    )
    monkeypatch.setattr(cli, "make_engine", lambda *a, **k: workflow_engine)
    (owner,) = owners(workflow_engine, "seoul")
    from test_todos import seed_policy

    with Session(workflow_engine) as db, db.begin():
        _, policy_id = seed_policy(db, policy_item)
    assert cli.main(["--apply", "--policy-id", str(policy_id), "--user-id", str(owner)]) == 0
    import json

    assert json.loads(capsys.readouterr().out)["created"] == 1
    assert cli.main(["--apply"]) == 0
    assert json.loads(capsys.readouterr().out)["notifications"] == 0
    with Session(workflow_engine) as db:
        assert notifications.policy_unread_count(db, owner) == 0


def test_policy_event_api_is_separate_and_owner_scoped(profile_api, policy_item):
    client, engine, _, headers = profile_api
    from test_todos import seed_policy

    with Session(engine) as db, db.begin():
        owner = db.scalar(select(User.id).where(User.email == EMAIL))
        other = seed_user(db, "other-impact@example.invalid")
        _, policy_id = seed_policy(db, policy_item)
        db.add(UserProfile(user_id=owner, birth_date=date(2000, 1, 1), region_code="seoul"))
    with Session(engine) as db, db.begin():
        impact.apply_publication(db, policy_id, None, reference_date=TODAY)
    legacy = client.get("/api/v1/notifications", headers=headers).json()
    assert legacy["total"] == 1 and "policy_version_id" not in legacy["items"][0]
    response = client.get("/api/v1/notifications/policy-events", headers=headers)
    assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
    body = response.json()
    assert body["total"] == 1 and body["items"][0]["todo_id"] is None
    assert body["items"][0]["policy_id"] == str(policy_id)
    eid = body["items"][0]["id"]
    assert (
        client.post(f"/api/v1/notifications/{eid}/read", json={}, headers=headers).status_code
        == 404
    )
    assert (
        client.post("/api/v1/notifications/read-all", json={}, headers=headers).json()["updated"]
        == 1
    )
    assert (
        client.get("/api/v1/notifications/policy-events/unread-count", headers=headers).json()[
            "count"
        ]
        == 1
    )
    assert (
        client.post(
            f"/api/v1/notifications/policy-events/{eid}/read", json={}, headers=headers
        ).status_code
        == 200
    )
    assert (
        client.get("/api/v1/notifications/policy-events/unread-count", headers=headers).json()[
            "count"
        ]
        == 0
    )
    assert client.get("/api/v1/notifications/policy-events").status_code == 401
    assert (
        client.get("/api/v1/notifications/policy-events?limit=0", headers=headers).status_code
        == 422
    )
    with Session(engine) as db:
        assert notifications.list_policy_events(db, other).total == 1
        with pytest.raises(AppError):
            notifications.mark_policy_event_read(db, other, UUID(eid))


@pytest.fixture
def postgres_impact(postgres_database, monkeypatch):
    url, engine, _ = postgres_database
    command.upgrade(migration_config(monkeypatch, url), "head")
    return engine


@pytest.mark.parametrize("writer", ["manual", "notifications", "completion", "profile"])
def test_postgres_publication_and_user_writer_lock_order(
    postgres_impact, examples, settings, policy_item, monkeypatch, writer
):
    engine = postgres_impact
    publish_input(engine, prepared(engine, examples, settings, policy_item))
    (owner,) = owners(engine, "seoul")
    if writer == "completion":
        with Session(engine) as db, db.begin():
            todos.synchronize(db, owner)
            todo_id = db.scalar(select(UserTodo.id))
    approval = prepared(engine, examples, settings, policy_item, 1)
    recorded = approve(engine, approval)
    owner_locked, policy_locked = Event(), Event()
    original = impact.active_owners

    def publication_owners(*args, **kwargs):
        policy_locked.set()  # Existing policy row lock is already held by publication.
        yield from original(*args, **kwargs)

    monkeypatch.setattr(impact, "active_owners", publication_owners)

    def write_user():
        with Session(engine) as db, db.begin():
            db.execute(text("SET LOCAL lock_timeout='5s'"))
            todos.lock_todo_owner(db, owner)
            owner_locked.set()
            assert policy_locked.wait(10)
            if writer == "completion":
                todos.change_completion(db, owner, todo_id, True)
            elif writer == "profile":
                profiles.update_profile(db, db.get(User, owner), ProfilePatch(region_code="busan"))
            elif writer == "notifications":
                notifications.synchronize(db, owner)
            else:
                # INSERT must take a Policy FK KEY SHARE while publication waits for this user.
                todos.synchronize(db, owner)

    def publish_now():
        assert owner_locked.wait(10)
        return publish(engine, recorded, approval)

    with ThreadPoolExecutor(max_workers=2) as pool:
        writer_future = pool.submit(write_user)
        publisher_future = pool.submit(publish_now)
        writer_future.result(15)
        assert publisher_future.result(15)["created"] == 1
    with Session(engine) as db, db.begin():
        if writer == "profile":
            assert db.get(UserProfile, owner).region_code == "busan"
            assert count(engine, UserTodo) == 0
        else:
            row = db.scalar(select(UserTodo))
            assert row.status == ("completed" if writer == "completion" else "pending")
            assert count(engine, UserTodo) == 1
        # Reconciliation/manual sync uses the same event keys, including after profile changes.
        notifications.synchronize(db, owner)
        size = count(engine, Notification)  # separate connection sees committed rows only
    assert count(engine, Notification) >= size


def test_postgres_same_publication_converges(postgres_impact, examples, settings, policy_item):
    engine = postgres_impact
    owners(engine, "seoul", "seoul")
    approval = prepared(engine, examples, settings, policy_item)
    recorded = approve(engine, approval)
    barrier = Barrier(2)

    def once():
        barrier.wait(10)
        return publish(engine, recorded, approval)["created"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(once) for _ in range(2)]
        assert sorted(f.result(20) for f in futures) == [0, 1]
    assert count(engine, UserTodo) == 2 and count(engine, Notification) == 4


def test_postgres_different_policy_publications_converge(
    postgres_impact, examples, settings, policy_item, monkeypatch
):
    engine = postgres_impact
    owners(engine, "seoul", "seoul")
    first = prepared(engine, examples, settings, policy_item)
    import json

    other_examples = json.loads(json.dumps(examples).replace("EXAMPLE_001", "EXAMPLE_002"))
    second = prepared(engine, other_examples, settings, policy_item)
    second.policy.policy_key = "other-publication"
    second.policy.sources[0].external_id = "EXAMPLE_002"
    approvals = [(first, approve(engine, first)), (second, approve(engine, second))]
    barrier = Barrier(2)
    original = impact.active_owners

    def synchronized(*args, **kwargs):
        barrier.wait(10)
        yield from original(*args, **kwargs)

    monkeypatch.setattr(impact, "active_owners", synchronized)
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(publish, engine, record, approval) for approval, record in approvals]
        assert all(f.result(20)["created"] == 1 for f in futures)
    assert count(engine, UserTodo) == 4 and count(engine, Notification) == 8


def test_postgres_notification_upgrade_preserves_legacy_and_rls(
    postgres_database, monkeypatch, policy_item
):
    url, engine, probe = postgres_database
    config = migration_config(monkeypatch, url)
    command.upgrade(config, "20261129_0150")
    from test_todos import seed_todo_graph

    owner, policy_id, todo_id, _ = seed_todo_graph(engine, policy_item)
    legacy = Table("notifications", MetaData(), autoload_with=engine)
    nid = uuid4()
    read_at = datetime.now(UTC)
    with engine.begin() as conn:
        conn.execute(
            legacy.insert().values(
                id=nid,
                user_id=owner,
                todo_id=todo_id,
                event_key="a" * 64,
                kind="new_todo",
                title="기존 알림",
                body="보존",
                read_at=read_at,
            )
        )
    command.upgrade(config, "head")
    command.check(config)
    with Session(engine) as db:
        row = db.get(Notification, nid)
        assert row.todo_id == todo_id and row.read_at == read_at and row.policy_version_id is None
    with engine.begin() as conn:
        assert conn.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid='public.notifications'::regclass")
        )
        for role in CLIENT_ROLES:
            assert not conn.scalar(
                text("SELECT has_table_privilege(:r,'public.notifications','SELECT')"), {"r": role}
            )
        conn.exec_driver_sql(f'GRANT SELECT ON public.notifications TO "{probe}"')
        conn.exec_driver_sql(f'SET LOCAL ROLE "{probe}"')
        assert conn.scalar(text("SELECT count(*) FROM notifications")) == 0
    command.downgrade(config, "20261129_0150")
    assert "policy_version_id" not in {
        c["name"] for c in inspect(engine).get_columns("notifications")
    }
    command.upgrade(config, "head")
    command.check(config)
    with Session(engine) as db, db.begin():
        assert db.get(Notification, nid).read_at == read_at
        context = policy_service.get_policy_context(db, policy_id, TODAY)
        from app.modules.todos.schemas import TodoSyncResult

        notifications.generate_policy_event(
            db,
            owner,
            context,
            before_state="eligible",
            after_state="eligible",
            counts=TodoSyncResult(created=0, updated=0, archived=0, assessments=[]),
        )
    with pytest.raises(RuntimeError, match="POLICY_EVENTS_EXIST"):
        command.downgrade(config, "20261129_0150")
    with Session(engine) as db:
        assert db.get(Notification, nid).read_at == read_at
        assert notifications.policy_unread_count(db, owner) == 1


@pytest.mark.parametrize("kind", ["new_todo", "due_soon", "policy_changed"])
def test_postgres_notification_reference_constraints(postgres_impact, kind):
    engine = postgres_impact
    (owner,) = owners(engine, "seoul")
    with pytest.raises(IntegrityError), Session(engine) as db, db.begin():
        db.add(
            Notification(
                user_id=owner, event_key="b" * 64, kind=kind, title="잘못된 참조", body="거부"
            )
        )


def test_future_change_keeps_current_action_until_effective_date(
    workflow_engine, examples, settings, policy_item
):
    (owner,) = owners(workflow_engine, "seoul")
    publish_input(workflow_engine, prepared(workflow_engine, examples, settings, policy_item))
    with Session(workflow_engine) as db:
        todo = db.scalar(select(UserTodo))
        before = (todo.id, todo.action_id, todo.title, todo.updated_at)
    changed = prepared(workflow_engine, examples, settings, policy_item, 1)
    changed.policy.effective_from = date(2026, 12, 5)
    changed.policy.actions[0].title = "미래 시행 행동"
    assert publish_input(workflow_engine, changed)["impact"]["processed"] == 0
    with Session(workflow_engine) as db, db.begin():
        todo = db.get(UserTodo, before[0])
        assert (todo.id, todo.action_id, todo.title, todo.updated_at) == before
        assert notifications.policy_unread_count(db, owner) == 1
        assert impact.reconcile(db, reference_date=date(2026, 12, 5))["updated"] == 1
        assert db.get(UserTodo, before[0]).title == "미래 시행 행동"
        assert notifications.policy_unread_count(db, owner) == 1  # no historical event replay


@pytest.mark.parametrize("template", [3, 4])
def test_partial_failed_never_touch_users(
    workflow_engine, examples, settings, policy_item, template
):
    owners(workflow_engine, "seoul")
    result = analyze(
        workflow_engine,
        detect(workflow_engine, examples),
        examples,
        settings,
        [],
        template=template,
    )
    from app.modules.policies.review_service import load_analysis
    from app.modules.policies.service import PolicyImportError

    with pytest.raises(PolicyImportError), Session(workflow_engine) as db:
        load_analysis(db, UUID(result["analysis_id"]))
    for model in [PolicyVersion, UserTodo, Notification]:
        assert count(workflow_engine, model) == 0


def test_target_policy_scope_and_recovery_restores_existing_id(
    workflow_engine, examples, settings, policy_item
):
    (owner,) = owners(workflow_engine, "seoul")
    from test_todos import seed_policy

    other = dict(policy_item, policy_key="other-policy")
    with Session(workflow_engine) as db, db.begin():
        _, other_id = seed_policy(db, other)
        todos.synchronize(db, owner)
        existing = db.scalar(select(UserTodo))
        before = (existing.id, existing.action_id, existing.updated_at)
    first = publish_input(
        workflow_engine, prepared(workflow_engine, examples, settings, policy_item)
    )
    policy_id = None
    with Session(workflow_engine) as db, db.begin():
        row = db.get(UserTodo, before[0])
        assert (row.id, row.action_id, row.updated_at) == before
        policy_id = db.get(PolicyVersion, UUID(first["version_id"])).policy_id
        target = db.scalar(select(UserTodo).where(UserTodo.policy_id == policy_id))
        target_id = target.id
        profiles.update_profile(db, db.get(User, owner), ProfilePatch(region_code="busan"))
        assert impact.reconcile(db, policy_id=policy_id, user_id=owner)["archived"] == 1
        assert (
            db.get(UserTodo, before[0]).status == "pending"
        )  # explicit scope excludes other policy
        profiles.update_profile(db, db.get(User, owner), ProfilePatch(region_code="seoul"))
        assert impact.reconcile(db, policy_id=policy_id, user_id=owner)["updated"] == 1
        assert db.get(UserTodo, target_id).status == "pending"
    with pytest.raises(AppError), Session(workflow_engine) as db, db.begin():
        impact.reconcile(db, policy_id=uuid4())
    with pytest.raises(AppError), Session(workflow_engine) as db, db.begin():
        impact.reconcile(db, user_id=uuid4())


def test_profile_after_publication_then_manual_sync_preserves_completion(
    workflow_engine, examples, settings, policy_item
):
    (owner,) = owners(workflow_engine, "seoul")
    publish_input(workflow_engine, prepared(workflow_engine, examples, settings, policy_item))
    with Session(workflow_engine) as db, db.begin():
        row = db.scalar(select(UserTodo))
        todos.change_completion(db, owner, row.id, True)
        completed = (row.id, row.action_id, row.completed_at.replace(tzinfo=UTC))
        profiles.update_profile(db, db.get(User, owner), ProfilePatch(region_code="busan"))
        notifications.synchronize(db, owner)
        assert (row.id, row.action_id, row.completed_at.replace(tzinfo=UTC)) == completed
        assert row.status == "completed"
