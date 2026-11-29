"""Synthetic raw sources/provider doubles, isolated SQLite/PostgreSQL; never production."""

import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib.resources import files
from pathlib import Path
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, inspect, select, text
from sqlalchemy.orm import Session
from test_auth_migrations import CLIENT_ROLES, migration_config
from test_auth_migrations import postgres_admin as postgres_admin
from test_auth_migrations import postgres_database as postgres_database
from test_policy_data import policy_item as policy_item

from alembic import command
from app.core.db import Base, make_engine
from app.models import (
    Policy,
    PolicyAnalysisRun,
    PolicyCandidate,
    PolicyReview,
    PolicyVersion,
    User,
    UserTodo,
)
from app.modules.policies.analysis_service import (
    PolicyAnalysisSettings,
    analyze_candidate,
    analyze_detection,
    candidate_packet,
    installed_ai_commit,
)
from app.modules.policies.analysis_validation import HASHES, validate_output, validate_packet
from app.modules.policies.candidate_service import digest
from app.modules.policies.collector import SOURCE_URL
from app.modules.policies.detection_service import business_payload, detect_changes
from app.modules.policies.review_service import ReviewApprovalInput, approve_review, publish_review
from app.modules.policies.schemas import PolicyImportFile
from app.modules.policies.service import PolicyImportError, import_policies, today_kst
from scripts import analyze_policy_candidates as analysis_cli
from scripts import import_policies as import_cli
from scripts import review_policy_candidate as review_cli


@pytest.fixture
def examples():
    return json.loads(
        Path("docs/contracts/policy-ai-analysis-v1.examples.json").read_text(encoding="utf-8")
    )["examples"]


@pytest.fixture(params=["sqlite", "postgres"])
def workflow_engine(request, tmp_path, monkeypatch):
    if request.param == "postgres":
        url, engine, _ = request.getfixturevalue("postgres_database")
        command.upgrade(migration_config(monkeypatch, url), "head")
        yield engine
    else:
        engine = make_engine(f"sqlite:///{tmp_path / 'review.db'}")
        Base.metadata.create_all(engine)
        yield engine
        engine.dispose()


@pytest.fixture
def settings():
    return PolicyAnalysisSettings(
        _env_file=None, gemini_api_key="synthetic-test-only", gemini_model="gemini-3.5-flash-lite"
    )


def detect(engine, examples, index=0):
    case = examples[index]["input"]["items"][0]
    collection = {
        "collection_schema_version": 1,
        "source_url": SOURCE_URL,
        "review_required": True,
        "collected_on": today_kst().isoformat(),
        "candidates": [{"external_id": case["external_id"], **case["after"]}],
    }
    with Session(engine) as db, db.begin():
        return detect_changes(db, collection)


def provider(examples, calls, *, mutation=None, template=None):
    def generate(settings, packet, candidate_id, prompt_version):
        calls.append(str(candidate_id))
        item = packet["items"][0]
        output = deepcopy(
            examples[template if template is not None else 1 if item["before"] else 0]["output"]
        )
        output.update(
            candidate_id=str(candidate_id),
            model=settings.gemini_model,
            prompt_version=prompt_version,
        )
        output["input_hashes"] = {key: item[key] for key in HASHES}
        if mutation:
            mutation(output)
        return output

    return generate


def analyze(engine, detected, examples, settings, calls, **kwargs):
    return analyze_candidate(
        engine,
        detected["items"][0]["candidate_id"],
        settings=settings,
        generate=provider(examples, calls, **kwargs),
    )


