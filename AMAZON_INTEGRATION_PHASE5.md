# Amazon integration — Phase 5: observed-route optimization benchmark

## Purpose and source
Use the locally available Amazon Last Mile Routing Research Challenge 2021
model-apply input/score files: 13 historical routes with original stop
locations, directional travel-time estimates, package service times/windows
and recorded stop sequences. The dataset is provided under CC BY-NC 4.0;
keep raw data private and observe its license. This is a small four-city
local subset, not evidence of national or Indian generalization.

## Method
- One vehicle, the identical set of original dropoff stops and the original
  station; return to station included in every comparison. No synthetic
  parcels, customer features, vehicle count, or travel-speed assumptions.
- Recorded order uses the supplied actual sequence. Greedy nearest-neighbour
  chooses the smallest outgoing directed travel time; stop identifiers break
  ties. Raahi calls its existing production PyVRP solver with 350 iterations
  and fixed seed 42; the recorded sequence is withheld from the solver.
- Travel-only experiment relaxes service, windows and capacity so all
  methods address the same routing subproblem. The solver uses ceil-rounded
  seconds; reported travel times sum the original decimal matrix entries.
  Nonzero diagonal entries are normalized to zero for the solver and never
  counted in route scores; no actual source file is edited.
- Independent route replay checks coverage/duplicates, depot return,
  feasibility and planned duration. A second sensitivity experiment adds
  the sum of observed planned parcel service times and conservatively
  intersects all specified parcel windows at each stop, enforcing completion
  before the intersection ends. Time is relative to original recorded
  departure; replay fixes departure. A generous 48-hour bound is not an
  observed driver shift. Actual capacity, mass, service and waiting remain
  unknown. Incompatible intersections are explicitly marked unavailable.
- Matched comparisons include only complete, replay-feasible routes for
  the methods being compared. Partial routes are never treated as savings.
  The same three-way cohort is used in primary totals; the constrained
  comparison also reports pairwise valid cohorts.
- Scaling uses nested 50, 100, 150 and up-to-200 stops from the largest
  locally available route (stable ID order); 3 same-seed runs per size.
  Timings are machine-specific and include solver construction/replay,
  not input loading or ML evaluation. They are not production load tests.
- No measured road distance exists in the provided matrices. Geodesic
  distances are separately calculated as straight-line distances. An
  assumption-based calculator shows modeled fuel/CO2/time-value differences
  with editable parameters, including negative values. None are actual
  Amazon costs, emissions or guaranteed savings. No predicted failure
  prevention is attributed to the route optimization.

## Reproduce
From repository root, install pinned requirements, then:

    python scripts/benchmark_amazon_routing.py --source PATH_TO_almrrc2021-data-training --out PATH_TO_OUTPUT/amazon_routing_evaluation.json

For slow machines, use the same command with --checkpoint --start 1 --end 3
(and other nonoverlapping ranges through 13); then --aggregate to verify
source hashes and combine all 13 checkpoints and run scaling. Keep checkpoints
and raw source data out of Git. The aggregate output contains no route IDs,
parcel IDs, coordinates or raw matrix entries.

Configure the backend before launch:

    $env:RAAHI_AMAZON_ROUTING_DIR = "PATH_TO_OUTPUT"

Follow phase 3/4 guides for regional scenario and ML evidence configuration.
The Benchmarks page calls GET /api/v1/benchmarks/amazon-routing; only the
validated aggregate evidence is returned. Missing, invalid or public-mode
configuration disables the panel. The planning engine and existing synthetic
slot-model behavior are unchanged.

## Results (local completed run)

- 13 source routes, 2,038 dropoff stops and 3,129 parcel entries.
- Two routes failed independent replay because of duplicate source package
  identifiers (four duplicate entries across the two); keep them in the
  audit but exclude them from all savings comparisons. One unused
  nonzero source diagonal entry was normalized to zero in the solver.
- Primary matched cohort: 11 routes, 1,746 stops, 2,674 parcel entries.
  Recorded order 152,161.1 s; nearest neighbour 158,687.0 s; Raahi
  137,458.1 s. Raahi reduced estimated travel time by 9.66% vs recorded
  and 13.38% vs nearest neighbour. It won on all 11 matched routes.
  Geodesic length: 754.36 km recorded vs 734.74 km Raahi (not road km).
- Stricter service-and-window replay: 10/13 recorded, 9/13 nearest,
  11/13 Raahi are complete and feasible under the modeled rules.
  On 10 recorded-vs-Raahi paired feasible routes, travel time falls
  9.29%, planned elapsed time (including planned service/wait) falls 2.00%.
  All three methods share eight feasible routes; report them separately.
- Scaling median solver times: 50 stops 0.687 s; 100 1.091 s;
  150 1.322 s; 192 1.700 s; 3/3 complete valid replays at each size.
- Verification: 12 targeted Python tests passed, actual aggregate API
  and public-mode gate passed, final typecheck and lint passed.
  Next.js optimized compilation succeeded; full build completion was
  not verified because session polling was blocked by an unexpected
  external telemetry request. Manual browser and full regression pending.
