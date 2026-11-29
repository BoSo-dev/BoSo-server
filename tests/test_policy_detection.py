import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import timedelta
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session
from test_auth_migrations import CLIENT_ROLES, migration_config
from test_auth_migrations import postgres_admin as postgres_admin
from test_auth_migrations import postgres_database as postgres_database
from test_policy_candidates import source_pair as source_pair
from test_policy_data import policy_item as policy_item

from alembic import command
from app.core.db import Base, get_db, make_engine
from app.main import create_app
from app.models import Policy, PolicyCandidate, PolicyCollectionState, PolicyVersion
from app.modules.policies.candidate_service import import_candidates, prepare_candidates
from app.modules.policies.collector import SOURCE_URL
from app.modules.policies.detection_service import detect_changes, prepare_collection
from app.modules.policies.schemas import PolicyImportFile
from app.modules.policies.service import PolicyImportError, import_policies, today_kst
from scripts import detect_policy_changes as cli


@pytest.fixture(params=["sqlite", "postgres"])
def detection_engine(request, tmp_path, monkeypatch):
    if request.param == "postgres":
        url, engine, _ = request.getfixturevalue("postgres_database")
        command.upgrade(migration_config(monkeypatch, url), "head")
        yield engine
    else:
        engine = make_engine(f"sqlite:///{tmp_path / 'detection.db'}")
        Base.metadata.create_all(engine)
        yield engine
        engine.dispose()


def detect(engine, collection, **kwargs):
    with Session(engine) as db, db.begin():
        return detect_changes(db, collection, **kwargs)


def count(engine, model):
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model))


def publish(engine, policy_item, external_id="test123"):
    item = deepcopy(policy_item)
    item["sources"][0].update(url=SOURCE_URL, external_id=external_id)
    with Session(engine) as db, db.begin():
        import_policies(db, PolicyImportFile(schema_version=1, policies=[item]))
        row = db.scalar(select(Policy).where(Policy.policy_key == item["policy_key"]))
        return row.id, row.policy_key


def test_new_repeat_metadata_and_no_publication(detection_engine, source_pair):
    collection, _ = source_pair
    a = detect(detection_engine, collection)
    assert a["counts"] == {"new": 1, "changed": 0, "unchanged": 0}
    before = a["items"][0]
    changed = deepcopy(collection)
    changed["reviewed_on"] = "2026-01-01"
    changed["candidates"][0]["draft"] = {"summary": "AI output must not change detection"}
    for section in ("listing", "detail"):
        changed["candidates"][0][section].update(수정일시="2026-11-29", 조회수=999)
    b = detect(detection_engine, changed)
    assert b["counts"]["unchanged"] == 1
    assert b["items"][0]["metadata_only"] is True
    assert b["items"][0]["before_raw_hash"] != b["items"][0]["after_raw_hash"]
    assert b["items"][0]["candidate_id"] == before["candidate_id"]
    assert b["items"][0]["revision"] == 1
    assert count(detection_engine, PolicyCandidate) == 1
    assert count(detection_engine, PolicyCollectionState) == 1
    assert count(detection_engine, Policy) == 0
    assert count(detection_engine, PolicyVersion) == 0


def test_later_collection_date_is_metadata(detection_engine, source_pair):
    collection, _ = deepcopy(source_pair)
    collection["collected_on"] = (today_kst() - timedelta(days=1)).isoformat()
    detect(detection_engine, collection)
    collection["collected_on"] = today_kst().isoformat()
    repeated = detect(detection_engine, collection)
    assert repeated["counts"]["unchanged"] == 1
    assert repeated["items"][0]["metadata_only"] is True
    assert count(detection_engine, PolicyCandidate) == 1


def test_change_and_restore_have_distinct_review_candidates(detection_engine, source_pair):
    a, _ = source_pair
    first = detect(detection_engine, a)["items"][0]
    b = deepcopy(a)
    b["candidates"][0]["detail"]["지원내용"] = "월 30,000원 지원"
    second = detect(detection_engine, b)["items"][0]
    assert second["status"] == "changed" and second["changed_fields"] == ["detail"]
    assert second["before"] == first["after"]
    assert detect(detection_engine, b)["counts"]["unchanged"] == 1
    restored = detect(detection_engine, a)["items"][0]
    assert restored["status"] == "changed"
    assert restored["after_hash"] == first["after_hash"]
    assert restored["before"] == second["after"]
    assert len({x["candidate_id"] for x in [first, second, restored]}) == 3
    assert restored["revision"] == 3
    assert count(detection_engine, PolicyCandidate) == 3
    assert detect(detection_engine, a)["counts"]["unchanged"] == 1


