"""
Setting Field Compass up from an assistant: what is still to do, the user's
Kobo projects, adding one as a survey, and turning its suggested checks on.

The Kobo API key is never asked for here. What an assistant reads and sends
goes to its AI provider, so the key is entered in the app, on the page
``get_setup`` links to, as the app's own first-run steps have it
(frontend/components/notices/useSetupNotice.ts).
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Any
from urllib.parse import urlparse
from uuid import UUID

from limits import parse
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations
from pydantic import Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from database.models import SubmissionCurrent, SurveyConfig
from mcp_server.tools import (
    _TESTS,
    SurveyId,
    _caller,
    _session,
    _submission_counts,
    _survey,
    _visible_surveys,
)
from services import (
    kobo_projects,
    kobo_updates,
    new_surveys,
    sample_survey,
    suggested_checks,
    survey_settings,
)
from services.kobo_servers import user_server
from services.permissions import get_accessible_surveys
from services.survey_config import has_checks_on
from settings import get_settings

# Reading Kobo: the user's own account, outside Field Compass.
KOBO_READ = ToolAnnotations(read_only_hint=True, open_world_hint=True)
KOBO_WRITES = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)

_KOBO_CALLS = parse("20/minute")
_MAX_SURVEYS = 50
_MAX_PROJECTS = 100

# What each identifier is, for saying which a new survey's form didn't name.
_IDENTIFIER_NAMES = {
    "enumerator": "the enumerator question",
    "date_interview": "the interview date",
    "start_time": "the start time",
    "end_time": "the end time",
    "consent": "the consent question",
}


def _app(path: str) -> str:
    return f"{get_settings().public_app_url}{path}"


def _survey_page(survey_id: UUID | str, page: str = "submissions") -> str:
    return _app(f"/surveys/{survey_id}/{page}")


def _connect_kobo() -> dict[str, str]:
    return {
        "step": "Connect Kobo",
        "how": (
            "On this page in Field Compass, choose the Kobo server and paste the API key "
            "from Kobo (Account settings › Security there). The key goes there, not in this chat."
        ),
        "link": _app("/account/kobo"),
    }


def _to_do(
    survey: SurveyConfig, level: str, submissions: int, reviewed: bool, connected: bool
) -> dict[str, str] | None:
    """The survey's next setup step, as the app's steps along the top of a survey say it."""
    if level == "viewer":
        return None
    if not submissions:
        if level == "owner" and not connected:
            return _connect_kobo()
        return {
            "step": "Wait for submissions",
            "how": "They come in from Kobo by themselves, a few minutes after each is sent. None has come in yet.",
            "link": _survey_page(survey.survey_id),
        }
    if not has_checks_on(survey):
        later = (
            f"They turn on by themselves once {suggested_checks.AUTO_MIN_SUBMISSIONS} "
            "submissions are in. "
            if suggested_checks.turns_on_by_itself(survey)
            else ""
        )
        return {
            "step": "Turn checks on",
            "how": f"{later}turn_on_suggested_checks turns on those its data supports now, "
            "and checks can also be written for the survey.",
            "link": _survey_page(survey.survey_id, "settings/quality"),
        }
    if not reviewed:
        return {
            "step": "Review a submission",
            "how": "Approve or flag one in the review queue, or here with list_flagged_submissions "
            "and review_submission: the decision goes back to Kobo.",
            "link": _survey_page(survey.survey_id) + "?review=needs_review",
        }
    return None


def _reviewed(db: Session, ids: list[UUID]) -> set[UUID]:
    if not ids:
        return set()
    return {
        survey_id
        for (survey_id,) in db.query(SubmissionCurrent.survey_id)
        .filter(
            SubmissionCurrent.survey_id.in_(ids),
            SubmissionCurrent.kobo_validation_status.is_not(None),
        )
        .distinct()
    }


def get_setup() -> dict[str, Any]:
    """What is set up in Field Compass and what is still to do: whether your Kobo account is connected and, for each survey, whether its submissions are in, its checks are on and a first submission has been reviewed. Each step still to do comes with the page to do it on."""
    with _session() as db:
        user = _caller(db)
        connected = bool(user.kobo_api_token_encrypted)
        visible = _visible_surveys(db, user)
        shown = visible[:_MAX_SURVEYS]
        ids = [s.survey_id for s, _ in shown]
        counts, _ = _submission_counts(db, ids)
        reviewed = _reviewed(db, ids)
        surveys = []
        for survey, level in shown:
            submissions = counts.get(survey.survey_id, 0)
            surveys.append(
                {
                    "survey_id": str(survey.survey_id),
                    "name": survey.survey_name,
                    "your_access": level,
                    "submissions": submissions,
                    "checks_on": has_checks_on(survey),
                    "first_review_done": survey.survey_id in reviewed,
                    # Made-up submissions, to try the app (add_sample_survey).
                    "sample": sample_survey.is_sample(survey),
                    "to_do": _to_do(
                        survey, level, submissions, survey.survey_id in reviewed, connected
                    ),
                }
            )

        if not connected:
            next_step: dict[str, str] | None = _connect_kobo()
        elif not visible:
            next_step = {
                "step": "Add a survey",
                "how": "Pick one of your Kobo projects (list_kobo_projects), then add it (add_survey).",
                "link": _app("/new"),
            }
        else:
            next_step = next((s["to_do"] for s in surveys if s["to_do"]), None)
        return {
            "kobo": {
                "connected": connected,
                "server": urlparse(user_server(user)).hostname if connected else None,
            },
            "surveys": surveys,
            "more_surveys": len(visible) - len(shown),
            "next_step": next_step,
            # Before any survey: everything can be tried on made-up data first.
            "try_without_kobo": None
            if visible
            else "add_sample_survey adds a household survey with sample submissions, not real answers, "
            "to try the checks and the review queue without a Kobo project.",
        }


def list_kobo_projects() -> dict[str, Any]:
    """The survey projects in your Kobo account: deployed first, then drafts, then archived, newest first in each, with how many submissions each has and which survey of yours already reads it."""
    with _session() as db:
        user = _caller(db, _KOBO_CALLS)
        if not user.kobo_api_token_encrypted:
            raise ToolError(
                f"Kobo isn't connected yet: connect it in Field Compass, at {_app('/account/kobo')}."
            )
        try:
            projects = kobo_projects.list_projects(db, user)
        except kobo_projects.KoboProjectError as exc:
            raise ToolError(exc.message) from exc
        shown = projects[:_MAX_PROJECTS]
        # Exactly what the privacy notice says an assistant receives (site/privacy/):
        # a field added here is one to add there.
        return {
            "projects": [
                {
                    "project_id": project.uid,
                    "name": project.name,
                    "status": project.status,
                    "submissions": project.submission_count,
                    "last_changed": project.date_modified,
                    "already_a_survey": project.existing_survey_name,
                }
                for project in shown
            ],
            "more_projects": len(projects) - len(shown),
        }


def add_survey(
    kobo_project: Annotated[
        str,
        Field(
            min_length=1,
            max_length=500,
            description="The project's id, from list_kobo_projects, or its link in Kobo",
        ),
    ],
    name: Annotated[
        str | None,
        Field(
            max_length=255,
            description="The survey's name in Field Compass; the project's name in Kobo if left out",
        ),
    ] = None,
) -> dict[str, Any]:
    """Add one of your Kobo projects to Field Compass as a survey, with the settings the New survey page fills in by itself: the identifiers and "don't know" options it recognises in the form. Its submissions start coming in from Kobo, and its suggested checks turn on by themselves once enough are in."""
    with _session() as db:
        user = _caller(db, _KOBO_CALLS)
        if not user.kobo_api_token_encrypted:
            raise ToolError(
                f"Kobo isn't connected yet: connect it in Field Compass, at {_app('/account/kobo')}."
            )
        asset_uid = kobo_projects.asset_uid_from(kobo_project)
        if asset_uid is None:
            raise ToolError(
                "That isn't a Kobo project id or link: use a project_id from list_kobo_projects."
            )
        reading = [s for s in get_accessible_surveys(db, user) if s.kobo_asset_id == asset_uid]
        own = next((s for s in reading if s.user_id == user.user_id), None)
        if own is not None:
            # Most likely the same request again: one survey per project is enough.
            raise ToolError(
                f"Your survey '{own.survey_name}' (survey_id {own.survey_id}) already reads this project."
            )
        try:
            form = kobo_projects.read_form(user, asset_uid)
        except kobo_projects.KoboProjectError as exc:
            raise ToolError(exc.message) from exc

        survey_name = ((name or "").strip() or (form.asset_name or "").strip() or asset_uid)[:255]
        config = new_surveys.default_config(form)
        try:
            survey, first_pull = new_surveys.create_survey(db, user, survey_name, asset_uid, config)
        except new_surveys.SurveyNameTaken as exc:
            raise ToolError(f"{exc.message}: give this one another name.") from exc

        identifiers = config["core_identifiers"]
        missing = [label for key, label in _IDENTIFIER_NAMES.items() if not identifiers.get(key)]
        if first_pull is not None:
            submissions = "Its submissions are coming in from Kobo now."
        elif kobo_updates.enabled_on_server():
            submissions = "Its submissions come in from Kobo within a few minutes."
        else:
            submissions = "This server doesn't pull by itself: open the survey and refresh it to bring its submissions in."
        return {
            "survey_id": str(survey.survey_id),
            "name": survey.survey_name,
            "questions": len(form.survey),
            "language": form.languages[0] if form.languages else None,
            "recognised": {key: identifiers.get(key) or None for key in _IDENTIFIER_NAMES},
            "dont_know_options": config["special_values"]["dk_string_value"],
            "not_recognised": (
                f"Not found in the form under a usual name: {', '.join(missing)}. "
                "They can be chosen in the survey's settings; the checks that need them stay off until then."
                if missing
                else None
            ),
            "submissions": submissions,
            "also_read_by": [s.survey_name for s in reading] or None,
            "checks": (
                "Suggested checks turn on by themselves once "
                f"{suggested_checks.AUTO_MIN_SUBMISSIONS} submissions are in."
            ),
            "targets": "None yet. Ask the user how many interviews they plan, in all or per group "
            "such as each region, and set that with update_survey_settings: progress is measured against it.",
            "links": {
                "submissions": _survey_page(survey.survey_id),
                "settings": _survey_page(survey.survey_id, "settings"),
            },
        }


def turn_on_suggested_checks(survey_id: SurveyId) -> dict[str, Any]:
    """Turn on the built-in checks this survey's data supports, with limits read from its submissions: the ones Settings › Quality checks ticks, each flagging a tenth of the submissions or fewer. Says what each turned on flags, and which were left off and why."""
    with _session() as db:
        user = _caller(db, _TESTS)
        survey = _survey(db, user, survey_id, "editor")
        found = suggested_checks.suggest(db, survey, suggested_checks.live_form(survey, user))
        ticked = [item for item in found.items if item.ticked]
        left_off = [
            {
                "check": item.title,
                "setting": item.setting,
                "why": f"It would flag {item.flagged} of {found.submissions} submissions: more than a tenth.",
            }
            for item in found.items
            if not item.ticked
        ]
        settings_page = _survey_page(survey.survey_id, "settings/quality")
        if not ticked:
            return {
                "turned_on": [],
                "left_off": left_off,
                "note": (
                    "Nothing turned on: each would flag too many submissions, so turning one "
                    "on is the user's call, in the survey's settings."
                    if left_off
                    else "Nothing to turn on: the checks its data supports are on already."
                ),
                "settings": settings_page,
            }
        suggested_checks.turn_on(db, survey, found, [item.key for item in ticked], user=user)
        db.commit()
        return {
            "turned_on": [
                {
                    "check": item.title,
                    "setting": item.setting,
                    "flags": f"{item.flagged} of {found.submissions} submissions",
                }
                for item in ticked
            ],
            "left_off": left_off,
            "note": "The submissions already in are checked again in a few seconds. "
            "Undo is in the survey's settings.",
            "settings": settings_page,
        }


