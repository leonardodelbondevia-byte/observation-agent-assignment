"""Configuration of the /observe stage. Its values are written to every output."""
from __future__ import annotations

# Bump when the batch layout or the answer format changes: every batch is then redone.
FORMAT_VERSION = 1

BATCH_MIN_CHARS = 40_000    # from this size on, a batch may close at a stable boundary
BATCH_MAX_CHARS = 60_000    # never exceeded, so one Read call returns the whole file
PART_MAX_CHARS = 50_000     # a longer message is split into parts, never truncated
LINE_MAX_CHARS = 1_500      # longer lines are wrapped at a space
BOUNDARY_MODULUS = 16       # a message whose path hash is 0 modulo this may close a batch
CHECKPOINTS = 4             # codes spread over a batch and returned by the agent
MAX_ATTEMPTS = 3
QUOTE_MAX_CHARS = 200
QUOTE_MIN_CHARS = 10
MAX_OBSERVATIONS = 12
REVIEW_MAX_CHARS = 50_000   # text handed to one privacy reviewer

# An opportunity is published only with this much validated support.
MIN_OCCURRENCES = 3         # distinct threads, dated, in the sender's own words
MIN_DAYS = 3                # a burst on one day is not recurrence
MIN_SHOWN_QUOTES = 3        # quotes the reader can see, not only withheld ones

# A drafted artifact needs more: it will be used, not only read.
DRAFT_MIN_OCCURRENCES = 5
DRAFT_MIN_SHOWN_QUOTES = 4
MAX_DRAFTS = 6
DRAFT_KINDS = {
    "report_preparation": "checklist", "record_update": "checklist", "approval_request": "email_template",
    "reconciliation": "reconciliation_template", "exception_handling": "sop", "scheduling_coordination": "sop",
    "information_request": "email_template", "document_review": "checklist", "other": "checklist",
}
