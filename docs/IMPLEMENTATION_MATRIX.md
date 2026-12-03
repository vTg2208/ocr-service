# AranyaSetu implementation matrix

The central tracker for every requirement. Audited 2 December 2026 on
`feature/open-source-model-integrations`, at migration head `20261202_0021` (gap work added the same day; see the change log).

**Requirements source:** [PROBLEM_STATEMENT.txt](PROBLEM_STATEMENT.txt), the
team's Docker deployment requirements, and the platform capabilities the
project already committed to (see [IMPLEMENTATION_CHECKLIST.md](IMPLEMENTATION_CHECKLIST.md)
and [FINAL_OUTCOME_AUDIT.md](FINAL_OUTCOME_AUDIT.md)). If a separate master
requirements document exists, add its modules to this table.

**Audit evidence (this run):** Python suite `567 passed, 15 skipped` after the gap work (529 at the start of the audit) (the skips
need a live PostgreSQL service). JavaScript UI suite `107/107 passed` (97 at the start). Browser walkthrough `scripts/validate_modules.py`: 13/13 module checks, including a real Dynamic World run on Sentinel-2 scenes from 2025-02-16 and 2026-03-10. The new
Docker smoke test also passed against PostgreSQL 16.16 + PostGIS 3.7.0, covering
migrations, PostGIS geodesic area, storage, HTTP, sign-in, the Atlas API, OCR,
the worker runtime, persistence across a database restart, and a full
`pg_dump` → drop → `pg_restore` cycle.

**Status scale:** NOT IMPLEMENTED · PARTIALLY IMPLEMENTED · IMPLEMENTED BUT NOT
FUNCTIONAL · FUNCTIONAL BUT INCOMPLETE · FULLY IMPLEMENTED AND TESTED.
"Tested" means automated tests exercise the real code path. It does not mean
the model is accurate, the output is legally valid, or the system is ready for
production use.

## 1. Problem-statement modules

