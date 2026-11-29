import json

import pytest
from pydantic import ValidationError

from app.modules.policies.collector import CollectionError, Gov24Client, collect, fetch_all
from app.modules.policies.schemas import PolicyImportFile
from scripts import collect_policies


class FakeClient:
    def page(self, endpoint, page, params):
        if endpoint == "serviceList":
            return [
                {"서비스ID": "123", "서비스명": "청년 교통비 지원"},
                {"서비스ID": "456", "서비스명": "주거 지원"},
            ], 2
        return [
            {"서비스ID": "123", "서비스명": "청년 교통비 지원", "지원내용": "지원 조건 확인 필요"}
        ], 1


def test_collection_preserves_sources_and_requires_review():
    result = collect(FakeClient(), ["교통비"])
    assert len(result["candidates"]) == 1
    item = result["candidates"][0]
    assert item["external_id"] == "123"
    assert item["support_conditions"]
    assert item["draft"]["effective_from"] is None
    assert item["draft"]["eligibility"]["requires_confirmation"] is True
    with pytest.raises(ValidationError):
        PolicyImportFile.model_validate({"schema_version": 1, "policies": [item["draft"]]})


def test_page_limit_never_silently_truncates():
    class Endless:
        def page(self, *args):
            return [{"서비스ID": "123"}], 1000

    with pytest.raises(CollectionError, match="PAGE_LIMIT"):
        fetch_all(Endless(), "serviceList", {}, 2)


def test_policy_limit_and_empty_search():
    with pytest.raises(CollectionError, match="POLICY_LIMIT"):
        collect(FakeClient(), ["지원"], max_policies=1)
    assert collect(FakeClient(), ["없는정책"])["candidates"] == []


def test_detail_mismatch_rejected():
    class Mismatch(FakeClient):
        def page(self, endpoint, page, params):
            if endpoint == "serviceDetail":
                return [{"서비스ID": "another"}], 1
            return super().page(endpoint, page, params)

    with pytest.raises(CollectionError, match="DETAIL_INVALID"):
        collect(Mismatch(), ["교통비"])


def test_cli_never_overwrites_and_hides_failure(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("PUBLIC_DATA_API_KEY", "private-test-key")
    path = tmp_path / "review.json"
    path.write_text("existing")
    assert collect_policies.main(["--output", str(path)]) == 1
    assert path.read_text() == "existing"
    assert "OUTPUT_EXISTS" in capsys.readouterr().out
    path.unlink()
    monkeypatch.setattr(
        collect_policies,
        "collect",
        lambda *args: (_ for _ in ()).throw(RuntimeError("private-test-key")),
    )
    assert collect_policies.main(["--output", str(path)]) == 1
    output = capsys.readouterr().out
    assert "private-test-key" not in output
    assert not path.exists()


def test_http_failure_is_sanitized(monkeypatch):
    def fail(*args, **kwargs):
        raise RuntimeError("private-test-key")

    monkeypatch.setattr("app.modules.policies.collector.build_opener", fail)
    with pytest.raises(CollectionError, match="^PUBLIC_DATA_REQUEST_FAILED$"):
        Gov24Client("private-test-key").page("serviceList", 1, {})


def test_filtered_match_count_and_header_auth(monkeypatch):
    from io import BytesIO

    class Opener:
        def open(self, request, timeout):
            assert "private-test-key" not in request.full_url
            assert request.get_header("Authorization") == "Infuser private-test-key"
            assert timeout == 15
            return BytesIO(
                json.dumps(
                    {"data": [{"서비스ID": "123"}], "totalCount": 10000, "matchCount": 1}
                ).encode()
            )

    monkeypatch.setattr("app.modules.policies.collector.build_opener", lambda *args: Opener())
    assert len(fetch_all(Gov24Client("private-test-key"), "serviceList", {}, 1)) == 1


def test_cli_success(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("PUBLIC_DATA_API_KEY", "private-test-key")
    monkeypatch.setattr(collect_policies, "Gov24Client", lambda key: FakeClient())
    path = tmp_path / "review.json"
    assert collect_policies.main(["--output", str(path)]) == 0
    assert json.loads(path.read_text(encoding="utf-8"))["review_required"] is True
    assert "private-test-key" not in path.read_text(encoding="utf-8")
    assert json.loads(capsys.readouterr().out)["database"] == "not_connected"


def test_collector_conflicting_duplicate_and_identical_search_hits():
    class Fake:
        def __init__(self, conflict):
            self.n, self.conflict = 0, conflict

        def page(self, endpoint, page, params):
            if endpoint == "serviceList":
                self.n += 1
                return [
                    {
                        "서비스ID": "123",
                        "서비스명": "교통비",
                        "지원내용": str(self.n) if self.conflict else "same",
                    }
                ], 1
            if endpoint == "supportConditions":
                return [], 0
            return [{"서비스ID": "123", "서비스명": "교통비"}], 1

    assert len(collect(Fake(False), ["교통비", "교통비"])["candidates"]) == 1
    with pytest.raises(CollectionError, match="DUPLICATE_ID_CONFLICT"):
        collect(Fake(True), ["교통비", "교통비"])
