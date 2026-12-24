# Draft email template (proposed): Contract deal coverage

> Draft generated without a model from the evidence package of this opportunity. It is a proposal, not an existing procedure: it names no owner, sets no deadline and states no policy. Every hour and dollar figure is a hypothesis, and no saving has been validated in operation.

- Opportunity: `op-d0dcaf3a104b`, rank 2, tier `quantified_window_only`, confidence low
- Evidence base: 9 incidents across 14 messages in 13 threads and 5 active months, observed from 1999-12 to 2001-12 in mailbox `mailbox_01`.
- Evidence package: `evidence_package.json` in this folder. Every figure, quote and reviewer sentence below is read from it.

## How to use

Fill every field in square brackets from the message that reports the exception. The template names no recipient and states no deadline; choose both before sending.

## Template

```text
Subject: Flow outside deal or contract coverage: [meter number], [flow period]

Hello [recipient],

Flow was recorded at the meter below in a period that no deal or contract appears to cover:

- Meter: [meter number]
- Deal or contract: [number and effective period]
- Flow period: [dates]
- Volume: [MMBtu]
- Source message: [path and Message-ID]

Please confirm which action applies: [one of the requests listed below this template, or another].

Regards,
[sender]
```

## Requests made in the cited cases (reviewer assertions)

What the cited messages asked for, as summarized by the reviewer.

- `hoff_heller` (`expired_contract`, checks: `supported`)
  - Issue (reviewer assertion): 36,085 MMBtu flowed after the purchase contract expired; volume booked to Strangers Gas.
  - Requested (reviewer assertion): Extend purchase contract, create a new deal and contract, or approve write-off.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 36,085 MMBtu; comparison with the flows extracted from the sender's own text: `consistent`; extracted 36,085 MMBtu (`computed`) in `mailbox_01/logistics/2020.`.
- `hughes_1_cmp` (`expired_transport_contract`, checks: `inconclusive`)
  - Issue (reviewer assertion): Gas continued flowing after the EOG transport contract expired; volumes booked to Strangers Gas.
  - Requested (reviewer assertion): Obtain a deal to purchase the volumes.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: no MMBtu volume in the reviewer text.
- `masked_counterparty_m1_m2` (`contract_transition_and_missing_deal`, checks: `partially_supported`)
  - Issue (reviewer assertion): The [withheld] contract ended February 28, 2001; the replacement contract sent to the counterparty remained unsigned. May gas at meters [METER_ID] and [METER_ID] was placed on Strangers Gas, with no May deals identified and payment outstanding.
  - Requested (reviewer assertion): Confirm the purchasing counterparty and contract basis, establish the appropriate May deal, and reconcile the supplier payment.
  - Outcome (reviewer assertion, not machine-verified): `replacement_contract_unsigned_and_may_treatment_unconfirmed`
  - Volume check: no MMBtu volume in the reviewer text.
- `rusk_lone_star` (`partial_deal_coverage`, checks: `partially_supported`)
  - Issue (reviewer assertion): 30,287 MMBtu flowed across periods only partially covered by three deals.
  - Requested (reviewer assertion): Extend some or all deals, create a new deal, or approve write-off.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 30,287 MMBtu; comparison with the flows extracted from the sender's own text: `conflict`; extracted 16,529 MMBtu (`computed`) in `mailbox_01/logistics/2012.`.
- `sarco_lateral_m1` (`missing_or_inconsistent_deal_and_nomination`, checks: `supported`)
  - Issue (reviewer assertion): No initial deal, later period inconsistency for deal [BUSINESS_ID], and subsequent flow without nomination.
  - Requested (reviewer assertion): Create and associate valid deal, correct periods, and address later flow.
  - Outcome (reviewer assertion, not machine-verified): `deal_[BUSINESS_ID]_created_later_period_correction_not_confirmed`
  - Volume check: no MMBtu volume in the reviewer text.
