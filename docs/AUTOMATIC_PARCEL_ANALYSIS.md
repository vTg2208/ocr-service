# Automatic owner → staff → satellite workflow

Implemented on `feature/open-source-model-integrations`, 16 November 2026.

## What changed

1. Staff approval and creation of the satellite analysis/job share one database
   transaction. A queue write failure rolls back approval. No remote imagery or
   model inference runs inside that approval transaction.
2. Each job captures the submitted geometry and plot revision. Its automatic
   date range is the 90 days before the approval date, ending the previous day.
   Identical requests reuse the existing signature/job. An exact repeat by the same reviewer returns the saved approval/job;
   attempts to change a final review remain conflicts. Owners may still request
   a different historical interval through the existing dialog.
3. The worker persists stages: model loading, imagery search, imagery retrieval,
   segmentation and output preparation. Segmentation records completed/total
   patches. Stage percentages are milestones, not an estimate of remaining time.
   Patch progress is computed from actual completed patches. Short independent
   transactions fenced by the running job's lease make progress visible without
   accepting updates from a stale/completed worker. No new migration is needed;
   progress uses the existing processing-job result JSON.
4. The owner dashboard and saved-plot timeline display analysis status,
   percentage, patch counts, image date, coverage and class areas. Cloud-covered
   portions stay unknown. The Community Atlas includes a class legend and
   toggleable, clipped vector overlay for the owner and authorized staff.
   Other community members receive approved boundary data without the private
   analysis. Raster-only complexity-limit results retain artifact downloads.
5. A completed analysis remains unverified until staff record a satellite
   review. Plot approval, satellite review and an FRA title decision remain
   separate actions. Existing reviewed FRA observation/DSS safeguards remain.
   Personal resources are not automatically assigned to a legal FRA case.
   The existing case-bound analysis/review path supplies FRA asset and DSS
   evidence; no case association is inferred from plot approval or proximity.
6. The FRA dashboard's **All pending actions** list combines community plot
   reviews, mapping assistance, unanswered tickets, archive/intake/case/spatial
   review, failed/overdue processing, satellite verification and referrals.
   Category totals cover the full population and pages reach beyond 100 items.
   Community links open the selected submission or ticket; analysis buttons
   open the existing review/retry dialog.

The existing staff roles have registry-wide access. FRA location filters scope
FRA tasks; community records have no authoritative district/block assignments
and are explicitly shown as registry-wide. Per-officer geographic assignments
have not been invented or implemented as an access-control system.

## Run and check

Install the weights, run the API and worker as described in
[the manual guide](MANUAL_TEST_AND_SHOWCASE.md). Restart both processes after
updating code; a running process does not automatically reload these changes.
Preserve the existing database and private uploads.

Submit a new boundary, approve it once, and open its Satellite land cover dialog.
There should already be one queued analysis. Verify the owner dashboard and
the staff action queue. Wait for the real worker result, toggle its Community
Atlas overlay, and record an independent staff satellite review.

Older approvals are not silently rewritten at startup. To inspect and queue
older approved snapshots that have no analysis:

```powershell
python -m scripts.queue_approved_land_cover
python -m scripts.queue_approved_land_cover --apply
```

The default previews a count; existing analyses are retained. With Docker,
prefix these commands with `docker compose exec api`.

## GPU and CPU behavior

`LAND_COVER_DEVICE=auto` chooses CUDA if the installed PyTorch runtime can use
it, otherwise CPU. `cpu` forces CPU; `cuda` requests CUDA with CPU fallback.
Initialization/allocation/inference failures on CUDA retry on CPU; actual
device and inference fallback are retained in provenance. CPU inference and a
simulated CUDA failure are tested. A real GPU execution has not been certified.

The current Docker worker deliberately installs a CPU PyTorch build. Using a
physical GPU also requires a compatible CUDA PyTorch build, NVIDIA container
runtime and GPU allocation; setting the environment variable alone cannot add
GPU support to a CPU image.

## Exact model requirement still outstanding

The deployed baseline remains the pinned nine-band L1C / nine-class Dynamic
World model. Automatic execution does not turn it into the requested twelve-band
L2A / four-class model. It does not infer legal forest status or reproduce the
presentation's separate three-band U-Net experiment.

Open-source candidates were checked against the requested contract:

- [SSL4EO-S12](https://github.com/zhu-xlab/SSL4EO-S12) supplies self-supervised
  pretraining resources and downstream benchmarks. A pretrained encoder alone
  is not the requested trained four-class segmentation head.
- [TerraMind NYC model card](https://huggingface.co/msradam/TerraMind-base-Flood-NYC/blob/main/README.md)
  describes multimodal, four-timestep inputs and five-class NYC land cover,
  with an explicit restriction against use outside its NYC area. It is not a
  suitable drop-in Tamil Nadu checkpoint for these four classes.

No checked checkpoint has been validated here for the exact twelve-band input,
normalization, four target classes and Tamil Nadu use. That requirement remains
open. Completing it requires an appropriately licensed trained decoder/checkpoint,
its preprocessing/class contract and a held-out evaluation; arbitrary channel
padding or relabelling nine-class outputs would not satisfy it.

## Verification boundaries

API tests cover approval/job atomicity, deduplication, version binding, independent
progress visibility, stale-worker fencing, owner privacy, staff review and queue
pagination beyond 100 items. Predictor tests check patch counts and CPU fallback.
Chromium checks signup, submission, automatic queueing, owner progress, staff
queues and workspaces. Its overlay toggle uses an explicitly labelled synthetic
browser-only fixture, never a fabricated satellite benchmark. Actual remote
imagery/inference execution is documented in [the baseline guide](OPEN_SOURCE_LAND_COVER.md).
