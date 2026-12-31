# Priority 1 - Phase 7: Existing-feature integration

Scope: integrate the existing Raahi regional demo and research evidence; no new priority or Phase 8 work.

## Changes
- Orders: independently labeled retrospective Amazon screening on exact matching historical parcel IDs, batch-bound; historical review suggestions are not synthetic intervention predictions. Clear order details on batch change.
- Business Impact: existing historical routing benchmark and assumptions calculator accessible directly; simulated ROI remains independent, and calculated state cannot survive a batch switch.
- Live Operations: regional traffic location choices and exact location matching; road-closure choices from active simulation nodes; eligible rider selection; regional urgent coordinates and validation; no Bengaluru fallback for missing route geometry. Guided demo reset cannot replace a non-original Bengaluru scenario.
- Alternatives: collection point times use the scenario shift.
- Evidence API: only regional-source batches can receive historical parcel screening. Existing synthetic risk model remains the planner's operational model.

## Validation
- TypeScript: tsc --noEmit --incremental false passed.
- 14 focused tests passed (regional, Phase 7, Amazon risk and routing).
- 23 simulation/alternatives/business tests passed in offline mode; the one mocked OSRM test requires offline mode off, and passed separately (no network calls). 38 test cases passed in total.
- scripts/validate_phase7.py uses independently configured local Phase 2/4/5 artifacts and a temporary database; seven scenarios passed API checks for orders, routes, rider assignments, ROI, evidence, simulation, and customer tokens. Previous-region tokens are rejected.

| Region | Orders | Historical scores |
|---|---:|---:|
| Austin | 156 | 156 |
| Boston | 151 | 151 |
| Chicago | 163 | 163 |
| Los Angeles | 150 | 150 |
| Seattle | 154 | 154 |
| Bengaluru (Amazon-informed synthetic) | 60 | 0 |
| Bengaluru (original synthetic) | 60 | 0 |

Historical scores are retrospective research, not observed future outcomes. No changes to synthetic model training or cost optimization. Remaining limitations: browser click-through of the revised UI has not been performed; local evidence is not published to production. Regional location bounds are a coarse consistency guard, not a verified service polygon.
