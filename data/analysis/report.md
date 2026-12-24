# Email analysis report

Generated deterministically from the ingestion inventory. No model was used.
Observed facts are counts taken directly from the messages. Inferred findings
(threads, process candidates) are labeled with a confidence and the evidence behind them.

This report names no person. Email addresses are reduced to their domain and alias
pairs are only counted. Citations keep the corpus path and Message-ID, so every
claim can still be traced to its message.

## Observed facts

- Unique messages: 3237 (3 duplicate files collapsed)
- Date range: 1999-12-13T10:19:00+00:00 to 2002-03-25T23:13:29+00:00 across 28 months
- Date quality: {'invalid': 1, 'missing': 1, 'ok': 3234, 'outlier': 1}
- Mailboxes: {'mailbox_01': 1194, 'mailbox_02': 1169, 'mailbox_03': 216, 'mailbox_04': 658}
- Participants: 2712 addresses (382 senders) in 174 domains
- Sender-to-recipient relationships: 8218 (386 reciprocal pairs)
- Replies: 840, forwards: 436, without subject: 107
- Subject templates: 2231 distinct, 472 recurring

### Most active participants

Counts are per address, ranked by messages. No addresses are merged. The last column
counts the possible aliases inferred for the address (see below).

| Rank | Domain | Sent | Received (To) | Received (Cc) | Possible aliases (not merged) |
|---:|---|---:|---:|---:|---:|
| 1 | enron.com | 2 | 697 | 252 | 3 |
| 2 | enron.com | 789 | 13 | 0 | 4 |
| 3 | enron.com | 528 | 197 | 14 | 1 |
| 4 | enron.com | 0 | 259 | 21 | 1 |
| 5 | enron.com | 24 | 136 | 102 | 0 |
| 6 | enron.com | 164 | 47 | 20 | 0 |
| 7 | enron.com | 1 | 185 | 16 | 0 |
| 8 | enron.com | 12 | 99 | 49 | 0 |
| 9 | enron.com | 57 | 78 | 23 | 0 |
| 10 | enron.com | 55 | 83 | 16 | 1 |

### Most frequent subject templates

| Template | Messages | Threads | Months |
|---|---:|---:|---:|
| credit report--<date> | 61 | 61 | 4 |
| meter <n> | 38 | 31 | 13 |
| calpine daily gas nomination | 18 | 18 | 11 |
| california capacity report for week of <period>-<period> | 17 | 16 | 5 |
| <month> | 14 | 9 | 5 |
| lunch | 14 | 8 | 5 |
| cp&l | 11 | 3 | 3 |
| out of the office | 11 | 11 | 10 |
| <weekday> | 10 | 8 | 7 |
| <n> | 9 | 8 | 8 |

## Inferred findings

- Threads reconstructed: 2744 (367 with more than one message); reconstruction confidence {'high': 1412, 'low': 110, 'medium': 1222}
- Process candidates: 95 by kind {'recurring_subject_template': 37, 'repeated_body_template': 4, 'subject_term_family': 54}, by confidence {'high': 4, 'low': 25, 'medium': 66}

Candidates are repeated patterns, not confirmed processes. Their labels are text
taken from the messages; no purpose, owner or department is assumed.

### Possible address aliases (not merged)

53 address pairs may belong to one person, by confidence {'low': 41, 'medium': 12}. No header in the corpus states that two
addresses are one person, so nothing is merged and every count stays per address. Medium needs an
Exchange name in the sender's own X-From or two senders under the same full name; a name pattern
alone stays low. The pairs are not listed in this report. Each pair, with every signal's evidence
and counter-evidence, is in `participants.json`, which is regenerated locally and not published.

### Top 20 process candidates

#### calpine daily gas nomination (recurring_subject_template, pc-e53a207e3022)

- Confidence: **high** (score 6): +2: 18 separate occurrences (>= 10); +2: active in 11 distinct months (>= 6); +1: [address at calpine.com] takes part in 94% of occurrences; +1: specific label (4 content words)
- Observed: 18 occurrences, 18 messages, 11 months, 1999-12-14T15:17:00+00:00 to 2001-04-19T19:59:57+00:00, cadence irregular (17 days over 492 days, median gap 24.5 days, interval CV 1.05)
- Core participants: 5 above 50% of occurrences (domains: calpine.com, enron.com)
- Stated frequency: The subject says 'daily', but this archive does not show daily spacing: irregular (17 days over 492 days, median gap 24.5 days, interval CV 1.05). It may hold only some of these messages; the word alone does not establish a schedule.
- Inference: 18 separate threads share the subject template 'calpine daily gas nomination'. Recurrence suggests a repeated activity; its purpose is not established.
- Evidence (first 3 of 18):
  - `mailbox_01/logistics/579.` <22813924.1075854119163.JavaMail.evans@thyme>
  - `mailbox_01/logistics/880.` <5170740.1075854126066.JavaMail.evans@thyme>
  - `mailbox_01/logistics/1027.` <32341838.1075854129414.JavaMail.evans@thyme>

