# Checklist (proposed draft): Uncovered volume and writeoff

> Draft generated without a model from the evidence package of this opportunity. It is a proposal, not an existing procedure: it names no owner, sets no deadline and states no policy. Every hour and dollar figure is a hypothesis, and no saving has been validated in operation.

- Opportunity: `op-15ec59d214c4`, rank 1, tier `quantified_window_only`, confidence low
- Evidence base: 11 incidents across 12 messages in 12 threads and 5 active months, observed from 1999-12 to 2001-12 in mailbox `mailbox_01`.
- Evidence package: `evidence_package.json` in this folder. Every figure, quote and reviewer sentence below is read from it.

## Before acting

- [ ] Locate the message that reports the exception and record its path and Message-ID.
- [ ] Identify the exception type. The cases of this group used: `isolated_uncovered_flow`, `missing_deal`, `missing_deal_and_historical_volume_coverage`, `missing_deal_and_tracking_setup`, `missing_deal_invoice_and_allocation_mismatch`, `missing_deal_or_writeoff_approval`, `new_meter_startup_flow`, `uncovered_verified_flow`, `unresolved_historical_volume`.
- [ ] Copy the meter, deal or contract number exactly as the message states it.

### Triage — Identify exception meter period and volume

- [ ] detect missing deal
- [ ] detect new meter startup exception
- [ ] detect uncovered flow
- [ ] extract daily volumes
- [ ] extract historical volumes
- [ ] extract meter date and volume
- [ ] extract meter period and volume
- [ ] flag date inconsistency

### Validation — Check contract deal validity and coverage

- [ ] compare allocation and counterparty
- [ ] match invoice to deal
- [ ] match meter to deal
- [ ] validate first flow
- [ ] validate measurement

### Request preparation — Prepare structured request for human review

- [ ] prepare reconciliation
- [ ] prepare tracking request
- [ ] prepare writeoff request

### Follow up — Check replies pending actions and resolution evidence

- [ ] track approval
- [ ] track payment
- [ ] track signed approval
- [ ] verify volume resolution

## Closing

- [ ] Cite the message that confirms the outcome, by path and Message-ID.
- [ ] Report no saving: the estimates in the evidence package are hypotheses.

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
