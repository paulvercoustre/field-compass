"""
What an automatic update from Kobo (services/kobo_updates.py) runs of the AI
work a pull queues: AI reviews, transcriptions and translations.

A pull someone asks for does everything that is due. An automatic one, every
hour on an active survey, does only what new and changed answers need, so the
AI allowance (charged to the survey's owner either way) and the server's bill
are not spent without anyone asking. It leaves, for the next refresh:

- reviewing every answer again because the AI review settings, or the model
  the server reviews with, changed;
- translating every answer again into a newly chosen language;
- work someone stopped;
- a failure the provider billed (a reply it could not use), more than once a
  day. Failures that cost nothing -- a refused key, a timeout, an owner who
  hadn't confirmed their address -- are tried again at the next update.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from services.ai_errors import BAD_RESPONSE

# A billed failure is tried again by an automatic update after this long.
RETRY_BILLED_FAILURE_AFTER = timedelta(hours=20)


def _naive(value: datetime | None) -> datetime | None:
    if value is None or value.tzinfo is None:
        return value
    return value.astimezone(UTC).replace(tzinfo=None)


def may_retry_failure(error: str | None, failed_at: datetime | None) -> bool:
    """Whether an automatic update tries a failed item again now."""
    category = (error or "").split(":", 1)[0].strip()
    if category != BAD_RESPONSE:
        return True
    failed = _naive(failed_at)
    return failed is None or failed <= datetime.utcnow() - RETRY_BILLED_FAILURE_AFTER


def may_review(reason: str, *, input_changed: bool, error: str | None, failed_at) -> bool:
    """Whether an automatic update queues an AI review a pull would queue for ``reason``."""
    if reason == "rules_changed":
        return input_changed  # the answer changed too: it needs a review anyway
    if reason == "retry_cancelled":
        return False
    if reason == "retry_failed":
        return may_retry_failure(error, failed_at)
    return True
