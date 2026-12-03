"""Queue land-cover analysis for mapped FRA cases and print change alerts.

Preview (default; writes nothing):
    python -m scripts.monitor_fra_land_cover --actor priya

Queue CFR monitoring at most every 30 days (run from cron / Task Scheduler):
    python -m scripts.monitor_fra_land_cover --actor priya --right-type CFR --min-interval-days 30 --apply

Queue every mapped FRA case once (asset maps for all FRA villages):
    python -m scripts.monitor_fra_land_cover --actor priya --right-type IFR --right-type CR --right-type CFR --apply

With Docker: prefix with `docker compose exec worker`. The worker processes the
queued jobs; rerun the command later to see new change alerts.
"""

import argparse
from datetime import datetime, timezone
import json

from sqlalchemy import select

from app.db.fra_models import FRAClaim
from app.db.models import User
from app.db.session import get_session_factory
from app.services.land_cover_monitoring import monitoring_overview, queue_fra_land_cover


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--actor", required=True, help="external id of the reviewer/admin recorded as requester")
    parser.add_argument("--right-type", action="append", choices=("IFR", "CR", "CFR"), dest="right_types")
    parser.add_argument("--district"); parser.add_argument("--block"); parser.add_argument("--village")
    parser.add_argument("--min-interval-days", type=int, default=30)
    parser.add_argument("--apply", action="store_true", help="save the queued jobs (default: preview only)")
    args = parser.parse_args()
    right_types = args.right_types or ["CFR"]
    with get_session_factory()() as db:
        actor = db.scalar(select(User).where(User.external_id == args.actor.strip().lower()))
        if actor is None or actor.role not in {"reviewer", "admin"}:
            parser.error("--actor must be an existing reviewer or admin account")
        report = queue_fra_land_cover(
            db, actor_id=actor.id, as_of=datetime.now(timezone.utc).date(), right_types=right_types,
            district=args.district, block=args.block, village=args.village,
            min_interval_days=args.min_interval_days, trigger="scheduled_monitoring",
        )
        claims = list(db.scalars(select(FRAClaim).where(FRAClaim.right_type.in_(right_types))))
        alerts = [
            {"claim_number": item["claim_number"], **alert}
            for item in monitoring_overview(db, claims)["items"] for alert in item["alerts"]
        ]
        if args.apply:
            db.commit()
        else:
            db.rollback()
        print(json.dumps({"mode": "apply" if args.apply else "preview", "queue": report,
                          "change_alerts": alerts}, indent=2))


if __name__ == "__main__":
    main()
