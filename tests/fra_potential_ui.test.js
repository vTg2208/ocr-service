const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs');
const path = require('node:path');

const FRAAtlasUI = require('../app/static/fra/atlas.js');

test('atlas summary adds advisory potential-area rows only when the API reports them', () => {
  const base = { claim_count: 1, by_right_type: {}, claimed_area_sqm: 0, granted_area_sqm: 0 };
  assert.equal(FRAAtlasUI.summaryRows(base).some((row) => /Potential/.test(row.label)), false);
  const rows = FRAAtlasUI.summaryRows({ ...base, potential_candidate_count: 2, potential_cfr_area_sqm: 1500, potential_ifr_area_sqm: 40 });
  assert.deepEqual(rows.slice(-2).map((row) => row.label), ['Potential CFR area (advisory)', 'Potential IFR area (advisory)']);
  assert.match(rows.at(-2).value, /1,500 m²/);
});

test('potential features are labelled as advisory and never open a case', () => {
  const properties = { kind: 'potential', name: 'Potential IFR area · Kottur', district: 'Thanjavur', area_sqm: 4800, evidence_asset_count: 1, claim_id: 'ignored' };
  const item = FRAAtlasUI.featurePresentation(properties);
  assert.equal(item.name, 'Potential IFR area · Kottur');
  assert.match(item.meta, /advisory, not a claim/);
  assert.match(item.meta, /1 verified observations/);
  assert.equal(FRAAtlasUI.caseTarget(properties), null);
});

test('the Atlas offers the potential layer and the API default includes it', () => {
  const html = fs.readFileSync(path.join(__dirname, '../app/static/fra/index.html'), 'utf8');
  assert.match(html, /name="layers" value="potential_fra_area" checked/);
  const routes = fs.readFileSync(path.join(__dirname, '../app/api/fra_atlas_routes.py'), 'utf8');
  assert.match(routes, /potential_fra_area/);
});

const FRAPlannerUI = require('../app/static/fra/planner.js');

test('planner insight view explains the need score and similar-case suggestions', () => {
  const view = FRAPlannerUI.insightView({
    priority_rank: 1, claim_number: 'TN-1', right_type: 'IFR',
    need: { score: 77.5, band: 'high', confidence: 0.75, missing_factors: ['groundwater_status'],
      contributions: [{ label: 'No verified water source', points: 25, max_points: 25 }] },
    suggestions: [{ scheme_name: 'Jal Jeevan Mission', supporting_cases: 3, compared_cases: 4, support: 0.76, mean_similarity: 0.91, own_rule_outcome: 'insufficient_data' }],
  });
  assert.equal(view.title, '#1 · TN-1 · IFR');
  assert.equal(view.score, '77.5 / 100 · high need');
  assert.equal(view.confidence, '75% of need factors backed by verified facts');
  assert.deepEqual(view.drivers, ['No verified water source (+25 of 25)']);
  assert.deepEqual(view.missing, ['Groundwater condition']);
  assert.match(view.suggestions[0], /3 of 4 similar cases .*support 76%.*Insufficient data/);
  assert.equal(FRAPlannerUI.insightView({ need: { score: null, confidence: 0.2 } }).score, 'Not enough verified facts to score');
});

const FRAMonitoringUI = require('../app/static/fra/monitoring.js');

test('monitoring view explains change alerts and unreviewed observations', () => {
  const view = FRAMonitoringUI.itemView({
    claim_number: 'CFR-1', right_type: 'CFR', status: 'alert',
    observations: [{ acquired_at: '2026-03-01' }, { acquired_at: '2026-10-01' }],
    alerts: [{ message: 'Tree cover share fell by 25.0 percentage points between 2026-03-01 and 2026-10-01.', verified_observations: false }],
  });
  assert.equal(view.title, 'CFR-1 · CFR');
  assert.equal(view.status, 'Change alert');
  assert.equal(view.span, '2026-03-01 → 2026-10-01');
  assert.match(view.alerts[0], /25.0 percentage points .*not yet reviewed/);
  assert.equal(FRAMonitoringUI.itemView({ status: 'insufficient_observations', observations: [{}] }).span, '1 observation');
  assert.match(FRAMonitoringUI.batchMessage({ queued: 3, reused: 1, skipped_recent: 2, skipped_no_boundary: 4 }), /^3 analyses queued, 1 already requested, 2 analysed recently, 4 without a mapped boundary/);
});

