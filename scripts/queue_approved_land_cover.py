"""Preview/backfill approved snapshots missing any satellite analysis; never reset data."""
import argparse
import json
from sqlalchemy import exists, select
from app.db.community_models import PlotSubmission
from app.db.land_cover_models import LandCoverAnalysis
from app.db.session import get_session_factory
from app.services.land_cover import queue_approved_submission


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply',action='store_true',help='Save jobs; default only previews a count.')
    args=parser.parse_args()
    with get_session_factory()() as db:
        rows=db.scalars(select(PlotSubmission).where(PlotSubmission.status=='approved',
            ~exists().where(LandCoverAnalysis.target_type=='plot_submission',LandCoverAnalysis.target_id==PlotSubmission.id))
            .order_by(PlotSubmission.id)).all()
        if args.apply:
            # Reserve the same plot locks used by review, and recheck status.
            from app.db.user_plot_models import UserPlot
            for row in rows:
                db.scalar(select(UserPlot).where(UserPlot.id==row.plot_id).with_for_update())
                db.refresh(row)
                if row.status=='approved':queue_approved_submission(db,row,actor_id=row.reviewed_by or row.owner_id)
            db.commit()
        print(json.dumps({'mode':'apply' if args.apply else 'preview','approved_snapshots_without_analysis':len(rows)}))


if __name__=='__main__':main()