#### credit report--<date> (recurring_subject_template, pc-c2b810daed9b)

- Confidence: **high** (score 5): +2: 61 separate occurrences (>= 10); +1: active in 4 distinct months (>= 3); +1: [address at enron.com] takes part in 92% of occurrences; +1: specific label (2 content words)
- Observed: 61 occurrences, 61 messages, 4 months, 2001-02-02T10:08:00+00:00 to 2001-05-09T13:37:00+00:00, cadence irregular (48 days over 96 days, median gap 1 day, interval CV 0.67)
- Core participants: 2 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: 61 separate threads share the subject template 'credit report--<date>'. Recurrence suggests a repeated activity; its purpose is not established.
- Evidence (first 3 of 61):
  - `mailbox_02/sent/267.` <28339018.1075854398571.JavaMail.evans@thyme>
  - `mailbox_02/sent/264.` <573482.1075854398506.JavaMail.evans@thyme>
  - `mailbox_02/sent/260.` <21564339.1075854398419.JavaMail.evans@thyme>

#### california capacity report for week of <period>-<period> (recurring_subject_template, pc-140616c9d0e0)

- Confidence: **high** (score 5): +2: 16 separate occurrences (>= 10); +1: active in 5 distinct months (>= 3); +1: [address at enron.com] takes part in 100% of occurrences; +1: specific label (4 content words)
- Observed: 16 occurrences, 17 messages, 5 months, 2001-10-26T14:22:26+00:00 to 2002-03-22T15:22:48+00:00, cadence irregular (16 days over 147 days, median gap 7 days, interval CV 1.07)
- Core participants: 9 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: 16 separate threads share the subject template 'california capacity report for week of <period>-<period>'. Recurrence suggests a repeated activity; its purpose is not established.
- Evidence (first 3 of 17):
  - `mailbox_03/inbox/10.` <26509247.1075855001650.JavaMail.evans@thyme>
  - `mailbox_03/sent_items/18.` <20908601.1075860964839.JavaMail.evans@thyme>
  - `mailbox_03/sent_items/67.` <24952624.1075860965947.JavaMail.evans@thyme>

#### natural gas nomination for <period> (recurring_subject_template, pc-e552d1042646)

- Confidence: **high** (score 5): +1: 5 separate occurrences (>= 5); +1: active in 5 distinct months (>= 3); +1: regular spacing, about every few months (interval CV 0.48 <= 0.6); +1: [address at enron.com] takes part in 100% of occurrences; +1: specific label (3 content words)
- Observed: 5 occurrences, 6 messages, 5 months, 2000-02-24T10:02:00+00:00 to 2000-09-25T14:23:00+00:00, cadence regular, about every few months (5 days over 214 days, median gap 46 days, interval CV 0.48)
- Core participants: 17 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: 5 separate threads share the subject template 'natural gas nomination for <period>'. Recurrence suggests a repeated activity; its purpose is not established.
- Evidence (first 3 of 6):
  - `mailbox_01/logistics/834.` <20915534.1075854124953.JavaMail.evans@thyme>
  - `mailbox_01/logistics/970.` <5352661.1075854128107.JavaMail.evans@thyme>
  - `mailbox_01/logistics/1242.` <20822109.1075854134361.JavaMail.evans@thyme>

#### credit (subject_term_family, pc-f5ca36947863)

- Confidence: **medium** (score 5): +2: 77 separate occurrences (>= 10); +2: active in 8 distinct months (>= 6); +1: [address at enron.com] takes part in 87% of occurrences; capped at medium: a single shared subject word
- Observed: 77 occurrences, 77 messages, 8 months, 2000-12-11T11:00:00+00:00 to 2002-02-04T16:26:59+00:00, cadence irregular (58 days over 420 days, median gap 1 day, interval CV 3.76)
- Core participants: 2 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'credit' recurs in 77 threads under 11 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 77):
  - `mailbox_02/sent/401.` <5104679.1075854401507.JavaMail.evans@thyme>
  - `mailbox_02/sent/267.` <28339018.1075854398571.JavaMail.evans@thyme>
  - `mailbox_02/sent/264.` <573482.1075854398506.JavaMail.evans@thyme>