def approval_for(result, policy_item, *, version=1):
    data = result["result"]["extraction"]["data"]
    policy = deepcopy(policy_item)
    policy.update(
        policy_key="publication-only-test",
        title="가상 검수 흐름 테스트",
        is_example=False,
        version=version,
        summary=result["result"]["summary"]["data"]["summary"],
        content="검수된 합성 지원 내용",
        reviewed_on=today_kst().isoformat(),
        reviewed_by="synthetic-reviewer",
        eligibility=data["eligibility"],
        effective_from="2026-12-01",
        effective_until="2026-12-31",
        change_summary="공식 자료를 대조한 합성 검수 기록",
    )
    policy["sources"][0].update(
        kind="public_api",
        url=SOURCE_URL,
        external_id="EXAMPLE_001",
        checked_on=today_kst().isoformat(),
    )
    policy["actions"] = [
        {key: a[key] for key in ("action_key", "title", "description", "due_date", "url")}
        for a in data["actions"]
        if a["kind"] == "application"
    ]
    return ReviewApprovalInput.model_validate(
        {
            "schema_version": 1,
            "analysis_id": result["analysis_id"],
            "policy": policy,
            "action_sources": {a["action_key"]: a["action_key"] for a in policy["actions"]},
            "checks": {
                key: True
                for key in ("official_sources", "conditions", "benefits", "periods", "actions")
            },
            "reviewer_notes": "합성 자료: 실제 정책·지급 근거가 아님",
        }
    )


def approve(engine, approval):
    with Session(engine) as db, db.begin():
        return approve_review(db, approval)


def publish(engine, approved, approval):
    with Session(engine) as db, db.begin():
        return publish_review(
            db,
            UUID(approved["approval_id"]),
            PolicyImportFile(schema_version=1, policies=[approval.policy]),
        )


def count(engine, model):
    with Session(engine) as db:
        return db.scalar(select(func.count()).select_from(model))


def test_detect_analyze_cache_unchanged_and_original_packet(workflow_engine, examples, settings):
    detected = detect(workflow_engine, examples)
    calls = []
    first = analyze(workflow_engine, detected, examples, settings, calls)
    assert first["status"] == "success" and first["attempt"] == 1
    second = analyze(workflow_engine, detected, examples, settings, calls)
    assert second["cached"] and second["analysis_id"] == first["analysis_id"] and len(calls) == 1
    unchanged = detect(workflow_engine, examples)
    assert (
        analyze_detection(
            workflow_engine, unchanged, settings=settings, generate=provider(examples, calls)
        )
        == []
    )
    assert len(calls) == 1
    with Session(workflow_engine) as db:
        candidate = db.get(PolicyCandidate, UUID(detected["items"][0]["candidate_id"]))
        run = db.get(PolicyAnalysisRun, UUID(first["analysis_id"]))
        assert run.packet == candidate_packet(candidate)
        assert "synthetic-test-only" not in json.dumps(run.configuration)
    assert count(workflow_engine, PolicyVersion) == 0


def test_approval_and_new_publication_are_separate(
    workflow_engine, examples, settings, policy_item
):
    detected = detect(workflow_engine, examples)
    result = analyze(workflow_engine, detected, examples, settings, [])
    approval = approval_for(result, policy_item)
    with (
        pytest.raises(PolicyImportError, match="APPROVAL_REQUIRED"),
        Session(workflow_engine) as db,
        db.begin(),
    ):
        publish_review(db, uuid4(), PolicyImportFile(schema_version=1, policies=[approval.policy]))
    approved = approve(workflow_engine, approval)
    assert count(workflow_engine, PolicyVersion) == 0
    assert approve(workflow_engine, approval)["approval_id"] == approved["approval_id"]
    published = publish(workflow_engine, approved, approval)
    assert published["created"] == 1
    assert publish(workflow_engine, approved, approval)["unchanged"] == 1
    with Session(workflow_engine) as db:
        assert db.scalar(select(Policy)).policy_key == "publication-only-test"
        assert len(db.scalar(select(PolicyVersion)).actions) == 1
        assert db.scalar(select(PolicyReview)).status == "published"
        assert db.scalar(select(PolicyCandidate)).review_status == "pending"


