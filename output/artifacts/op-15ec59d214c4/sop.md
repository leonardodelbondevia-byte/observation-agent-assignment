# Standard operating procedure (proposed draft): Uncovered volume and writeoff

> Draft generated without a model from the evidence package of this opportunity. It is a proposal, not an existing procedure: it names no owner, sets no deadline and states no policy. Every hour and dollar figure is a hypothesis, and no saving has been validated in operation.

- Opportunity: `op-15ec59d214c4`, rank 1, tier `quantified_window_only`, confidence low
- Evidence base: 11 incidents across 12 messages in 12 threads and 5 active months, observed from 1999-12 to 2001-12 in mailbox `mailbox_01`.
- Evidence package: `evidence_package.json` in this folder. Every figure, quote and reviewer sentence below is read from it.

## Purpose

A proposed procedure for one exception of this group, assembled from the handling activities in the effort assumptions and the reviewer tags of its cases. It is a starting point for review with the people who do the work.

## When it applies

When a message reports one of the exception types listed below.

## Exception types in this group

As assigned by the reviewer to the cases of this group:

- `isolated_uncovered_flow` (cases: 1)
- `missing_deal` (cases: 3)
- `missing_deal_and_historical_volume_coverage` (cases: 1)
- `missing_deal_and_tracking_setup` (cases: 1)
- `missing_deal_invoice_and_allocation_mismatch` (cases: 1)
- `missing_deal_or_writeoff_approval` (cases: 1)
- `new_meter_startup_flow` (cases: 1)
- `uncovered_verified_flow` (cases: 1)
- `unresolved_historical_volume` (cases: 1)

## Procedure (proposed)

### Triage

- Purpose, from the effort assumptions: Identify exception meter period and volume
- Reviewer tags mapped to this step (hypothesis): `detect_missing_deal`, `detect_new_meter_startup_exception`, `detect_uncovered_flow`, `extract_daily_volumes`, `extract_historical_volumes`, `extract_meter_date_and_volume`, `extract_meter_period_and_volume`, `flag_date_inconsistency`
- Estimated minutes per incident (hypothesis): low 5, base 10, high 15
- Incidents whose reviewer tags map to this step (hypothesis): 11

### Validation

- Purpose, from the effort assumptions: Check contract deal validity and coverage
- Reviewer tags mapped to this step (hypothesis): `compare_allocation_and_counterparty`, `match_invoice_to_deal`, `match_meter_to_deal`, `validate_first_flow`, `validate_measurement`
- Estimated minutes per incident (hypothesis): low 5, base 10, high 20
- Incidents whose reviewer tags map to this step (hypothesis): 4

### Request preparation

- Purpose, from the effort assumptions: Prepare structured request for human review
- Reviewer tags mapped to this step (hypothesis): `prepare_reconciliation`, `prepare_tracking_request`, `prepare_writeoff_request`
- Estimated minutes per incident (hypothesis): low 5, base 10, high 15
- Incidents whose reviewer tags map to this step (hypothesis): 11

### Follow up

- Purpose, from the effort assumptions: Check replies pending actions and resolution evidence
- Reviewer tags mapped to this step (hypothesis): `track_approval`, `track_payment`, `track_signed_approval`, `verify_volume_resolution`
- Estimated minutes per incident (hypothesis): low 5, base 10, high 20
- Incidents whose reviewer tags map to this step (hypothesis): 11

## Cases of this group (reviewer assertions and pipeline checks)

The reviewer's summary of each case, with the result of the pipeline's checks of its meters, volumes and identifiers against the cited messages. The checks do not prove the process, the action or the outcome.

- `brown_common_point_m1` (`missing_deal_or_writeoff_approval`, checks: `supported`)
  - Issue (reviewer assertion): 203 MMBtu across several flow dates from March 1999 through July 2000 were booked to Strangers Gas.
  - Requested (reviewer assertion): Provide a deal to record the volumes or approve write-off to Unaccounted for Gas.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 203 MMBtu; comparison with the flows extracted from the sender's own text: `consistent`; extracted 203 MMBtu (`computed`) in `mailbox_01/logistics/1346.`.
- `butane_m1` (`missing_deal`, checks: `supported`)
  - Issue (reviewer assertion): 3,962 MMBtu flowed on September 5 and 6, 1999 without a deal at the meter in the adjacent months; volumes were booked to Strangers Gas.
  - Requested (reviewer assertion): Provide a deal or approve write-off to Unaccounted for Gas.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 3,962 MMBtu; comparison with the flows extracted from the sender's own text: `consistent`; extracted 3,962 MMBtu (`stated`) in `mailbox_01/logistics/1988.`.