#### meter (subject_term_family, pc-8308717a90db)

- Confidence: **medium** (score 4): +2: 164 separate occurrences (>= 10); +2: active in 22 distinct months (>= 6)
- Observed: 164 occurrences, 221 messages, 22 months, 1999-12-14T12:17:00+00:00 to 2001-12-05T17:54:54+00:00, cadence irregular (116 days over 722 days, median gap 3 days, interval CV 1.66)
- Core participants: 1 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'meter' (as 'meter', 'meters') recurs in 164 threads under 118 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 221):
  - `mailbox_01/logistics/581.` <4953932.1075854119207.JavaMail.evans@thyme>
  - `mailbox_01/logistics/583.` <10726062.1075854119265.JavaMail.evans@thyme>
  - `mailbox_01/logistics/590.` <21829522.1075854119423.JavaMail.evans@thyme>

#### deal (subject_term_family, pc-6a3b6f0e3438)

- Confidence: **medium** (score 4): +2: 150 separate occurrences (>= 10); +2: active in 27 distinct months (>= 6)
- Observed: 150 occurrences, 193 messages, 27 months, 1999-12-16T18:09:00+00:00 to 2002-02-14T14:27:16+00:00, cadence irregular (119 days over 791 days, median gap 4.5 days, interval CV 0.98)
- Core participants: none above 50%
- Inference: The subject word 'deal' (as 'deal', 'deals') recurs in 150 threads under 135 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 193):
  - `mailbox_01/logistics/596.` <1544466.1075854119555.JavaMail.evans@thyme>
  - `mailbox_01/logistics/623.` <32917497.1075854120155.JavaMail.evans@thyme>
  - `mailbox_01/logistics/645.` <459612.1075854120639.JavaMail.evans@thyme>

#### report (subject_term_family, pc-871f136cbed4)

- Confidence: **medium** (score 4): +2: 126 separate occurrences (>= 10); +2: active in 17 distinct months (>= 6)
- Observed: 126 occurrences, 131 messages, 17 months, 2000-02-09T13:41:00+00:00 to 2002-03-22T15:22:48+00:00, cadence irregular (99 days over 772 days, median gap 1.5 days, interval CV 3.14)
- Core participants: 2 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'report' (as 'report', 'reports') recurs in 126 threads under 36 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 131):
  - `mailbox_01/logistics/778.` <19772751.1075854123681.JavaMail.evans@thyme>
  - `mailbox_01/logistics/836.` <19384925.1075854125018.JavaMail.evans@thyme>
  - `mailbox_01/logistics/852.` <20307698.1075854125376.JavaMail.evans@thyme>

#### gas (subject_term_family, pc-b625cbeee5af)

- Confidence: **medium** (score 4): +2: 112 separate occurrences (>= 10); +2: active in 26 distinct months (>= 6)
- Observed: 112 occurrences, 138 messages, 26 months, 1999-12-14T12:49:00+00:00 to 2002-02-07T16:40:25+00:00, cadence irregular (96 days over 786 days, median gap 6 days, interval CV 1.05)
- Core participants: none above 50%
- Inference: The subject word 'gas' recurs in 112 threads under 82 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 138):
  - `mailbox_01/logistics/582.` <12196986.1075854119229.JavaMail.evans@thyme>
  - `mailbox_01/logistics/579.` <22813924.1075854119163.JavaMail.evans@thyme>
  - `mailbox_01/logistics/594.` <17240633.1075854119512.JavaMail.evans@thyme>

#### hpl (subject_term_family, pc-08708f81aa4e)

- Confidence: **medium** (score 4): +2: 66 separate occurrences (>= 10); +2: active in 20 distinct months (>= 6)
- Observed: 66 occurrences, 83 messages, 20 months, 1999-12-16T14:03:00+00:00 to 2001-10-15T19:26:49+00:00, cadence irregular (49 days over 669 days, median gap 6 days, interval CV 1.21)
- Core participants: 2 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'hpl' recurs in 66 threads under 61 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 83):
  - `mailbox_01/logistics/594.` <17240633.1075854119512.JavaMail.evans@thyme>
  - `mailbox_01/logistics/615.` <22447983.1075854119976.JavaMail.evans@thyme>
  - `mailbox_01/logistics/628.` <20986281.1075854120265.JavaMail.evans@thyme>

