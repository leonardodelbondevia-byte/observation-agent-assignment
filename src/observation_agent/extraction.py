"""Gas flow volumes (MMBtu) reported in meter emails.

Three phrasings are recognised, in this order of precedence:

1. ``daily_entries``: one "M/D/YY volume" pair per line. The total is
   *computed* by summing the lines; it is not read from the email.
2. ``single_date_flow``: "On 1/5/99, the above meter recorded flow 1,703
   Mmbtus." The total is *stated* in the text.
3. ``period_total``: "During the period of 9/5/99 thru 9/6/99, the above meter
   recorded flow of 3,962 Mmbtus." The total is *stated*; the number of flow
   days is unknown and left as ``None``.

Every result has the same keys, so callers never need to branch on which keys
exist. ``total_basis`` says whether the total was stated or computed, and
``evidence`` holds the matched spans (offsets into the text that was passed in).
Lines that look like flow entries but carry an impossible date are reported in
``rejected_lines`` instead of being dropped silently.

Two-digit years follow Python's ``%y`` pivot: 69-99 map to 1969-1999 and
00-68 to 2000-2068.
"""

from __future__ import annotations

import math
import re
from datetime import datetime

FLOW_LINE = re.compile(
    r"^\s*(\d{1,2}/\d{1,2}/\d{2,4})\s+([\d,]+(?:\.\d+)?)\s*$",
    re.MULTILINE,
)

SINGLE_DATE_FLOW = re.compile(
    r"\bon\s+(\d{1,2}/\d{1,2}/\d{2,4}),?\s+"
    r"the above meter recorded flow\s+([\d,]+(?:\.\d+)?)\s+Mmbtus",
    re.IGNORECASE,
)

PERIOD_TOTAL_FLOW = re.compile(
    r"\bDuring the period of\s+"
    r"(\d{1,2}/\d{1,2}/\d{2,4})\s+"
    r"(?:thru|through|to)\s+"
    r"(\d{1,2}/\d{1,2}/\d{2,4}),?\s+"
    r"the above meter recorded flow of\s+"
    r"([\d,]+(?:\.\d+)?)\s+Mmbtus",
    re.IGNORECASE,
)

DEFAULT_TOLERANCE_MMBTU = 0.001


def parse_us_date(value: str) -> str | None:
    """Parse an M/D/YY or M/D/YYYY date to ISO format; ``None`` if invalid."""
    for date_format in ("%m/%d/%y", "%m/%d/%Y"):
        try:
            return datetime.strptime(value, date_format).date().isoformat()
        except ValueError:
            continue
    return None


def _volume(raw: str) -> float:
    return float(raw.replace(",", ""))


def _evidence(match: re.Match) -> dict:
    return {"start": match.start(), "end": match.end(), "text": match.group(0)}


def _scan_flow_lines(text: str) -> tuple[list[dict], list[dict]]:
    entries, rejected = [], []
    for match in FLOW_LINE.finditer(text):
        raw_date, raw_volume = match.groups()
        parsed_date = parse_us_date(raw_date)
        if parsed_date is None:
            rejected.append({
                **_evidence(match),
                "reason": f"Unparseable date '{raw_date}'.",
            })
            continue
        entries.append({
            "date": parsed_date,
            "volume_mmbtu": _volume(raw_volume),
            "evidence": _evidence(match),
        })
    return entries, rejected


def extract_flow_entries(text: str) -> list[dict]:
    """Extract per-line date and volume pairs from tabular email text.

    Raises:
        TypeError: if ``text`` is not a string.
    """
    _require_str(text)
    entries, _ = _scan_flow_lines(text)
    return entries


def _result(flow_type: str, **fields: object) -> dict:
    result = {
        "flow_type": flow_type,
        "entries": [],
        "flow_date": None,
        "period_start": None,
        "period_end": None,
        "total_volume_mmbtu": None,
        "total_basis": None,
        "flow_days": None,
        "evidence": [],
        "rejected_lines": [],
    }
    result.update(fields)
    return result


def extract_flow_evidence(text: str) -> dict:
    """Extract flow volumes from ``text``, keeping their original granularity.

    Raises:
        TypeError: if ``text`` is not a string.
    """
    _require_str(text)
    entries, rejected = _scan_flow_lines(text)

    if entries:
        return _result(
            "daily_entries",
            entries=entries,
            total_volume_mmbtu=sum(e["volume_mmbtu"] for e in entries),
            total_basis="computed",
            flow_days=len(entries),
            evidence=[e["evidence"] for e in entries],
            rejected_lines=rejected,
        )

    single = SINGLE_DATE_FLOW.search(text)
    if single:
        flow_date = parse_us_date(single.group(1))
        if flow_date:
            return _result(
                "single_date_flow",
                flow_date=flow_date,
                total_volume_mmbtu=_volume(single.group(2)),
                total_basis="stated",
                flow_days=1,
                evidence=[_evidence(single)],
                rejected_lines=rejected,
            )
        rejected.append({
            **_evidence(single),
            "reason": f"Unparseable date '{single.group(1)}'.",
        })

    period = PERIOD_TOTAL_FLOW.search(text)
    if period:
        start = parse_us_date(period.group(1))
        end = parse_us_date(period.group(2))
        if start and end and start <= end:
            return _result(
                "period_total",
                period_start=start,
                period_end=end,
                total_volume_mmbtu=_volume(period.group(3)),
                total_basis="stated",
                evidence=[_evidence(period)],
                rejected_lines=rejected,
            )
        rejected.append({
            **_evidence(period),
            "reason": (
                f"Invalid period '{period.group(1)}' to '{period.group(2)}'."
            ),
        })

    return _result("unknown", rejected_lines=rejected)


def validate_volume_total(
    entries: list[dict],
    expected_total: float,
    tolerance: float = DEFAULT_TOLERANCE_MMBTU,
) -> dict:
    """Compare the sum of ``entries`` with a total stated elsewhere.

    Raises:
        TypeError: if ``expected_total`` is not a number.
        ValueError: if ``expected_total`` is not finite, ``tolerance`` is
            negative, or an entry has no ``volume_mmbtu``.
    """
    if isinstance(expected_total, bool) or not isinstance(
        expected_total, (int, float)
    ):
        raise TypeError(
            "Expected total must be a number, "
            f"got {type(expected_total).__name__}."
        )
    if not math.isfinite(expected_total):
        raise ValueError(f"Expected total must be finite, got {expected_total}.")
    if tolerance < 0:
        raise ValueError(f"Tolerance must be non-negative, got {tolerance}.")

    for index, entry in enumerate(entries):
        if "volume_mmbtu" not in entry:
            raise ValueError(f"Entry {index} has no 'volume_mmbtu': {entry!r}.")

    calculated_total = sum(entry["volume_mmbtu"] for entry in entries)
    return {
        "calculated_total": calculated_total,
        "expected_total": float(expected_total),
        "difference": calculated_total - expected_total,
        "matches": abs(calculated_total - expected_total) <= tolerance,
        "entry_count": len(entries),
    }


def _require_str(text: object) -> None:
    if not isinstance(text, str):
        raise TypeError(f"Expected text to be str, got {type(text).__name__}.")
