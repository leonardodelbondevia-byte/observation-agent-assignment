"""Who appears in the corpus, and who writes to whom.

Counts, edges, domains and mailbox anchors are observed facts, always per
address. Possible aliases between addresses are inferred and never merged.
"""

from __future__ import annotations

import re
from collections import Counter

from observation_agent.analysis.loader import ref, sort_key
from observation_agent.analysis.normalize import domain_of


def _span(messages: list[dict]) -> dict:
    dated = [m["when"] for m in messages if m["when"]]
    return {
        "first_seen": min(dated) if dated else None,
        "last_seen": max(dated) if dated else None,
    }


def analyze_participants(messages: list[dict]) -> list[dict]:
    """One entry per address seen in From, To or Cc."""
    roles: dict[str, dict[str, list[dict]]] = {}
    names: dict[str, Counter] = {}

    for message in messages:
        for role in ("from", "to", "cc"):
            for address in dict.fromkeys(message[role]):
                roles.setdefault(address, {"from": [], "to": [], "cc": []})[role].append(message)
        if len(message["from"]) == 1 and message.get("x_from"):
            names.setdefault(message["from"][0], Counter())[message["x_from"]] += 1

    result = []
    for address in sorted(roles):
        by_role = roles[address]
        involved = {m["path"]: m for role in by_role.values() for m in role}
        ordered = sorted(involved.values(), key=sort_key)
        counterparts = Counter()
        for m in by_role["from"]:
            counterparts.update(set(m["to"]) | set(m["cc"]))
        for m in by_role["to"] + by_role["cc"]:
            counterparts.update(m["from"])
        counterparts.pop(address, None)

        result.append(
            {
                "finding_type": "observed",
                "address": address,
                "domain": domain_of(address),
                # X-From display names as written on messages this address sent.
                "display_names": sorted(names.get(address, {})),
                "messages_sent": len(by_role["from"]),
                "messages_received_to": len(by_role["to"]),
                "messages_received_cc": len(by_role["cc"]),
                "messages_total": len(involved),
                "distinct_counterparts": len(counterparts),
                "top_counterparts": [
                    {"address": a, "messages": n}
                    for a, n in sorted(counterparts.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
                ],
                "mailboxes": sorted({m["mailbox"] for m in involved.values()}),
                **_span(ordered),
                "evidence": [ref(m, compact=True) for m in ordered],
            }
        )

    result.sort(key=lambda p: (-p["messages_total"], p["address"]))
    return result


def analyze_relationships(messages: list[dict]) -> list[dict]:
    """Directed sender -> recipient edges, split by To and Cc."""
    edges: dict[tuple[str, str], dict[str, list[dict]]] = {}
    for message in messages:
        for sender in dict.fromkeys(message["from"]):
            for role in ("to", "cc"):
                for recipient in dict.fromkeys(message[role]):
                    if recipient == sender:
                        continue
                    edges.setdefault((sender, recipient), {"to": [], "cc": []})[role].append(message)

    result = []
    for (sender, recipient), by_role in edges.items():
        involved = {m["path"]: m for role in by_role.values() for m in role}
        ordered = sorted(involved.values(), key=sort_key)
        reverse = edges.get((recipient, sender))
        reverse_count = len({m["path"] for r in reverse.values() for m in r}) if reverse else 0
        result.append(
            {
                "finding_type": "observed",
                "sender": sender,
                "recipient": recipient,
                "messages": len(involved),
                "as_to": len(by_role["to"]),
                "as_cc": len(by_role["cc"]),
                "reverse_messages": reverse_count,
                "reciprocal": reverse_count > 0,
                **_span(ordered),
                "evidence": [ref(m, compact=True) for m in ordered],
            }
        )

    result.sort(key=lambda e: (-e["messages"], e["sender"], e["recipient"]))
    return result


# An address present in more than this share of one mailbox's messages anchors
# that mailbox: it appears because of how the archive was collected.
ANCHOR_MIN_SHARE = 0.5


def mailbox_anchors(messages: list[dict]) -> list[dict]:
    """Per mailbox, the address present in the largest share of its messages.

    Reported only when that share exceeds ANCHOR_MIN_SHARE. This is an
    observed count, not a claim about who owned the mailbox. Recurrence
    measures must not treat such an address as evidence of a stable process,
    since it is present in most messages of the mailbox by construction.
    """
    by_mailbox: dict[str, list[dict]] = {}
    for message in messages:
        by_mailbox.setdefault(message["mailbox"], []).append(message)

    anchors = []
    for mailbox in sorted(by_mailbox):
        members = by_mailbox[mailbox]
        presence = Counter(a for m in members for a in set(m["from"]) | set(m["to"]) | set(m["cc"]))
        if not presence:
            continue
        address, count = min(presence.items(), key=lambda kv: (-kv[1], kv[0]))
        share = count / len(members)
        if share <= ANCHOR_MIN_SHARE:
            continue
        cited = sorted(
            (m for m in members if address in set(m["from"]) | set(m["to"]) | set(m["cc"])), key=sort_key
        )
        anchors.append(
            {
                "finding_type": "observed",
                "mailbox": mailbox,
                "address": address,
                "messages": count,
                "mailbox_messages": len(members),
                "share": round(share, 2),
                "evidence": [ref(m, compact=True) for m in cited],
            }
        )
    return anchors


def domain_counts(messages: list[dict]) -> list[dict]:
    """Messages per address domain, counting each message once per domain."""
    members: dict[str, list[dict]] = {}
    for message in sorted(messages, key=sort_key):
        for domain in sorted({domain_of(a) for role in ("from", "to", "cc") for a in message[role]}):
            members.setdefault(domain, []).append(message)
    return [
        {
            "finding_type": "observed",
            "domain": d,
            "messages": len(ms),
            "evidence": [ref(m, compact=True) for m in ms],
        }
        for d, ms in sorted(members.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ]


# --- possible address aliases (inferred, never merged) ----------------------

# Exchange legacy DN as written in X-From: ".../CN=RECIPIENTS/CN=Jdoe>".
_EXCHANGE_CN = re.compile(r"/CN=RECIPIENTS/CN=([A-Za-z][A-Za-z0-9]*)>")
_NAME_TOKEN = re.compile(r"[a-z][a-z']*")

# Signals that can lift a pair to medium. A name pattern alone never does:
# "q..doe" fits "Jane Q Doe", but also any other Q. Doe.
ALIAS_STRONG_SIGNALS = frozenset({"exchange_dn", "same_display_name"})
ALIAS_MAX_CONFIDENCE = "medium"


def display_name_tokens(x_from: str | None) -> list[str]:
    """Lowercase name tokens of an X-From display name, first name first.

    "Doe, Jane </O=...>" and "Jane Q Doe" both give a usable name;
    anything that is itself an address or a path gives nothing.
    """
    text = (x_from or "").split("<", 1)[0].strip().strip('"').strip()
    if not text or "@" in text or "/" in text:
        return []
    if "," in text:
        last, _, first = text.partition(",")
        text = f"{first} {last}"
    tokens = _NAME_TOKEN.findall(text.lower())
    return tokens if len(tokens) >= 2 else []


def exchange_cn(x_from: str | None) -> str | None:
    match = _EXCHANGE_CN.search(x_from or "")
    return match.group(1).lower() if match else None


def _name_patterns(tokens: list[str]) -> dict[str, str]:
    """Address local parts a display name could produce, with the rule used."""
    first, last, middles = tokens[0], tokens[-1], tokens[1:-1]
    patterns = {f"{first}.{last}": "first.last", f"{first[0]}{last}": "initial+last"}
    for middle in middles:
        patterns[f"{first}.{middle}.{last}"] = "first.middle.last"
        patterns[f"{first}.{middle[0]}.{last}"] = "first.middle-initial.last"
        patterns[f"{middle[0]}..{last}"] = "middle-initial..last"
    return patterns


def _base_domain(address: str) -> str:
    return ".".join(domain_of(address).split(".")[-2:])


def alias_candidates(messages: list[dict]) -> list[dict]:
    """Pairs of addresses that may belong to one person. Inferred, never merged.

    No header in the corpus states that two addresses are one person, so each
    pair is a hypothesis for review and every count elsewhere stays per
    address. Only a sender's own X-From can link addresses; recipients carry
    no display name. Signals, each citing the messages it comes from:

    - exchange_dn: the Exchange recipient name in a sender's X-From
      ("CN=Jdoe") equals the other address's local part ("jdoe");
    - same_display_name: both addresses sent mail under the same full name;
    - name_pattern: the other local part is a usual form of the sender's
      display name ("Jane Q Doe" -> "q..doe", "jdoe").

    Counter-evidence keeps a pair at low: both addresses on one message, a
    local part that fits more than one sender's name, or two senders whose
    display names never agree. Confidence is at most medium, and only a
    strong signal reaches it.
    """
    present: dict[str, dict[str, dict]] = {}
    for message in messages:
        for address in {a for role in ("from", "to", "cc") for a in message[role]}:
            present.setdefault(address, {})[message["path"]] = message
    by_local: dict[tuple[str, str], set[str]] = {}
    for address in present:
        if "@" in address:
            by_local.setdefault((address.split("@", 1)[0], _base_domain(address)), set()).add(address)

    names: dict[str, dict[tuple[str, ...], dict[str, dict]]] = {}
    pairs: dict[tuple[str, str], dict[tuple[str, str], dict]] = {}
    fits: dict[str, set[str]] = {}

    def add(owner: str, other: str, signal: str, detail: str, message: dict) -> None:
        pair = tuple(sorted((owner, other)))
        entry = pairs.setdefault(pair, {}).setdefault(
            (signal, detail), {"signal": signal, "source_address": owner, "detail": detail, "messages": {}}
        )
        entry["messages"][message["path"]] = message

    for message in messages:
        if len(message["from"]) != 1 or "@" not in message["from"][0]:
            continue
        owner = message["from"][0]
        base = _base_domain(owner)
        tokens = display_name_tokens(message.get("x_from"))
        if tokens:
            names.setdefault(owner, {}).setdefault(tuple(tokens), {})[message["path"]] = message
            for local, rule in _name_patterns(tokens).items():
                for other in by_local.get((local, base), set()) - {owner}:
                    fits.setdefault(other, set()).add(owner)
                    add(owner, other, "name_pattern", f"'{local}' is the {rule} form of '{' '.join(tokens)}'", message)
        cn = exchange_cn(message.get("x_from"))
        if cn:
            for other in by_local.get((cn, base), set()) - {owner}:
                add(owner, other, "exchange_dn", f"X-From of {owner} names Exchange recipient CN={cn}", message)

    # Two senders under the same full name.
    by_name: dict[tuple[str, ...], list[str]] = {}
    for address, variants in names.items():
        for tokens in variants:
            by_name.setdefault(tokens, []).append(address)
    for tokens, addresses in by_name.items():
        for i, a in enumerate(sorted(addresses)):
            for b in sorted(addresses)[i + 1 :]:
                if _base_domain(a) == _base_domain(b):
                    for owner in (a, b):
                        for message in names[owner][tokens].values():
                            add(owner, b if owner == a else a, "same_display_name",
                                f"both sent as '{' '.join(tokens)}'", message)

    result = []
    for (a, b), found in pairs.items():
        co_addressed = sorted(
            (present[a][p] for p in present[a].keys() & present[b].keys()), key=sort_key
        )
        counter = []
        if co_addressed:
            counter.append(f"both addresses appear on {len(co_addressed)} message(s)")
        for target, owner in ((a, b), (b, a)):
            rivals = sorted(fits.get(target, set()) - {owner, target})
            if rivals and any(s["source_address"] == owner and s["signal"] == "name_pattern" for s in found.values()):
                counter.append(f"'{target}' also fits the display name of {', '.join(rivals)}")
        if a in names and b in names and not set(names[a]) & set(names[b]):
            counter.append("both addresses sent mail, under different display names")
        strong = any(s["signal"] in ALIAS_STRONG_SIGNALS for s in found.values())
        confidence = ALIAS_MAX_CONFIDENCE if strong and not counter else "low"

        def side(address: str) -> dict:
            seen = sorted(present[address].values(), key=sort_key)
            return {
                "address": address,
                "messages": len(seen),
                "messages_sent": sum(1 for m in seen if address in m["from"]),
                "display_names": sorted(" ".join(t) for t in names.get(address, {})),
                **_span(seen),
                "example_evidence": [ref(m, compact=True) for m in seen[:5]],
            }

        result.append(
            {
                "finding_type": "inferred",
                "addresses": [side(a), side(b)],
                "merged": False,
                "confidence": confidence,
                "signals": [
                    {
                        "signal": s["signal"],
                        "source_address": s["source_address"],
                        "detail": s["detail"],
                        "evidence": [ref(m, compact=True) for m in sorted(s["messages"].values(), key=sort_key)],
                    }
                    for _, s in sorted(found.items())
                ],
                "counter_evidence": counter,
                "co_addressed_evidence": [ref(m, compact=True) for m in co_addressed],
            }
        )
    rank = {"medium": 0, "low": 1}
    result.sort(
        key=lambda p: (
            rank[p["confidence"]],
            -sum(s["messages"] for s in p["addresses"]),
            p["addresses"][0]["address"],
            p["addresses"][1]["address"],
        )
    )
    return result
