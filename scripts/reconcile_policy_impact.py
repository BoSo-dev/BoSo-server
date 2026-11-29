"""Explicit public-policy recovery; default dry run never connects to a database."""

import argparse
import json
from uuid import UUID

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.db import make_engine
from app.core.errors import AppError
from app.modules.policies.impact_service import reconcile


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--policy-id", type=UUID)
    parser.add_argument("--user-id", type=UUID)
    args = parser.parse_args(argv)
    if not args.apply:
        print(json.dumps({"status": "dry_run", "database": "not_connected"}))
        return 0
    engine = None
    try:
        engine = make_engine(get_settings().get_database_url(), null_pool=True)
        with Session(engine) as db, db.begin():
            result = reconcile(db, policy_id=args.policy_id, user_id=args.user_id)
        print(json.dumps({"status": "ok", **result}))
        return 0
    except AppError as exc:
        print(json.dumps({"status": "failed", "code": exc.code}))
    except Exception:
        print(json.dumps({"status": "failed", "code": "POLICY_IMPACT_RECONCILE_FAILED"}))
    finally:
        if engine is not None:
            engine.dispose()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