- `south_katy` (`historical_and_future_coverage_gap`, checks: `supported`)
  - Issue (reviewer assertion): September and October volumes lacked confirmed coverage; deal [BUSINESS_ID] was also nearing expiry while gas continued flowing.
  - Requested (reviewer assertion): Regularize historical volumes and extend or replace the deal for future production.
  - Outcome (reviewer assertion, not machine-verified): `renegotiation_pending`
  - Volume check: no MMBtu volume in the reviewer text.
- `southern_union_lockhart` (`expired_deal`, checks: `supported`)
  - Issue (reviewer assertion): 16 MMBtu flowed after deal [BUSINESS_ID] expired; volume booked to Strangers Gas.
  - Requested (reviewer assertion): Extend existing deal, create a new deal, or approve write-off.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 16 MMBtu; comparison with the flows extracted from the sender's own text: `no_extraction`.
- `texas_city_m1` (`deal_coverage_gap`, checks: `supported`)
  - Issue (reviewer assertion): 1,075 MMBtu flowed in May 2000. Deal [BUSINESS_ID] covered April and resumed June 13, leaving a coverage gap from May 1 through June 12.
  - Requested (reviewer assertion): Extend Deal [BUSINESS_ID], create a new deal, or obtain write-off approval.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 1,075 MMBtu; comparison with the flows extracted from the sender's own text: `consistent`; extracted 1,075 MMBtu (`computed`) in `mailbox_01/logistics/2017.`.
- `texoma_tejas_m1` (`expired_deal`, checks: `supported`)
  - Issue (reviewer assertion): 11,980 MMBtu flowed from January 1 to 4, 2000 after Deal [BUSINESS_ID] expired on December 31, 1999; volumes were booked to Strangers Gas.
  - Requested (reviewer assertion): Extend Deal [BUSINESS_ID], create a new deal, or obtain write-off approval.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 11,980 MMBtu; comparison with the flows extracted from the sender's own text: `consistent`; extracted 11,980 MMBtu (`computed`) in `mailbox_01/logistics/2002.`.
- `wellhead_meters_m1_m2` (`deal_effective_date_and_missing_coverage`, checks: `partially_supported`)
  - Issue (reviewer assertion): Meter [METER_ID] began flowing one day before Deal [BUSINESS_ID] became effective; the deal was extended to cover February 10. Meter [METER_ID] had February flow despite Deal [BUSINESS_ID] covering only January, and was temporarily placed on Strangers Gas pending contract review.
  - Requested (reviewer assertion): Validate deal effective dates against meter flow, establish valid coverage for meter [METER_ID], and arrange the required accounting treatment.
  - Outcome (reviewer assertion, not machine-verified): `meter_[METER_ID]_extension_confirmed_meter_[METER_ID]_pending`
  - Volume check: no MMBtu volume in the reviewer text.

## Exception types in this group

As assigned by the reviewer to the cases of this group:

- `contract_transition_and_missing_deal` (cases: 1)
- `deal_coverage_gap` (cases: 1)
- `deal_effective_date_and_missing_coverage` (cases: 1)
- `expired_contract` (cases: 1)
- `expired_deal` (cases: 2)
- `expired_transport_contract` (cases: 1)
- `historical_and_future_coverage_gap` (cases: 1)
- `missing_or_inconsistent_deal_and_nomination` (cases: 1)
- `partial_deal_coverage` (cases: 1)

## Estimates (hypotheses)

Built from unvalidated effort minutes and a curated case sample, at a blended rate of 85 USD per hour. They are not measured effort.

| Figure (hypothesis) | Low | Base | High |
|---|---:|---:|---:|
| Minutes per incident | 20 | 40 | 70 |
| Minutes over the observed window | 180 | 360 | 630 |
| Hours over the observed window | 3.00 | 6.00 | 10.50 |
| USD over the observed window | 255.00 | 510.00 | 892.50 |
| Potentially automatable hours (upper bound) | 2.42 | 4.83 | 8.58 |
| Potentially automatable USD (upper bound) | 205.42 | 410.83 | 729.58 |

- Monthly figure: not computed (frequency insufficient; no monthly value is computed; 5 active months < 6; 55.56% of incidents fall in 2000-12 (> 50.0%)).
- Savings validated in operation: none.
- Window figures add up the documented incidents over the observed period; they are never divided into months.

