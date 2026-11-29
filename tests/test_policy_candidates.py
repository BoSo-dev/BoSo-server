import json
from copy import deepcopy

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session
from test_auth_migrations import CLIENT_ROLES, migration_config
from test_auth_migrations import postgres_admin as postgres_admin
from test_auth_migrations import postgres_database as postgres_database

from alembic import command
from app.core.db import Base, get_db, make_engine
from app.main import create_app
from app.models import PolicyCandidate
from app.modules.policies.candidate_service import digest, import_candidates, prepare_candidates
from app.modules.policies.collector import SOURCE_URL
from app.modules.policies.service import PolicyImportError, today_kst
from scripts import import_policy_candidates as cli


@pytest.fixture
def source_pair():
    detail = {"서비스ID": "test123", "서비스명": "검수 대기 교통 정책"}
    collection = {
        "collection_schema_version": 1,
        "review_required": True,
        "source_url": SOURCE_URL,
        "collected_on": today_kst().isoformat(),
        "candidates": [
            {
                "external_id": "test123",
                "detail": detail,
                "listing": {"서비스ID": "test123"},
                "support_conditions": [],
            }
        ],
    }
    report = {
        "reviewed_on": today_kst().isoformat(),
        "decisions": [
            {
                "external_id": "test123",
                "decision": "held",
                "reason": "시행일 확인 필요",
                "detail_sha256": digest(detail),
            }
        ],
    }
    return collection, report


@pytest.fixture
def candidate_engine(tmp_path):
    engine = make_engine(f"sqlite:///{tmp_path / 'candidates.db'}")
    Base.metadata.create_all(engine)
    yield engine
    engine.dispose()


def test_snapshots_idempotent_and_history_preserved(source_pair, candidate_engine):
    candidates = prepare_candidates(*source_pair)
    with Session(candidate_engine) as db, db.begin():
        assert import_candidates(db, candidates) == {"created": 1, "unchanged": 0}
        assert import_candidates(db, candidates) == {"created": 0, "unchanged": 1}
        changed = candidates[0].model_copy(update={"review_reason": "공식 기간 재확인 필요"})
        assert import_candidates(db, [changed])["created"] == 1
    with Session(candidate_engine) as db:
        assert db.scalar(select(func.count()).select_from(PolicyCandidate)) == 2


def test_failed_transaction_does_not_partially_commit(source_pair, candidate_engine):
    with pytest.raises(RuntimeError), Session(candidate_engine) as db, db.begin():
        import_candidates(db, prepare_candidates(*source_pair))
        raise RuntimeError("abort")
    with Session(candidate_engine) as db:
        assert db.scalar(select(func.count()).select_from(PolicyCandidate)) == 0


@pytest.mark.parametrize("mutation", ["detail", "listing", "duplicate", "source", "future"])
def test_invalid_sources_rejected(source_pair, mutation):
    collection, report = deepcopy(source_pair)
    if mutation == "detail":
        collection["candidates"][0]["detail"]["서비스명"] = "changed after review"
    elif mutation == "listing":
        collection["candidates"][0]["listing"]["서비스ID"] = "another"
    elif mutation == "duplicate":
        report["decisions"] *= 2
    elif mutation == "source":
        collection["source_url"] = "https://example.invalid"
    else:
        report["reviewed_on"] = "2099-01-01"
    with pytest.raises(ValueError):
        prepare_candidates(collection, report)


def test_approved_records_are_not_staged(source_pair):
    source_pair[1]["decisions"][0]["decision"] = "approved"
    with pytest.raises(PolicyImportError, match="COUNT_INVALID"):
        prepare_candidates(*source_pair)


def test_pending_records_not_public(source_pair, candidate_engine):
    with Session(candidate_engine) as db, db.begin():
        import_candidates(db, prepare_candidates(*source_pair))
    app = create_app()

    def override_db():
        with Session(candidate_engine) as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        response = client.get("/api/v1/policies")
        assert response.status_code == 200
        assert response.json()["total"] == 0


def test_cli_dry_run_and_private_failure(source_pair, tmp_path, monkeypatch, capsys):
    collection, decisions = tmp_path / "collection.json", tmp_path / "decisions.json"
    for path, payload in zip((collection, decisions), source_pair, strict=True):
        path.write_text(json.dumps(payload), encoding="utf-8")

    def fail(*args, **kwargs):
        raise RuntimeError("private-db-password")

    monkeypatch.setattr(cli, "make_engine", fail)
    args = [str(collection), "--decisions", str(decisions)]
    assert cli.main(args) == 0
    assert json.loads(capsys.readouterr().out)["database"] == "not_connected"
    assert cli.main([*args, "--apply"]) == 1
    assert "private-db-password" not in capsys.readouterr().out


def test_postgres_candidate_migration_rls_and_history(postgres_database, monkeypatch, source_pair):
    url, engine, probe = postgres_database
    config = migration_config(monkeypatch, url)
    command.upgrade(config, "20261127_0120")
    previous = set(inspect(engine).get_table_names())
    command.upgrade(config, "head")
    command.check(config)
    candidates = prepare_candidates(*source_pair)
    with Session(engine) as db, db.begin():
        assert import_candidates(db, candidates)["created"] == 1
        assert import_candidates(db, candidates)["unchanged"] == 1
    with engine.begin() as connection:
        assert connection.scalar(
            text(
                "SELECT relrowsecurity FROM pg_class WHERE oid='public.policy_candidates'::regclass"
            )
        )
        for role in CLIENT_ROLES:
            assert not connection.scalar(
                text("SELECT has_table_privilege(:role, 'public.policy_candidates', 'SELECT')"),
                {"role": role},
            )
        connection.exec_driver_sql(f'GRANT SELECT ON public.policy_candidates TO "{probe}"')
        connection.exec_driver_sql(f'SET LOCAL ROLE "{probe}"')
        assert connection.scalar(text("SELECT count(*) FROM public.policy_candidates")) == 0
    command.downgrade(config, "20261127_0120")
    assert set(inspect(engine).get_table_names()) == previous
    command.upgrade(config, "head")
    command.check(config)
