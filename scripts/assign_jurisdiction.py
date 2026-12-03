"""Limit a reviewer to districts/blocks, or restore state-wide access.

    python -m scripts.assign_jurisdiction --admin <admin> --user <reviewer> --area Thanjavur
    python -m scripts.assign_jurisdiction --admin <admin> --user <reviewer> --area "Salem/Attur" --department forest
    python -m scripts.assign_jurisdiction --admin <admin> --user <reviewer> --state-wide
    python -m scripts.assign_jurisdiction --list

An area is "District" or "District/Block". Names must exist in the FRA village
reference. With Docker: prefix with `docker compose exec api`.
"""

import argparse
import json

from sqlalchemy import select

from app.db.jurisdiction_models import DEPARTMENTS, UserJurisdiction
from app.db.models import User
from app.db.session import get_session_factory
from app.services.jurisdiction import set_jurisdictions


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--admin", help="external id of the administrator making the change (audited)")
    parser.add_argument("--user", help="external id of the reviewer")
    parser.add_argument("--area", action="append", default=[], help='"District" or "District/Block"; repeatable')
    parser.add_argument("--department", choices=DEPARTMENTS)
    parser.add_argument("--state-wide", action="store_true", help="remove all assignments")
    parser.add_argument("--list", action="store_true", help="show staff and their scope")
    args = parser.parse_args()
    with get_session_factory()() as db:
        if args.list:
            rows = []
            for user in db.scalars(select(User).where(User.role.in_(("reviewer", "admin"))).order_by(User.external_id)):
                areas = db.scalars(select(UserJurisdiction).where(UserJurisdiction.user_id == user.id)).all()
                rows.append({"user": user.external_id, "role": user.role,
                             "scope": [f"{a.district}{'/' + a.block if a.block else ''}" for a in areas] or "state-wide",
                             "department": next((a.department for a in areas if a.department), None)})
            print(json.dumps(rows, indent=2))
            return
        if not args.admin or not args.user or (bool(args.area) == args.state_wide):
            parser.error("give --admin, --user and either one or more --area or --state-wide")
        admin = db.scalar(select(User).where(User.external_id == args.admin.strip().lower()))
        if admin is None or admin.role != "admin":
            parser.error("--admin must be an existing administrator account")
        user = db.scalar(select(User).where(User.external_id == args.user.strip().lower()))
        if user is None:
            parser.error("--user does not exist")
        areas = [{"district": item.split("/", 1)[0], "block": item.split("/", 1)[1] if "/" in item else None}
                 for item in args.area]
        try:
            cleaned = set_jurisdictions(db, user=user, areas=areas, department=args.department, actor_id=admin.id)
        except ValueError as exc:
            parser.error(str(exc))
        db.commit()
        print(json.dumps({"user": user.external_id, "areas": cleaned or "state-wide", "department": args.department}))


if __name__ == "__main__":
    main()
