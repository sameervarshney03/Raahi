# Raahi · Phase 5 Full-Platform & Hackathon Demonstration Script

Launch both servers from Windows PowerShell (`e:\lastmile`):
- **Backend API (`http://127.0.0.1:8000`):** `.\.venv\Scripts\python.exe -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000`
- **Frontend (`http://127.0.0.1:3000`):** `cd e:\lastmile\frontend; npm run dev`
- **Optional Live OSRM Check:** `.\.venv\Scripts\python.exe scripts\verify_osrm.py --endpoint https://router.project-osrm.org` (or `--endpoint http://127.0.0.1:5000` for local Docker OSRM)
- **Optional Backup Streamlit App:** `.\.venv\Scripts\python.exe -m streamlit run app.py`

---

## Part 1 — Planning, Consolidation & Geographical Analytics (`/`, `/routes`, `/orders`, `/risk`, `/consolidation`)

1. **Overview (`/`):** Review `DEMO_SEED42` (`60/60` assigned, `S1 -> Plan D` saving `₹10.85/order`, `24` visits saving `108m` gate entry) and stacked Cost Comparison chart.
2. **Route Planner + Geographical Layers (`/routes`):**
   - Confirm explicit routing status (`Offline Haversine (Estimated)` or `OSRM Road Network (Live/Cached)`).
   - Switch **Geographical Layer** to **Predicted Failure Risk** / **Order Density Heatmap** / **Observed Failed Deliveries**, showing the interactive legend, min-sample-size guard (`n >= 3`), and Area-Level statistics table.
3. **Orders & Dataset Readiness (`/orders`):** Point out the 4 downloadable anonymised real-data templates (`orders`, `historical_attempts`, `riders`, `delivery_outcomes`), upload a CSV (`three_parcel_fixture.csv`), inspect the **Post-Upload Data Quality Report**, and reload `DEMO_SEED42` from Overview.
4. **Failure Prediction (`/risk`) & Consolidation (`/consolidation`):** Inspect top review candidates (`Avoidable Retry ₹`) and expand `V_E17` (`A101`, `A102`, `A103` saving `6 min`).

---

## Part 2 — Business Impact & Simulator (`/simulator`, `/business`)

1. **Cost Simulator (`/simulator`):** Toggle **Active-Route** (`₹1,702.72`) vs **Fixed-Shift Payroll** (`₹5,264.03`, `₹4,320.00` fixed fleet payroll) and inspect the reconciled per-order ledger.
2. **Business Impact (`/business`):** Select **30-Seed Historical Benchmark**, configure daily volume (`800`), subscription (`₹15,000/mo`), implementation (`₹50,000`), inspect Conservative/Central/Optimistic ROI, provenance ledger, and optionally enter a verified vehicle CO₂e factor (Tailpipe vs Well-to-Wheel) without invented defaults.

---

## Part 3 — 12-Step Live Operations & Customer Portal (`/live`, `/customer/track/[token]`, `/rider`)

1. Open **Live Operations (`/live`)** and click **Demo Mode** to reveal the 12-step walkthrough.
2. Start simulation (`60x`), advance into mid-shift (`10:15 IST`), click moving rider markers (`R1–R4`) to inspect telemetry, and trigger **Rider Breakdown (`R2`)**.
3. Inspect the **Proposed Route Reoptimisation** & **Service Recovery Economics** card (`9/13` rescued = `69.2%`, immediate op. spend vs adjustable future retry cost, operational exception for `4` unplaceable parcels) + **Decision Explanation**, then **Accept Revised Plan**.
4. Open a **Customer Portal** link (`/customer/track/[token]`) on mobile (`390 px`), add a landmark, authorize security desk, and verify the incoming request lands on `/live` without exposing other customers' orders.
5. Finish on mobile **Rider View (`/rider`)** and click **Reset Demo State** when done.

## Submission demo workflow (updated)

- **Overview:** Reset demo returns to the original seed-42, 60-order batch. Customize demo creates a separate synthetic batch with 20–100 orders and an integer seed from 0 to 999999. Repeating seed and count reproduces orders; custom configurations use offline estimated routing and the same four-rider fleet, so some larger batches may contain unassigned parcels. No new historical ML training data is created by changing the order seed.
- **Live Operations:** Start/pause/resume the simulation, pause to step through the next delivery event, and restart to clear simulated progress for the active batch. The guided demo uses the original fixture and follows its scripted steps. Disruption controls inject synthetic events, not real traffic reports.
- **Customer requests:** Search by order ID, select any order from the current batch, and open its tracking link. Old batch tokens cannot view or modify orders in the current batch.
- **Advanced tools:** Delivery alternatives, Benchmarks & ML and private GPS (when enabled) remain accessible in the navigation's Advanced tools section. Model calibration and routing settings are under Advanced routing and risk settings on the Cost Simulator.