#### book (subject_term_family, pc-609b616f9928)

- Confidence: **medium** (score 4): +2: 64 separate occurrences (>= 10); +2: active in 13 distinct months (>= 6)
- Observed: 64 occurrences, 83 messages, 13 months, 2000-06-08T14:34:00+00:00 to 2002-01-31T16:16:32+00:00, cadence irregular (50 days over 602 days, median gap 5 days, interval CV 1.95)
- Core participants: 1 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'book' (as 'book', 'books') recurs in 64 threads under 55 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 83):
  - `mailbox_02/sent/784.` <20634870.1075854410304.JavaMail.evans@thyme>
  - `mailbox_02/sent/778.` <28014826.1075854410172.JavaMail.evans@thyme>
  - `mailbox_02/sent/772.` <4102448.1075854410041.JavaMail.evans@thyme>

#### enron (subject_term_family, pc-54e14b91b403)

- Confidence: **medium** (score 4): +2: 46 separate occurrences (>= 10); +2: active in 17 distinct months (>= 6)
- Observed: 46 occurrences, 48 messages, 17 months, 1999-12-29T16:08:00+00:00 to 2002-03-25T22:57:44+00:00, cadence irregular (41 days over 817 days, median gap 7.5 days, interval CV 1.83)
- Core participants: none above 50%
- Inference: The subject word 'enron' recurs in 46 threads under 42 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 48):
  - `mailbox_01/logistics/627.` <2788300.1075854120243.JavaMail.evans@thyme>
  - `mailbox_01/logistics/651.` <32658201.1075854120775.JavaMail.evans@thyme>
  - `mailbox_01/logistics/830.` <8920245.1075854124865.JavaMail.evans@thyme>

#### nomination (subject_term_family, pc-33ab717c3a28)

- Confidence: **medium** (score 4): +2: 44 separate occurrences (>= 10); +2: active in 16 distinct months (>= 6)
- Observed: 44 occurrences, 46 messages, 16 months, 1999-12-14T15:17:00+00:00 to 2001-11-12T17:43:23+00:00, cadence irregular (41 days over 699 days, median gap 7.5 days, interval CV 1.79)
- Core participants: 2 above 50% of occurrences (domains: calpine.com, enron.com)
- Inference: The subject word 'nomination' (as 'nomination', 'nominations') recurs in 44 threads under 19 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 46):
  - `mailbox_01/logistics/579.` <22813924.1075854119163.JavaMail.evans@thyme>
  - `mailbox_01/logistics/607.` <19906340.1075854119800.JavaMail.evans@thyme>
  - `mailbox_01/logistics/615.` <22447983.1075854119976.JavaMail.evans@thyme>

#### energy (subject_term_family, pc-d178625a4e2c)

- Confidence: **medium** (score 4): +2: 40 separate occurrences (>= 10); +2: active in 17 distinct months (>= 6)
- Observed: 40 occurrences, 44 messages, 17 months, 2000-02-29T16:29:00+00:00 to 2002-02-07T06:39:10+00:00, cadence irregular (36 days over 709 days, median gap 8 days, interval CV 1.36)
- Core participants: none above 50%
- Inference: The subject word 'energy' recurs in 40 threads under 33 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 44):
  - `mailbox_01/logistics/857.` <26442201.1075854125514.JavaMail.evans@thyme>
  - `mailbox_01/logistics/862.` <18496532.1075854125638.JavaMail.evans@thyme>
  - `mailbox_01/logistics/864.` <11672459.1075854125709.JavaMail.evans@thyme>

#### change (subject_term_family, pc-ef387de98392)

- Confidence: **medium** (score 4): +2: 38 separate occurrences (>= 10); +2: active in 20 distinct months (>= 6)
- Observed: 38 occurrences, 42 messages, 20 months, 1999-12-14T14:36:00+00:00 to 2002-03-19T14:56:54+00:00, cadence irregular (34 days over 826 days, median gap 16 days, interval CV 1.09)
- Core participants: none above 50%
- Inference: The subject word 'change' (as 'change', 'changes') recurs in 38 threads under 36 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 42):
  - `mailbox_01/logistics/584.` <18524080.1075854119287.JavaMail.evans@thyme>
  - `mailbox_01/logistics/728.` <12364147.1075854122552.JavaMail.evans@thyme>
  - `mailbox_01/logistics/797.` <12353021.1075854124105.JavaMail.evans@thyme>

#### capacity (subject_term_family, pc-5bf3de989901)

