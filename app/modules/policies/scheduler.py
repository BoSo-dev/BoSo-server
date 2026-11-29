"""Operator CLI: run, reconcile, tick, worker, history. No public mutation API."""

import argparse
import json
import signal
from threading import Event
from uuid import UUID

from app.core.config import get_settings
from app.core.db import make_engine
from app.modules.policies.scheduler_service import error_code, history, run_once, tick
from app.modules.policies.scheduler_settings import SchedulerSettings


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["run", "reconcile", "tick", "worker", "history"])
    parser.add_argument("--run-id", type=UUID)
    args = parser.parse_args(argv)
    engine = None
    stop = Event()

    def emit(value):
        print(json.dumps(value, ensure_ascii=False), flush=True)

    try:
        settings = SchedulerSettings()
        if args.command in {"worker", "tick"} and not settings.policy_scheduler_enabled:
            emit({"status": "disabled"})
            return 0
        # Advisory locks need a physical session. Use the existing direct/session URL.
        engine = make_engine(get_settings().get_database_url(migration=True), null_pool=True)
        if args.command == "history":
            emit(history(engine, run_id=args.run_id))
        elif args.command in {"run", "reconcile"}:
            result = run_once(
                engine,
                settings=settings,
                kind="collection" if args.command == "run" else "reconcile",
            )
            emit(result)
            return 0 if result["status"] == "success" else 1
        elif args.command == "tick":
            results = tick(engine, settings=settings)
            emit(results)
            return 1 if any(r["status"] in {"partial", "failed"} for r in results) else 0
        else:
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
            signal.signal(signal.SIGINT, lambda *_: stop.set())
            emit(
                {
                    "status": "worker_started",
                    "timezone": "Asia/Seoul",
                    "time": settings.policy_scheduler_time.isoformat(),
                }
            )
            while not stop.is_set():
                try:
                    results = tick(engine, settings=settings)
                    for result in results:
                        if result["status"] != "already_run":
                            emit(result)
                except Exception as exc:
                    emit({"status": "failed", "code": error_code(exc)})
                stop.wait(settings.policy_scheduler_poll_seconds)
        return 0
    except Exception as exc:
        emit({"status": "failed", "code": error_code(exc)})
        return 1
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
