"""
Data Merger
Handles upsert logic for submissions with edit detection and history tracking.
"""

import logging
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import jsonpatch
from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SubmissionHistory
from services.kobo_servers import kobo_web_url

logger = logging.getLogger(__name__)

# Kobo's processing results for a submission (transcripts, translations). They
# change without the submission being edited, so they are refreshed on every
# pull and never count as an edit.
SUPPLEMENT_KEY = "_supplementalDetails"

# Added to the answers by the pull, from the audit log (etl/pipeline.py), not
# sent by Kobo: a pull that could not read the log keeps the ones stored.
AUDIT_KEYS = ("active_interview_time", "total_duration")


def _keeping_audit_times(old: dict[str, Any] | None, new: dict[str, Any]) -> dict[str, Any]:
    old = old or {}
    kept = {key: old[key] for key in AUDIT_KEYS if key in old and key not in new}
    return {**new, **kept} if kept else new


def _without_supplement(data: dict[str, Any] | None) -> dict[str, Any]:
    return {key: value for key, value in (data or {}).items() if key != SUPPLEMENT_KEY}


def _refresh_supplement(existing: SubmissionCurrent, new_data: dict[str, Any]) -> bool:
    """Take Kobo's current processing results; returns whether they changed."""
    old = (existing.submission_data or {}).get(SUPPLEMENT_KEY)
    new = new_data.get(SUPPLEMENT_KEY)
    if old == new:
        return False
    data = dict(existing.submission_data or {})
    if new is None:
        data.pop(SUPPLEMENT_KEY, None)
    else:
        data[SUPPLEMENT_KEY] = new
    existing.submission_data = data
    return True


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value


def _decided_here_since(existing: SubmissionCurrent, fetched_at: datetime | None) -> bool:
    """
    The row changed here after Kobo's copy was read -- a reviewer's decision,
    most likely. Kobo has the decision too, but the copy this pull read may
    predate it: keep ours until the next pull reads Kobo's again.
    """
    if fetched_at is None or existing.updated_at is None:
        return False
    return _naive_utc(existing.updated_at) > _naive_utc(fetched_at)