- Confidence: **medium** (score 4): +2: 34 separate occurrences (>= 10); +2: active in 6 distinct months (>= 6)
- Observed: 34 occurrences, 38 messages, 6 months, 2001-10-17T14:06:40+00:00 to 2002-03-22T15:22:48+00:00, cadence irregular (25 days over 156 days, median gap 6 days, interval CV 0.77)
- Core participants: 8 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'capacity' recurs in 34 threads under 15 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 38):
  - `mailbox_01/logistics/42.` <29471340.1075840432891.JavaMail.evans@thyme>
  - `mailbox_03/inbox/10.` <26509247.1075855001650.JavaMail.evans@thyme>
  - `mailbox_03/inbox/40.` <19052977.1075862060133.JavaMail.evans@thyme>

#### meter <n> (recurring_subject_template, pc-0917fe269cea)

- Confidence: **medium** (score 4): +2: 31 separate occurrences (>= 10); +2: active in 13 distinct months (>= 6)
- Observed: 31 occurrences, 38 messages, 13 months, 2000-01-13T15:23:00+00:00 to 2001-05-21T15:01:59+00:00, cadence irregular (29 days over 494 days, median gap 12 days, interval CV 0.93)
- Core participants: 1 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: 31 separate threads share the subject template 'meter <n>'. Recurrence suggests a repeated activity; its purpose is not established.
- Evidence (first 3 of 38):
  - `mailbox_01/logistics/684.` <1254946.1075854121514.JavaMail.evans@thyme>
  - `mailbox_01/logistics/694.` <4151097.1075854121771.JavaMail.evans@thyme>
  - `mailbox_01/logistics/750.` <18926434.1075854123033.JavaMail.evans@thyme>

#### request (subject_term_family, pc-4f9b6af1518f)

- Confidence: **medium** (score 4): +2: 30 separate occurrences (>= 10); +2: active in 19 distinct months (>= 6)
- Observed: 30 occurrences, 42 messages, 19 months, 2000-03-03T08:54:00+00:00 to 2002-02-05T03:09:39+00:00, cadence irregular (29 days over 704 days, median gap 21 days, interval CV 0.97)
- Core participants: 1 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'request' (as 'request', 'requests') recurs in 30 threads under 26 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 42):
  - `mailbox_01/logistics/870.` <18288506.1075854125844.JavaMail.evans@thyme>
  - `mailbox_02/sent/768.` <29433654.1075854409951.JavaMail.evans@thyme>
  - `mailbox_02/sent/767.` <11874673.1075854409930.JavaMail.evans@thyme>

#### texas (subject_term_family, pc-d8832a73f9d3)

- Confidence: **medium** (score 4): +2: 29 separate occurrences (>= 10); +2: active in 20 distinct months (>= 6)
- Observed: 29 occurrences, 33 messages, 20 months, 1999-12-15T14:41:00+00:00 to 2002-01-24T15:38:29+00:00, cadence irregular (28 days over 771 days, median gap 22 days, interval CV 1.08)
- Core participants: 1 above 50% of occurrences (domains: enron.com; 1 mailbox anchor)
- Inference: The subject word 'texas' recurs in 29 threads under 26 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 33):
  - `mailbox_01/logistics/592.` <26881928.1075854119467.JavaMail.evans@thyme>
  - `mailbox_01/logistics/699.` <18967987.1075854121891.JavaMail.evans@thyme>
  - `mailbox_01/logistics/822.` <5528313.1075854124681.JavaMail.evans@thyme>

#### call (subject_term_family, pc-6c139780abfc)

- Confidence: **medium** (score 4): +2: 28 separate occurrences (>= 10); +2: active in 12 distinct months (>= 6)
- Observed: 28 occurrences, 31 messages, 12 months, 1999-12-22T09:30:00+00:00 to 2002-03-25T19:18:05+00:00, cadence irregular (23 days over 824 days, median gap 8 days, interval CV 1.4)
- Core participants: none above 50%
- Inference: The subject word 'call' (as 'call', 'calls') recurs in 28 threads under 22 different subject templates. This suggests a family of related activities; the shared word may also be coincidental.
- Evidence (first 3 of 31):
  - `mailbox_01/logistics/609.` <20768571.1075854119845.JavaMail.evans@thyme>
  - `mailbox_01/logistics/1026.` <19728903.1075854129392.JavaMail.evans@thyme>
  - `mailbox_01/logistics/1334.` <10036548.1075854136612.JavaMail.evans@thyme>
