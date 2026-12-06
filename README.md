# SmartBOM & Order-to-Dispatch Copilot

**Local enterprise-depth prototype, not a production-ready deployment.** A local planning demo for modular office furniture: multi-level BOM explosion and plant stock shortages; TensorFlow demand and dispatch/installation delay models; and a NetSuite-shaped mock sync console. **All seeded SKUs, BOMs, inventory, customer records, prices, delivery outcomes and default history are illustrative—not AFC production records.** Models are not validated for operational decisions. No Oracle calls are made. This is not an Oracle-certified integration; payloads demonstrate the shapes and concepts and require tenant-specific schema verification before any integration.

## Requirements

- Python 3.11 with venv support; Node.js 18+ and npm. Python 3.11 and Node 22 were used for the demo.
- Enough disk for TensorFlow (about 2 GB installed). CPU is sufficient; a GPU and credentials are not required.
- Commands below are for macOS/Linux shell. Open two terminals; execute them in the project root. In Windows use the matching virtual-environment and path syntax.

## Setup and seed

```bash
cd '/workspace/Projects/AFC homework' # or cd to your extracted demo folder
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
.venv/bin/python backend/seed.py
.venv/bin/python backend/enterprise_seed.py
cd frontend && npm install && cd ..
```

The baseline seed creates `backend/data/smartbom.db`, 2 plants, 15 finished products, assemblies, raw materials, stock and 104 weeks of history. The enterprise seed adds illustrative machine centers, routing and policies without overwriting existing configuration. It is repeatable and preserves existing records, including sync logs. Some raw material stocks are deliberately low. Optionally put local `*superstore*.csv` and `*dataco*.csv` under `backend/data/kaggle/` **before first seeding**; the adapters use supported Superstore Furniture fields and DataCo late-delivery/ship fields as rough proxies. With missing/unusable files they generate deterministic synthetic data. No dataset or credentials are downloaded. Sources are surfaced by the catalog; synthetic examples are not AFC sales or outcomes. Existing historical rows are preserved on reseed, so to replace prior synthetic history with new CSV data use a **fresh database** (back up the old one first; it contains sync logs), then seed and retrain. DataCo-derived BOM, plant and customization features are proxy values.

## Train or load models

The original two CPU models and the separately versioned enterprise models are included in `backend/models/`. To retrain both after seeding:

```bash
.venv/bin/python backend/train_models.py
(cd backend && ../.venv/bin/python -m ml.trainer)
```

The demand model predicts the next week from an 8-week window, recursively forecasts future weeks and explodes predicted finished-goods demand into leaf components. The demand metrics are holdout MAE/RMSE in items/week (chronological split); the classifier reports holdout accuracy, precision, recall and F1. The delay model uses order size, BOM depth/components, lead time, customization, mode and plant. Risk tiers are demonstration thresholds (low < 0.4, medium < 0.7, high ≥ 0.7), not calibrated commitments. TensorFlow may print CUDA warnings on CPU-only machines; no GPU is necessary.

## Run locally

Terminal 1, from the project root:

