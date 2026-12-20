"""Inference boundary, georeferencing, privacy, worker, and review contracts."""

from contextlib import contextmanager
from datetime import datetime, timezone
import importlib.util
from pathlib import Path
import unittest
from unittest.mock import patch
import uuid

import numpy as np
from rasterio.io import MemoryFile
from rasterio.transform import from_bounds, from_origin
from rasterio.warp import transform_geom
from shapely.geometry import box, mapping, MultiPolygon, shape
from sqlalchemy import select

from app.config import get_settings
from app.db.community_models import PlotSubmission, UserResource
from app.db.fra_completion_models import AssetFeature, ProcessingJob
from app.db.fra_models import FRAClaim, FRAGeometryVersion, RightsHolder
from app.db.land_cover_models import LandCoverAnalysis
from app.db.models import User
from app.services.land_cover import run_analysis, job_handler, review_analysis
from app.services.land_cover_raster import (
    BAND_KEYS, DynamicWorldPredictor, LandCoverError, SentinelLandCoverReader, asset_url,
    summarize, weights_ready,
)
from app.services.processing_jobs import run_one_job
from app.services.stac_imagery import SceneCandidate
from tests import test_community_portal as fixtures


class MemoryStorage:
    def __init__(self):
        self.values = {}

    def put(self, content, suffix):
        key = str(uuid.uuid4()) + suffix
        self.values[key] = content
        return key

    def read(self, key):
        return self.values[key]

    def delete(self, key):
        self.values.pop(key, None)


class SceneSearch:
    def search(self, geometry, dates, collections, cloud):
        l1c = collections == ["sentinel-2-l1c"]
        keys = BAND_KEYS if l1c else ("scl",)
        return [SceneCandidate(scene_id=f"S2A_44PKU_20260101_0_{'L1C' if l1c else 'L2A'}",
            provider="test", collection=collections[0], acquired_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
            footprint=geometry, cloud_cover=0, asset_keys=keys, license_reference=None,
            private_asset_references={key: {"href": "https://private-provider.invalid/secret"} for key in keys})]


class PreparedPixels:
    def __init__(self, valid=True):
        self.valid = valid

    def read(self, assets, geometry, quality):
        bounds = shape(transform_geom("EPSG:4326", "EPSG:32644", geometry)).bounds
        profile = dict(driver="GTiff", width=12, height=12, crs="EPSG:32644", transform=from_bounds(*bounds, 12, 12))
        mask = np.full((12, 12), self.valid)
        return np.full((9, 12, 12), 1000, dtype="float32"), np.ones_like(mask), mask, profile


class PredictPixels:
    def predict(self, raw):
        probabilities = np.zeros((9, *raw.shape[1:]), dtype="float32")
        probabilities[0, :, :6] = 1
        probabilities[4, :, 6:] = 1
        return probabilities


