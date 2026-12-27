# Delivery alternatives (offline scenarios)

Open **Delivery Alternatives** in the sidebar. These are read-only dispatcher planning previews, not live dispatch mutations. They use anonymized or synthetic scenario inputs and do not send notifications. A stale batch/snapshot is rejected.

## Collection points
Pick a hypothetical site pin or reuse a nearby order pin; this does not prove a facility exists. Choose receiving hours, distance radius, storage count and weight, then select nearby prepaid orders under explicit assumed consent. The server rejects COD, duplicate/unknown/attempted orders, incompatible windows, distance and capacity violations. It reruns the same offline grouped-visit planner on the original and hypothetical batches, reports visits, driving distance, route minutes and travel + labour costs, and only reports a saving when both plans feasibly serve the same full batch. The model excludes collection staff, storage and customer pickup travel costs. Facility availability, actual customer consent, custody, pickup verification and applying the new plan are future operational work.

## Walking and parking
Select a rider and contiguous Plan D stops, enter a hypothetical parking pin, walking speed/detour, carrying and walking limits and parking search assumptions. Compare direct estimated driving with parking once, a walking loop returning to the vehicle, then driving to the next stop/depot. Both alternatives replay the selected stop windows and downstream deadline; the parking option also checks assumed permission, weight and walking length. Time saving is suppressed if either alternative is infeasible. No real parking availability, pedestrian network, access restrictions or safety has been verified.

## Workload balancing
Find up to three whole-visit transfers from the longest route using independent route replay, full coverage checks, load and shift constraints, and an explicit operating cost increase cap. Search is bounded (120 orders, 20 riders). It reports before/after route durations, parcel counts, cost and proposed moves, and can correctly return no feasible improvement. It does not apply transfers or alter parcel custody. Actual dispatch acceptance and risk rescoring remain future work.

The alternatives impose conservative assumptions and intentionally avoid creating live routes for unverified locations or changing delivery custody. Local tests cover rejection paths, equal coverage, route feasibility, and snapshot/order immutability; browser walkthrough is pending.