const FRASensorsUI = require('../app/static/fra/sensors.js');

test('sensor view labels synthetic devices, place and reference-limit flags', () => {
  const view = FRASensorsUI.deviceView({
    device_code: 'WQ-1', display_name: 'Hand pump', sensor_kind: 'water_quality', village: 'Kottur Demo', district: 'Thanjavur',
    active: true, synthetic: true, last_seen_at: '2026-12-01T06:30:00+00:00',
    latest: [{ metric: 'fluoride_mg_l', value: 2.4, unit: 'mg/L', quality_flag: 'above_reference' }, { metric: 'water_ph', value: 7.1, unit: 'pH', quality_flag: 'within_reference' }],
    flags: [{ metric: 'fluoride_mg_l', value: 2.4, unit: 'mg/L', quality_flag: 'above_reference' }],
  });
  assert.equal(view.title, 'Hand pump (synthetic demo)');
  assert.match(view.meta, /water quality · Kottur Demo, Thanjavur · last reading 2026-12-01 06:30 UTC/);
  assert.equal(view.latest, 'fluoride 2.4 mg/L · water ph 7.1 pH');
  assert.deepEqual(view.flags, ['fluoride 2.4 mg/L — above reference limit']);
  assert.match(FRASensorsUI.deviceView({ sensor_kind: 'rainfall', claim_number: 'TN-1', active: false }).meta, /Case TN-1 · deactivated/);
});

test('FRA page loads the sensor panel script and never renders tokens through innerHTML', () => {
  const html = fs.readFileSync(path.join(__dirname, '../app/static/fra/index.html'), 'utf8');
  assert.match(html, /id="sensorList"/);
  assert.match(html, /sensors\.js\?v=/);
  const source = fs.readFileSync(path.join(__dirname, '../app/static/fra/sensors.js'), 'utf8');
  assert.doesNotMatch(source, /innerHTML/);
});

test('sensor registration needs a village or case and never sends empty links', () => {
  assert.throws(() => FRASensorsUI.registrationBody({ device_code: 'WQ-1', sensor_kind: 'water_quality' }), /village or case/);
  assert.deepEqual(FRASensorsUI.registrationBody({ device_code: ' WQ-1 ', display_name: '', sensor_kind: 'water_quality', village_id: 'v1', claim_id: '' }),
    { device_code: 'WQ-1', display_name: '', sensor_kind: 'water_quality', village_id: 'v1' });
  assert.equal(FRASensorsUI.registrationBody({ device_code: 'R', sensor_kind: 'rainfall', claim_id: 'c1' }).claim_id, 'c1');
});

test('planner pages long lists and labels what remains', () => {
  const FRAPlannerUI = require('../app/static/fra/planner.js');
  assert.equal(FRAPlannerUI.PAGE_SIZE, 20);
  assert.equal(FRAPlannerUI.moreLabel(168, 20), 'Show 20 more of 148 remaining');
  assert.equal(FRAPlannerUI.moreLabel(25, 20), 'Show 5 more of 5 remaining');
  assert.equal(FRAPlannerUI.moreLabel(20, 20), '');
});

test('restricted staff see only their districts and start in their first area', () => {
  const FRAWorkspace = require('../app/static/fra/app.js');
  const user = { restricted: true, jurisdictions: [{ district: 'Thanjavur', block: 'Kumbakonam' }, { district: 'Salem', block: null }] };
  assert.deepEqual(FRAWorkspace.scopedDistricts(user, ['Dharmapuri', 'Salem', 'Thanjavur']), ['Salem', 'Thanjavur']);
  assert.deepEqual(FRAWorkspace.defaultScope(user), { district: 'Thanjavur', block: 'Kumbakonam' });
  assert.deepEqual(FRAWorkspace.scopedDistricts({ restricted: false }, ['A', 'B']), ['A', 'B']);
  assert.equal(FRAWorkspace.defaultScope({ restricted: false }), null);
});