- `decker_m1` (`new_meter_startup_flow`, checks: `supported`)
  - Issue (reviewer assertion): 18 MMBtu flowed on January 25, 2000 and was booked to Strangers Gas. The meter became effective on January 1, and the sender suggested startup may have caused the flow.
  - Requested (reviewer assertion): Obtain write-off approval and verify the cause of the startup flow.
  - Outcome (reviewer assertion, not machine-verified): `approval_not_confirmed`
  - Volume check: reviewer value 18 MMBtu; comparison with the flows extracted from the sender's own text: `no_extraction`.
- `el_campo_m1` (`missing_deal`, checks: `supported`)
  - Issue (reviewer assertion): 2,164 MMBtu flowed during September 1999 with no deals attached and was booked to Strangers Gas.
  - Requested (reviewer assertion): Provide a deal for the volumes or approve write-off to Unaccounted for Gas.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 2,164 MMBtu; comparison with the flows extracted from the sender's own text: `consistent`; extracted 2,164 MMBtu (`computed`) in `mailbox_01/logistics/1985.`.
- `four_square_m1` (`missing_deal_invoice_and_allocation_mismatch`, checks: `supported`)
  - Issue (reviewer assertion): Four Square invoiced 1,654 units for May 2001 at 4.825, but no May deal was found in Unify and the gas was pathed to Strangers Gas. The supplier reported non-payment.
  - Requested (reviewer assertion): Confirm whether HPLC purchased the gas, identify the correct counterparty and deal, and reconcile the invoice and allocation.
  - Outcome (reviewer assertion, not machine-verified): `purchase_and_payment_status_unconfirmed`
  - Volume check: no MMBtu volume in the reviewer text.
- `hpl_m1` (`missing_deal_and_historical_volume_coverage`, checks: `supported`)
  - Issue (reviewer assertion): 66,833 MMBtu for January through June 1999 were booked to Strangers Gas because no deal was available. The message also states that Deal [BUSINESS_ID] expired on December 31, 1999, a date inconsistent with the described production period.
  - Requested (reviewer assertion): Establish a valid deal for the historical volumes or obtain write-off authorization; verify the conflicting dates.
  - Outcome (reviewer assertion, not machine-verified): `deal_or_writeoff_not_confirmed`
  - Volume check: reviewer value 66,833 MMBtu; comparison with the flows extracted from the sender's own text: `no_extraction`.
- `hungerford_m1` (`uncovered_verified_flow`, checks: `supported`)
  - Issue (reviewer assertion): 10 MMBtu flowed on June 16, 1999; Gas Measurement verified the flow and no deals were present for the adjacent months. The volume was booked to Strangers Gas.
  - Requested (reviewer assertion): Obtain approval to write off the volume to Unaccounted for Gas Loss.
  - Outcome (reviewer assertion, not machine-verified): `approval_not_confirmed`
  - Volume check: reviewer value 10 MMBtu; comparison with the flows extracted from the sender's own text: `no_extraction`.
- `mt_belvieu_m1` (`isolated_uncovered_flow`, checks: `supported`)
  - Issue (reviewer assertion): 15 MMBtu flowed on May 31, 2000 and was booked to Strangers Gas; this was the only flow reported for the meter during the stated period.
  - Requested (reviewer assertion): Obtain approval to write off the volume to Unaccounted for Gas.
  - Outcome (reviewer assertion, not machine-verified): `approval_not_confirmed`
  - Volume check: reviewer value 15 MMBtu; comparison with the flows extracted from the sender's own text: `no_extraction`.
- `pasadena_m1` (`missing_deal`, checks: `supported`)
  - Issue (reviewer assertion): 1,613 MMBtu flowed on November 10 and 11, 1999 without a deal at the meter in the adjacent months; volumes were booked to Strangers Gas.
  - Requested (reviewer assertion): Provide a deal or approve write-off to Unaccounted for Gas.
  - Outcome (reviewer assertion, not machine-verified): `not_confirmed`
  - Volume check: reviewer value 1,613 MMBtu; comparison with the flows extracted from the sender's own text: `no_extraction`.
