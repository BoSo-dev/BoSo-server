"""Scheduler evidence: synthetic Gov24/AI, real disposable PostgreSQL only."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from io import BytesIO
from threading import Event
from urllib.error import HTTPError, URLError

import pytest
from pydantic import ValidationError
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session
from test_auth_migrations import CLIENT_ROLES, migration_config
from test_auth_migrations import postgres_admin as postgres_admin
from test_auth_migrations import postgres_database as postgres_database
from test_policy_data import policy_item as policy_item
from test_policy_review_publication import approval_for, approve, count, provider, publish
from test_policy_review_publication import examples as examples
from test_policy_review_publication import settings as settings
from test_todos import seed_policy, seed_user

from alembic import command
from app.models import (
    Notification,
    Policy,
    PolicyAnalysisRun,
    PolicyCandidate,
    PolicyReview,
    UserTodo,
)
from app.modules.policies import scheduler as cli
from app.modules.policies import scheduler_service as service
from app.modules.policies.collector import CollectionError, Gov24Client
from app.modules.policies.scheduler_models import PolicyAutomationRun
from app.modules.policies.scheduler_settings import SchedulerSettings


@pytest.fixture
def scheduler_engine(postgres_database, monkeypatch):
    url, engine, _ = postgres_database
    command.upgrade(migration_config(monkeypatch, url), "head")
    return engine


class Source:
    """Use the contract's raw records through the real collector, without network IO."""

    def __init__(self, examples, index=0):
        self.raw = deepcopy(examples[index]["input"]["items"][0]["after"])

    def page(self, endpoint, page, params):
        if endpoint == "serviceList":
            return [self.raw["listing"]], 1
        if endpoint == "serviceDetail":
            return [self.raw["detail"]], 1
        rows = self.raw["support_conditions"]
        return rows, len(rows)


def run(engine, examples, settings, calls, **kwargs):
    kwargs.setdefault("client", Source(examples))
    kwargs.setdefault("generate", provider(examples, calls))
    return service.run_once(engine, analysis_settings=settings, **kwargs)


def test_new_unchanged_changed_private_and_no_duplicate_analysis(
    scheduler_engine, examples, settings
):
    calls = []
    first = run(scheduler_engine, examples, settings, calls)
    assert first["status"] == "success"
    assert first["result"]["detection"]["counts"] == {"new": 1, "changed": 0, "unchanged": 0}
    assert first["result"]["analyses"][0]["status"] == "success"
    again = run(scheduler_engine, examples, settings, calls)
    assert again["result"]["detection"]["counts"]["unchanged"] == 1
    assert again["result"]["analyses"] == [] and len(calls) == 1
    changed = run(scheduler_engine, examples, settings, calls, client=Source(examples, 1))
    assert changed["result"]["detection"]["counts"]["changed"] == 1
    assert changed["result"]["analyses"][0]["status"] == "success" and len(calls) == 2
    assert count(scheduler_engine, PolicyCandidate) == 2
    assert count(scheduler_engine, PolicyAnalysisRun) == 2
    for model in (Policy, PolicyReview, UserTodo, Notification):
        assert count(scheduler_engine, model) == 0
    assert len(service.history(scheduler_engine)) == 3


def test_manual_and_scheduled_overlap_rejected(scheduler_engine, examples, settings):
    entered, release = Event(), Event()
    calls = []

    def generate(*args):
        entered.set()
        assert release.wait(10)
        return provider(examples, calls)(*args)

    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(
            run,
            scheduler_engine,
            examples,
            settings,
            calls,
            generate=generate,
            trigger="scheduled",
            slot="collection:2026-11-29",
        )
        try:
            assert entered.wait(10)
            assert run(scheduler_engine, examples, settings, calls) == {"status": "busy"}
        finally:
            release.set()
        assert future.result(15)["status"] == "success"
    assert len(calls) == 1 and count(scheduler_engine, PolicyAutomationRun) == 1
    assert run(scheduler_engine, examples, settings, calls)["status"] == "success"
    assert len(calls) == 1  # lock was released, no repeated analysis