def test_changed_version_preserves_id_old_version_completed_todo(
    workflow_engine, examples, settings, policy_item
):
    initial = analyze(workflow_engine, detect(workflow_engine, examples), examples, settings, [])
    a1 = approval_for(initial, policy_item)
    publish(workflow_engine, approve(workflow_engine, a1), a1)
    with Session(workflow_engine) as db, db.begin():
        policy = db.scalar(select(Policy))
        old = db.scalar(select(PolicyVersion))
        old_id, old_hash, policy_id, action_id = (
            old.id,
            old.content_hash,
            policy.id,
            old.actions[0].id,
        )
        owner = User(email="completion-test@example.com", password_hash="synthetic-only")
        db.add(owner)
        db.flush()
        todo = UserTodo(
            user_id=owner.id,
            policy_id=policy.id,
            action_id=action_id,
            action_key=old.actions[0].action_key,
            title="기존 완료",
            description="원래 완료 이력",
            due_date=None,
            status="completed",
            completed_at=datetime.now(UTC),
        )
        db.add(todo)
        db.flush()
        todo_id = todo.id
    detected = detect(workflow_engine, examples, 1)
    changed = analyze(workflow_engine, detected, examples, settings, [])
    assert changed["status"] == "success"
    a2 = approval_for(changed, policy_item, version=2)
    a2.policy.content = "검수된 합성 지원 내용 변경"
    result = publish(workflow_engine, approve(workflow_engine, a2), a2)
    assert result["created"] == 1 and count(workflow_engine, PolicyVersion) == 2
    with Session(workflow_engine) as db:
        assert db.scalar(select(Policy)).id == policy_id
        assert db.get(PolicyVersion, old_id).content_hash == old_hash
        todo = db.get(UserTodo, todo_id)
        assert todo.status == "completed" and todo.action_id == action_id
        assert count(workflow_engine, UserTodo) == 1


def test_same_substantive_content_does_not_create_version(
    workflow_engine, examples, settings, policy_item
):
    first = analyze(workflow_engine, detect(workflow_engine, examples), examples, settings, [])
    old = approval_for(first, policy_item)
    publish(workflow_engine, approve(workflow_engine, old), old)
    newer = analyze(workflow_engine, detect(workflow_engine, examples, 1), examples, settings, [])
    reviewed = approval_for(newer, policy_item, version=2)
    reviewed.policy = old.policy.model_copy(
        deep=True,
        update={
            "version": 2,
            "summary": "표현만 바꾼 검수 요약",
            "reviewed_by": "other-reviewer",
            "change_summary": "재확인",
        },
    )
    result = publish(workflow_engine, approve(workflow_engine, reviewed), reviewed)
    assert result["unchanged"] == 1 and count(workflow_engine, PolicyVersion) == 1


@pytest.mark.parametrize("template,expected", [(3, "partial"), (4, "failed")])
def test_partial_failed_are_saved_but_cannot_approve(
    workflow_engine, examples, settings, policy_item, template, expected
):
    detected = detect(workflow_engine, examples)
    calls = []
    result = analyze(workflow_engine, detected, examples, settings, calls, template=template)
    assert result["status"] == expected and result["retryable"]
    with (
        pytest.raises(PolicyImportError, match="ANALYSIS_NOT_SUCCESSFUL"),
        Session(workflow_engine) as db,
        db.begin(),
    ):
        from app.modules.policies.review_service import load_analysis

        load_analysis(db, UUID(result["analysis_id"]))
    assert analyze(workflow_engine, detected, examples, settings, calls)["cached"]
    assert len(calls) == 1 and count(workflow_engine, PolicyReview) == 0


@pytest.mark.parametrize(
    "mutation,code",
    [
        (lambda o: o.update(extra="bad"), "RESPONSE_INVALID"),
        (lambda o: o.update(candidate_id=str(uuid4())), "BINDING_INVALID"),
        (lambda o: o["summary"]["evidence"][0].update(quote="없는 직접 인용"), "EVIDENCE_INVALID"),
        (
            lambda o: o["extraction"]["data"]["actions"][0].update(due_date="2026-12-11"),
            "EVIDENCE_INVALID",
        ),
        (
            lambda o: o["extraction"]["data"].update(benefits="월 999,999원을 지원합니다."),
            "EVIDENCE_INVALID",
        ),
        (
            lambda o: o["extraction"]["data"]["actions"][0].update(url="https://www.gov.kr/forged"),
            "EVIDENCE_INVALID",
        ),
    ],
)
def test_independent_validation_rejects_bad_output(
    workflow_engine, examples, settings, mutation, code
):
    result = analyze(
        workflow_engine,
        detect(workflow_engine, examples),
        examples,
        settings,
        [],
        mutation=mutation,
    )
    assert result["status"] == "failed" and result["failure_code"].endswith(code)
    assert result["result"] is None and not result["retryable"]


