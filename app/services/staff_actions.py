"""Complete, paginated action lists using the existing registry-wide staff role."""
from collections import Counter
from datetime import timedelta
from sqlalchemy import select
from app.db.community_models import PlotSubmission, SupportTicket, TicketMessage
from app.db.fra_completion_models import ProcessingJob, DSSReferral
from app.db.fra_models import DSSRecommendation, FRAClaim
from app.db.land_cover_models import LandCoverAnalysis
from app.db.models import utcnow
from app.services.community_portal import utc
from app.services.fra_dashboards import verifier_dashboard
from app.services.fra_locations import claim_location, location_matches


def action_queue(db, *, category=None, offset=0, limit=25, district=None, block=None, village=None):
    scope=dict(district=district,block=block,village=village)
    verifier=verifier_dashboard(db,**scope,queue_limit=None)
    rows=[]
    for key, items in verifier['queues'].items():
        rows.extend({**item,'category':key,'id':item.get('record_id') or item.get('claim_id') or item.get('job_id') or str(index)} for index,item in enumerate(items))
    # Community records have no authoritative district/block assignment. Keep
    # their registry-wide scope explicit instead of silently dropping tasks.
    submissions={s.id:s for s in db.scalars(select(PlotSubmission).order_by(PlotSubmission.created_at,PlotSubmission.id))}
    def plot_row(s,kind,reason):
        return {'category':kind,'id':str(s.id),'reference':s.name,'status':s.status,'reason':reason,
            'workspace':f'/staff-services?submission={s.id}','scope':'registry-wide community',
            'analysis_endpoint':f'/api/staff/portal/submissions/{s.id}/land-cover'}
    for s in submissions.values():
        if s.status in {'submitted','under_review'}:
            rows.append(plot_row(s,'plot_reviews','Submitted boundary awaits staff review'))
    for ticket in db.scalars(select(SupportTicket).where(SupportTicket.status.notin_(['resolved','closed'])).order_by(SupportTicket.created_at,SupportTicket.id)):
        latest=db.scalar(select(TicketMessage).where(TicketMessage.ticket_id==ticket.id).order_by(TicketMessage.created_at.desc(),TicketMessage.id.desc()).limit(1))
        mapping=ticket.category=='plot_mapping' and ticket.plot_id is None
        if mapping or (latest and latest.author_role=='user'):
            rows.append({'category':'mapping_requests' if mapping else 'ticket_replies','id':str(ticket.id),
                'reference':ticket.subject,'status':ticket.status,'reason':'Mapping assistance requested' if mapping else 'Owner is awaiting a staff reply',
                'workspace':f'/staff-services?ticket={ticket.id}','scope':'registry-wide community'})
    cutoff=utcnow()-timedelta(hours=1)
    for analysis in db.scalars(select(LandCoverAnalysis).order_by(LandCoverAnalysis.created_at,LandCoverAnalysis.id)):
        if analysis.target_type!='plot_submission':
            claim=db.get(FRAClaim,analysis.target_id)
            if claim is None or not location_matches(claim_location(claim),**scope):continue
            from app.services.land_cover import current_target
            from app.services.land_cover_raster import LandCoverError
            try:current_target(db,analysis)
            except LandCoverError:continue
            row={'reference':claim.claim_number,'workspace':'/fra#cases','id':str(analysis.id),
                'analysis_endpoint':f'/api/fra/claims/{claim.id}/land-cover'}
        else:
            s=submissions.get(analysis.target_id)
            if not s or s.status!='approved':continue
            row=plot_row(s,'satellite_review','Satellite evidence awaits verification')
            row['id']=str(analysis.id)
        job=db.get(ProcessingJob,analysis.processing_job_id)
        if analysis.state=='completed' and analysis.review_state=='unverified':
            rows.append({**row,'category':'satellite_review','status':'unverified','reason':'Completed segmentation awaits satellite review'})
        # FRA failures already appear in verifier.processing_failures.
        if analysis.target_type=='plot_submission' and job and (job.state in {'failed','quarantined'} or
            (job.state in {'queued','running'} and utc(job.created_at)<cutoff)):
            rows.append({**row,'category':'analysis_failures','status':job.state,'job_id':str(job.id),'reason':'Analysis failed or has been pending for over one hour'})
    for referral,claim in db.execute(select(DSSReferral,FRAClaim).join(DSSRecommendation,DSSReferral.recommendation_id==DSSRecommendation.id)
        .join(FRAClaim,DSSRecommendation.claim_id==FRAClaim.id).where(DSSReferral.status.notin_(['completed','closed','rejected','withdrawn'])).order_by(DSSReferral.created_at,DSSReferral.id)):
        if location_matches(claim_location(claim),**scope):
            rows.append({'category':'referrals','id':str(referral.id),'reference':claim.claim_number,'status':referral.status,
                'reason':f'Departmental referral: {referral.department}','workspace':'/fra#planner'})
    counts=dict(Counter(row['category'] for row in rows))
    if category:rows=[row for row in rows if row['category']==category]
    return {'items':rows[offset:offset+limit],'total':len(rows),'counts':counts,'offset':offset,'limit':limit,
        'scope_note':'FRA tasks follow the selected location filters and, for district-scoped reviewers, their assigned jurisdiction. Community portal tasks (plot submissions, tickets) are registry-wide.'}