def test_legacy_held_snapshot_is_preserved_and_reused(detection_engine, source_pair):
    with Session(detection_engine) as db, db.begin():
        import_candidates(db, prepare_candidates(*source_pair))
        old = db.scalar(select(PolicyCandidate))
        original = (old.id, old.content_hash, old.payload, old.review_reason, old.review_status)
    assert detect(detection_engine, source_pair[0])["counts"]["unchanged"] == 1
    changed = deepcopy(source_pair[0])
    changed["candidates"][0]["detail"]["신청기한"] = "2026-12-31"
    assert detect(detection_engine, changed)["counts"]["changed"] == 1
    with Session(detection_engine) as db:
        old = db.get(PolicyCandidate, original[0])
        assert (
            old.id,
            old.content_hash,
            old.payload,
            old.review_reason,
            old.review_status,
        ) == original
    assert count(detection_engine, PolicyCandidate) == 2


def test_published_identity_baseline_and_existing_version_untouched(
    detection_engine, source_pair, policy_item
):
    identity = publish(detection_engine, policy_item)
    collection = source_pair[0]
    with pytest.raises(PolicyImportError, match="BASELINE_REQUIRED"):
        detect(detection_engine, collection)
    assert count(detection_engine, PolicyCollectionState) == 0
    baseline = detect(detection_engine, collection, baseline=True)
    assert baseline["items"][0]["comparison_kind"] == "baseline"
    assert count(detection_engine, PolicyCandidate) == 0
    assert detect(detection_engine, collection)["counts"]["unchanged"] == 1
    changed = deepcopy(collection)
    changed["candidates"][0]["detail"]["지원대상"] = "서울 거주 청년"
    packet = detect(detection_engine, changed)["items"][0]
    assert (packet["policy_id"], packet["policy_key"]) == (str(identity[0]), identity[1])
    with Session(detection_engine) as db:
        row = db.scalar(select(Policy))
        assert (row.id, row.policy_key) == identity
        assert db.scalar(select(PolicyVersion)).version == 1
    assert count(detection_engine, PolicyVersion) == 1
    with pytest.raises(PolicyImportError, match="BASELINE_CONFLICT"):
        detect(detection_engine, collection, baseline=True)


def test_source_external_id_collision_aborts_batch(detection_engine, source_pair, policy_item):
    publish(detection_engine, policy_item)
    other = deepcopy(policy_item)
    other["policy_key"] += "-different"
    publish(detection_engine, other)
    with pytest.raises(PolicyImportError, match="IDENTITY_CONFLICT"):
        detect(detection_engine, source_pair[0], baseline=True)
    assert count(detection_engine, PolicyCollectionState) == 0


def test_duplicate_ids_reject_before_any_write(detection_engine, source_pair):
    c = deepcopy(source_pair[0])
    c["candidates"] *= 2
    with pytest.raises(PolicyImportError, match="DUPLICATE_ID"):
        detect(detection_engine, c)
    assert count(detection_engine, PolicyCandidate) == 0
    assert count(detection_engine, PolicyCollectionState) == 0


def test_stale_input_cannot_rewind(detection_engine, source_pair):
    c = deepcopy(source_pair[0])
    detect(detection_engine, c)
    c["collected_on"] = (today_kst() - timedelta(days=1)).isoformat()
    with pytest.raises(PolicyImportError, match="STALE_INPUT"):
        detect(detection_engine, c)
    assert count(detection_engine, PolicyCandidate) == 1


def test_normalization_and_support_conditions(detection_engine, source_pair):
    c = deepcopy(source_pair[0])
    row = c["candidates"][0]
    row["support_conditions"] = [
        {"서비스ID": "test123", "조건": "성인"},
        {"서비스ID": "test123", "조건": "서울"},
    ]
    detect(detection_engine, c)
    row["support_conditions"].reverse()
    row["detail"]["서비스명"] = "  검수 대기\n교통 정책  "
    assert detect(detection_engine, c)["counts"]["unchanged"] == 1
    row["support_conditions"][0]["조건"] = "경기"
    packet = detect(detection_engine, c)["items"][0]
    assert packet["status"] == "changed" and packet["changed_fields"] == ["support_conditions"]
    row["detail"]["새로운지원조건"] = "제외 대상 있음"
    assert detect(detection_engine, c)["counts"]["changed"] == 1


def test_transaction_rollback_and_api_non_exposure(detection_engine, source_pair):
    with pytest.raises(RuntimeError), Session(detection_engine) as db, db.begin():
        detect_changes(db, source_pair[0])
        raise RuntimeError("abort")
    assert count(detection_engine, PolicyCollectionState) == 0
    detect(detection_engine, source_pair[0])
    app = create_app()

    def override_db():
        with Session(detection_engine) as db:
            yield db

    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        assert client.get("/api/v1/policies").json()["total"] == 0


