"""Approval transaction, persisted progress and complete staff queues."""
import unittest
import uuid
from unittest.mock import patch
from sqlalchemy import select, func
from app.db.community_models import PlotSubmission
from app.db.fra_completion_models import ProcessingJob
from app.db.land_cover_models import LandCoverAnalysis
from app.services.land_cover import job_handler, queue_approved_submission
from app.services.processing_jobs import run_one_job
from tests import test_community_portal as fixtures


class AutomaticWorkflowTests(unittest.TestCase):
    setUp=fixtures.CommunityWorkflowTests.setUp
    tearDown=fixtures.CommunityWorkflowTests.tearDown
    clear_limits=fixtures.CommunityWorkflowTests.clear_limits
    account=fixtures.CommunityWorkflowTests.account
    plot=fixtures.CommunityWorkflowTests.plot
    submit=fixtures.CommunityWorkflowTests.submit
    review=fixtures.CommunityWorkflowTests.review

    def test_approval_enqueues_once_and_repeated_requests_reuse_snapshot_job(self):
        plot=self.plot(self.alice);submitted=self.submit(self.alice,plot)
        self.review(submitted)
        # The exact same approved review is idempotent; a changed final review conflicts.
        with self.factory() as db:
            approved=db.get(PlotSubmission,uuid.UUID(submitted['id']))
            note=approved.review_note
        repeated=self.staff.post(f"/api/staff/portal/submissions/{submitted['id']}/review",
            json={'status':'approved','note':note,'expected_revision':submitted['revision']})
        self.assertEqual(repeated.status_code,200,repeated.text)
        url=f"/api/user/plots/{plot['id']}/land-cover"
        automatic=self.alice.get(url).json()['items']
        self.assertEqual(len(automatic),1)
        self.assertEqual(automatic[0]['state'],'queued')
        self.assertEqual(self.alice.post(url,json={}).json()['id'],automatic[0]['id'])
        with self.factory() as db:
            s=db.get(PlotSubmission,uuid.UUID(submitted['id']))
            from app.config import get_settings
            with patch.object(get_settings(),'land_cover_max_cloud',20):
                again=queue_approved_submission(db,s,actor_id=s.reviewed_by)
            db.commit()
            self.assertEqual(str(again.id),automatic[0]['id'])
            self.assertEqual(db.scalar(select(func.count()).select_from(ProcessingJob)),1)
        self.assertEqual(self.bob.get('/api/land-cover/'+automatic[0]['id']).status_code,404)

    def test_approval_rolls_back_if_job_cannot_be_saved(self):
        s=self.submit(self.alice,self.plot(self.alice))
        with patch('app.services.land_cover.queue_approved_submission',side_effect=RuntimeError('test queue failure')):
            with self.assertRaises(RuntimeError):
                self.review(s)
        with self.factory() as db:
            self.assertEqual(db.get(PlotSubmission,uuid.UUID(s['id'])).status,'submitted')
            self.assertEqual(db.scalar(select(func.count()).select_from(LandCoverAnalysis)),0)

    def test_progress_is_visible_from_an_independent_session_and_fenced(self):
        self.review(self.submit(self.alice,self.plot(self.alice)))
        observed=[]
        def run(db,job,*,progress):
            progress(stage='segmentation',percent=57,completed_patches=1,total_patches=2)
            with self.factory() as other:
                observed.append(other.get(ProcessingJob,job.id).result_json.get('progress'))
            return {'status':'completed'}
        with patch('app.services.land_cover.run_analysis',side_effect=run):
            with self.factory() as db:
                job=run_one_job(db,worker_id='progress-test',handlers={'land_cover':job_handler})
                self.assertEqual(job.state,'completed')
                identifier=job.id
            self.assertEqual(observed[0]['completed_patches'],1)
            # A stale worker cannot publish progress into a completed job.
            with self.factory() as db:
                job=db.get(ProcessingJob,identifier)
                previous=job.result_json.copy()
                job_handler(db,job)
            with self.factory() as db:self.assertEqual(db.get(ProcessingJob,identifier).result_json,previous)

    def test_staff_queue_paginates_every_pending_plot_without_owner_access(self):
        s=self.submit(self.alice,self.plot(self.alice))
        with self.factory() as db:
            original=db.get(PlotSubmission,uuid.UUID(s['id']))
            for index in range(105):
                db.add(PlotSubmission(plot_id=original.plot_id,owner_id=original.owner_id,
                    plot_revision=index+2,name=f'TEST pending {index}',village=original.village,
                    geometry=original.geometry,area_sqm=original.area_sqm,status='submitted',
                    public_label='',community_name='',share_label=False))
            db.commit()
        url='/api/fra/dashboard/actions?category=plot_reviews&limit=100'
        first=self.staff.get(url).json();second=self.staff.get(url+'&offset=100').json()
        self.assertEqual(first['total'],106)
        self.assertEqual(len(first['items']),100);self.assertEqual(len(second['items']),6)
        self.assertEqual(len({r['id'] for r in first['items']+second['items']}),106)
        self.assertEqual(self.alice.get(url).status_code,403)
        self.review(s)
        updated=self.staff.get(url).json()
        self.assertEqual(updated['counts']['plot_reviews'],105)