class LandCoverJourneyTests(unittest.TestCase):
    setUp = fixtures.CommunityWorkflowTests.setUp
    tearDown = fixtures.CommunityWorkflowTests.tearDown
    clear_limits = fixtures.CommunityWorkflowTests.clear_limits
    account = fixtures.CommunityWorkflowTests.account
    plot = fixtures.CommunityWorkflowTests.plot
    submit = fixtures.CommunityWorkflowTests.submit
    review = fixtures.CommunityWorkflowTests.review

    def request(self):
        plot = self.plot(self.alice)
        submission = self.review(self.submit(self.alice, plot))
        url = f"/api/user/plots/{plot['id']}/land-cover"
        response = self.alice.post(url, json={})
        self.assertEqual(response.status_code, 202, response.text)
        return plot, submission, response.json(), url

    def process(self, analysis, valid=True):
        storage = MemoryStorage()
        with self.factory() as db:
            job = run_one_job(db, worker_id="test-worker", handlers={"land_cover": lambda session, task:
                run_analysis(session, task, stac=SceneSearch(), reader=PreparedPixels(valid), predictor=PredictPixels(), storage=storage)})
            self.assertEqual(job.state, "completed", job.error_message)
        return storage

    def test_plot_to_worker_private_results_review_and_owner_resources(self):
        plot, submission, analysis, url = self.request()
        duplicate = self.alice.post(url, json={}).json()
        self.assertEqual(duplicate['id'], analysis['id'])
        self.assertEqual(self.bob.get(url).status_code, 404)
        self.assertEqual(self.alice.get('/api/user/dashboard').json()['plot_workflows'][0]['analysis_status'], 'queued')
        storage = self.process(analysis)
        detail_url = '/api/land-cover/' + analysis['id']
        result = self.alice.get(detail_url).json()
        self.assertEqual(result['state'], 'completed')
        self.assertTrue(result['provenance']['pixel_inference'])
        self.assertFalse(result['provenance']['synthetic'])
        self.assertEqual(result['review_state'], 'unverified')
        self.assertEqual(self.alice.get('/api/user/resources').json()['items'], [])
        self.assertNotIn('secret', str(result))
        self.assertNotIn('artifact_keys_json', result)
        self.assertEqual(self.bob.get(detail_url).status_code, 404)
        for path in [result['geojson_url'], result['report_url'], *result['artifacts'].values()]:
            self.assertEqual(self.bob.get(path).status_code, 404)
        with patch('app.api.land_cover_routes.create_storage', return_value=storage):
            response = self.alice.get(result['artifacts']['labels'])
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers['cache-control'], 'no-store')
            with MemoryFile(response.content) as memory:
                with memory.open() as raster:
                    self.assertEqual(raster.count, 1)
                    self.assertEqual(raster.nodata, 255)
                    self.assertEqual(set(np.unique(raster.read(1))), {0, 4})
        payload = {'state': 'verified', 'note': 'Compared the source scene and masked pixels.', 'expected_revision': result['revision']}
        self.assertEqual(self.alice.post(detail_url+'/review', json=payload).status_code, 403)
        response = self.staff.post(detail_url+'/review', json=payload)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.staff.post(detail_url+'/review', json=payload).status_code, 409)
        self.assertEqual(len(self.alice.get('/api/user/resources').json()['items']), 2)
        self.assertEqual(self.bob.get('/api/user/resources').json()['items'], [])
        workflow = self.alice.get('/api/user/dashboard').json()['plot_workflows'][0]
        self.assertEqual(workflow['steps'][3]['state'], 'done')
        self.assertNotIn('analysis', self.bob.get('/api/user/atlas').json()['features'][0]['properties'])
        own_atlas=self.alice.get('/api/user/atlas').json()['features'][0]['properties']['analysis']
        self.assertEqual(own_atlas['review_state'],'verified')
        self.assertEqual(own_atlas['progress']['percent'],100)

    def test_unapproved_boundary_dates_and_wrong_owner_are_rejected(self):
        plot = self.plot(self.alice)
        url = f"/api/user/plots/{plot['id']}/land-cover"
        self.assertEqual(self.alice.post(url, json={}).status_code, 422)
        self.review(self.submit(self.alice, plot))
        self.assertEqual(self.bob.post(url, json={}).status_code, 404)
        self.assertEqual(self.alice.post(url, json={'start_date':'2025-01-01','end_date':'2026-01-01'}).status_code, 422)
        self.assertEqual(self.alice.post(url, json={'end_date':'2099-01-01'}).status_code, 422)

    def test_superseded_snapshot_cannot_publish_stale_analysis(self):
        plot, submission, analysis, url = self.request()
        self.process(analysis)
        changed = self.alice.put('/api/user/plots/'+plot['id'], json={'name':'Changed', 'coordinates':[
            [78.14,11.66],[78.142,11.66],[78.142,11.661],[78.14,11.661]], 'expected_revision':1}).json()
        self.review(self.submit(self.alice, changed))
        result = self.alice.get('/api/land-cover/'+analysis['id']).json()
        response = self.staff.post('/api/land-cover/'+analysis['id']+'/review', json={
            'state':'verified', 'note':'Cannot publish superseded evidence', 'expected_revision':result['revision']})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.alice.get('/api/user/resources').json()['items'], [])

    def test_verified_old_resources_leave_current_dashboard_after_new_boundary_approval(self):
        plot,_,analysis,_=self.request();self.process(analysis)
        detail_url='/api/land-cover/'+analysis['id'];detail=self.alice.get(detail_url).json()
        result=self.staff.post(detail_url+'/review',json={'state':'verified','note':'Checked source','expected_revision':detail['revision']})
        self.assertEqual(result.status_code,200,result.text)
        self.assertEqual(len(self.alice.get('/api/user/resources').json()['items']),2)
        changed=self.alice.put('/api/user/plots/'+plot['id'],json={'name':'New revision','coordinates':[
            [78.14,11.66],[78.142,11.66],[78.142,11.661],[78.14,11.661]],'expected_revision':1}).json()
        self.review(self.submit(self.alice,changed))
        self.assertEqual(self.alice.get('/api/user/resources').json()['items'],[])
        self.assertEqual(self.alice.get('/api/user/dashboard').json()['counts']['verified_resources'],0)
        with self.factory() as db:self.assertEqual(len(db.scalars(select(UserResource)).all()),2)

    def test_missing_clear_pixels_and_missing_scenes_do_not_invent_results(self):
        _, _, analysis, _ = self.request()
        storage = self.process(analysis, valid=False)
        detail = self.alice.get('/api/land-cover/'+analysis['id']).json()
        self.assertEqual(detail['state'], 'insufficient_resolution')
        self.assertEqual(detail['artifacts'], {})
        self.assertEqual(storage.values, {})

    def test_failure_does_not_expose_provider_reference_or_write_partial_results(self):
        _, _, analysis, _ = self.request()
        with self.factory() as db:
            with patch('app.services.land_cover.DynamicWorldPredictor', side_effect=RuntimeError('https://secret.invalid/key')):
                job = run_one_job(db, worker_id='test', handlers={'land_cover':job_handler})
                self.assertEqual(job.error_code, 'land_cover_processing_failed')
        result = self.alice.get('/api/land-cover/'+analysis['id']).json()
        self.assertNotIn('secret', str(result))
        self.assertEqual(result['artifacts'], {})

    def test_fra_analysis_publishes_only_after_review_into_asset_pipeline(self):
        with self.factory() as db:
            owner = db.scalar(select(User).where(User.display_name=='Alice'))
            holder = RightsHolder(display_name='Test holder', holder_type='individual')
            db.add(holder); db.flush()
            claim = FRAClaim(claim_number='TN-LC-1', right_type='IFR', status='submitted', submitted_by=owner.id, rights_holder_id=holder.id)
            db.add(claim); db.flush()
            polygon = MultiPolygon([box(78.14,11.66,78.141,11.661)])
            db.add(FRAGeometryVersion(claim=claim, version=1, geometry=mapping(polygon), source='Test boundary', boundary_quality='estimated', created_by=owner.id))
            db.commit(); identifier = str(claim.id)
        url = f'/api/fra/claims/{identifier}/land-cover'
        response = self.alice.post(url,json={'start_date':'2026-01-01','end_date':'2026-01-30'})
        self.assertEqual(response.status_code,202,response.text)
        analysis = response.json(); self.process(analysis)
        with self.factory() as db:
            self.assertEqual(db.scalars(select(AssetFeature)).all(), [])
        detail = self.alice.get('/api/land-cover/'+analysis['id']).json()
        response = self.staff.post('/api/land-cover/'+analysis['id']+'/review',json={
            'state':'verified','note':'Inspected the land-cover source','expected_revision':detail['revision']})
        self.assertEqual(response.status_code,200,response.text)
        with self.factory() as db:
            assets = db.scalars(select(AssetFeature)).all()
            self.assertEqual({a.asset_class for a in assets},{'water_body','agricultural_land'})
            self.assertTrue(all(a.verification_state=='verified' and not a.synthetic for a in assets))
            from app.services.dss_facts import CURRENT_FACT_VERSION, derive_facts, fact_values
            from app.services.village_asset_profiles import claim_asset_context
            claim = db.get(FRAClaim, uuid.UUID(identifier))
            snapshot = derive_facts(db, claim, CURRENT_FACT_VERSION, claim.submitted_by, 'land-cover-reviewed')
            self.assertTrue(fact_values(snapshot)['water_source_present'])
            self.assertGreater(claim_asset_context(db,claim)['mapped_asset_coverage_percent'],0)
            geometry = max(claim.geometry_versions,key=lambda v:v.version).geometry
            db.add(FRAGeometryVersion(claim=claim,version=2,geometry=geometry,source='Updated survey',boundary_quality='estimated',created_by=claim.submitted_by))
            db.flush()
            changed = derive_facts(db,claim,CURRENT_FACT_VERSION,claim.submitted_by,'land-cover-stale')
            self.assertIsNone(fact_values(changed)['water_source_present'])

    def _fra_analysis_with_trees(self, number):
        with self.factory() as db:
            owner = db.scalar(select(User).where(User.display_name=='Alice'))
            holder = RightsHolder(display_name='Forest holder', holder_type='individual')
            db.add(holder); db.flush()
            claim = FRAClaim(claim_number=number, right_type='CFR', status='submitted', submitted_by=owner.id, rights_holder_id=holder.id)
            db.add(claim); db.flush()
            polygon = MultiPolygon([box(78.14,11.66,78.141,11.661)])
            db.add(FRAGeometryVersion(claim=claim, version=1, geometry=mapping(polygon), source='Test boundary', boundary_quality='estimated', created_by=owner.id))
            db.commit(); identifier = str(claim.id)
        analysis = self.alice.post(f'/api/fra/claims/{identifier}/land-cover', json={'start_date':'2026-01-01','end_date':'2026-01-30'}).json()
        self.process(analysis)
        with self.factory() as db:
            row = db.get(LandCoverAnalysis, uuid.UUID(analysis['id']))
            features = dict(row.features_json); first = features['features'][0]
            trees = {**first, 'properties': {**first['properties'], 'class_name': 'trees'}}
            built = {**first, 'properties': {**first['properties'], 'class_name': 'built_area'}}
            row.features_json = {**features, 'features': [*features['features'], trees, built]}
            db.commit()
        return analysis, self.alice.get('/api/land-cover/'+analysis['id']).json()

    def test_reviewer_can_explicitly_confirm_tree_cover_as_forest_cover(self):
        analysis, detail = self._fra_analysis_with_trees('TN-LC-TREES-1')
        response = self.staff.post('/api/land-cover/'+analysis['id']+'/review', json={
            'state':'verified', 'note':'Compared with field report and high-resolution imagery',
            'expected_revision':detail['revision'], 'confirmed_classes':['trees', 'built_area']})
        self.assertEqual(response.status_code, 200, response.text)
        with self.factory() as db:
            assets = {a.observed_value_json['asset_subtype']: a for a in db.scalars(select(AssetFeature))}
            self.assertEqual(assets['trees'].asset_class, 'forest_cover')
            self.assertEqual(assets['trees'].observed_value_json['class_mapping_basis'], 'reviewer_confirmed')
            self.assertEqual(assets['built_area'].asset_class, 'homestead')
            self.assertEqual(assets['water'].observed_value_json['class_mapping_basis'], 'automatic')

    def test_tree_cover_stays_unmapped_without_confirmation_and_invalid_confirmation_is_refused(self):
        analysis, detail = self._fra_analysis_with_trees('TN-LC-TREES-2')
        refused = self.staff.post('/api/land-cover/'+analysis['id']+'/review', json={
            'state':'rejected', 'note':'Cloud artefacts', 'expected_revision':detail['revision'], 'confirmed_classes':['trees']})
        self.assertEqual(refused.status_code, 409)
        invalid = self.staff.post('/api/land-cover/'+analysis['id']+'/review', json={
            'state':'verified', 'note':'x', 'expected_revision':detail['revision'], 'confirmed_classes':['water']})
        self.assertEqual(invalid.status_code, 422)
        detail = self.alice.get('/api/land-cover/'+analysis['id']).json()
        accepted = self.staff.post('/api/land-cover/'+analysis['id']+'/review', json={
            'state':'verified', 'note':'Checked imagery', 'expected_revision':detail['revision']})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        with self.factory() as db:
            trees = [a for a in db.scalars(select(AssetFeature)) if a.observed_value_json['asset_subtype'] == 'trees']
            self.assertEqual([(a.asset_class, a.observed_value_json['class_mapping_basis']) for a in trees],
                             [('other_asset', 'unmapped_class')])

    def test_batch_queue_and_monitoring_endpoints_are_staff_only_and_changes_follow_case_access(self):
        analysis, _detail = self._fra_analysis_with_trees('TN-LC-MONITOR-1')
        claim_id = analysis['target_id']
        self.assertEqual(self.alice.post('/api/fra/land-cover/batch', json={}).status_code, 403)
        self.assertEqual(self.alice.get('/api/fra/land-cover/monitoring').status_code, 403)
        queued = self.staff.post('/api/fra/land-cover/batch', json={'right_types': ['CFR']})
        self.assertEqual(queued.status_code, 202, queued.text)
        self.assertIn('batch_id', queued.json())
        overview = self.staff.get('/api/fra/land-cover/monitoring?right_type=CFR')
        self.assertEqual(overview.status_code, 200, overview.text)
        self.assertIn(claim_id, [item['claim_id'] for item in overview.json()['items']])
        own = self.alice.get(f'/api/fra/claims/{claim_id}/land-cover/changes')
        self.assertEqual(own.status_code, 200, own.text)
        self.assertEqual(own.json()['status'], 'insufficient_observations')
        self.assertEqual(self.staff.post('/api/fra/land-cover/batch', json={'right_types': ['XYZ']}).status_code, 422)

    def test_matching_quality_acquisition_is_required(self):
        _, _, analysis, _ = self.request()
        stac=SceneSearch()
        original=stac.search
        stac.search=lambda geometry,dates,collections,cloud: [] if collections==['sentinel-2-l2a'] else original(geometry,dates,collections,cloud)
        storage=MemoryStorage()
        with self.factory() as db:
            job=db.get(ProcessingJob,uuid.UUID(analysis['job_id']))
            result=run_analysis(db,job,stac=stac,predictor=PredictPixels(),storage=storage)
            self.assertEqual(result['status'],'insufficient_imagery')
            self.assertEqual(storage.values,{})

    def test_private_input_and_validity_artifacts_preserve_reproducibility(self):
        _, _, analysis, _ = self.request()
        storage=self.process(analysis)
        detail=self.alice.get('/api/land-cover/'+analysis['id']).json()
        with patch('app.api.land_cover_routes.create_storage',return_value=storage):
            response=self.alice.get(detail['artifacts']['input'])
            with MemoryFile(response.content) as memory:
                with memory.open() as raster:
                    self.assertEqual(raster.descriptions,BAND_KEYS)
                    self.assertEqual(raster.count,9)
                    self.assertTrue(np.all(raster.read()==1000))
            response=self.alice.get(detail['artifacts']['validity'])
            with MemoryFile(response.content) as memory:
                with memory.open() as raster:self.assertEqual(set(np.unique(raster.read(1))),{2})