- `tatton_m1` (`missing_deal_and_tracking_setup`, checks: `supported`)
  - Issue (reviewer assertion): 9 MMBtu flowed on August 1, 1999 and was booked to Strangers Gas. A later message says meter [METER_ID] was added to deal [BUSINESS_ID] without deal volume so Volume Management could assign a Track ID.
  - Requested (reviewer assertion): Assign the Track ID and resolve the historical volume through a valid deal or approved write-off.
  - Outcome (reviewer assertion, not machine-verified): `tracking_setup_confirmed_final_volume_resolution_not_confirmed`
  - Volume check: reviewer value 9 MMBtu; comparison with the flows extracted from the sender's own text: `no_extraction`.
- `texoma_gsu_m1` (`unresolved_historical_volume`, checks: `supported`)
  - Issue (reviewer assertion): 1,703 MMBtu flowed on January 5, 1999 and was booked to Strangers Gas.
  - Requested (reviewer assertion): Obtain approval to write off the volume to Unaccounted for Gas Loss.
  - Outcome (reviewer assertion, not machine-verified): `approval_not_confirmed`
  - Volume check: reviewer value 1,703 MMBtu; comparison with the flows extracted from the sender's own text: `consistent`; extracted 1,703 MMBtu (`stated`) in `mailbox_01/logistics/1499.`.

## Recording the outcome

Record an outcome only with the message that confirms it, cited by path and Message-ID. None of the reviewer outcomes in this package was machine-verified.

## Estimates (hypotheses)

Built from unvalidated effort minutes and a curated case sample, at a blended rate of 85 USD per hour. They are not measured effort.

| Figure (hypothesis) | Low | Base | High |
|---|---:|---:|---:|
| Minutes per incident | 20 | 40 | 70 |
| Minutes over the observed window | 220 | 440 | 770 |
| Hours over the observed window | 3.67 | 7.33 | 12.83 |
| USD over the observed window | 311.67 | 623.33 | 1,090.83 |
| Potentially automatable hours (upper bound) | 3.08 | 6.17 | 10.50 |
| Potentially automatable USD (upper bound) | 262.08 | 524.17 | 892.50 |

- Monthly figure: not computed (frequency insufficient; no monthly value is computed; 5 active months < 6; 54.55% of incidents fall in 2000-12 (> 50.0%)).
- Savings validated in operation: none.
- Window figures add up the documented incidents over the observed period; they are never divided into months.

## Evidence

Every citation of this opportunity in `opportunities.json`. Each published quote was found verbatim in the raw message file and in the inventory at its offsets. In a quote marked as masked, meter, contract and deal numbers read [METER_ID], [CONTRACT_ID] or [BUSINESS_ID]: the check ran on the original text at the same offsets, which this copy does not show.

- `mailbox_01/logistics/1346.` · `<15252818.1075854136881.JavaMail.evans@thyme>` · case `brown_common_point_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/1988.` · `<16987616.1075854317126.JavaMail.evans@thyme>` · case `butane_m1` · role `event`
  Quote, from the sender's own text:
  > During the period of 9/5/99 thru 9/6/99, the above meter recorded flow of
  > 3,962 Mmbtus
- `mailbox_01/logistics/2014.` · `<15473661.1075854317729.JavaMail.evans@thyme>` · case `decker_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/1985.` · `<24914201.1075854317057.JavaMail.evans@thyme>` · case `el_campo_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/29.` · `<18508743.1075840432573.JavaMail.evans@thyme>` · case `four_square_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > meter [METER_ID]
- `mailbox_01/logistics/1973.` · `<28840489.1075854316785.JavaMail.evans@thyme>` · case `hpl_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Deal #[BUSINESS_ID]
- `mailbox_01/logistics/2024.` · `<8745252.1075854317959.JavaMail.evans@thyme>` · case `hungerford_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/2006.` · `<16788060.1075854317541.JavaMail.evans@thyme>` · case `mt_belvieu_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/2013.` · `<10214788.1075854317706.JavaMail.evans@thyme>` · case `pasadena_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/188.` · `<16011811.1075840436723.JavaMail.evans@thyme>` · case `tatton_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > meter [METER_ID]
- `mailbox_01/logistics/2033.` · `<25339808.1075854318162.JavaMail.evans@thyme>` · case `tatton_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/1499.` · `<24627055.1075854140391.JavaMail.evans@thyme>` · case `texoma_gsu_m1` · role `event`
  Quote, from the sender's own text:
  > On 1/5/99, the above meter recorded flow 1,703 Mmbtus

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
