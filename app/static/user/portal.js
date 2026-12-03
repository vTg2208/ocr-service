/* Shared read models: no synthetic numbers or hardcoded eligibility in the UI. */
(() => {
  const $=(id)=>document.getElementById(id);
  const panels={dashboard:'dashboardSection',profile:'profileSection',atlas:'atlasSection',schemes:'schemesSection',tickets:'ticketsSection',saved:'savedSection',map:'mapSection',documents:'documentsSection'};
  const headings = {
    dashboard: ['Your dashboard', 'Find community updates, check your plot reviews, and ask for help.'],
    profile: ['Your profile', 'Add your details so staff can contact you about your plot.'],
    atlas: ['Community Atlas', 'Explore plot boundaries shared by community members and approved by staff.'],
    schemes: ['Schemes and resources', 'Browse published schemes and staff-verified observations.'],
    tickets: ['Help requests', 'Ask for help, attach documents, and follow staff replies.'],
    saved: ['Your plots and submissions', 'Open saved drafts, check review progress, and read feedback.'],
    map: ['Map your plot', 'Mark the corners, check for overlaps, and submit your boundary for review.'],
    documents: ['Submit a land document', 'Staff can map your boundary and post updates here.'],
  };
  let otpChallenge=null;let section='dashboard',profile=null,selectedTicket=null,atlasMap=null,atlasLayer=null,atlasCoverLayers=[],submissions=[],profileBusy=false;
  const gates={};const gate=(key)=>{gates[key]=(gates[key]||0)+1;const id=gates[key];return()=>gates[key]===id;};
  const say=(text,error=false)=>{$('status').textContent=text;$('status').dataset.error=String(error);};
  const el=(tag,text,cls)=>{const node=document.createElement(tag);if(text!=null)node.textContent=String(text);if(cls)node.className=cls;return node;};
  const empty=(host,text)=>{host.replaceChildren(el('p',text,'muted empty-copy'));};
  function card(host,title,text,meta){const item=el('article',null,'feed-item');item.append(el('h3',title),el('p',text));if(meta)item.append(el('small',meta,'muted'));host.append(item);return item;}
  function ensureAnalysisPanels(){
    // A previously cached HTML shell can load a newer revalidated script.
    // Restore additive widgets without breaking the rest of the workspace.
    if(!$('dashboardAnalyses')){
      const anchor=$('dashboardResources');
      if(anchor?.parentElement){const section=el('section',null,'portal-card'),host=el('div');host.id='dashboardAnalyses';section.append(el('h2','My satellite analyses'),host);anchor.parentElement.after(section);}
    }
    if(!$('atlasAnalysisControls')){
      const anchor=$('atlasLegend');
      if(anchor){const host=el('section');host.id='atlasAnalysisControls';host.setAttribute('aria-label','Private plot land-cover overlays');anchor.after(host);}
    }
  }
  ensureAnalysisPanels();
  function renderPublications(host,items,assistance=false){host.replaceChildren();if(!items.length){empty(host,'No published updates are available yet.');return;}items.forEach((p)=>{const item=card(host,p.title,p.body,`${p.synthetic?'Synthetic example · ':''}${p.availability==='upcoming'?'Upcoming · ':''}${p.district||'All locations'}`);if(p.starts_at)item.append(el('p',`Starts ${new Date(p.starts_at).toLocaleDateString('en-IN',{day:'2-digit',month:'short',year:'numeric'})}`,'muted'));if(p.source_url){const a=el('a','View source');a.href=p.source_url;a.target='_blank';a.rel='noopener noreferrer';item.append(a);}if(assistance){const b=el('button','Ask for assistance','secondary-action');b.onclick=()=>{location.hash='tickets';$('ticketForm').elements.category.value='scheme_assistance';$('ticketScheme').value=p.id;$('ticketForm').elements.subject.value=`Assistance: ${p.title}`.slice(0,180);};item.append(b);}});}
  function renderResources(host,items){host.replaceChildren();if(!items.length){empty(host,'Not assessed yet. Verified observations will appear here when staff record them.');return;}items.forEach((r)=>card(host,r.name,r.description,`${r.synthetic?'Synthetic example · ':''}${r.source} · ${new Date(r.observed_at).toLocaleDateString('en-IN',{day:'2-digit',month:'short',year:'numeric'})}`));}
  function renderSubmissions(){const host=$('submissionList');host.replaceChildren();if(!submissions.length)empty(host,'You have not submitted a boundary for review. Saved drafts remain private.');submissions.forEach((s)=>card(host,s.name,`${s.status.replaceAll('_',' ')} · plot revision ${s.plot_revision}`,s.review_note||'Awaiting staff review'));updateSubmissionState();}
  function updateSubmissionState(){const draft=window.UserPlotMap?.getDraft();if(!draft?.saved){$('submissionState').textContent='Save your draft before submitting. It remains private until approved.';return;}const s=submissions.find((s)=>s.plot_id===draft.saved.id&&s.plot_revision===draft.saved.revision);$('submissionState').textContent=s?`${s.status.replaceAll('_',' ')}${s.review_note?': '+s.review_note:''}`:'This saved revision has not been submitted.';if(s)$('submitPlot').disabled=true;}
  async function loadDashboard(){const current=gate('dashboard');try{const data=await FRAApi.request('/api/user/dashboard');if(!current())return;profile=data.profile;renderVerification();submissions=data.submissions;$('completionText').textContent=`${profile.completion_percent}% complete. ${profile.missing_steps.length?'Still to add: '+profile.missing_steps.map(s=>s==='land_record'?'plot or land document':s.replaceAll('_',' ')).join(', ')+'.':'Your profile essentials are complete.'}`;$('profileProgress').value=profile.completion_percent;$('profileCompletionPrompt').hidden=profile.completion_percent>=100;const metrics=$('dashboardMetrics');metrics.replaceChildren();Object.entries(data.counts).forEach(([key,value])=>{const box=el('div',null,'metric-tile');box.append(el('strong',value),el('span',key.replaceAll('_',' ')));metrics.append(box);});renderPublications($('dashboardAnnouncements'),data.announcements);renderPublications($('dashboardSchemes'),data.schemes);renderResources($('dashboardResources'),data.resources);const updates=$('dashboardUpdates');updates.replaceChildren();data.submissions.slice(0,3).forEach(s=>card(updates,s.name,s.status.replaceAll('_',' '),s.review_note));data.tickets.slice(0,3).forEach(t=>{const item=card(updates,t.subject,t.latest_reply,`${t.status.replaceAll('_',' ')} · ${t.latest_reply_role==='user'?'Your message':'Staff reply'}`);const b=el('button','Open conversation','text-action');b.onclick=()=>{location.hash='tickets';openTicket(t.id);};item.append(b);});if(!updates.children.length)empty(updates,'Your submission reviews and staff replies will appear here.');renderWorkflows(data.plot_workflows||[],data.tickets);renderDashboardAnalyses(data.plot_workflows||[]);renderSubmissions();}catch(e){if(e.status===401)location.assign('/login');else say(e.message,true);}}
  async function loadProfile(){if(profileBusy)return;const current=gate('profile');try{profile=await FRAApi.request('/api/user/profile');if(!current())return;for(const [name,value]of Object.entries(profile)){const input=$('profileForm').elements.namedItem(name);if(input){if(input.type==='checkbox')input.checked=value;else input.value=value;}}renderVerification();}catch(e){say(e.message,true);}}
  async function loadAtlas(){const current=gate('atlas');try{const data=await FRAApi.request('/api/user/atlas');if(!current())return;document.dispatchEvent(new CustomEvent('user:atlas-data',{detail:data}));if(typeof L!=='undefined'&&!atlasMap){atlasMap=L.map('communityMap').setView([11.6643,78.1460],8);L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',{maxZoom:19,attribution:'© OpenStreetMap contributors'}).addTo(atlasMap);atlasLayer=L.geoJSON(null,{style:f=>({color:f.properties.color,fillOpacity:.27,weight:2}),onEachFeature:(f,l)=>{const label=el('span',f.properties.label);l.bindTooltip(label,{permanent:true,direction:'center'});const popup=el('div');popup.append(el('strong',f.properties.label),el('p',`${f.properties.name} · ${f.properties.village}`),el('small','Staff-approved mapping; not a legal title'));l.bindPopup(popup);}}).addTo(atlasMap);}if(atlasLayer){atlasLayer.clearLayers();atlasLayer.addData(data);renderAtlasAnalysis(data);if(section==='atlas'){atlasMap.invalidateSize();if(data.features.length)atlasMap.fitBounds(atlasLayer.getBounds(),{padding:[24,24],maxZoom:15});}}$('atlasSummary').textContent=`${data.features.length} approved ${data.features.length===1?'boundary':'boundaries'} shared with the community.`;const legend=$('atlasLegend');legend.replaceChildren();data.features.forEach(f=>{const chip=el('span',`${f.properties.label}${f.properties.is_mine?' · yours':''}`,'legend-chip');chip.style.borderLeftColor=f.properties.color;legend.append(chip);});}catch(e){say(e.message,true);}}
  async function loadSchemes(){const current=gate('schemes');try{const [pub,res]=await Promise.all([FRAApi.request('/api/user/publications?kind=scheme'),FRAApi.request('/api/user/resources')]);if(!current())return;renderPublications($('schemeList'),pub.items,true);renderResources($('resourceList'),res.items);const select=$('ticketScheme'),value=select.value;select.replaceChildren(new Option('No scheme selected',''));pub.items.forEach(p=>select.add(new Option(p.title,p.id)));select.value=[...select.options].some(o=>o.value===value)?value:'';}catch(e){say(e.message,true);}}
  async function loadTicketChoices(){try{const data=await FRAApi.request('/api/user/plots');const select=$('ticketPlot'),value=select.value;select.replaceChildren(new Option('No plot selected',''));data.items.forEach(p=>select.add(new Option(p.name,p.id)));select.value=[...select.options].some(o=>o.value===value)?value:'';}catch(e){say(e.message,true);}}
  async function loadTickets(){const current=gate('tickets');try{const data=await FRAApi.request('/api/user/tickets');if(!current())return;const host=$('ticketList');host.replaceChildren();if(!data.items.length)empty(host,'No help requests yet. Create one above when you need support.');data.items.forEach(t=>{const b=el('button',`${t.subject} · ${t.status.replaceAll('_',' ')}`,'ticket-list-button');b.onclick=()=>openTicket(t.id);host.append(b);});if(selectedTicket)await openTicket(selectedTicket.id);}catch(e){say(e.message,true);}}
  async function openTicket(id){const current=gate('ticketDetail');try{const t=await FRAApi.request(`/api/user/tickets/${id}`);if(!current())return;selectedTicket=t;$('ticketTitle').textContent=t.subject;$('ticketState').textContent=t.status.replaceAll('_',' ');const host=$('ticketMessages');host.replaceChildren();t.messages.forEach(m=>card(host,m.author_role==='user'?'You':'Registry staff',m.body,new Date(m.created_at).toLocaleString('en-IN')));const files=$('ticketAttachments');files.replaceChildren();t.attachments.forEach(a=>{const link=el('a',a.filename);link.href=a.download_url;files.append(link);});$('ticketReplyForm').hidden=false;$('ticketFileForm').hidden=false;}catch(e){say(e.message,true);}}
  function navigate(hash){const requested=String(hash).replace('#','')||'dashboard';section=panels[requested]?requested:'dashboard';for(const [key,id]of Object.entries(panels))$(id).hidden=key!==section;document.querySelectorAll('[data-user-section]').forEach(a=>{const active=a.dataset.userSection===section||(['map','documents'].includes(section)&&a.dataset.userSection==='saved');a.classList.toggle('active',active);if(active)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});$('pageTitle').textContent=headings[section][0];$('pageSubtitle').textContent=headings[section][1];if(section==='profile')loadProfile();if(section==='atlas'){requestAnimationFrame(()=>atlasMap?.invalidateSize());loadAtlas();}if(section==='schemes')loadSchemes();if(section==='tickets'){loadTickets();loadTicketChoices();loadSchemes();}if(section==='saved'){loadDashboard();window.UserPlotMap?.refresh();}if(section==='map'){requestAnimationFrame(()=>window.UserPlotMap?.invalidate());loadAtlas();}if(section==='dashboard')loadDashboard();}

  function appendAnalysisSummary(host,w){
    const progress=w.analysis_progress||{};
    host.append(el('p',`${(progress.stage||w.analysis_status||'not requested').replaceAll('_',' ')} · ${progress.percent||0}% · ${w.analysis_review_state||'unverified'}`));
    const bar=el('progress');bar.max=100;bar.value=progress.percent||0;bar.setAttribute('aria-label','Analysis progress');host.append(bar);
    if(progress.total_patches)host.append(el('p',`${progress.completed_patches||0} / ${progress.total_patches} patches processed`));
    const summary=w.analysis_summary||{};
    if(summary.valid_fraction!=null)host.append(el('p',`${(summary.valid_fraction*100).toFixed(1)}% usable coverage; clouds and missing pixels remain unknown.`));
    if(w.analysis_acquired_at)host.append(el('p',`Imagery: ${new Date(w.analysis_acquired_at).toLocaleDateString('en-IN')}`));
    (summary.classes||[]).filter(row=>row.pixels>0).forEach(row=>host.append(el('p',`${row.class_name.replaceAll('_',' ')}: ${Math.round(row.estimated_area_sqm).toLocaleString('en-IN')} m² (estimate)`)));
    host.append(el('small','Supporting satellite evidence; staff review is separate from plot approval.'));
  }
  function renderDashboardAnalyses(workflows){
    const host=$('dashboardAnalyses');if(!host)return;host.replaceChildren();
    const rows=workflows.filter(w=>w.analysis_id);
    if(!rows.length)empty(host,'Analysis starts automatically when staff approve a submitted boundary.');
    rows.forEach(w=>{const item=card(host,w.name,`Approved revision ${w.approved_revision}`,w.analysis_note);appendAnalysisSummary(item,w);const button=el('button','Open analysis','secondary-action');button.dataset.landCoverEndpoint=`/api/user/plots/${w.plot_id}/land-cover`;item.append(button);});
  }
  function renderAtlasAnalysis(data){
    atlasCoverLayers.forEach(layer=>atlasMap.removeLayer(layer));atlasCoverLayers=[];
    const host=$('atlasAnalysisControls');if(!host)return;host.replaceChildren();
    data.features.filter(f=>f.properties.analysis).forEach(feature=>{
      const a=feature.properties.analysis,p=feature.properties;
      const item=card(host,p.name,`${a.state.replaceAll('_',' ')} · ${a.review_state}`, a.provenance.synthetic?'SYNTHETIC TEST DATA: browser overlay fixture.':'Satellite observations are private to the owner and staff.');
      if(a.features?.features?.length){
        const toggle=el('input');toggle.type='checkbox';toggle.checked=true;
        const label=el('label',` Show land cover for ${p.name}`);label.prepend(toggle);item.append(label);
        const cover=L.geoJSON(a.features,{style:f=>({color:f.properties.color,weight:1,fillOpacity:.6}),onEachFeature:(f,l)=>l.bindTooltip(el('span',`${f.properties.class_name.replaceAll('_',' ')} · ${a.review_state}`))}).addTo(atlasMap);
        atlasCoverLayers.push(cover);toggle.onchange=()=>toggle.checked?cover.addTo(atlasMap):atlasMap.removeLayer(cover);
        const legend=el('div',null,'atlas-legend');
        (a.summary.classes||[]).filter(row=>row.pixels>0).forEach(row=>{const chip=el('span',`${row.class_name.replaceAll('_',' ')} · ${Math.round(row.estimated_area_sqm)} m²`,'legend-chip');chip.style.borderLeftColor=row.color;legend.append(chip);});item.append(legend);
      }
      if(a.summary.valid_fraction!=null)item.append(el('p',`${(a.summary.valid_fraction*100).toFixed(1)}% usable coverage; remaining area unknown.`));
      if(a.provenance.acquired_at)item.append(el('p',`Imagery: ${new Date(a.provenance.acquired_at).toLocaleDateString('en-IN')}`));
      const button=el('button','Analysis and source details','secondary-action');button.dataset.landCoverEndpoint=`/api/user/plots/${p.plot_id}/land-cover`;item.append(button);
    });
  }
  function renderWorkflows(workflows,tickets){
    const host=$('plotWorkflowList');host.replaceChildren();const profileHost=$('profilePlotStatus');profileHost.replaceChildren();
    if(!workflows.length)empty(host,'No mapped plots yet. Map one yourself or upload a document for staff.');
    workflows.forEach(w=>{const item=card(host,w.name,`Revision ${w.plot_revision}${w.atlas_visible?' · Visible in Atlas (approved revision '+w.approved_revision+')':' · Private until approved'}`,w.review_note);
      const timeline=el('ol',null,'plot-timeline');timeline.setAttribute('aria-label','Plot progress');
      w.steps.forEach(step=>{const li=el('li',null,step.state);li.append(el('strong',step.label));if(step.at)li.append(el('small',new Date(step.at).toLocaleDateString('en-IN',{day:'2-digit',month:'short',year:'numeric'})));if(step.state==='current')li.setAttribute('aria-current','step');timeline.append(li);});item.append(timeline);
      if(w.status==='approved')item.append(el('p',w.analysis_note,'muted'));
      if(w.analysis_id)appendAnalysisSummary(item,w);
      if(w.atlas_visible){const analyse=el('button','Satellite land cover','secondary-action');analyse.type='button';analyse.dataset.landCoverEndpoint=`/api/user/plots/${w.plot_id}/land-cover`;item.append(analyse);}
      const link=el('a',w.atlas_visible?'View in Atlas':'Open plot','secondary-action');link.href=w.atlas_visible?'#atlas':'#map';if(!w.atlas_visible)link.onclick=async event=>{event.preventDefault();try{const plot=await FRAApi.request(`/api/user/plots/${w.plot_id}`);window.UserPlotMap?.open?.(plot);}catch(error){say(error.message,true);}};item.append(link);
      card(profileHost,w.name,w.status.replaceAll('_',' '),w.review_note);
    });
    const requests=$('documentRequestList');requests.replaceChildren();const docs=tickets.filter(t=>t.category==='plot_mapping');
    if(!docs.length)empty(requests,'No document mapping requests.');docs.forEach(t=>{const item=card(requests,t.subject,t.plot_id?'Mapped by staff · follow the plot above':'Awaiting staff mapping',t.latest_reply);const b=el('button','Open conversation','secondary-action');b.onclick=()=>{location.hash='tickets';openTicket(t.id);};item.append(b);});
  }
  $('plotDocumentForm').onsubmit=async event=>{event.preventDefault();const form=event.currentTarget,b=form.querySelector('button');b.disabled=true;
    try{const t=await FRAApi.request('/api/user/plot-requests',{method:'POST',body:new FormData(form)});form.reset();selectedTicket=t;location.hash='tickets';await openTicket(t.id);await loadTickets();await loadDashboard();say('Document submitted to staff. Follow their replies in this conversation.');}
    catch(e){say(e.message,true);}finally{b.disabled=false;}};
  window.UserPortal={navigate};window.addEventListener('hashchange',()=>navigate(location.hash));
  $('profileForm').onsubmit=async(event)=>{event.preventDefault();if(profileBusy)return;profileBusy=true;const form=event.currentTarget,b=form.querySelector('button');b.disabled=true;const data=Object.fromEntries(new FormData(form));data.share_label=form.elements.share_label.checked;data.expected_revision=profile?.revision??0;try{profile=await FRAApi.request('/api/user/profile',FRAApi.json('PUT',data));$('userName').textContent=profile.display_name;otpChallenge=null;$('otpForm').hidden=true;renderVerification();say('Profile saved. You can add or submit your plot whenever you’re ready.');await loadDashboard();}catch(e){say(e.message,true);}finally{profileBusy=false;b.disabled=false;}};
  function renderVerification(){
    const verifiedLabel=channel=>profile?.[channel+'_verified']?(profile[channel+'_verification_method']==='development_terminal'?'Verified (development)':'Verified'):'Not verified';
    $('emailVerificationState').textContent=profile?.email ? `Email: ${verifiedLabel('email')}` : 'No email saved';
    $('phoneVerificationState').textContent=profile?.phone ? `Phone: ${verifiedLabel('phone')}` : 'No phone saved';
    $('requestEmailOTP').disabled=!profile?.email || !!profile?.email_verified;
    $('requestPhoneOTP').disabled=!profile?.phone || !!profile?.phone_verified;
  }
  async function requestOTP(channel){const typed=$('profileForm').elements.namedItem(channel).value.trim();if((channel==='email'?typed.toLowerCase():typed)!==profile?.[channel]){$('otpStatus').textContent='Save your updated contact details before requesting a code.';return;}const button=$(channel==='email'?'requestEmailOTP':'requestPhoneOTP');button.disabled=true;
    try{otpChallenge=await FRAApi.request('/api/user/profile/otp/request',FRAApi.json('POST',{channel}));$('otpForm').hidden=false;$('otpCode').value='';$('otpLabel').textContent=`Enter the six-digit ${channel} code`;$('otpStatus').textContent=otpChallenge.delivery==='development_terminal'?'Development code printed in the API terminal. Expires in five minutes.':`Code sent to your saved ${channel}. Expires in five minutes.`;$('otpCode').focus();}
    catch(error){$('otpStatus').textContent=error.message;}finally{renderVerification();}}
  $('requestEmailOTP').onclick=()=>requestOTP('email');$('requestPhoneOTP').onclick=()=>requestOTP('phone');
  $('otpForm').onsubmit=async(event)=>{event.preventDefault();if(!otpChallenge)return;const b=event.currentTarget.querySelector('button');b.disabled=true;
    try{await FRAApi.request('/api/user/profile/otp/verify',FRAApi.json('POST',{channel:otpChallenge.channel,challenge_id:otpChallenge.challenge_id,code:$('otpCode').value}));otpChallenge=null;$('otpForm').hidden=true;await loadProfile();await loadDashboard();$('otpStatus').textContent='Contact verified and saved.';}
    catch(error){$('otpStatus').textContent=error.message;}finally{b.disabled=false;}};
  $('checkOverlap').onclick=async()=>{const draft=window.UserPlotMap?.getDraft();if(!draft?.closed)return;const boundaryKey=JSON.stringify(draft.points);const b=$('checkOverlap');b.disabled=true;try{const data=await FRAApi.request('/api/user/overlap-check'+(draft.saved?'?plot_id='+draft.saved.id:''),FRAApi.json('POST',{name:$('plotName').value.trim()||'Draft plot',coordinates:draft.points}));if(JSON.stringify(window.UserPlotMap.getDraft().points)!==boundaryKey){say('Boundary changed during the check. Run the overlap check again.');return;}$('overlapResult').textContent=data.items.length?data.items.map(f=>`${f.label}: ${f.overlap_sqm.toLocaleString('en-IN')} m² (${f.candidate_overlap_percent}%)`).join('; '):'No area overlaps with currently approved community boundaries.';window.UserPlotMap.showOverlaps({type:'FeatureCollection',features:data.items.map(f=>({type:'Feature',geometry:f.geometry,properties:{}}))});}catch(e){say(e.message,true);}finally{b.disabled=false;}};
  $('submitPlot').onclick=async()=>{const draft=window.UserPlotMap?.getDraft();if(!draft?.saved||draft.dirty)return;if(!confirm('Submit this saved boundary for staff review? It will appear in the shared Atlas only after approval.'))return;const b=$('submitPlot');b.disabled=true;try{await FRAApi.request(`/api/user/plots/${draft.saved.id}/submit`,FRAApi.json('POST',{expected_revision:draft.saved.revision}));say('Boundary submitted. Staff review status is available in My plots.');await loadDashboard();}catch(e){say(e.message,true);b.disabled=false;}};
  $('ticketForm').onsubmit=async(event)=>{event.preventDefault();const form=event.currentTarget,b=form.querySelector('button');b.disabled=true;const data=Object.fromEntries(new FormData(form));data.plot_id=data.plot_id||null;data.scheme_id=data.scheme_id||null;try{const t=await FRAApi.request('/api/user/tickets',FRAApi.json('POST',data));form.reset();selectedTicket=t;await loadTickets();say('Request sent. You can add supporting documents below.');}catch(e){say(e.message,true);}finally{b.disabled=false;}};
  $('ticketReplyForm').onsubmit=async(event)=>{event.preventDefault();if(!selectedTicket)return;const form=event.currentTarget,b=form.querySelector('button');b.disabled=true;try{selectedTicket=await FRAApi.request(`/api/user/tickets/${selectedTicket.id}/messages`,FRAApi.json('POST',{message:form.elements.message.value,expected_revision:selectedTicket.revision}));form.reset();await loadTickets();say('Reply sent.');}catch(e){say(e.message,true);}finally{b.disabled=false;}};
  $('ticketFileForm').onsubmit=async(event)=>{event.preventDefault();if(!selectedTicket)return;const form=event.currentTarget,b=form.querySelector('button');b.disabled=true;const data=new FormData(form);data.append('expected_revision',selectedTicket.revision);try{selectedTicket=await FRAApi.request(`/api/community/tickets/${selectedTicket.id}/attachments`,{method:'POST',body:data});form.reset();await openTicket(selectedTicket.id);say('Document attached securely.');}catch(e){say(e.message,true);}finally{b.disabled=false;}};
  $('refreshAtlas').onclick=()=>{say('');loadAtlas();};$('refreshPortal').onclick=()=>{say('');navigate(location.hash);};
  document.addEventListener('user:plot-state',updateSubmissionState);document.addEventListener('user:plot-saved',()=>{loadDashboard();loadTicketChoices();});
  const refresh=()=>{if(document.hidden||profileBusy)return;loadDashboard();if(section==='atlas'||section==='map')loadAtlas();if(section==='tickets')loadTickets();if(section==='schemes')loadSchemes();if(section==='saved')window.UserPlotMap?.refresh();};
  setInterval(refresh,30000);window.addEventListener('focus',refresh);navigate(location.hash||'#dashboard');loadSchemes();
})();
