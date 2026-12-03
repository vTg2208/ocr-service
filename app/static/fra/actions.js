/* Full staff task population with pagination; counts are never page lengths. */
(() => {
  const host=document.getElementById('staffActionQueue');
  if(!host)return;
  const queue=host.closest('details') || host;
  const el=(tag,text)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;return n;};
  let offset=0,category='',version=0;
  const categories=['plot_reviews','mapping_requests','ticket_replies','archive_review','intake_triage','claims_review','spatial_disposition','processing_failures','analysis_failures','satellite_review','unverified_observations','referrals'];
  const select=el('select');select.setAttribute('aria-label','Task category');select.add(new Option('All pending actions',''));
  categories.forEach(key=>select.add(new Option(key.replaceAll('_',' '),key)));
  const summary=el('p'),scope=el('p'),list=el('ol'),previous=el('button','Previous'),next=el('button','Next'),refresh=el('button','Refresh actions');
  summary.setAttribute('role','status');host.append(select,refresh,scope,summary,list,previous,next);
  async function load(){
    const current=++version;const query=new URLSearchParams({offset:String(offset),limit:'25'});
    if(category)query.set('category',category);
    ['district','block','village'].forEach(key=>{const value=document.getElementById('context'+key[0].toUpperCase()+key.slice(1))?.value;if(value)query.set(key,value);});
    try{
      const data=await FRAApi.request('/api/fra/dashboard/actions?'+query);
      if(current!==version)return;
      scope.textContent=data.scope_note;
      summary.textContent=`${data.total} pending actions · ${data.total?offset+1:0}–${Math.min(offset+data.limit,data.total)} shown`;
      for(const option of select.options){if(option.value)option.textContent=`${option.value.replaceAll('_',' ')} (${data.counts[option.value]||0})`;}
      list.replaceChildren();
      data.items.forEach(item=>{
        const row=el('li');row.append(el('strong',item.reference||'Work item'),el('p',`${item.category.replaceAll('_',' ')} · ${item.status||'pending'} · ${item.reason||''}`));
        const link=el('a','Open responsible workspace');link.href=item.workspace;row.append(link);
        if(item.analysis_endpoint&&['satellite_review','analysis_failures'].includes(item.category)){
          const button=el('button','Open satellite analysis');button.dataset.landCoverEndpoint=item.analysis_endpoint;row.append(button);
        }
        list.append(row);
      });
      previous.disabled=offset===0;next.disabled=offset+data.limit>=data.total;
    }catch(error){if(current!==version)return;if(error.status===403){queue.hidden=true;}else summary.textContent=error.message;}
  }
  select.onchange=()=>{category=select.value;offset=0;load();};
  previous.onclick=()=>{offset=Math.max(0,offset-25);load();};next.onclick=()=>{offset+=25;load();};refresh.onclick=load;
  document.addEventListener('fra:section',event=>{if(event.detail.section==='dashboard')load();});
  document.addEventListener('fra:context',()=>{offset=0;load();});
  document.addEventListener('land-cover:reviewed',load);
  setInterval(()=>{if(!document.hidden&&!document.getElementById('dashboardPanel').hidden)load();},30000);
  load();
})();