def get_survey_settings(survey_id: SurveyId) -> dict[str, Any]:
    """A survey's settings, as its checks read them: which questions are the enumerator ID, consent, interview date and start and end times; the numbers, answer options and typed answers that mean "don't know"; the collection period; the targets, how many interviews are planned in all or per group; the interview length that is flagged; and which built-in checks are on, with their limits."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id)
        return {
            "survey_id": str(survey.survey_id),
            "name": survey.survey_name,
            # As on the settings page: its owner.
            "you_can_change_them": survey.user_id == user.user_id,
            **survey_settings.read(survey.config_data),
            "settings_page": _survey_page(survey.survey_id, "settings"),
        }


def update_survey_settings(
    survey_id: SurveyId,
    changes: Annotated[
        survey_settings.SettingsChange,
        Field(description="Only what to change: anything left out stays as it is"),
    ],
) -> dict[str, Any]:
    """Change a survey's settings: its identifiers, the numbers, answer options and typed answers that mean "don't know", the collection period, the targets, the interview length that is flagged, and its built-in checks with their limits. Only the survey's owner can. Everything is checked against the form first; if anything is wrong, nothing is saved. New targets replace all the ones there were: when get_survey_settings shows some, tell the user what they replace first. The submissions already in are checked again with the new settings."""
    with _session() as db:
        user = _caller(db)
        survey = _survey(db, user, survey_id, "owner")
        try:
            config = survey_settings.changed(survey.config_data, changes)
        except survey_settings.SettingsInvalid as exc:
            raise ToolError("Nothing was saved: " + " ".join(exc.problems)) from exc
        saved = survey_settings.save(db, survey, user, config)
        if saved:
            survey.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(survey)
        return {
            "saved": saved,
            "note": "The submissions already in are checked again in a few seconds."
            if saved
            else "Nothing changed: the settings were already these.",
            **survey_settings.read(survey.config_data),
        }


def add_sample_survey() -> dict[str, Any]:
    """Add a sample survey: a household survey with sample submissions (not real answers), problems planted in them and its checks on, to try Field Compass without a Kobo project. Each account has one; asking again gives the same survey."""
    with _session() as db:
        user = _caller(db)
        survey, created = sample_survey.add(db, user)
        count = (
            db.query(func.count(SubmissionCurrent._id))
            .filter(SubmissionCurrent.survey_id == survey.survey_id)
            .scalar()
        )
        return {
            "survey_id": str(survey.survey_id),
            "name": survey.survey_name,
            "added_now": created,
            "submissions": count,
            "about": "Its submissions are samples, not real answers, with problems planted in them: rushed interviews, "
            "a Saturday, incomes typed with extra zeros, impossible household answers. Its checks "
            "run on them within seconds. It has no Kobo project: nothing is pulled from Kobo or sent there.",
            "links": {
                "submissions": _survey_page(survey.survey_id),
                "data_quality": _survey_page(survey.survey_id, "quality"),
            },
        }