def calculate_json_diff(old_data: dict[str, Any], new_data: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Calculate JSON patch diff between old and new data.

    A replaced or removed value also keeps what it was (``old``), which a
    JSON patch alone doesn't, so an edit can be shown as "old → new".

    Args:
        old_data: Previous submission data
        new_data: New submission data

    Returns:
        List of JSON patch operations
    """
    try:
        # Create JSON patch
        patch = jsonpatch.make_patch(old_data, new_data)

        # Convert to list of dicts
        patches = []
        for op in patch:
            patch_dict = {
                "op": op["op"],
                "path": op["path"],
            }
            if "value" in op:
                patch_dict["value"] = op["value"]
            if "from" in op:
                patch_dict["from"] = op["from"]
            if op["op"] in ("replace", "remove"):
                patch_dict["old"] = jsonpatch.JsonPointer(op["path"]).resolve(old_data, None)
            patches.append(patch_dict)

        return patches
    except Exception as e:  # noqa: BLE001 -- a diff of arbitrary JSON must not stop the merge
        logger.error(f"Error calculating JSON diff: {e}")
        return []


def is_edited_submission(kobo_data: dict[str, Any] | None = None) -> tuple[bool, str]:
    """
    Check if a submission has been edited by looking for deprecatedID.

    Kobo sets the 'meta/deprecatedID' field when a submission is edited.
    This is the most reliable indicator of an edit.

    Args:
        kobo_data: Raw Kobo data to check for deprecatedID

    Returns:
        Tuple of (is_edited: bool, reason: str)
    """
    if not kobo_data:
        return False, "No Kobo data provided"

    # Check for meta/deprecatedID field
    # This field is set by Kobo when a submission is edited
    deprecated_id = kobo_data.get("meta/deprecatedID")
    if not deprecated_id:
        # Also check nested meta dict if it exists
        meta = kobo_data.get("meta", {})
        if isinstance(meta, dict):
            deprecated_id = meta.get("deprecatedID")

    if deprecated_id:
        # Remove 'uuid:' prefix if present
        deprecated_id_clean = deprecated_id.replace("uuid:", "").strip()
        logger.info(f"Found deprecatedID: {deprecated_id_clean} - submission was edited")
        return True, f"deprecatedID found: {deprecated_id_clean}"

    # No deprecatedID found - submission was not edited
    return False, "No deprecatedID found"


def parse_kobo_submission(kobo_data: dict[str, Any]) -> dict[str, Any]:
    """
    Parse Kobo API submission data into our format.

    Args:
        kobo_data: Raw submission data from Kobo API

    Returns:
        Parsed submission data dictionary
    """
    # Extract metadata
    submission_id = kobo_data.get("_id")
    uuid = kobo_data.get("_uuid", "")
    submission_time_str = kobo_data.get("_submission_time", "")
    end_time_str = kobo_data.get("end", "")

    # Parse timestamps
    # Handle timezone-aware and timezone-naive timestamps
    try:
        if (
            "Z" in submission_time_str
            or "+" in submission_time_str
            or submission_time_str.count("-") > 2
        ):
            # Has timezone info
            submission_time = datetime.fromisoformat(submission_time_str.replace("Z", "+00:00"))
        else:
            # No timezone - try to infer from end_time if available
            submission_time = datetime.fromisoformat(submission_time_str)
            # If end_time has timezone, assume submission_time is in same timezone
            if end_time_str:
                try:
                    end_temp = datetime.fromisoformat(end_time_str.replace("Z", "+00:00"))
                    if end_temp.tzinfo:
                        # Apply same timezone to submission_time
                        submission_time = submission_time.replace(tzinfo=end_temp.tzinfo)
                    else:
                        # Both naive, assume UTC
                        submission_time = submission_time.replace(tzinfo=UTC)
                except (ValueError, TypeError, AttributeError):
                    submission_time = submission_time.replace(tzinfo=UTC)
            else:
                # No end_time to infer from, assume UTC
                submission_time = submission_time.replace(tzinfo=UTC)
    except (ValueError, AttributeError) as e:
        logger.warning(f"Could not parse _submission_time: {submission_time_str}, error: {e}")
        submission_time = datetime.utcnow()

    try:
        if end_time_str:
            end_time = datetime.fromisoformat(end_time_str.replace("Z", "+00:00"))
            # If end_time is naive but submission_time has timezone, apply same timezone
            if end_time.tzinfo is None and submission_time.tzinfo:
                end_time = end_time.replace(tzinfo=submission_time.tzinfo)
            elif end_time.tzinfo is None:
                end_time = end_time.replace(tzinfo=UTC)
        else:
            # No end_time provided, use submission_time
            end_time = submission_time
    except (ValueError, AttributeError) as e:
        logger.warning(f"Could not parse end time: {end_time_str}, error: {e}")
        end_time = submission_time if "submission_time" in locals() else datetime.utcnow()

    # Ensure both are timezone-aware and in UTC for storage
    if submission_time.tzinfo is None:
        submission_time = submission_time.replace(tzinfo=UTC)
    else:
        submission_time = submission_time.astimezone(UTC)

    end_time = end_time.replace(tzinfo=UTC) if end_time.tzinfo is None else end_time.astimezone(UTC)

    # Extract submission data - keep ALL fields (don't filter out metadata)
    # This ensures form fields like 'start' and 'end' are preserved in submission_data
    # Kobo's metadata fields (like '_submission_time', 'end') are already extracted separately above
    # If there are form fields with the same names, they will be in submission_data
    submission_data = dict(kobo_data.items())

    # Extract Kobo validation status
    # _validation_status is a dict with format: {'timestamp': ..., 'uid': ..., 'by_whom': ..., 'label': 'Approved'}
    # We need to extract the 'label' field which contains the actual status
    kobo_validation_status_raw = kobo_data.get("_validation_status")
    kobo_validation_status = None
    if kobo_validation_status_raw:
        if isinstance(kobo_validation_status_raw, dict):
            # Extract the label from the validation status dict
            kobo_validation_status = kobo_validation_status_raw.get("label")
        elif isinstance(kobo_validation_status_raw, str):
            # If it's already a string, use it directly
            kobo_validation_status = kobo_validation_status_raw

    # Extract audit URL
    # Kobo provides _audit_URL in API response, but if not present, check _attachments
    # The audit file is often in _attachments with download_url
    audit_url = kobo_data.get("_audit_URL") or kobo_data.get("audit_URL")

    # If no direct audit URL, check attachments for audit.csv
    if not audit_url:
        attachments = kobo_data.get("_attachments", [])
        if attachments:
            for attachment in attachments:
                if isinstance(attachment, dict):
                    filename = attachment.get("filename", "") or attachment.get(
                        "media_file_basename", ""
                    )
                    if filename and "audit.csv" in filename.lower():
                        audit_url = attachment.get("download_url")
                        if audit_url:
                            logger.debug(f"Found audit URL in attachments: {audit_url}")
                            break

    # Extract deprecatedID (indicates submission was edited)
    # Check both 'meta/deprecatedID' (flat key) and nested 'meta' dict
    deprecated_id = kobo_data.get("meta/deprecatedID")
    if not deprecated_id:
        meta = kobo_data.get("meta", {})
        if isinstance(meta, dict):
            deprecated_id = meta.get("deprecatedID")

    return {
        "_id": submission_id,
        "_uuid": uuid,
        "_submission_time": submission_time,
        "end": end_time,
        "submission_data": submission_data,
        "audit_url": audit_url,
        "kobo_validation_status": kobo_validation_status,
        "deprecated_id": deprecated_id,  # Store deprecatedID for edit detection
    }


def _same_time(stored: datetime | None, new: datetime | None) -> bool:
    """
    One instant, whatever the zones. Stored times are UTC; a database that
    keeps no zone (SQLite) gives them back without one, which is no change
    in Kobo.
    """
    if stored is None or new is None:
        return stored is new
    if stored.tzinfo is None:
        stored = stored.replace(tzinfo=UTC)
    if new.tzinfo is None:
        new = new.replace(tzinfo=UTC)
    return stored == new


def merge_submission(
    db: Session,
    parsed_submission: dict[str, Any],
    survey_id: str,
    kobo_asset_id: str | None = None,
    kobo_data: dict[str, Any] | None = None,
    kobo_api_url: str | None = None,
    fetched_at: datetime | None = None,
) -> tuple[SubmissionCurrent, SubmissionHistory | None, bool]:
    """
    Merge a submission into the database (upsert with edit detection).

    Uses improved edit detection based on:
    1. meta/deprecatedID field (primary indicator)
    2. UUID comparison (secondary indicator)
    3. Data change detection (tertiary indicator)

    Args:
        db: Database session
        parsed_submission: Parsed submission data from parse_kobo_submission
        survey_id: UUID of the survey configuration
        kobo_asset_id: Optional Kobo asset ID for constructing edit URL
        kobo_data: Optional raw Kobo data for checking deprecatedID
        kobo_api_url: The survey's Kobo server, for the edit URL
        fetched_at: When the pull started reading Kobo: a validation status
            stored here since then is kept over the copy's

    Returns:
        Tuple of (SubmissionCurrent, SubmissionHistory or None, is_new: bool)
    """
    submission_id = parsed_submission["_id"]
    new_uuid = parsed_submission["_uuid"]
    new_submission_time = parsed_submission["_submission_time"]
    new_end = parsed_submission["end"]
    new_data = parsed_submission["submission_data"]
    kobo_validation_status = parsed_submission.get("kobo_validation_status")
    deprecated_id = parsed_submission.get("deprecated_id")

    # Construct Kobo edit URL
    kobo_edit_url = None
    if kobo_asset_id:
        kobo_edit_url = f"{kobo_web_url(kobo_api_url)}/#/forms/{kobo_asset_id}/data/table"

    # Only this survey's own row: _id is a counter on one Kobo server, so
    # another survey's row with the same _id is a different submission, and a
    # pull must never reach it (whatever server answered the pull).
    existing = (
        db.query(SubmissionCurrent)
        .filter(
            SubmissionCurrent.survey_id == UUID(str(survey_id)),
            SubmissionCurrent._id == submission_id,
        )
        .first()
    )

    history_record = None

    if existing:
        new_data = _keeping_audit_times(existing.submission_data, new_data)
        if _decided_here_since(existing, fetched_at):
            kobo_validation_status = existing.kobo_validation_status

        # Check if this is an edit by looking for deprecatedID
        is_edited, edit_reason = is_edited_submission(kobo_data=kobo_data)

        if is_edited:
            # Calculate diff before updating (always calculate for edited submissions)
            old_data = existing.submission_data
            data_delta = calculate_json_diff(
                _without_supplement(old_data), _without_supplement(new_data)
            )

            # Use deprecated_id from parsed data, or fall back to existing UUID
            deprecated_uuid = existing._uuid
            if deprecated_id:
                # Remove 'uuid:' prefix if present
                deprecated_uuid = deprecated_id.replace("uuid:", "").strip()
                logger.debug(f"Using deprecatedID from Kobo: {deprecated_uuid}")

            # Only create history record and mark as edited if data actually changed
            # deprecatedID persists in Kobo even after edits are processed, so we need
            # to check if there are actual data changes to avoid re-processing
            if len(data_delta) > 0:
                # Create history record
                history_record = SubmissionHistory(
                    survey_id=existing.survey_id,
                    kobo_id=submission_id,
                    timestamp=new_end,
                    deprecated_uuid=deprecated_uuid,
                    data_delta=data_delta,
                )
                db.add(history_record)

                # Update existing submission
                existing._uuid = new_uuid
                existing._submission_time = new_submission_time
                existing.end = new_end
                existing.submission_data = new_data
                existing.is_edited = True  # Temporary flag: needs validation
                existing.has_edit_history = True  # Permanent flag: was edited at least once
                existing.kobo_validation_status = kobo_validation_status
                existing.kobo_edit_url = kobo_edit_url
                existing.updated_at = existing.kobo_changed_at = datetime.utcnow()

                logger.info(
                    f"Updated submission {submission_id} (edited: {edit_reason}, {len(data_delta)} data changes)"
                )
            else:
                # No data changes despite deprecatedID being present
                # This means the edit was already processed in a previous run
                # Just update metadata if needed, and ensure has_edit_history is set

                # Set has_edit_history if not already set (for submissions edited before this flag existed)
                if not existing.has_edit_history:
                    existing.has_edit_history = True
                    logger.debug(
                        f"Set has_edit_history for submission {submission_id} (deprecatedID present)"
                    )

                metadata_changed = False

                if existing._uuid != new_uuid:
                    existing._uuid = new_uuid
                    metadata_changed = True

                if not _same_time(existing._submission_time, new_submission_time):
                    existing._submission_time = new_submission_time
                    metadata_changed = True

                if not _same_time(existing.end, new_end):
                    existing.end = new_end
                    metadata_changed = True

                if existing.kobo_validation_status != kobo_validation_status:
                    existing.kobo_validation_status = kobo_validation_status
                    metadata_changed = True

                if existing.kobo_edit_url != kobo_edit_url:
                    existing.kobo_edit_url = kobo_edit_url
                    metadata_changed = True

                if _refresh_supplement(existing, new_data):
                    metadata_changed = True

                # Don't set is_edited=True since no answer changed. What did
                # (Kobo's validation status, say) is still read by the checks:
                # they run again.
                if metadata_changed:
                    existing.kobo_changed_at = datetime.utcnow()
                    logger.debug(
                        f"Updated metadata for submission {submission_id} (deprecatedID present but no data changes)"
                    )
                else:
                    logger.debug(
                        f"No changes for submission {submission_id} (deprecatedID present but already processed)"
                    )

        else:
            # No edit in Kobo, but the record is still Kobo's: take it whole,
            # answers included, whatever changed in it (validation status,
            # attachments, processing results). The answers stored are always
            # the ones Kobo has now, never what an earlier pull left.

            # CRITICAL FIX: Reset is_edited flag if it was previously True
            # This ensures submissions that were once edited but are now unchanged get reset
            if existing.is_edited:
                existing.is_edited = False
                logger.info(
                    f"Reset is_edited flag for submission {submission_id} (no deprecatedID found in current import)"
                )

            metadata_changed = False

            if existing.submission_data != new_data:
                existing.submission_data = new_data
                metadata_changed = True

            if existing._uuid != new_uuid:
                existing._uuid = new_uuid
                metadata_changed = True
                logger.debug(f"UUID updated for submission {submission_id} (no edit detected)")

            if not _same_time(existing._submission_time, new_submission_time):
                existing._submission_time = new_submission_time
                metadata_changed = True

            if not _same_time(existing.end, new_end):
                existing.end = new_end
                metadata_changed = True

            if existing.kobo_validation_status != kobo_validation_status:
                existing.kobo_validation_status = kobo_validation_status
                metadata_changed = True

            if existing.kobo_edit_url != kobo_edit_url:
                existing.kobo_edit_url = kobo_edit_url
                metadata_changed = True

            # Only if something actually changed: the checks run again then
            if metadata_changed:
                existing.updated_at = existing.kobo_changed_at = datetime.utcnow()
                logger.debug(f"Updated submission {submission_id} metadata (no edit detected)")

        db.commit()
        db.refresh(existing)
        return existing, history_record, False  # False = not newly created
    # New submission - check if it has deprecatedID (unlikely but possible)
    # If it has deprecatedID, it means it was edited before first import
    is_edited_on_import = deprecated_id is not None

    new_submission = SubmissionCurrent(
        _id=submission_id,
        survey_id=survey_id,
        _uuid=new_uuid,
        _submission_time=parsed_submission["_submission_time"],
        end=new_end,
        submission_data=new_data,
        is_edited=is_edited_on_import,  # Mark as edited if it has deprecatedID
        data_quality_issues=[],
        qa_status="PENDING_APPROVAL",  # Will be updated by HFC engine
        kobo_validation_status=kobo_validation_status,
        kobo_edit_url=kobo_edit_url,
    )

    db.add(new_submission)
    db.commit()
    db.refresh(new_submission)

    if is_edited_on_import:
        logger.info(
            f"Created new submission {submission_id} (was edited before import, deprecatedID: {deprecated_id})"
        )
    else:
        logger.info(f"Created new submission {submission_id}")

    return new_submission, None, True  # True = newly created
