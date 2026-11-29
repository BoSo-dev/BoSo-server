"""Explicit private AI analysis of a detected candidate; default is DB/network-free."""

import argparse
import json
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import make_engine
from app.modules.policies.analysis_service import analyze_candidate
from app.modules.policies.models import PolicyAnalysisRun
from app.modules.policies.service import PolicyImportError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate_id", type=UUID)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--retry", action="store_true")
    parser.add_argument("--prompt-version", default="collected-policy-v1")
    parser.add_argument(
        "--output", type=Path, help="Exclusive private review export; never overwrites"
    )
    args = parser.parse_args(argv)
    engine = None
    try:
        if not args.apply:
            print(
                json.dumps(
                    {"status": "dry_run", "database": "not_connected", "external_called": False}
                )
            )
            return 0
        if args.output and (args.output.exists() or not args.output.parent.is_dir()):
            raise PolicyImportError("POLICY_ANALYSIS_OUTPUT_UNAVAILABLE")
        engine = make_engine(get_settings().get_database_url(), null_pool=True)
        result = analyze_candidate(
            engine, args.candidate_id, prompt_version=args.prompt_version, retry=args.retry
        )
        if args.output:
            with Session(engine) as db:
                row = db.get(PolicyAnalysisRun, UUID(result["analysis_id"]))
                export = {
                    **result,
                    "packet": row.packet,
                    "configuration": row.configuration,
                    "base_version_id": str(row.base_version_id) if row.base_version_id else None,
                }
                with args.output.open("x", encoding="utf-8") as stream:
                    json.dump(export, stream, ensure_ascii=False, indent=2)
        # Raw result is in the private DB; logs contain only identifiers/state.
        print(json.dumps({k: v for k, v in result.items() if k != "result"}))
        return 0 if result["status"] == "success" else 1
    except PolicyImportError as exc:
        print(json.dumps({"status": "failed", "code": str(exc)}))
    except Exception:
        print(json.dumps({"status": "failed", "code": "POLICY_ANALYSIS_FAILED"}))
    finally:
        if engine is not None:
            engine.dispose()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