class RasterContractTests(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec('torch'), 'Optional torch runtime required')
    def test_tiling_reports_completed_patches_and_cuda_failure_falls_back_to_cpu(self):
        import torch
        class TinyModel:
            def to(self,device):return self
            def __call__(self,x):return torch.zeros((1,9,*x.shape[2:]))
        predictor=DynamicWorldPredictor.__new__(DynamicWorldPredictor)
        predictor.model=TinyModel();predictor.device='cuda';predictor.runtime={'device':'cuda'}
        original_to=torch.Tensor.to
        def bounded_to(tensor,*args,**kwargs):
            if args and args[0]=='cuda':raise RuntimeError('Synthetic CUDA allocation failure')
            return original_to(tensor,*args,**kwargs)
        updates=[]
        with patch.object(torch.Tensor,'to',bounded_to):
            result=predictor.predict(np.ones((9,260,260),dtype='float32'),on_progress=lambda done,total:updates.append((done,total)))
        self.assertEqual(updates,[(1,4),(2,4),(3,4),(4,4)])
        self.assertEqual(predictor.runtime['device'],'cpu')
        self.assertEqual(predictor.runtime['fallback'],'cuda_inference_failed')
        self.assertEqual(result.shape,(9,260,260))
        np.testing.assert_allclose(result.sum(axis=0),1,atol=1e-6)

    def test_clouds_nodata_and_boundary_pixels_are_excluded_from_statistics(self):
        inside = np.ones((10,10),dtype=bool)
        valid = inside.copy(); valid[:5] = False
        probs = np.zeros((9,10,10),dtype='float32'); probs[0]=1
        geometry = mapping(MultiPolygon([box(78,11,79,12)]))
        profile = dict(driver='GTiff',width=10,height=10,crs='EPSG:4326',transform=from_bounds(78,11,79,12,10,10))
        labels, summary, features = summarize(probs,inside,valid,profile,geometry)
        self.assertEqual(summary['valid_pixels'],50)
        self.assertEqual(summary['classes'][0]['fraction'],1)
        self.assertTrue(np.all(labels[:5]==255))
        self.assertIsNone(summary['accuracy'])
        self.assertTrue(all(shape(f['geometry']).within(shape(geometry)) for f in features['features']))

    def test_asset_urls_are_allowlisted_and_only_public_sentinel_bucket_is_rewritten(self):
        allowed={'sentinel-s2-l1c.s3.amazonaws.com'}
        self.assertEqual(asset_url({'href':'s3://sentinel-s2-l1c/tiles/B02.jp2'},allowed_hosts=allowed),
                         'https://sentinel-s2-l1c.s3.amazonaws.com/tiles/B02.jp2')
        for url in ['http://127.0.0.1/key','s3://private-bucket/key','https://user:password@sentinel-s2-l1c.s3.amazonaws.com/key',
                    'https://sentinel-s2-l1c.s3.amazonaws.com/../private']:
            with self.subTest(url=url), self.assertRaises(LandCoverError):
                asset_url({'href':url},allowed_hosts=allowed)

    def test_reader_applies_radiometric_offset_and_cloud_mask_on_aligned_grid(self):
        data=np.full((256,256),1500,dtype='uint16')
        qa=np.full((128,128),4,dtype='uint8');qa[60:68,60:68]=9
        contents={}
        for key in [*BAND_KEYS,'scl']:
            is_qa=key=='scl'; values=qa if is_qa else data
            with MemoryFile() as memory:
                with memory.open(driver='GTiff',count=1,width=values.shape[1],height=values.shape[0],dtype=str(values.dtype),
                    crs='EPSG:32644',transform=from_origin(500000,1300000,20 if is_qa else 10,20 if is_qa else 10),nodata=0) as dst:
                    dst.write(values,1)
                contents[key]=memory.read()
        @contextmanager
        def opener(url):
            key=url.rsplit('/',1)[-1]
            with MemoryFile(contents[key]) as memory:
                with memory.open() as dataset:yield dataset
        assets={key:{'href':'https://sentinel-s2-l1c.s3.amazonaws.com/'+key,
            'raster:bands':[{'scale':.0001,'offset':-.1}]} for key in BAND_KEYS}
        quality={'href':'https://sentinel-s2-l1c.s3.amazonaws.com/scl'}
        geometry=transform_geom('EPSG:32644','EPSG:4326',mapping(MultiPolygon([box(501100,1298500,501500,1298900)])))
        reader=SentinelLandCoverReader(opener=opener)
        raw,inside,valid,profile=reader.read(assets,geometry,quality)
        np.testing.assert_allclose(raw[:,valid],500,atol=.001)
        self.assertLess(valid.sum(),inside.sum())
        self.assertEqual(abs(profile['transform'].a),10)
        with self.assertRaisesRegex(LandCoverError,'bounded'):
            SentinelLandCoverReader(opener=opener,max_pixels=1).read(assets,geometry,quality)

    @unittest.skipUnless(importlib.util.find_spec('torch') and weights_ready('models/dynamic_world.pt'),
                         'Optional real model smoke test requires torch and installed checksum-verified weights.')
    def test_real_pretrained_weights_produce_finite_probabilities(self):
        probabilities=DynamicWorldPredictor('models/dynamic_world.pt').predict(np.full((9,8,9),1500,dtype='float32'))
        self.assertEqual(probabilities.shape,(9,8,9))
        np.testing.assert_allclose(probabilities.sum(axis=0),1,atol=1e-6)
        self.assertTrue(np.isfinite(probabilities).all())