def test_only_transient_failures_retry_with_backoff_and_limit(workflow_engine, examples, settings):
    detected = detect(workflow_engine, examples)
    cid = detected["items"][0]["candidate_id"]
    calls = []
    generate = provider(examples, calls, template=4)
    result = analyze_candidate(workflow_engine, cid, settings=settings, generate=generate)
    with pytest.raises(PolicyImportError, match="BACKOFF"):
        analyze_candidate(workflow_engine, cid, settings=settings, generate=generate, retry=True)
    for attempt in [2, 3]:
        with Session(workflow_engine) as db, db.begin():
            db.get(PolicyAnalysisRun, UUID(result["analysis_id"])).finished_at = datetime.now(
                UTC
            ) - timedelta(seconds=30)
        result = analyze_candidate(
            workflow_engine, cid, settings=settings, generate=generate, retry=True
        )
        assert result["attempt"] == attempt
    with pytest.raises(PolicyImportError, match="RETRY_FORBIDDEN"):
        analyze_candidate(workflow_engine, cid, settings=settings, generate=generate, retry=True)
    assert len(calls) == 3


def test_stale_candidate_and_review_base_are_rejected(
    workflow_engine, examples, settings, policy_item
):
    initial = analyze(workflow_engine, detect(workflow_engine, examples), examples, settings, [])
    approval = approval_for(initial, policy_item)
    approved = approve(workflow_engine, approval)
    detect(workflow_engine, examples, 1)
    with pytest.raises(PolicyImportError, match="CANDIDATE_STALE"):
        publish(workflow_engine, approved, approval)
    result = analyze(workflow_engine, detect(workflow_engine, examples, 1), examples, settings, [])
    newer = approval_for(result, policy_item)
    with Session(workflow_engine) as db, db.begin():
        import_policies(db, PolicyImportFile(schema_version=1, policies=[newer.policy]))
    with pytest.raises(PolicyImportError, match="BASE_CHANGED"):
        approve(workflow_engine, newer)


def test_confirmation_mapping_and_tampered_file_rejected(
    workflow_engine, examples, settings, policy_item
):
    result = analyze(workflow_engine, detect(workflow_engine, examples), examples, settings, [])
    approval = approval_for(result, policy_item)
    key = approval.policy.actions[0].action_key
    approval.action_sources[key] = "check-residence-condition"
    with pytest.raises(PolicyImportError, match="CONFIRMATION_NOT_PUBLISHABLE"):
        approve(workflow_engine, approval)
    approval.action_sources[key] = key
    recorded = approve(workflow_engine, approval)
    tampered = approval.model_copy(deep=True)
    tampered.policy.summary = "승인하지 않은 요약"
    with pytest.raises(PolicyImportError, match="PAYLOAD_MISMATCH"):
        publish(workflow_engine, recorded, tampered)


def test_concurrent_claim_and_no_lock_during_provider(workflow_engine, examples, settings):
    detected = detect(workflow_engine, examples)
    cid = detected["items"][0]["candidate_id"]
    entered, release = Event(), Event()
    calls = []
    original = provider(examples, calls)

    def blocking(*args):
        with Session(workflow_engine) as db, db.begin():
            assert (
                db.scalar(
                    select(PolicyCandidate)
                    .where(PolicyCandidate.id == UUID(cid))
                    .with_for_update(nowait=True)
                )
                is not None
            )
        entered.set()
        assert release.wait(timeout=15)
        return original(*args)

    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(
            analyze_candidate, workflow_engine, cid, settings=settings, generate=blocking
        )
        assert entered.wait(timeout=10)
        second = analyze_candidate(workflow_engine, cid, settings=settings, generate=original)
        assert second["status"] == "running" and second["cached"]
        release.set()
        assert future.result(timeout=20)["status"] == "success"
    assert len(calls) == 1 and count(workflow_engine, PolicyAnalysisRun) == 1


