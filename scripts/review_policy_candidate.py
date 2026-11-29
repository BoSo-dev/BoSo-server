"""Record explicit official-source review approval; does not publish a policy."""

import argparse
import json
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import make_engine
from app.modules.policies.review_service import ReviewApprovalInput, approve_review
from app.modules.policies.service import PolicyImportError
from scripts.import_policy_candidates import read_json


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument(
        "--approve", action="store_true", help="Operator confirms official-source review"
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    engine = None
    try:
        approval = ReviewApprovalInput.model_validate(read_json(args.file))
        if not args.apply:
            print(json.dumps({"status": "valid", "database": "not_connected", "approved": False}))
            return 0
        if not args.approve:
            raise PolicyImportError("POLICY_APPROVAL_EXPLICIT_REQUIRED")
        engine = make_engine(get_settings().get_database_url(), null_pool=True)
        with Session(engine) as db, db.begin():
            result = approve_review(db, approval)
        print(json.dumps({"status": "ok", **result}))
        return 0
    except PolicyImportError as exc:
        print(json.dumps({"status": "failed", "code": str(exc)}))
    except Exception:
        print(json.dumps({"status": "failed", "code": "POLICY_REVIEW_INVALID"}))
    finally:
        if engine is not None:
            engine.dispose()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
