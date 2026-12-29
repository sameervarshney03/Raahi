# Public dataset fit for Feature 2

Decision: retain Raahi's deterministic synthetic Bengaluru dataset as the default application and demonstration data. Do not import an external dataset as if it were an operational Raahi batch, and do not fabricate missing fields to make an external source pass the order CSV validator. The user authorized a public dataset only if it improves this project; the available sources are useful for narrower, separately labelled research benchmarks.

## Sources checked

- Amazon Last Mile Routing Research Challenge: [source description](https://www.amazon.science/publications/2021-amazon-last-mile-routing-research-challenge-data-set), [data schema](https://github.com/MIT-CAVE/rc-cli/blob/main/templates/data_structures.md), [download and license](https://registry.opendata.aws/amazon-last-mile-challenges/). It contains 9,184 historical US routes with obfuscated stop coordinates, package dimensions and delivery time windows, observed sequences, and travel times. The release is CC BY-NC 4.0, so any later benchmark must retain attribution and comply with noncommercial terms.
- LaDe: [dataset card](https://huggingface.co/datasets/Cainiao-AI/LaDe). It contains package, courier and task-event information for Chinese cities. The delivery subset's listed fields do not cover Raahi's required parcel weight, payment method and historical first-attempt features.
- Delivering Data: [Zenodo record](https://zenodo.org/records/15310106). It has actual shipment weights and time windows, but exact locations are deliberately withheld; the supplied distance/time matrices cannot be treated as Raahi WGS84 pins. The record is CC BY 4.0.

## Fit against Raahi's order CSV

| Raahi field or assumption | Amazon release | Consequence |
| --- | --- | --- |
| `order_id`, `entrance_id`, `lat`, `lon` | Obfuscated package and stop IDs and stop coordinates | Can support a separate route/stop benchmark; physical entrance identity and pin accuracy are not established. |
| `date`, `window_start`, `window_end` in IST | Historical US routes and UTC delivery windows | A timezone conversion and selection of same-day windows would be needed; US geography and depot cannot validate an Indian dispatch operation. |
| `weight_g` and rider capacity in grams | Package dimensions and vehicle volume capacity, not shipment mass | Cannot infer weight from dimensions or claim weight-constrained Raahi routes are based on measured weights. |
| `payment`, `address_type`, `address_complete`, `prior_attempts`, `prior_failures`, `preferred_slot` | No equivalent verified fields in the published route/package schema | Filling these with defaults would be scenario assumptions, not real observations; COD, risk, and preference claims would be invalid. |
| Indian depot, travel rates in INR and local road routing | US depots/routes and published travel-time matrices | Existing Bengaluru settings would produce meaningless distance, cost, and savings comparisons. |

## Scope and future use

Keep the 20-order upload fixture and 60-order seed visibly synthetic. A future public-data benchmark may evaluate only the overlapping route/stop questions, using an isolated adapter and source attribution, with absent fields excluded from reported metrics. No public dataset was downloaded or committed in this review. Feature 2's CSV intake/validation can be assessed locally with synthetic fixtures; a real Indian operational pilot remains unverified and is not a prerequisite for preserving the demo.