def test_installed_package_and_backend_schema_match(examples):
    from boso_ai.backend import analyze_collected_policy
    from boso_ai.llm_client import GeminiClient, LLMSettings

    assert len(installed_ai_commit()) == 40
    schema = (
        files("app.modules.policies")
        .joinpath("contracts/policy-ai-analysis-output-v1.schema.json")
        .read_bytes()
    )
    assert schema == Path("docs/contracts/policy-ai-analysis-output-v1.schema.json").read_bytes()
    assert json.loads(schema) == json.loads(
        files("boso_ai").joinpath("contracts/policy-ai-analysis-output-v1.schema.json").read_text()
    )
    template = examples[0]["output"]

    class FakeClient(GeminiClient):
        def generate_structured(self, **kwargs):
            task = (
                "summary"
                if kwargs["schema"]["properties"]["data"]["$ref"].endswith("summary_data")
                else "extraction"
            )
            return {
                "data": deepcopy(template[task]["data"]),
                "evidence": [
                    {k: v for k, v in e.items() if k not in {"source_key", "source_url"}}
                    for e in template[task]["evidence"]
                ],
            }

    client = FakeClient(
        LLMSettings(api_key="synthetic-only", model="gemini-3.5-flash-lite", max_attempts=1)
    )
    result = analyze_collected_policy(
        client=client,
        packet=examples[0]["input"],
        candidate_id=examples[0]["output"]["candidate_id"],
    )
    assert result.status == "success"
    validate_output(
        result.model_dump(mode="json"),
        examples[0]["input"],
        {"model": client.settings.model, "prompt_version": "collected-policy-v1"},
    )


