const FRAMonitoringUI = (() => {
  const LABELS = { alert: 'Change alert', stable: 'Stable', insufficient_observations: 'Needs a second observation', low_clear_coverage: 'Too cloudy to compare', no_boundary: 'No mapped boundary' };
  function statusLabel(status) { return LABELS[status] || String(status || '').replaceAll('_', ' '); }
  function itemView(item = {}) {
    const observations = item.observations || [];
    const span = observations.length >= 2 ? `${observations[0].acquired_at} → ${observations.at(-1).acquired_at}` : `${observations.length} observation${observations.length === 1 ? '' : 's'}`;
    return {
      title: `${item.claim_number || 'FRA case'} · ${item.right_type || ''}`.trim(),
      status: statusLabel(item.status),
      span,
      alerts: (item.alerts || []).map((alert) => `${alert.message}${alert.verified_observations ? '' : ' (at least one observation not yet reviewed)'}`),
    };
  }
  function batchMessage(report = {}) {
    return `${report.queued || 0} analyses queued, ${report.reused || 0} already requested, ${report.skipped_recent || 0} analysed recently, ${report.skipped_no_boundary || 0} without a mapped boundary. The worker processes them in the background.`;
  }
  return { batchMessage, itemView, statusLabel };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = FRAMonitoringUI;

if (typeof document !== 'undefined') (() => {
  const list = document.querySelector('#cfrMonitoringList'); if (!list) return;
  const status = document.querySelector('#monitoringStatus'); const batch = document.querySelector('#assetBatchLandCover'); const requests = FRAApi.requestGate(); let loaded = false;
  async function load() {
    const current = requests.begin(); const context = FRAApi.contextQuery();
    try {
      const data = await FRAApi.request(`/api/fra/land-cover/monitoring?right_type=CFR${context ? `&${context}` : ''}`);
      if (!current()) return; list.replaceChildren(); loaded = true;
      const summary = data.summary || {}; status.textContent = `${summary.alert || 0} CFR areas with change alerts · ${summary.stable || 0} stable · ${summary.insufficient_observations || 0} awaiting a second observation. ${data.disclaimer || ''}`;
      (data.items || []).forEach((item) => {
        const view = FRAMonitoringUI.itemView(item); const row = document.createElement('li'); const name = document.createElement('strong'); const meta = document.createElement('small');
        name.textContent = view.title; meta.textContent = `${view.status} · ${view.span}`; row.append(name, meta);
        view.alerts.forEach((text) => { const alert = document.createElement('p'); alert.className = 'monitoring-alert'; alert.textContent = text; row.appendChild(alert); });
        list.appendChild(row);
      });
      if (!(data.items || []).length) { const empty = document.createElement('li'); empty.className = 'empty-row'; empty.textContent = 'No CFR cases match these filters.'; list.appendChild(empty); }
    } catch (error) { if (current()) status.textContent = error.status === 403 ? 'Reviewer or administrator access is required for forest monitoring.' : error.message; }
  }
  batch?.addEventListener('click', async () => {
    batch.disabled = true; status.textContent = 'Queuing land-cover analysis for every mapped FRA case…';
    try {
      const report = await FRAApi.request('/api/fra/land-cover/batch', FRAApi.json('POST', { right_types: ['IFR', 'CR', 'CFR'], min_interval_days: 30 }));
      status.textContent = FRAMonitoringUI.batchMessage(report);
    } catch (error) { status.textContent = error.status === 403 ? 'Reviewer or administrator access is required to queue batch analysis.' : error.message; }
    finally { batch.disabled = false; }
  });
  document.querySelector('#refreshMonitoring')?.addEventListener('click', load);
  document.addEventListener('fra:section', (event) => { if (event.detail.section === 'assets' && !loaded) load(); });
  document.addEventListener('fra:context', () => { loaded = false; requests.invalidate(); if (!document.querySelector('#assetsPanel')?.hidden) load(); });
})();
