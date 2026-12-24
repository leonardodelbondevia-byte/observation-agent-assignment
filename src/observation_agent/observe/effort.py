"""Minutes per occurrence by kind of work. Every value is a hypothesis.

Nobody timed this work. The table exists so that code, not a model, turns a
count into hours. ``exception_handling`` is the sum of the four activities of
data/manual/effort_assumptions.csv; a test keeps the two equal.
"""
from __future__ import annotations

RATE_USD_PER_HOUR = 85
SCENARIOS = ("low", "base", "high")

MINUTES = {
    "report_preparation": (10, 20, 40),
    "record_update": (5, 10, 20),
    "approval_request": (5, 10, 15),
    "reconciliation": (15, 30, 60),
    "exception_handling": (20, 40, 70),
    "scheduling_coordination": (5, 10, 20),
    "information_request": (5, 10, 20),
    "document_review": (15, 30, 60),
    "other": (5, 10, 15),
}
KINDS = tuple(MINUTES)
BASIS = ("Unvalidated assumptions about handling time per occurrence, by kind of work. "
         "Not measured, timed or confirmed by anyone who did the work.")