def test_cli_defaults_and_unapproved_real_import(
    tmp_path, monkeypatch, capsys, examples, policy_item
):
    assert analysis_cli.main([str(uuid4())]) == 0
    assert json.loads(capsys.readouterr().out)["external_called"] is False
    with pytest.raises(ValueError):
        ReviewApprovalInput.model_validate({})
    path = tmp_path / "unapproved.json"
    path.write_text(json.dumps({"schema_version": 1, "policies": [policy_item]}), encoding="utf-8")
    monkeypatch.setattr(
        import_cli, "get_settings", lambda: pytest.fail("Must not load DB settings")
    )
    assert import_cli.main([str(path), "--apply"]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "POLICY_APPROVAL_REQUIRED"


def test_postgres_review_migration_rls(postgres_database, monkeypatch):
    url, engine, probe = postgres_database
    config = migration_config(monkeypatch, url)
    command.upgrade(config, "20261129_0140")
    before = set(inspect(engine).get_table_names())
    command.upgrade(config, "head")
    command.check(config)

    with engine.begin() as c:
        for table in ["policy_analysis_runs", "policy_reviews"]:
            assert c.scalar(
                text("SELECT relrowsecurity FROM pg_class WHERE oid=CAST(:t AS regclass)"),
                {"t": "public." + table},
            )
            for role in CLIENT_ROLES:
                assert not c.scalar(
                    text("SELECT has_table_privilege(:r,:t,'SELECT')"),
                    {"r": role, "t": "public." + table},
                )
            c.exec_driver_sql(f'GRANT SELECT ON public."{table}" TO "{probe}"')
        c.exec_driver_sql(f'SET LOCAL ROLE "{probe}"')
        for table in ["policy_analysis_runs", "policy_reviews"]:
            assert c.scalar(text(f'SELECT count(*) FROM public."{table}"')) == 0
    command.downgrade(config, "20261129_0140")
    assert set(inspect(engine).get_table_names()) == before
    command.upgrade(config, "head")
    command.check(config)


def test_operator_cli_export_approval_publication(
    workflow_engine, examples, settings, policy_item, tmp_path, monkeypatch, capsys
):
    detected = detect(workflow_engine, examples)
    cid = detected["items"][0]["candidate_id"]
    calls = []
    monkeypatch.setattr(analysis_cli, "make_engine", lambda *a, **k: workflow_engine)
    monkeypatch.setattr(review_cli, "make_engine", lambda *a, **k: workflow_engine)
    monkeypatch.setattr(import_cli, "make_engine", lambda *a, **k: workflow_engine)
    # Real analysis service/storage, synthetic provider: no network request.
    monkeypatch.setattr(
        analysis_cli,
        "analyze_candidate",
        lambda engine, candidate, **kw: analyze_candidate(
            engine, candidate, settings=settings, generate=provider(examples, calls), **kw
        ),
    )
    export = tmp_path / "private-analysis.json"
    assert analysis_cli.main([cid, "--apply", "--output", str(export)]) == 0
    capsys.readouterr()
    result = json.loads(export.read_text(encoding="utf-8"))
    assert result["packet"]["items"][0]["candidate_id"] == cid
    assert "synthetic-test-only" not in export.read_text(encoding="utf-8")
    assert analysis_cli.main([cid, "--apply", "--output", str(export)]) == 1
    assert json.loads(capsys.readouterr().out)["code"] == "POLICY_ANALYSIS_OUTPUT_UNAVAILABLE"
    assert len(calls) == 1
    approval = approval_for(result, policy_item)
    review_path = tmp_path / "review.json"
    review_path.write_text(approval.model_dump_json(), encoding="utf-8")
    assert review_cli.main([str(review_path), "--apply"]) == 1
    assert count(workflow_engine, PolicyReview) == 0
    capsys.readouterr()
    assert review_cli.main([str(review_path), "--approve", "--apply"]) == 0
    recorded = json.loads(capsys.readouterr().out)
    assert count(workflow_engine, PolicyVersion) == 0
    publication = tmp_path / "publication.json"
    publication.write_text(
        PolicyImportFile(schema_version=1, policies=[approval.policy]).model_dump_json(),
        encoding="utf-8",
    )
    assert (
        import_cli.main([str(publication), "--apply", "--approval", recorded["approval_id"]]) == 0
    )
    assert json.loads(capsys.readouterr().out)["created"] == 1
    assert count(workflow_engine, PolicyVersion) == 1


def test_expired_claim_is_not_automatically_reissued(workflow_engine, examples, settings):
    detected = detect(workflow_engine, examples)
    calls = []
    result = analyze(workflow_engine, detected, examples, settings, calls)
    with Session(workflow_engine) as db, db.begin():
        row = db.get(PolicyAnalysisRun, UUID(result["analysis_id"]))
        row.status = "running"
        row.result = None
        row.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    expired = analyze(workflow_engine, detected, examples, settings, calls)
    assert expired["failure_code"] == "POLICY_AI_LEASE_EXPIRED"
    assert expired["status"] == "failed" and not expired["retryable"]
    assert len(calls) == 1
    with pytest.raises(PolicyImportError, match="RETRY_FORBIDDEN"):
        analyze_candidate(workflow_engine, result["candidate_id"], settings=settings, retry=True)


def test_publication_rollback_preserves_approval(workflow_engine, examples, settings, policy_item):
    result = analyze(workflow_engine, detect(workflow_engine, examples), examples, settings, [])
    approval = approval_for(result, policy_item)
    recorded = approve(workflow_engine, approval)
    with Session(workflow_engine) as db:
        publish_review(
            db,
            UUID(recorded["approval_id"]),
            PolicyImportFile(schema_version=1, policies=[approval.policy]),
        )
        db.rollback()
    assert count(workflow_engine, PolicyVersion) == 0
    with Session(workflow_engine) as db:
        assert db.get(PolicyReview, UUID(recorded["approval_id"])).status == "approved"
    assert publish(workflow_engine, recorded, approval)["created"] == 1


def change_parent_targets(output, *, root=False):
    for entry in output["extraction"]["evidence"]:
        if entry["evidence_id"].startswith(("x_before_", "x_after_")):
            index = entry["targets"][0].split("/")[2]
            entry["targets"] = ["/changes" if root else f"/changes/{index}"]


def validate_example(case):
    output = case["output"]
    validate_output(
        output,
        case["input"],
        {"model": output["model"], "prompt_version": output["prompt_version"]},
    )


@pytest.mark.parametrize("root", [False, True], ids=["change-item", "changes-array"])
def test_change_description_accepts_parent_target(examples, root):
    case = deepcopy(examples[1])
    change_parent_targets(case["output"], root=root)
    # Both sides' numeric facts must remain supported by their respective raw quotes.
    case["output"]["extraction"]["data"]["changes"][0]["description"] = (
        "월 10,000원에서 20,000원으로 변경"
    )
    validate_example(case)


@pytest.mark.parametrize(
    "defect",
    [
        "missing-before",
        "missing-after",
        "wrong-side",
        "wrong-quote",
        "invented-number",
        "sibling-target",
        "before-current-fact",
        "date-parent-only",
        "url-parent-only",
    ],
)
def test_parent_targets_do_not_bypass_grounding(examples, defect):
    case = deepcopy(examples[1])
    change_parent_targets(case["output"])
    output = case["output"]
    task = output["extraction"]
    refs = {e["evidence_id"]: e for e in task["evidence"]}
    if defect in {"missing-before", "missing-after"}:
        removed = "x_before_benefit" if defect == "missing-before" else "x_after_benefit"
        task["evidence"] = [e for e in task["evidence"] if e["evidence_id"] != removed]
    elif defect == "wrong-side":
        refs["x_before_benefit"]["side"] = "after"
    elif defect == "wrong-quote":
        refs["x_before_benefit"]["quote"] = "원문에 없는 문장"
    elif defect == "invented-number":
        task["data"]["changes"][0]["description"] = "월 999,999원으로 변경"
    elif defect == "sibling-target":
        refs["x_before_benefit"]["targets"] = ["/changes/1"]
    elif defect == "before-current-fact":
        refs["x_before_benefit"]["targets"].append("/benefits")
    elif defect == "date-parent-only":
        refs["x_application"]["targets"] = ["/application_period"]
    else:
        refs["x_url"]["targets"] = ["/actions/0", "/actions/1"]
    with pytest.raises(PolicyImportError, match="EVIDENCE_INVALID"):
        validate_example(case)


REGION_TEST_NAMES = [
    ("seoul", "서울", "서울특별시"),
    ("busan", "부산", "부산광역시"),
    ("daegu", "대구", "대구광역시"),
    ("incheon", "인천", "인천광역시"),
    ("gwangju", "광주", "광주광역시"),
    ("daejeon", "대전", "대전광역시"),
    ("ulsan", "울산", "울산광역시"),
    ("sejong", "세종", "세종특별자치시"),
    ("gyeonggi", "경기", "경기도"),
    ("gangwon", "강원", "강원특별자치도"),
    ("chungbuk", "충북", "충청북도"),
    ("chungnam", "충남", "충청남도"),
    ("jeonbuk", "전북", "전북특별자치도"),
    ("jeonnam", "전남", "전라남도"),
    ("gyeongbuk", "경북", "경상북도"),
    ("gyeongnam", "경남", "경상남도"),
    ("jeju", "제주", "제주특별자치도"),
]


def regional_example(examples, code, name):
    # Replace source and quotes together; facts are still checked against fixed raw input.
    case = json.loads(json.dumps(examples[0], ensure_ascii=False).replace("서울", name))
    case["output"]["extraction"]["data"]["eligibility"]["region_codes"] = [code]
    item = case["input"]["items"][0]
    item["after_hash"] = digest(business_payload(item["after"]))
    item["after_raw_hash"] = digest(item["after"])
    case["output"]["input_hashes"] = {key: item[key] for key in HASHES}
    validate_packet(case["input"], case["output"]["candidate_id"])
    return case


@pytest.mark.parametrize(
    "code,name",
    [(code, name) for code, short, formal in REGION_TEST_NAMES for name in (short, formal)]
    + [("gangwon", "강원도"), ("jeonbuk", "전라북도"), ("jeju", "제주도")],
)
def test_region_formal_and_short_names_are_grounded(examples, code, name):
    validate_example(regional_example(examples, code, name))


@pytest.mark.parametrize("defect", ["other-region", "invented-age", "wrong-quote", "wrong-side"])
def test_region_alias_does_not_bypass_grounding(examples, defect):
    case = regional_example(examples, "chungbuk", "충청북도")
    task = case["output"]["extraction"]
    ref = next(e for e in task["evidence"] if e["evidence_id"] == "x_target")
    if defect == "other-region":
        task["data"]["eligibility"]["region_codes"] = ["chungnam"]
    elif defect == "invented-age":
        task["data"]["eligibility"]["age_min"] = 20
    elif defect == "wrong-quote":
        ref["quote"] = "충북 거주 만 19세 이상입니다."
    else:
        ref["side"] = "before"
    with pytest.raises(PolicyImportError, match="EVIDENCE_INVALID"):
        validate_example(case)