| # | Requirement | Frontend | Backend | Database | Integrated with | Tests | Status | Remaining work |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1.1 | Digitize scanned FRA documents (OCR) | Archive upload, OCR inspection, evidence overlays (`static/fra/archive.js`, `shared/document-overlay.js`) | `image_processor`, `pdf_processor`, `ocr_engine` (PaddleOCR PP-OCRv5 + Tamil), thread-pool execution | `FRAExtractionRun`, `OCRPageArtifact` | Archive review → promotion | `test_ocr_engine`, `test_pdf_processor`, `test_document_overlays`, integration pipelines | FUNCTIONAL BUT INCOMPLETE | Measure accuracy on verified Tamil labels. Only an execution check has been done so far. |
| 1.2 | NER: village, patta holder, coordinates, claim status | Field review with evidence chain | `fra_entity_extraction`, `fra_document_classification` | `FRAFieldReview` | Promotion to native cases | `test_fra_entity_extraction`, `test_fra_document_classification` | FUNCTIONAL BUT INCOMPLETE | Rule- and layout-based, not a trained NER model. Precision and recall on real documents have not been measured. |
| 1.3 | Standardize legacy registers (CSV/XLSX) | Case Management → Legacy Records | `fra_tabular_intake`, `fra_archive`, `fra_intake` | `FRAImportBatch`, `FRAArchiveRecord`, `FRAIntakeItem` | Native FRA cases | `test_fra_tabular_intake`, `test_fra_archive*`, `test_fra_intake*` | FULLY IMPLEMENTED AND TESTED | None for the software. Real legacy registers have not been supplied. |
| 1.4 | Integrate patta holders' shapefiles | Staged import preview and publication | `fra_geospatial_import` (GeoJSON, zipped Shapefile, KML, GeoPackage) | `SpatialImportBatch`, `SpatialReferenceFeature` | Atlas, spatial policy | `test_fra_geospatial_import`, `test_fra_geospatial_api` | FULLY IMPLEMENTED AND TESTED | Authoritative shapefiles must come from the department. |
| 1.5 | FRA claim lifecycle, decisions, titles | Case Management | `fra_workflow`, `fra_claims`, `fra_cases` | `FRAClaim`, `FRADecision`, `FRATitle`, `FRAGeometryVersion` | Atlas, DSS, reports, audit | `test_fra_workflow`, `test_fra_claims`, `test_fra_case_api`, `test_new_fra_claim_flow` | FULLY IMPLEMENTED AND TESTED | None |
| 1.6 | FRA Atlas: granted and claimed areas | FRA Atlas (`atlas.js`, Leaflet) | `fra_atlas` | claims, titles, villages, references | Dashboard, cases | `test_fra_atlas*` | FULLY IMPLEMENTED AND TESTED | None |
| 1.7 | FRA Atlas: **potential** FRA areas from AI and satellite data | Atlas layer `potential_fra_area` (dashed, labelled "advisory, not a claim"), summary rows | `fra_potential_areas` (`fra-potential-areas-v1`): CFR candidates = forest reference ∩ village − live claims; IFR candidates = reviewer-verified agricultural/homestead assets in open forest | derived on request from `SpatialReferenceFeature`, `FRAClaim`, `AssetFeature` | Atlas features, filters and summary | `test_fra_potential_areas`, `fra_potential_ui.test.js` | FUNCTIONAL BUT INCOMPLETE | Quality depends on authoritative forest layers (1.15) being imported. Candidates are advisory screening prompts, never claims or eligibility findings. |
| 1.8 | WebGIS layers: IFR/CR, village boundaries, land use, assets | Atlas layer groups; Community Atlas land-cover overlays | `fra_atlas`, `community_portal` | as above | Assets, imagery | `test_fra_atlas`, `land_cover_ui.test.js` | FULLY IMPLEMENTED AND TESTED | None |
| 1.9 | Filters: state, district, village, tribal group | Shared hierarchy filter | `fra_atlas` (`tribal_group` filter), `fra_locations` | villages, holders | Dashboard, planner | `test_fra_atlas*` | FULLY IMPLEMENTED AND TESTED | None |
| 1.10 | Progress tracking at village, block, district and state level | Atlas progress table, FRA Overview | `fra_dashboards`, `fra_atlas` | aggregates | Shared filters | `test_fra_dashboards`, `test_fra_dashboard_api` | FULLY IMPLEMENTED AND TESTED | None |
| 1.11 | Real satellite imagery ingestion | Asset Intelligence | `stac_imagery`, `satellite_ingestion`, `historical_evidence` | `ImagerySceneRecord`, `ImageryArtifact` | Assets, Atlas | `test_stac_imagery`, `test_satellite_ingestion`, `test_historical_evidence` | FULLY IMPLEMENTED AND TESTED | None. A live Sentinel-2 run has been recorded. |
| 1.12 | AI asset mapping: agricultural land, water bodies | Land-cover progress, results and review UI | `land_cover`, `land_cover_raster`, Dynamic World CNN | `LandCoverAnalysis`, `AssetFeature` | Village profiles, DSS facts | `test_land_cover`, `test_automatic_land_cover` | FUNCTIONAL BUT INCOMPLETE | No held-out ground-truth accuracy. The 12-band/4-class research checkpoint has not been supplied. |
| 1.13 | AI asset mapping: **forest cover** and **homesteads** | Land-cover review: confirmation checkboxes for trees / built area on FRA cases | `land_cover.review_analysis(confirmed_classes=…)`: `trees` → `forest_cover`, `built_area` → `homestead` only when a reviewer verifies and confirms; otherwise they stay `other_asset` | `AssetFeature.observed_value_json.class_mapping_basis` (`automatic` / `reviewer_confirmed` / `unmapped_class`) | Village asset profiles, DSS facts, potential IFR areas | `test_land_cover` (confirmation, refusal, 409/422) | FUNCTIONAL BUT INCOMPLETE | Human confirmation stands in for a validated model. Accuracy against field truth has not been measured. |
| 1.14 | Supervised classifier trained by the project (Random Forest or CNN) | none | `model_gateway` adapter contract only | `InferenceRun` | Asset pipeline | `test_model_gateway`, `test_fra_adapter_factory` | PARTIALLY IMPLEMENTED | Labelled training data and a training and evaluation pipeline are needed. Currently only a pretrained model is used. |
| 1.15 | Forest, groundwater and infrastructure (PM Gati Shakti) layers | Atlas supporting layers | `fra_reference_spatial`, `reference_contracts` | `SpatialReferenceFeature` | Spatial findings, DSS facts | `test_fra_reference_spatial` | FUNCTIONAL BUT INCOMPLETE | The import contracts exist, but no authoritative forest, groundwater or Gati Shakti datasets are bundled or connected. |
| 1.16 | Village asset profiles for all FRA villages | Asset Intelligence: "Queue analysis for all mapped cases", CFR change monitoring list | `land_cover_monitoring.queue_fra_land_cover` (skips recent and duplicate requests), `scripts/monitor_fra_land_cover.py` for scheduled runs; `POST /api/fra/land-cover/batch` | `LandCoverAnalysis`, `ProcessingJob` | Worker, village asset profiles | `test_land_cover_monitoring`, `test_land_cover` batch API test | FUNCTIONAL BUT INCOMPLETE | Needs Dynamic World weights on the worker and outbound access to Sentinel-2 STAC. Throughput at state scale has not been measured. |
| 1.17 | Rule-based DSS for CSS scheme layering (PM-KISAN, JJM, MGNREGA, PMAY-G, DAJGUA) | DSS Planner | `dss_facts`, `dss_engine`, `scheme_catalog`, `scheme_convergence`, `dss_referrals` | `DSSFactSnapshot`, `SchemeRuleSet`, `SchemeCatalogEntry`, `DSSRecommendation`, `DSSReferral` | Assets, cases, reports | `test_dss_*`, `test_scheme_*`, `test_water_dss_journey` | FULLY IMPLEMENTED AND TESTED | The scheme catalogue entries are draft and non-authoritative. Real eligibility rules need departmental approval. |
| 1.18 | Prioritized interventions (for example borewells for a low water index) | Planner priority display | rule priority conditions, JJM water use case | as above | as above | water DSS journey test | FULLY IMPLEMENTED AND TESTED | None |
| 1.19 | **AI-enhanced** DSS | Planner: "AI-assisted prioritisation" list | `dss_insights` (`fra-dss-insights-v1`): explainable need index from verified facts plus k-nearest-neighbour (Gower) scheme suggestions from cases the governed rules recommended; `GET /api/fra/dss/insights` | reads `DSSFactSnapshot`, `DSSRecommendation` | Rule-based DSS (unchanged) | `test_dss_insights` | FUNCTIONAL BUT INCOMPLETE | Weights are documented expert defaults, not learned. Suggestions only prompt a rule evaluation; peer case identities are visible to staff only. |
| 1.20 | Reports for decision-makers | Reports view | `fra_reports` | report artifacts | Atlas, DSS | `test_fra_reports` | FULLY IMPLEMENTED AND TESTED | None |
| 1.21 | Target-user roles (MoTA, district, forest/revenue, planning, NGO) | Sidebar shows the reviewer's scope; district filter offers only assigned districts and starts in the first one | `user_jurisdictions` (district, optional block, department); `app/services/jurisdiction.py` enforces scope in `claim_for_user`, `visible_claim_ids`, case list, dashboards, action queue, Atlas (full detail in scope, public view elsewhere), land-cover batch/monitoring, asset list, jobs, IoT; admin API `/api/admin/jurisdictions`, `/api/admin/users/{id}/jurisdictions`; `scripts/assign_jurisdiction.py` | `user_jurisdictions` (migration `20261202_0021`) | All case-bound routes | `test_jurisdiction` | FUNCTIONAL BUT INCOMPLETE | Access is by location; department is recorded and shown but does not change permissions. Reviewers without an assignment stay state-wide (backward compatible). The archive digitisation queue and village-level reports remain state-wide. |