## Evidence

Every citation of this opportunity in `opportunities.json`. Each published quote was found verbatim in the raw message file and in the inventory at its offsets. In a quote marked as masked, meter, contract and deal numbers read [METER_ID], [CONTRACT_ID] or [BUSINESS_ID]: the check ran on the original text at the same offsets, which this copy does not show.

- `mailbox_01/logistics/2020.` · `<1007009.1075854317870.JavaMail.evans@thyme>` · case `hoff_heller` · role `event`
  No quote published (`none_available`).
- `mailbox_01/logistics/2027.` · `<22301080.1075854318028.JavaMail.evans@thyme>` · case `hughes_1_cmp` · role `no_claim_evidence`
  No quote published (`none_available`).
- `mailbox_01/logistics/85.` · `<29885631.1075840434103.JavaMail.evans@thyme>` · case `masked_counterparty_m1_m2` · role `event`
  Quote, from a quoted or forwarded chain (written by an earlier sender):
  > has not yet executed and returned
- `mailbox_01/logistics/2012.` · `<30724065.1075854317684.JavaMail.evans@thyme>` · case `rusk_lone_star` · role `event`
  No quote published (`none_available`).
- `mailbox_01/logistics/1090.` · `<28084003.1075854130881.JavaMail.evans@thyme>` · case `sarco_lateral_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter [METER_ID]
- `mailbox_01/logistics/1178.` · `<29023642.1075854132882.JavaMail.evans@thyme>` · case `sarco_lateral_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > deal # [BUSINESS_ID]
- `mailbox_01/logistics/1184.` · `<31779246.1075854133015.JavaMail.evans@thyme>` · case `sarco_lateral_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > deal # [BUSINESS_ID]
- `mailbox_01/logistics/1506.` · `<20236292.1075854140581.JavaMail.evans@thyme>` · case `sarco_lateral_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > meter [METER_ID]
- `mailbox_01/logistics/2036.` · `<25383139.1075854318229.JavaMail.evans@thyme>` · case `south_katy` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Deal #[BUSINESS_ID]
- `mailbox_01/logistics/2040.` · `<7558194.1075854318319.JavaMail.evans@thyme>` · case `south_katy` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Deal #[BUSINESS_ID]
- `mailbox_01/logistics/2005.` · `<5255670.1075854317519.JavaMail.evans@thyme>` · case `southern_union_lockhart` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Deal #[BUSINESS_ID]
- `mailbox_01/logistics/2017.` · `<12468396.1075854317803.JavaMail.evans@thyme>` · case `texas_city_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Deal #[BUSINESS_ID]
- `mailbox_01/logistics/2002.` · `<19364831.1075854317450.JavaMail.evans@thyme>` · case `texoma_tejas_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Deal #[BUSINESS_ID]
- `mailbox_01/logistics/899.` · `<9696391.1075854126488.JavaMail.evans@thyme>` · case `wellhead_meters_m1_m2` · role `event`
  No quote published (`none_available`).

## Assumptions

- each case with a resolved event citation is one incident
- every incident needs all four handling activities in effort_assumptions.csv
- minutes per activity are the hypothesis values in effort_assumptions.csv
- 85 USD per hour, blended

## Limitations

- the cases are a reviewer's curated sample, so counts are a lower bound of documented incidents, not a full count
- a definition over the curated sample; it does not establish that each case is an independent operational incident
- window figures add up the documented incidents; they are not a monthly rate
- the tag-to-activity mapping is a hypothesis: a tag prefix does not prove an activity can be automated
- automatable effort is an upper bound; no automation or realization rate is applied
- the artifact is a proposed draft built only from this evidence package; it does not describe an existing procedure, names no owner and sets no deadline
- reviewer text is the reviewer's summary of the cited messages; only its meters, MMBtu volumes and identifiers were checked, and outcomes were never machine-verified
- the package covers the curated cases of one mailbox folder, not every exception in the company

## Not verified

- actual handling time per incident
- whether the requested actions and approvals happened
- the share of the work that automation would remove
- how many similar incidents the archive holds outside the curated sample