def test_kst_schedule_midnight_six_am_restart_and_disabled(scheduler_engine, examples, settings):
    config = SchedulerSettings(_env_file=None, policy_scheduler_enabled=True)
    calls = []
    args = dict(
        settings=config,
        client=Source(examples),
        analysis_settings=settings,
        generate=provider(examples, calls),
    )
    # 14:59 UTC is 23:59 KST; 15:00 is the next date boundary.
    before = datetime(2026, 11, 28, 14, 59, tzinfo=UTC)
    assert [r["kind"] for r in service.tick(scheduler_engine, now=before, **args)] == [
        "reconcile",
        "collection",
    ]
    midnight = before + timedelta(minutes=1)
    assert [r["kind"] for r in service.tick(scheduler_engine, now=midnight, **args)] == [
        "reconcile"
    ]
    at_six = datetime(2026, 11, 28, 21, tzinfo=UTC)
    rows = service.tick(scheduler_engine, now=at_six, **args)
    assert [r["status"] for r in rows] == ["already_run", "success"]
    # A new process (no in-memory state), including clock rewind and config time changes.
    assert all(
        r["status"] == "already_run" for r in service.tick(scheduler_engine, now=at_six, **args)
    )
    config.policy_scheduler_time = datetime.strptime("07:00", "%H:%M").time()
    assert all(
        r["status"] == "already_run"
        for r in service.tick(scheduler_engine, now=at_six + timedelta(hours=1), **args)
    )
    config.policy_scheduler_enabled = False
    assert service.tick(scheduler_engine, now=at_six + timedelta(days=1), **args) == []
    assert len(calls) == 1


@pytest.mark.parametrize("failure", [429, 503, "timeout", "connection"])
def test_http_transient_retries_bounded_and_sanitized(monkeypatch, failure):
    calls, waits = [], []

    class Opener:
        def open(self, request, timeout):
            calls.append(1)
            if failure == "timeout":
                raise TimeoutError("secret")
            if failure == "connection":
                raise URLError("secret")
            raise HTTPError("secret", failure, "secret", {}, None)

    monkeypatch.setattr("app.modules.policies.collector.build_opener", lambda *_: Opener())
    client = Gov24Client("secret-key", max_attempts=3, wait=waits.append)
    with pytest.raises(CollectionError, match="^PUBLIC_DATA_REQUEST_FAILED$"):
        client.page("serviceList", 1, {})
    assert len(calls) == 3 and waits == [1, 2]
    assert client.requests == 3 and client.retries == 2


@pytest.mark.parametrize("failure", [401, 403, "invalid_json"])
def test_permanent_api_errors_not_retried(monkeypatch, failure):
    calls, waits = [], []

    class Opener:
        def open(self, request, timeout):
            calls.append(1)
            if failure == "invalid_json":
                return BytesIO(b"invalid")
            raise HTTPError("secret", failure, "secret", {}, None)

    monkeypatch.setattr("app.modules.policies.collector.build_opener", lambda *_: Opener())
    with pytest.raises(CollectionError, match="PUBLIC_DATA_REQUEST_FAILED"):
        Gov24Client("secret-key", max_attempts=3, wait=waits.append).page("serviceList", 1, {})
    assert len(calls) == 1 and waits == []


def test_retry_success_then_real_collection_detection(
    scheduler_engine, examples, settings, monkeypatch
):
    source, seen, waits = Source(examples), [], []

    class Opener:
        def open(self, request, timeout):
            seen.append(request.full_url)
            if len(seen) == 1:
                raise HTTPError("secret", 503, "secret", {}, None)
            endpoint = request.full_url.split("?")[0].rsplit("/", 1)[1]
            rows, total = source.page(endpoint, 1, {})
            return BytesIO(json.dumps({"data": rows, "totalCount": total}).encode())

    monkeypatch.setattr("app.modules.policies.collector.build_opener", lambda *_: Opener())
    result = run(
        scheduler_engine,
        examples,
        settings,
        [],
        client=Gov24Client("secret-key", max_attempts=3, wait=waits.append),
    )
    assert result["status"] == "success" and result["result"]["api"]["retries"] == 1
    assert waits == [1]


def test_api_failure_still_reconciles_and_logs_no_secrets(
    scheduler_engine, examples, settings, policy_item
):
    with Session(scheduler_engine) as db, db.begin():
        seed_policy(db, policy_item)
        seed_user(db)

    class Failure:
        def page(self, *args):
            raise RuntimeError("secret-key database-password")

    result = run(
        scheduler_engine,
        examples,
        settings,
        [],
        client=Failure(),
        now=datetime(2026, 12, 2, tzinfo=UTC),
    )
    assert result["status"] == "partial" and result["result"]["impact"]["created"] == 1
    assert result["result"]["errors"] == [
        {"stage": "collection", "code": "POLICY_AUTOMATION_FAILED"}
    ]
    assert count(scheduler_engine, PolicyCandidate) == 0
    assert "secret" not in json.dumps(service.history(scheduler_engine))