```bash
cd backend
../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Terminal 2, from the project root:

```bash
cd frontend
npm run dev -- --host 127.0.0.1 --port 5173
```

Open **http://127.0.0.1:5173**. To enable the optional *local mock* webhook simulator, export a strong random `NETSUITE_WEBHOOK_SECRET` in terminal 1 before starting the API (e.g. `export NETSUITE_WEBHOOK_SECRET="$(../.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')"`); do not commit or share it. Without it, the simulator is disabled. The mock HMAC convention is not verified against Oracle.

Open **http://127.0.0.1:5173**. API health: http://127.0.0.1:8000/health. Interactive OpenAPI: http://127.0.0.1:8000/docs. Vite proxies API calls to port 8000. `.env` is loaded from the project root. By default the database path is absolute under `backend/data`, independent of the working directory. If you override `DATABASE_URL`, use an absolute SQLite URL so seeding and the API use the same database.

## Walkthrough

1. **Order & BOM:** pick Panel Pro, a quantity such as 100, `GN-ECOTECH-12`, and a target date; explode the order. Red rows indicate shortages. Requirements are gross, multi-level quantities; available stock is not netted against intermediate assemblies. Repeated materials are aggregated before comparing with available stock, and deficits are plant-specific (`on_hand - allocated`), not reservations.
2. **Intelligence:** select a SKU and generate its historical and eight-week forecast and component requirements. Set order quantity, customization, shipping mode and lead-time window to score dispatch/installation delay risk. These are synthetic-trained illustrative predictions, not actual AFC performance.
3. **NetSuite sync:** trigger a mock order; opt into the forced transient error, then retry using the same idempotency key. Inspect the failed and successful attempts, local-to-NetSuite comparison, and payloads for `salesOrder`, `workOrder` and `itemFulfillment`. Replaying a successful key returns the existing result; reusing it with a changed order is rejected.

`MOCK_NETSUITE=true` is the default. Live settings are placeholders for a future implementation; live traffic is deliberately blocked even if `LIVE_NETSUITE=true`. The mock uses illustrative IDs and cannot validate real tenant schemas, permissions or account configuration. There are no live credentials or calls.

## Checks

From the backend directory while the API is running:

```bash
../.venv/bin/python -m pytest tests -q
../.venv/bin/python tests/smoke_api.py
../.venv/bin/python tests/smoke_enterprise.py
```

The smoke test seeds no data: it expects the API, seed and saved models to be ready. It checks health, catalog, multi-level BOM, shortages, forecast, risk, mock failure/retry, replay/conflict, logs, missing SKU and invalid inputs. The smoke test writes mock sync logs. For a production bundle sanity check:

```bash
cd frontend
npm run build
```

All data stays locally in SQLite and the `backend/models` files. This demo has no authentication and is designed for loopback-only use—not internet exposure, multi-user production, or production integrations.

## Enterprise workflow and 3-minute walkthrough

The original Order & BOM, Intelligence and NetSuite screens remain available. The Enterprise command center adds:

1. **Overview / project (about 1 minute):** inspect the two demo plant aliases, 11 sample centers and reservation-backed utilization. Create two zones, add Panel Pro and mesh chair SKUs, choose per-zone installation dates and specify transit, installation and QA day offsets. Simulate, expand the catalog BOM, and inspect gross/net materials, POs, operation bars, zone milestones and readiness blocks. Push the simulated project to **mock** ERP to create a mock sales order and a mock work order per scheduled operation; no dispatch occurs. Replay uses the same idempotency key.
2. **ML workbench (about 1 minute):** request a 4- or 12-week forecast with weekly P10/P50/P90, material rollup and reorder signal; inspect the synthetic holdout metrics. Change risk inputs and run the risk model, then inspect integrated-gradient attributions **in logit units**, not percentage-point causes. Inject a simulated center fault and inspect its reconstruction error and heuristic capacity factor. If a work-center code is provided, it persists as simulated telemetry and affects later MRP until stale.
3. **ERP / copilot (about 1 minute):** review mock records, jobs, payloads and drift; retry due jobs or run the due-job processor; optionally trigger the signed mock webhook when the local secret is set. Ask the copilot, for example, “Which raw materials will stock out if we accept a 1,200-unit Panel Pro order for Gurugram next month?” It runs a read-only MRP what-if, cites returned quantities and labels its date assumption. The open blocked-work-order question is not supported with authoritative data and returns unavailable rather than guessing.

## What is modeled—and what is not

- The requested Unit 1/Unit 2 names map to existing `GN-ECOTECH-12` and `GN-ECOTECH-II` IDs so legacy endpoints stay compatible. Machine names, routes, rates, procurement leads, BWR/CRCA labels and yields are **unverified illustrative configuration**, not assertions of actual AFC capacity or material grades. Material-grade labels are not enforced. The BIFMA lab entry is illustrative and does not imply a test result or certification.
- Net MRP accounts for on-hand, allocated stock and safety stock, then propagates net production through the BOM. Inventory is pooled across plants; transfers and replenishment receipts are not modeled. The scheduler uses calendar days, not a factory holiday calendar, and only recorded reservations; shared SKUs are pooled to the earliest zone deadline, not separately allocated by floor. It does not reserve stock, book capacity, create real POs or certify feasibility. Finish/dimension inputs do not modify the recipe.
- Demand quantile bands are uncalibrated; the sum of marginal weekly P90 values is **not** a cumulative P90. The delay model and anomaly model use synthetic examples. Integrated gradients attribute logit changes relative to a model baseline; they do not establish causality. Telemetry-derived capacity is an explicit heuristic, not a measured machine capacity. Absent or stale telemetry is unknown, not healthy.
- NetSuite-shaped records, state, retry jobs, webhook signatures and drift are local simulations—not Oracle-certified schemas or a live integration. The exponential retry queue is durable but requires an external scheduler to call `POST /api/v1/enterprise/erp/jobs/process-due`; it does not run automatically. A webhook requires `NETSUITE_WEBHOOK_SECRET` and validates an HMAC-SHA256 demo convention; real NetSuite event authentication/protocol has not been verified. No live request is made even if credentials are supplied.
- This is **not production-grade**: it has no authentication/RBAC, tenant isolation, verified ERP integration, deployment/monitoring, validated real plant data, robust factory calendars or production migration process. Do not expose it to the internet or use its outputs for manufacturing decisions. SQLAlchemy models are additive, but `create_all` is not a migration tool: an older enterprise database may require a schema migration (or a new demo database). Back up existing SQLite data before any migration; seeding does not overwrite existing routes or policies.
- `smoke_enterprise.py` writes simulated ERP and telemetry records and requires a locally configured webhook secret. The older smoke script writes mock sync logs. Use a disposable database if you do not want test records.
