# Changes made in this review

## Bugs fixed
1. NetSuite sync log timestamps were UTC but sent without a timezone, so browsers showed them wrong (5.5h off in India). Now sent as UTC and shown in local time. (backend/app/services/netsuite_connector.py, frontend main.tsx)
2. "Simulate a retryable failure" was ticked by default, so your first sync always failed. Now opt-in, as the README says.
3. `crypto.randomUUID()` crashes on non-HTTPS pages (e.g. opening the app via a LAN IP) and blanked the Enterprise tab. Now a safe `uuid()` helper (frontend/src/api.ts).
4. Validation errors said only "Request validation failed." Now they name the field, e.g. "quantity: Input should be less than or equal to 500". (backend/app/main.py)
5. Enterprise forecast could treat negative stock (allocated > on hand) as available. Clamped at 0. (ml_enterprise.py)
6. Success/info messages used the red error icon. Fixed.

## UI
- New readable, token-based stylesheet (style.css); larger text, better contrast, sticky table headers, focus rings.
- New Views.tsx: materials / purchase-order tables, zone cards, severity-coloured alerts, KPI summary, attribution bars, telemetry result card, status badges.
- Project planner pre-filled with demo values; copilot has clickable example questions; lead-time slider is usable (0-120).

## Not verified
The sandbox had no FastAPI/TensorFlow/Vite, so backend tests and `npm run build` were NOT run. Frontend was bundled with esbuild and exercised in a real browser against mocked API responses. Please run:
  python -m pytest tests -q   (from backend/)   and   npm run build   (from frontend/)
