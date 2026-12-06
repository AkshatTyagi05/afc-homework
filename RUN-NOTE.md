# SmartBOM enterprise upgrade — local run note

Test environment: Dexto Cloud, Python 3.11.2, Node 22.23.5, TensorFlow 2.18.1 CPU. All factory/ERP data and model labels are illustrative; no live NetSuite or AFC systems were contacted.

## Commands and outcomes

- `.venv/bin/pip install --retries 1 --timeout 15 pytest httpx joblib scikit-learn`: passed. An earlier background install failed with hidden output during a shared-computer lifecycle conflict; the foreground retry succeeded.
- `.venv/bin/python backend/enterprise_seed.py`: passed on the existing baseline SQLite database; 7 sample Unit 1 and 4 sample Unit 2 centers, retaining old plant codes. A separate fresh in-memory seed was checked twice by the MRP tests.
- `(cd backend && ../.venv/bin/python -m ml.trainer)`: passed; wall time 9.127 s (internal training/save 4.799 s). Three new versioned TensorFlow/Keras artifacts, joblib preprocessing, and metrics saved; the existing two models remain. Synthetic holdout metrics: forecast MAE 4.962, RMSE 6.138, P10–P90 coverage 75.7%; risk ROC-AUC 0.597, precision 0.505, recall 0.477. These are not production validation.
- `PYTHONPATH=backend .venv/bin/python -m pytest -q backend/tests`: **40 passed**, one Starlette/httpx deprecation warning.
- `cd frontend && npm run build`: passed; Vite warned the minified JS chunk is 644.70 kB, above 500 kB.
- `cd backend && ../.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`: passed after restarting the original local server. An ephemeral local webhook test secret was set privately for this run.
- `cd backend && ../.venv/bin/python tests/smoke_api.py`: passed all original health, catalog, BOM, forecast, risk, mock sync/retry/logs and error checks.
- `.venv/bin/python backend/tests/smoke_enterprise.py`: passed twice: 11 work centers, phased two-zone MRP and readiness blocker; 12-week quantiles/material rollup; risk and integrated gradients; persisted simulated CNC fault and corresponding scheduler factor; cited copilot what-if; mock project SalesOrder/15 WorkOrders, replay and conflict; signed mock webhook and rejected unsigned webhook. The smoke test writes mock ERP and simulated telemetry rows; no actual order, PO, allocation or dispatch is made.
- The first version of the enterprise smoke test expected a raw PO at 450/500 units and failed because existing intermediate inventory covered all raw net requirements. The test was corrected to use a larger order; the algorithm was not altered to force a shortage.
- An initial route-inspection one-liner assumed every FastAPI router object had `.path` and raised `AttributeError`; inspecting the generated OpenAPI instead confirmed the routes.

## Current limitations

No live NetSuite, Oracle-certified schemas/signature protocol, automatic retry worker, authentication/RBAC, production deployment, migrations, actual AFC stock/routings, validated models or BIFMA certification. BWR/CRCA grade labels are not enforced. Project scheduling is a deterministic calendar-day simulation: pooled stock and shared SKUs use the earliest zone deadline, with no actual inter-plant transfers, per-floor allocation, reservations or supplier confirmations. Missing/stale telemetry is unknown and simulated readings use a disclosed heuristic. See README for details and demo steps.

- Desktop browser: passed overview, multi-zone MRP, expandable BOM, timeline, mock project push/replay, 4-week forecast, risk sliders/attributions, telemetry, copilot, ERP retry, webhook and drift resolution, plus original BOM. A separate browser check showed the 12-week P10–P90 shaded interval and chart. Mobile viewport remains unverified because the scoped browser did not permit changing viewport size.
- A first 12-week browser selection using the generic label timed out without selecting anything; a semantic Playwright selection succeeded. One attempted frontend edit used the wrong relative path and failed with `FileNotFoundError`; correcting the working-directory path succeeded and the final build passed.
- Portable archive integrity and extraction checked with Python `zipfile`; after copying `.env.example`, both seed scripts ran successfully from the extracted package, and its OpenAPI routes and saved model pointer were present. TensorFlow printed non-fatal CUDA plugin warnings on CPU.
