# Cover metered gas flow without a valid deal

> Draft proposal, written by an agent from the cited messages and checked by code. It names no owner, sets no deadline and proves no saving. A person must review it before use.

## When to use this
- Use this procedure when a meter shows flow and no deal is in place to allocate it [E30, E55].
- Use it when the deal at the meter has expired [E25, E53, E74].
- Use it when flow falls on a day the deal does not include, such as a spill-over day [E35, E47].
- Use it when gas flowed with no nomination [E34, E65].

## Before you start
1. Open the list of allocation exceptions you are working from [E16, E54]. [TO CONFIRM: where the list is kept and how often it is issued]
2. Check whether the meter is on the UA4 report [E6, E84]. [TO CONFIRM: what UA4 covers and who issues it]
3. Get access to Sitara, CPR, OSS and Path Manager, which the messages name as places where deals are entered or checked [E4, E10, E100]. [TO CONFIRM: which of these are in use today and how to get access]

## Step 1: Record the flow
1. Write down the meter as [METER_ID].
2. List each flow day that has no deal attached [E72, E92].
3. Write down the volume for those days [E58, E97].
4. Note whether there was a nomination [E57, E65].
5. Check whether more volumes may still arrive; one message warned of this for a meter with a chart [E29]. [TO CONFIRM: how to tell that volumes are final]
6. Confirm that the flow is valid, because one message suspected a test volume [E63, E75]. [TO CONFIRM: who confirms valid flow]

## Step 2: Look for an existing deal
1. Search for a deal at the meter for the flow dates [E32, E100].
2. If none appears in OSS, ask whether there is a deal in CPR that did not feed over [E7].
3. If you find an earlier deal, note its expiry date [E20, E74].
4. Check whether the evergreen flag is applied [E19, E27].
5. Note the last month in which a deal was entered [E33].

## Step 3: Ask for a decision
Send one request per meter to the deal owner. [TO CONFIRM: who decides whether to extend, create or write off, and how to find the deal owner]

Choose the question that fits:
- **Expired deal, or a missing day:** ask whether the deal can be extended to cover the flow [E15, E47, E90].
- **Deal not found:** ask for a new deal to be set up for the flow days [E34, E48].
- **Unclear which applies:** ask whether to extend the deal or create a new one [E80, E83].
- **Possible test volume, or no agreed deal:** ask whether to put in a deal or use the Strangers Agreement [E63]. Do not assume that agreement is right; one sender doubted it [E49]. [TO CONFIRM: when the Strangers Agreement may be used]

Do not extend a deal or insert a volume before you have an answer; senders asked first [E85, E95]. [TO CONFIRM: whether any small volume can be covered without approval]

## Step 4: Send the request
Copy this text and fill in each marker:

> Meter: [METER_ID]
> Flow days without a deal: [TO CONFIRM: dates]
> Volume: [TO CONFIRM: volume and unit]
> Nomination: [TO CONFIRM: yes or no]
> Last deal found and expiry date: [TO CONFIRM: deal and date, or none]
> Please extend the deal, create a new one, or tell me how to cover this flow.
> Please reply with the deal number.

The request asks for the deal number because earlier requests did the same [E51]. It asks which action was taken because senders needed to know if a deal was new or extended [E81].

## Step 5: Follow up
1. Log the date you sent the request. [TO CONFIRM: where requests are logged]
2. If there is no reply, send a follow-up note [E12]. [TO CONFIRM: how long to wait and who is the backup]
3. If the item affects Settlement, say so in the note; one sender asked for a quick resolution for that reason [E2].

## Step 6: Close the item
1. Check that the deal now includes every flow day you listed [E47, E88].
2. Allocate the volumes to the deal [E43, E99]. [TO CONFIRM: the allocation steps in the system]
3. If an accounting arrangement is needed, request it [E1, E21, E23]. [TO CONFIRM: when one is needed and who creates it]
4. Check that the exception has cleared [E96]. [TO CONFIRM: where the cleared status appears]
5. If the flow may continue, ask whether the deal should also cover future months [E79].

## Old production periods
1. Keep old-period items on a separate list; messages mention UA4 work for 1998 and booking back to 6/1/99 [E9, E102].
2. Ask for the contract information needed to assign the business [E5, E6].
3. Send the item to the desk that handles old periods. [TO CONFIRM: which desk handles old production periods]

## Open points to settle
- [TO CONFIRM: who decides whether to extend, create or write off]
- [TO CONFIRM: who handles old production periods]
- [TO CONFIRM: the third option in the message that lists extending deals and a new deal, because the quote is cut off] [E73]
- [TO CONFIRM: where volumes go while no deal covers them, because the quote is cut off] [E67]