## 2. Platform modules

| # | Module | Frontend | Backend | Database | Tests | Status | Remaining work |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2.1 | Authentication (demo code, passwords, OIDC + PKCE) | Login page | `session_routes`, `user_portal_routes`, `oidc_routes` | `User`, `AccountCredential` | `test_demo_auth`, `test_production_integrations` | FUNCTIONAL BUT INCOMPLETE | Test against a real OIDC provider. Only mocked transports are tested today. |
| 2.2 | Authorization (owner scope, reviewer and admin) | Role-aware UI | `fra_access`, route dependencies | n/a | access tests across the API suites | FULLY IMPLEMENTED AND TESTED | See 1.21 |
| 2.3 | Citizen and community portal (plots, submissions, tickets, messages) | `/my-plots`, `/staff-services` | `community_routes`, `community_portal`, `staff_actions` | community and plot models | `test_community_*`, `test_portal_live_workflow` | FULLY IMPLEMENTED AND TESTED | None |
| 2.4 | Contact verification (email and SMS one-time codes) | Profile | `contact_otp`, `contact_delivery` (SMTP, Twilio) | challenge tables | `test_contact_otp` | FUNCTIONAL BUT INCOMPLETE | Delivery through real SMTP and Twilio has not been tested. |
| 2.5 | Uploads: validation, malware scanning, private storage | All upload forms | `file_validation`, `malware`, `storage` (local or S3) | storage references | `test_private_storage`, `test_production_safeguards` | FULLY IMPLEMENTED AND TESTED | Not yet tested against a live ClamAV container (the Docker smoke test covers this). |
| 2.6 | Durable background jobs | Job status and retry UI | `processing_jobs`, `fra_job_handlers`, worker script | `ProcessingJob` | `test_processing_jobs`, `test_fra_job_handlers` | FULLY IMPLEMENTED AND TESTED | None |
| 2.7 | Audit trail | Evidence and provenance panels | `audit` | `AuditEvent` | across the suites | FULLY IMPLEMENTED AND TESTED | None |
| 2.8 | Migrations | n/a | Alembic, `scripts.migrate` | 19 revisions | `test_migrations` (drift and upgrade/downgrade) | FULLY IMPLEMENTED AND TESTED | None |
| 2.9 | **Docker deployment** (API + frontend, worker, PostGIS, Redis, ClamAV) | served by the API | `Dockerfile` (runtime and dev targets), `docker-compose.yml`, `.dev.yml`, `.prod.yml`, `.dockerignore`, `scripts/docker_smoke_test.py` | named volumes, PostGIS initialization, migrations on start | Smoke test and backup/restore verified against native PostGIS. **Images not built here:** this computer has no Docker engine. | FUNCTIONAL BUT INCOMPLETE | On a Docker host, run the validation checklist in [DOCKER.md](DOCKER.md#4-verify-the-installation), then tick section 4 below. |

## 3. Problem-statement future scope

| # | Item | Status | Notes |
| --- | --- | --- | --- |
| 3.1 | Real-time satellite feeds for CFR monitoring | FUNCTIONAL BUT INCOMPLETE | Scheduled re-analysis (`scripts/monitor_fra_land_cover.py`, cron or Task Scheduler) and change alerts (`GET /api/fra/claims/{id}/land-cover/changes`, `GET /api/fra/land-cover/monitoring`) for tree loss and built, crop or bare-ground gain. Not real-time: limited by the Sentinel-2 revisit and cloud cover. Alerts prompt field verification. |
| 3.2 | IoT sensors (soil, water quality) | FUNCTIONAL BUT INCOMPLETE | `fra-iot-sensors-v1`: staff register devices against an FRA village or case (Asset Intelligence form with village/case dropdowns, or `/api/iot/devices`; one-time token stored only as a SHA-256 hash; rotation; deactivation), devices post idempotent batches to `POST /api/iot/readings` with `X-Device-Token`, impossible values refuse the batch, water quality is flagged against BIS IS 10500 permissible limits. **Feeds the DSS:** when no published groundwater layer covers a case, the median of ≥3 depth-to-water readings from the last 90 days sets `groundwater_status` (CGWB depth bands; source marked `sensor_observation`), and recent water-quality exceedances appear in `source_quality_flags`. Synthetic devices inform only synthetic villages. Scoped by jurisdiction. Tables `sensor_devices`, `sensor_readings` (migration `20261202_0020`). Tests: `test_iot_sensors`. No real devices are connected. |
| 3.3 | Mobile feedback from patta holders | PARTIALLY IMPLEMENTED | The responsive citizen web portal supports plots, submissions, tickets and messages. There is no native or offline mobile app. |

## 4. Docker acceptance checklist

Tick each item on a real Docker host. Record who checked it, the date, and the OS.

| # | Check | How | Windows | macOS | Linux |
| --- | --- | --- | --- | --- | --- |
| 4.1 | Clean build of every image | `docker compose build --no-cache` | ☐ | ☐ | ☐ |
| 4.2 | All services healthy | `docker compose up -d` then `docker compose ps` | ☐ | ☐ | ☐ |
| 4.3 | DB, PostGIS, migrations, Redis, ClamAV, storage, HTTP, sign-in, GIS API | `docker compose exec api python -m scripts.docker_smoke_test` | ☐ | ☐ | ☐ |
| 4.4 | Worker runtime and shared volume | `docker compose exec worker python -m scripts.docker_smoke_test --role worker` | ☐ | ☐ | ☐ |
| 4.5 | OCR in the container | `... docker_smoke_test --ocr` | ☐ | ☐ | ☐ |
| 4.6 | Browser login and a document upload through the UI | `/login`, then Case Management → Legacy Records | ☐ | ☐ | ☐ |
| 4.7 | Data persists after the containers are recreated | `--write-marker`, `down`, `up -d`, `--check-marker` | ☐ | ☐ | ☐ |
| 4.8 | Backup and restore | [DOCKER.md](DOCKER.md#backup-and-restore) | ☐ | ☐ | ☐ |
| 4.9 | Development hot reload | dev overlay: edit a file in `app/` and see the reload in the logs | ☐ | ☐ | ☐ |
| 4.10 | Fresh clone by a teammate new to the project, following only the README | README → Quick start | ☐ | ☐ | ☐ |

## 5. Change log

| Date | Change | Files |
| --- | --- | --- |
| 2026-12-02 | Browser walkthrough fixes and remaining gaps: planner pages long lists (20 at a time) and folds evidence into a collapsible section; map and register stay at viewport height on wide screens; sensor form uses village/case dropdowns; sensor readings feed `groundwater_status` and quality flags; district/block-scoped reviewer access with admin API, CLI and UI scope (1.21, migration `20261202_0021`); repeatable module walkthrough `scripts/validate_modules.py` including a real Sentinel-2 worker run | `app/static/fra/planner.js`, `sensors.js`, `app.js`, `styles.css`, `index.html`; `app/services/jurisdiction.py`, `dss_facts.py`, `iot_sensors.py`; `app/api/fra_access.py`, `admin_jurisdiction_routes.py` and scoped routes; `app/db/jurisdiction_models.py`; `scripts/assign_jurisdiction.py`, `validate_modules.py`; tests |
| 2026-12-02 | Gap work: advisory potential FRA areas in the Atlas (1.7); reviewer-confirmed forest cover and homesteads (1.13); batch land-cover queue and CFR change monitoring (1.16, 3.1); explainable need index and similar-case suggestions for the DSS (1.19); IoT sensor registration and ingestion with migration `20261202_0020` (3.2) | `app/services/fra_potential_areas.py`, `dss_insights.py`, `land_cover_monitoring.py`, `iot_sensors.py`, `land_cover.py`, `fra_atlas.py`; `app/api/iot_routes.py`, `land_cover_routes.py`, `fra_planning_routes.py`, `fra_atlas_routes.py`; `app/db/sensor_models.py`; `app/static/fra/*`; `scripts/monitor_fra_land_cover.py`, `scripts/seed_synthetic_sensors.py`; tests |
| 2026-12-02 | Docker hardening: multi-stage image, `.dockerignore`, development and production overlays, the internal service addresses (`DATABASE_URL`, `CLAMAV_HOST`, `REDIS_URL`) can no longer be overridden by a host `.env`, the worker now gets `REDIS_URL` (required in production), worker health check, database credentials from `.env`, API bound to localhost by default, smoke and persistence test script, Docker guide with backup, restore and troubleshooting, this matrix | `Dockerfile`, `docker-compose*.yml`, `.dockerignore`, `.env*.example`, `.gitignore`, `scripts/docker_smoke_test.py`, `docs/DOCKER.md`, `README.md` |