def test_crash_after_detection_recovered_and_old_run_marked(
    scheduler_engine, examples, settings, monkeypatch
):
    original = service.pending_candidates
    monkeypatch.setattr(
        service, "pending_candidates", lambda *_: (_ for _ in ()).throw(SystemExit())
    )
    with pytest.raises(SystemExit):
        run(scheduler_engine, examples, settings, [])
    assert (
        count(scheduler_engine, PolicyCandidate) == 1
        and count(scheduler_engine, PolicyAnalysisRun) == 0
    )
    monkeypatch.setattr(service, "pending_candidates", original)
    calls = []
    result = run(scheduler_engine, examples, settings, calls)
    assert result["result"]["detection"]["counts"]["unchanged"] == 1
    assert len(calls) == 1 and result["status"] == "success"
    assert {r["status"] for r in service.history(scheduler_engine)} == {"success", "interrupted"}


def test_failed_ai_not_automatically_reissued(scheduler_engine, examples, settings):
    calls = []

    def failure(*args):
        calls.append(1)
        raise RuntimeError("secret-key")

    first = run(scheduler_engine, examples, settings, calls, generate=failure)
    assert first["status"] == "partial" and first["result"]["analyses"][0]["status"] == "failed"
    run(scheduler_engine, examples, settings, calls, generate=failure)
    assert calls == [1] and count(scheduler_engine, PolicyAnalysisRun) == 1
    assert count(scheduler_engine, PolicyReview) == 0


@pytest.mark.parametrize("recover", [True, False])
def test_ai_transient_retry_contract_and_limit(scheduler_engine, examples, settings, recover):
    calls, waits = [], []
    good = provider(examples, calls)
    bad = provider(examples, calls, template=4)

    def generate(*args):
        return good(*args) if recover and len(calls) else bad(*args)

    def wait(seconds):
        waits.append(seconds)
        # Move only the persisted backoff clock; no paid call or real sleeping.
        with Session(scheduler_engine) as db, db.begin():
            for row in db.scalars(select(PolicyAnalysisRun)):
                row.finished_at = datetime.now(UTC) - timedelta(seconds=20)

    result = run(scheduler_engine, examples, settings, calls, generate=generate, wait=wait)
    assert len(calls) == (2 if recover else 3)
    assert waits == ([2] if recover else [2, 8])
    assert result["status"] == ("success" if recover else "partial")
    assert count(scheduler_engine, PolicyAnalysisRun) == len(calls)
    assert count(scheduler_engine, Policy) == 0


def test_reconcile_rollback_does_not_block_private_collection(
    scheduler_engine, examples, settings, policy_item, monkeypatch
):
    with Session(scheduler_engine) as db, db.begin():
        seed_policy(db, policy_item)
        seed_user(db)
    original = service.impact_service.reconcile

    def fail(db, **kwargs):
        original(db, **kwargs)
        raise RuntimeError("secret database details")

    monkeypatch.setattr(service.impact_service, "reconcile", fail)
    result = run(scheduler_engine, examples, settings, [], now=datetime(2026, 12, 2, tzinfo=UTC))
    assert result["status"] == "partial" and "impact" not in result["result"]
    assert result["result"]["detection"]["counts"]["new"] == 1
    assert result["result"]["analyses"][0]["status"] == "success"
    assert count(scheduler_engine, UserTodo) == count(scheduler_engine, Notification) == 0


def test_lock_session_loss_stops_work(scheduler_engine):
    with service.single_flight(scheduler_engine) as lock:
        lock.invalidate()
        with pytest.raises(ValueError, match="POLICY_AUTOMATION_LOCK_LOST"):
            service.guard(lock)
    with service.single_flight(scheduler_engine) as lock:
        assert lock is not None


