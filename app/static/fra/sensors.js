const FRASensorsUI = (() => {
  const FLAG_LABELS = { above_reference: 'above reference limit', below_reference: 'below reference limit', within_reference: 'within reference limit', no_reference: 'no reference limit' };
  function metricLabel(metric) { return String(metric || '').replace(/_(percent|mg_l|ntu|ds_m|mm|m|c)$/, '').replaceAll('_', ' '); }
  function readingText(reading = {}) {
    return `${metricLabel(reading.metric)} ${reading.value} ${reading.unit || ''}`.replace(/\s+/g, ' ').trim();
  }
  function deviceView(device = {}) {
    const place = device.claim_number ? `Case ${device.claim_number}` : [device.village, device.district].filter(Boolean).join(', ') || 'Unlinked';
    const flags = (device.flags || []).map((flag) => `${readingText(flag)} — ${FLAG_LABELS[flag.quality_flag] || flag.quality_flag}`);
    return {
      title: `${device.display_name || device.device_code}${device.synthetic ? ' (synthetic demo)' : ''}`,
      meta: `${String(device.sensor_kind || '').replaceAll('_', ' ')} · ${place} · ${device.active ? (device.last_seen_at ? `last reading ${device.last_seen_at.slice(0, 16).replace('T', ' ')} UTC` : 'no readings yet') : 'deactivated'}`,
      latest: (device.latest || []).map(readingText).join(' · '),
      flags,
    };
  }
  function registrationBody(values = {}) {
    const body = { device_code: String(values.device_code || '').trim(), display_name: String(values.display_name || '').trim(), sensor_kind: values.sensor_kind };
    if (values.village_id) body.village_id = values.village_id;
    if (values.claim_id) body.claim_id = values.claim_id;
    if (!body.village_id && !body.claim_id) throw new Error('Choose the FRA village or case this sensor serves.');
    return body;
  }
  return { deviceView, metricLabel, readingText, registrationBody };
})();
if (typeof module !== 'undefined' && module.exports) module.exports = FRASensorsUI;

if (typeof document !== 'undefined') (() => {
  const list = document.querySelector('#sensorList'); if (!list) return;
  const status = document.querySelector('#sensorStatus'); const form = document.querySelector('#sensorRegisterForm'); const tokenBox = document.querySelector('#sensorToken');
  const requests = FRAApi.requestGate(); let loaded = false;
  async function load() {
    const current = requests.begin(); const context = FRAApi.contextQuery();
    try {
      const data = await FRAApi.request(`/api/iot/devices${context ? `?${context}` : ''}`);
      if (!current()) return; loaded = true; list.replaceChildren();
      status.textContent = `${data.count} sensors · ${data.flagged_devices} with readings outside reference limits${data.synthetic_devices ? ` · ${data.synthetic_devices} synthetic demo` : ''}. ${data.disclaimer} Reference: ${data.reference_source}.`;
      (data.items || []).forEach((device) => {
        const view = FRASensorsUI.deviceView(device); const row = document.createElement('li'); const name = document.createElement('strong'); const meta = document.createElement('small');
        name.textContent = view.title; meta.textContent = view.meta; row.append(name, meta);
        if (view.latest) { const latest = document.createElement('p'); latest.textContent = view.latest; row.appendChild(latest); }
        view.flags.forEach((text) => { const flag = document.createElement('p'); flag.className = 'monitoring-alert'; flag.textContent = text; row.appendChild(flag); });
        list.appendChild(row);
      });
      if (!(data.items || []).length) { const empty = document.createElement('li'); empty.className = 'empty-row'; empty.textContent = 'No field sensors are registered for these filters.'; list.appendChild(empty); }
    } catch (error) { if (current()) status.textContent = error.status === 403 ? 'Reviewer or administrator access is required for field sensors.' : error.message; }
  }
  form?.addEventListener('submit', async (event) => {
    event.preventDefault(); const values = Object.fromEntries(new FormData(form)); tokenBox.hidden = true;
    try {
      const body = FRASensorsUI.registrationBody(values);
      const data = await FRAApi.request('/api/iot/devices', FRAApi.json('POST', body));
      tokenBox.textContent = `Device token for ${data.device.device_code} (shown once, store it on the device): ${data.device_token}`; tokenBox.hidden = false; form.reset(); load();
    } catch (error) { status.textContent = error.status === 403 ? 'Reviewer or administrator access is required to register sensors.' : error.message; }
  });
  const villageSelect = document.querySelector('#sensorVillage'); const claimSelect = document.querySelector('#sensorClaim');
  async function loadTargets() {
    if (!villageSelect) return;
    try {
      const context = FRAApi.contextQuery();
      const [villages, cases] = await Promise.all([FRAApi.request('/api/fra/villages'), FRAApi.request(`/api/fra/cases${context ? `?${context}` : ''}`)]);
      villageSelect.replaceChildren(new Option('Select a village', '')); (villages.items || []).forEach((item) => villageSelect.add(new Option(`${item.village_name} — ${item.district_name}`, item.id)));
      claimSelect.replaceChildren(new Option('Not linked to a case', '')); (cases.items || []).forEach((item) => claimSelect.add(new Option(`${item.claim_number} — ${item.right_type}`, item.id)));
    } catch (error) { villageSelect.replaceChildren(new Option('Villages unavailable', '')); }
  }
  document.querySelector('.sensor-register')?.addEventListener('toggle', (event) => { if (event.target.open) loadTargets(); });
  document.querySelector('#refreshSensors')?.addEventListener('click', load);
  document.addEventListener('fra:section', (event) => { if (event.detail.section === 'assets' && !loaded) load(); });
  document.addEventListener('fra:context', () => { loaded = false; requests.invalidate(); if (!document.querySelector('#assetsPanel')?.hidden) load(); });
})();
