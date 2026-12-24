# Checklist (proposed draft): Allocation measurement reconciliation

> Draft generated without a model from the evidence package of this opportunity. It is a proposal, not an existing procedure: it names no owner, sets no deadline and states no policy. Every hour and dollar figure is a hypothesis, and no saving has been validated in operation.

- Opportunity: `op-dd59952ffae0`, rank 3, tier `quantified_window_only`, confidence low
- Evidence base: 5 incidents across 15 messages in 9 threads and 4 active months, observed from 1999-12 to 2001-12 in mailbox `mailbox_01`.
- Evidence package: `evidence_package.json` in this folder. Every figure, quote and reviewer sentence below is read from it.

## Before acting

- [ ] Locate the message that reports the exception and record its path and Message-ID.
- [ ] Identify the exception type. The cases of this group used: `allocation_and_deal_setup`, `counterparty_allocation_and_deal_coverage`, `incorrect_volume_allocation`, `measurement_discrepancy_and_writeoff`, `terminated_contract`.
- [ ] Copy the meter, deal or contract number exactly as the message states it.

### Triage — Identify exception meter period and volume

- [ ] consolidate volumes
- [ ] detect allocation mismatch
- [ ] detect claim deadline
- [ ] extract volumes

### Validation — Check contract deal validity and coverage

- [ ] compare counterparty schedules
- [ ] compare meter and contract
- [ ] compare meter and pipeline allocations
- [ ] validate contract
- [ ] validate deal contract
- [ ] validate deal coverage

### Request preparation — Prepare structured request for human review

- [ ] prepare correction
- [ ] prepare correction request
- [ ] prepare request
- [ ] prepare writeoff request

### Follow up — Check replies pending actions and resolution evidence

- [ ] coordinate reallocation
- [ ] track accounting arrangement
- [ ] track approval
- [ ] track invoice followup
- [ ] verify resolution

## Closing

- [ ] Cite the message that confirms the outcome, by path and Message-ID.
- [ ] Report no saving: the estimates in the evidence package are hypotheses.

## Estimates (hypotheses)

Built from unvalidated effort minutes and a curated case sample, at a blended rate of 85 USD per hour. They are not measured effort.

| Figure (hypothesis) | Low | Base | High |
|---|---:|---:|---:|
| Minutes per incident | 20 | 40 | 70 |
| Minutes over the observed window | 100 | 200 | 350 |
| Hours over the observed window | 1.67 | 3.33 | 5.83 |
| USD over the observed window | 141.67 | 283.33 | 495.83 |
| Potentially automatable hours (upper bound) | 1.50 | 3.00 | 5.33 |
| Potentially automatable USD (upper bound) | 127.50 | 255.00 | 453.33 |

- Monthly figure: not computed (frequency insufficient; no monthly value is computed; 5 incidents < 6; 4 active months < 6).
- Savings validated in operation: none.
- Window figures add up the documented incidents over the observed period; they are never divided into months.

## Evidence

Every citation of this opportunity in `opportunities.json`. Each published quote was found verbatim in the raw message file and in the inventory at its offsets. In a quote marked as masked, meter, contract and deal numbers read [METER_ID], [CONTRACT_ID] or [BUSINESS_ID]: the check ran on the original text at the same offsets, which this copy does not show.

- `mailbox_01/logistics/1961.` · `<5323810.1075854316513.JavaMail.evans@thyme>` · case `bammel_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/1963.` · `<4067168.1075854316557.JavaMail.evans@thyme>` · case `bammel_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter #[METER_ID]
- `mailbox_01/logistics/1090.` · `<28084003.1075854130881.JavaMail.evans@thyme>` · case `crow_oconnor_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > meter [METER_ID]
- `mailbox_01/logistics/1106.` · `<21670337.1075854131257.JavaMail.evans@thyme>` · case `crow_oconnor_m1` · role `restatement`
  No quote published (`none_available`).
- `mailbox_01/logistics/1184.` · `<31779246.1075854133015.JavaMail.evans@thyme>` · case `crow_oconnor_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter [METER_ID]
- `mailbox_01/logistics/1960.` · `<11491916.1075854316490.JavaMail.evans@thyme>` · case `enerfin_m1` · role `no_claim_evidence`
  No quote published (`none_available`).
- `mailbox_01/logistics/1967.` · `<5196243.1075854316646.JavaMail.evans@thyme>` · case `enerfin_m1` · role `no_claim_evidence`
  No quote published (`none_available`).
- `mailbox_01/logistics/1971.` · `<11063224.1075854316736.JavaMail.evans@thyme>` · case `enerfin_m1` · role `no_claim_evidence`
  No quote published (`none_available`).
- `mailbox_01/logistics/1977.` · `<15646735.1075854316875.JavaMail.evans@thyme>` · case `enerfin_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > meter [METER_ID]
- `mailbox_01/logistics/1981.` · `<10647243.1075854316965.JavaMail.evans@thyme>` · case `enerfin_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > meter [METER_ID]
- `mailbox_01/logistics/2003.` · `<20286678.1075854317473.JavaMail.evans@thyme>` · case `enerfin_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > meter [METER_ID]
- `mailbox_01/logistics/1035.` · `<14260224.1075854129591.JavaMail.evans@thyme>` · case `meter_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter [METER_ID]
- `mailbox_01/logistics/1038.` · `<245545.1075854129658.JavaMail.evans@thyme>` · case `meter_m1` · role `event`
  Quote, from the sender's own text:
  Commercial identifiers masked in this copy; the original text at these offsets was checked.
  > Meter [METER_ID]
- `mailbox_01/logistics/2034.` · `<13305199.1075854318185.JavaMail.evans@thyme>` · case `texaco_fee` · role `event`
  No quote published (`none_available`).
- `mailbox_01/logistics/2045.` · `<23156789.1075854318430.JavaMail.evans@thyme>` · case `texaco_fee` · role `event`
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