@pytest.mark.parametrize("mutation", ["source", "id", "conditions", "title", "future", "shape"])
def test_invalid_collection(mutation, source_pair):
    c = deepcopy(source_pair[0])
    if mutation == "source":
        c["source_url"] = "https://example.invalid"
    elif mutation == "id":
        c["candidates"][0]["listing"]["서비스ID"] = "another"
    elif mutation == "conditions":
        c["candidates"][0]["support_conditions"] = [{"서비스ID": "another"}]
    elif mutation == "title":
        c["candidates"][0]["detail"]["서비스명"] = " "
    elif mutation == "future":
        c["collected_on"] = "2099-01-01"
    else:
        c["candidates"] = {}
    with pytest.raises(PolicyImportError):
        prepare_collection(c)


def test_cli_dry_run_no_database_and_output_failure(source_pair, tmp_path, monkeypatch, capsys):
    input_file, output = tmp_path / "input.json", tmp_path / "packet.json"
    input_file.write_text(json.dumps(source_pair[0]), encoding="utf-8")

    def fail(*args, **kwargs):
        raise RuntimeError("private-connection-secret")

    monkeypatch.setattr(cli, "make_engine", fail)
    assert cli.main([str(input_file)]) == 0
    assert json.loads(capsys.readouterr().out)["comparison_performed"] is False
    assert cli.main([str(input_file), "--apply", "--output", str(output)]) == 1
    assert not output.exists()
    assert "private-connection-secret" not in capsys.readouterr().out
    output.write_text("existing review")
    assert cli.main([str(input_file), "--apply", "--output", str(output)]) == 1
    assert output.read_text() == "existing review"
    assert "OUTPUT_EXISTS" in capsys.readouterr().out


def test_cli_apply_exports_comparison(detection_engine, source_pair, tmp_path, monkeypatch, capsys):
    path, output = tmp_path / "input.json", tmp_path / "packet.json"
    path.write_text(json.dumps(source_pair[0]), encoding="utf-8")
    monkeypatch.setattr(cli, "make_engine", lambda *a, **kw: detection_engine)
    assert cli.main([str(path), "--apply", "--output", str(output)]) == 0
    packet = json.loads(output.read_text(encoding="utf-8"))
    assert packet["items"][0]["before"] is None
    assert packet["review_required"] and packet["items"][0]["candidate_id"]
    assert json.loads(capsys.readouterr().out)["new"] == 1


def test_postgres_concurrent_repeat(postgres_database, monkeypatch, source_pair):
    url, engine, _ = postgres_database
    command.upgrade(migration_config(monkeypatch, url), "head")
    barrier = Barrier(2)

    def worker():
        barrier.wait(timeout=10)
        return detect(engine, source_pair[0])["counts"]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: worker(), range(2)))
    assert sum(r["new"] for r in results) == 1
    assert sum(r["unchanged"] for r in results) == 1
    assert count(engine, PolicyCandidate) == 1


def test_postgres_migration_rls_preserves_legacy(postgres_database, monkeypatch, source_pair):
    url, engine, probe = postgres_database
    config = migration_config(monkeypatch, url)
    command.upgrade(config, "20261129_0130")
    with Session(engine) as db, db.begin():
        import_candidates(db, prepare_candidates(*source_pair))
    before = set(inspect(engine).get_table_names())
    command.upgrade(config, "head")
    command.check(config)
    assert count(engine, PolicyCandidate) == 1
    assert detect(engine, source_pair[0])["counts"]["unchanged"] == 1
    with engine.begin() as c:
        assert c.scalar(
            text(
                "SELECT relrowsecurity FROM pg_class WHERE oid='public.policy_collection_states'::regclass"
            )
        )
        for role in CLIENT_ROLES:
            assert not c.scalar(
                text(
                    "SELECT has_table_privilege(:role,'public.policy_collection_states','SELECT')"
                ),
                {"role": role},
            )
        c.exec_driver_sql(f'GRANT SELECT ON public.policy_collection_states TO "{probe}"')
        c.exec_driver_sql(f'SET LOCAL ROLE "{probe}"')
        assert c.scalar(text("SELECT count(*) FROM public.policy_collection_states")) == 0
    command.downgrade(config, "20261129_0130")
    assert set(inspect(engine).get_table_names()) == before
    assert count(engine, PolicyCandidate) == 1
    command.upgrade(config, "head")
    command.check(config)
