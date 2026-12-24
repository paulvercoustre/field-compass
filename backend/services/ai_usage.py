"""Recording AI calls in ``ai_usage``: one row per call, success or not."""

from uuid import UUID

from sqlalchemy.orm import Session

from database.models import AIUsage
from services.ai_client import CallUsage, ResolvedProvider, UsageRecorder
from services.ai_pricing import cost_usd_micros
from services.ai_providers import note_outcome

QUALITATIVE_CHECK = "qualitative_check"
RULE_GENERATION = "rule_generation"
RULE_SUGGESTION = "rule_suggestion"
PRETEST = "pretest"
TRANSCRIPTION = "transcription"
TRANSLATION = "translation"


def _add(total: int | None, more: int | None) -> int | None:
    if more is None:
        return total
    return (total or 0) + more


def usage_recorder(
    db: Session,
    survey_id: UUID | None,
    feature: str,
    submission_id: int | None = None,
    provider: ResolvedProvider | None = None,
    user_id: UUID | None = None,
    billed_user_id: UUID | None = None,
    *,
    merge_retries: bool = False,
) -> UsageRecorder:
    """
    A recorder for AIClient that writes to ``db`` and commits.

    Commits on its own because a call is spent whether or not the caller's
    work later succeeds -- the allowance must count it either way. With the
    survey's own ``provider``, also updates that connection's health.
    ``billed_user_id`` is the account the call counts against -- the survey's
    owner -- and the cost is worked out now, at today's list price.
    ``survey_id`` is None for a form tested before it is a survey.
    With ``merge_retries=True``, a second recorded call (e.g. a repair pass)
    merges tokens and cost into the first row so one request counts once.
    """
    first_row_id: int | None = None

    def record(call: CallUsage) -> None:
        nonlocal first_row_id
        try:
            existing = (
                db.get(AIUsage, first_row_id)
                if merge_retries and first_row_id is not None
                else None
            )
            if existing is not None:
                existing.input_tokens = _add(existing.input_tokens, call.input_tokens)
                existing.output_tokens = _add(existing.output_tokens, call.output_tokens)
                existing.cached_input_tokens = _add(
                    existing.cached_input_tokens, call.cached_input_tokens
                )
                existing.reasoning_tokens = _add(existing.reasoning_tokens, call.reasoning_tokens)
                existing.cost_usd_micros = cost_usd_micros(
                    existing.model,
                    existing.input_tokens,
                    existing.output_tokens,
                    existing.cached_input_tokens,
                )
                if call.outcome == "ok" or existing.outcome != "ok":
                    existing.outcome = call.outcome
            else:
                row = AIUsage(
                    survey_id=survey_id,
                    feature=feature,
                    submission_id=submission_id,
                    model=call.model,
                    input_tokens=call.input_tokens,
                    output_tokens=call.output_tokens,
                    cached_input_tokens=call.cached_input_tokens,
                    reasoning_tokens=call.reasoning_tokens,
                    cost_usd_micros=cost_usd_micros(
                        call.model, call.input_tokens, call.output_tokens, call.cached_input_tokens
                    ),
                    outcome=call.outcome,
                    connection_id=provider.connection_id if provider else None,
                    user_id=user_id,
                    billed_user_id=billed_user_id,
                )
                db.add(row)
                db.flush()
                if merge_retries and first_row_id is None:
                    first_row_id = row.usage_id
            note_outcome(db, provider, call.outcome)
            db.commit()
        except Exception:
            db.rollback()
            raise

    return record