def test_reconcile_future_effective_expired_completed_and_read_preserved(
    scheduler_engine, policy_item
):
    # Two users let expiration archive pending work while preserving completed history.
    item = deepcopy(policy_item)
    item.update(effective_from="2026-12-02", effective_until="2026-12-03")
    with Session(scheduler_engine) as db, db.begin():
        seed_policy(db, item)
        seed_user(db, "first@example.invalid")
        seed_user(db, "second@example.invalid")

    def reconcile(day):
        return service.run_once(
            scheduler_engine, kind="reconcile", now=datetime(2026, 12, day, tzinfo=UTC)
        )

    assert reconcile(1)["result"]["impact"]["created"] == 0
    assert reconcile(2)["result"]["impact"]["created"] == 2
    with Session(scheduler_engine) as db, db.begin():
        todo = db.scalar(select(UserTodo).order_by(UserTodo.id))
        todo.status, todo.completed_at = "completed", datetime(2026, 12, 2, tzinfo=UTC)
        preserved = (todo.id, todo.action_id, todo.title, todo.completed_at)
        for row in db.scalars(select(Notification)):
            row.read_at = datetime(2026, 12, 2, tzinfo=UTC)
    size = count(scheduler_engine, Notification)
    assert reconcile(3)["result"]["impact"]["archived"] == 0  # inclusive until
    assert reconcile(4)["result"]["impact"]["archived"] == 1
    assert reconcile(4)["result"]["impact"]["archived"] == 0
    with Session(scheduler_engine) as db:
        todo = db.get(UserTodo, preserved[0])
        assert (todo.id, todo.action_id, todo.title, todo.completed_at) == preserved
        assert (
            db.scalar(select(UserTodo).where(UserTodo.status == "archived")).archived_reason
            == "policy_inactive"
        )
        assert all(row.read_at for row in db.scalars(select(Notification)))
    assert count(scheduler_engine, UserTodo) == 2 and count(scheduler_engine, Notification) == size


def test_analysis_requires_manual_review_to_publish(
    scheduler_engine, examples, settings, policy_item
):
    result = run(scheduler_engine, examples, settings, [])
    with Session(scheduler_engine) as db:
        analysis = db.scalar(select(PolicyAnalysisRun))
        from app.modules.policies.analysis_service import run_summary

        approval = approval_for(run_summary(analysis), policy_item)
    assert count(scheduler_engine, Policy) == 0 and result["status"] == "success"
    recorded = approve(scheduler_engine, approval)
    assert count(scheduler_engine, Policy) == 0
    assert publish(scheduler_engine, recorded, approval)["created"] == 1


def test_migration_rls_privileges_and_roundtrip(scheduler_engine, postgres_database, monkeypatch):
    url, _, _ = postgres_database
    with scheduler_engine.connect() as db:
        assert db.scalar(
            text("SELECT relrowsecurity FROM pg_class WHERE oid='policy_automation_runs'::regclass")
        )
        for role in CLIENT_ROLES:
            assert not db.scalar(
                text("SELECT has_table_privilege(:role, 'policy_automation_runs', 'SELECT')"),
                {"role": role},
            )
    config = migration_config(monkeypatch, url)
    command.downgrade(config, "20261129_0160")
    assert "policy_automation_runs" not in inspect(scheduler_engine).get_table_names()
    command.upgrade(config, "head")
    command.check(config)


@pytest.mark.parametrize(
    "values",
    [
        dict(policy_scheduler_time="06:00:01"),
        dict(policy_scheduler_time="06:00+09:00"),
        dict(policy_collection_keywords=[]),
        dict(policy_collection_max_attempts=4),
    ],
)
def test_invalid_configuration_rejected(values):
    with pytest.raises(ValidationError):
        SchedulerSettings(_env_file=None, **values)


def test_disabled_cli_does_not_open_database(monkeypatch, capsys):
    monkeypatch.setenv("POLICY_SCHEDULER_ENABLED", "false")
    monkeypatch.setattr(cli, "make_engine", lambda *_a, **_kw: pytest.fail("DB opened"))
    assert cli.main(["worker"]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "disabled"}


def test_cli_manual_history_and_failure_exit_code(scheduler_engine, monkeypatch, capsys):
    monkeypatch.setattr(cli, "make_engine", lambda *_a, **_kw: scheduler_engine)
    monkeypatch.setenv("PUBLIC_DATA_API_KEY", "")
    assert cli.main(["run"]) == 1
    result = json.loads(capsys.readouterr().out)
    assert (
        result["status"] == "partial"
        and result["result"]["errors"][0]["code"] == "PUBLIC_DATA_KEY_MISSING"
    )
    assert cli.main(["history", "--run-id", result["run_id"]]) == 0
    assert json.loads(capsys.readouterr().out)[0]["run_id"] == result["run_id"]
