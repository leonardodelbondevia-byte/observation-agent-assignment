# Gas Volume Reconciliation Template: Scheduled to Actuals and Allocations

> Draft proposal, written by an agent from the cited messages and checked by code. It names no owner, sets no deadline and proves no saving. A person must review it before use.

## Purpose and scope

Use one copy per meter or contract and production month.

- Use it when actuals do not match the schedule. One message reports that actuals on a contract "did not come in as scheduled." [E14]
- Use it when an allocation looks wrong. One message says that gas "looks like it is not allocating correctly" in a given month. [E3]
- Use it when two systems disagree. In one case "the path/nom in MOPS wasn't the same as the nom in POPS." [E9]
- Interconnect variances also appear in the evidence. [E13, E30] [TO CONFIRM: should interconnect and customer reconciliations use separate copies?]

## Header

| Field | Entry |
|---|---|
| Meter | [METER_ID] |
| Contract or deal | [TO CONFIRM: contract or deal reference] |
| Production month | [TO CONFIRM: month] |
| Counterparty or pipeline | [TO CONFIRM: counterparty] |
| Reconciliation type | [TO CONFIRM: interconnect or customer] |
| Unit of volume | [TO CONFIRM: unit used by each source] |
| Variance owner | [TO CONFIRM: team that owns a variance once identified] |

## Collect the volumes

1. Get the confirmed nomination for each day. Discrepancies have been traced to a single day with a confirmed nomination. [E1]
2. Get the scheduled volume for each day. [TO CONFIRM: source system and report]
3. Get the actual volume for the month. People ask colleagues directly for monthly volumes. [E32]
4. Get the allocated volume. [TO CONFIRM: source system and report]
5. Get the counterparty's numbers. Comparing both sides' numbers has been used to find differences. [E22]
6. If a meter statement is missing, request it. [TO CONFIRM: who supplies it and how]

## Daily comparison

Fill one row per day. Leave a cell blank if the source has not replied, and log it under Open requests.

| Day | Nominated | Scheduled | Actual | Allocated | Counterparty | Variance | Check result |
|---|---|---|---|---|---|---|---|
| | | | | | | | |
| | | | | | | | |
| | | | | | | | |

- Record the variance on the day it occurs. One message ties a variance to specific dates. [E19]
- Variance formula: [TO CONFIRM: which two columns are compared, and the sign]
- Tolerance: [TO CONFIRM: size of variance that needs investigation]

## Check each variance

Work down the list. Stop when the cause is proven, and write it in the variance log.

1. Compare the nomination across systems. A mismatch between MOPS and POPS has been found before. [E9]
2. Check for an entry error. One message asks if a daily figure was intentional or "a slip of the fingers". [E47]
3. Check for volumes set to zero. One message asks why the volumes at a meter "were zeroed out". [E38]
4. Check that a deal exists for the month. One message reports deals that could not be found. [E25]
5. Check that the correct transport contract is named. Accounting setup has waited for this. [E24]
6. Check that the gas shows as received in the system. In one case nothing in OSS indicated receipt on HPL. [E2]
7. Ask whether fuel must be booked on the contract. This question has been raised before. [E23]
8. Compare actual flow with the nomination over several months. One volume ran over the nomination for "at least the past six months". [E46]
9. Check whether earlier months were changed. One message describes "changing volumes two, three or more times." [E36]

## Variance log

| Day or period | Variance | Cause found | Proof attached | Correction needed | Status |
|---|---|---|---|---|---|
| | | | | | |
| | | | | | |

- Write "not known" if no cause is proven. [TO CONFIRM: approved status and cause codes]
- Carry items still open into the next copy. Outstanding items have been kept as a list with a detail spreadsheet. [E26, E27]

## Open requests

| Question | Sent to | Date sent | Reply | Date of reply |
|---|---|---|---|---|
| | | | | |
| | | | | |

1. Ask one question per request.
2. State the meter, the days and both volumes. One request listed the days with discrepancies. [E6]
3. Ask which volume is correct. February allocations depended on that confirmation. [E18]
4. Ask whether the volumes were confirmed with the customer. This check appears in the evidence. [E29]
5. If there is no reply, escalate. [TO CONFIRM: escalation contact and waiting time]
6. If the contact is absent, use the backup. [TO CONFIRM: backup contact]

## Correct and re-allocate

1. Get approval for the correction. [TO CONFIRM: approver]
2. Enter the agreed volumes. [E20]
3. Re-allocate the meter. [E20]
4. Compare the new allocation with the agreed volumes.
5. Tell the teams that use the result. An interconnect report issue has been linked to payment issues. [E21] [TO CONFIRM: teams to notify]
6. If a prior month must change, stop and confirm first. Changing previous months and removing an OBA has been discussed. [E35] [TO CONFIRM: rule for prior-month changes]

## Sign-off

- [ ] Every day has a volume from each source, or an open request.
- [ ] Every variance has a proven cause, or is marked open.
- [ ] Corrections are entered and the meter is re-allocated. [E20]
- [ ] Volumes are confirmed by the counterparty. [TO CONFIRM: form of confirmation needed]
- [ ] Open items are carried forward.

Prepared by: [TO CONFIRM: role]
Reviewed by: [TO CONFIRM: role]
Close date: [TO CONFIRM: close calendar]
