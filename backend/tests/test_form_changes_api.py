"""The Form page's refresh and change list through the API."""

from sqlalchemy import event

import routers.form_changes as form_changes_router
import tests.test_runs_api as runs_api
from database.models import FormChange, SurveyConfig
from services import kobo_updates
from tests.test_form_changes import CROP, INCOME, SIZE, V1, _asset, _collected, _Kobo, _stored

# The runs API tests' fixtures: a client signed in as the survey's owner.
client = runs_api.client
db = runs_api.db
survey = runs_api.survey

URL = "/api/surveys/{}/form-changes"


def _ready(db, survey):
    row = db.get(SurveyConfig, survey.survey_id)
    _stored(row, "v1", [INCOME])
    _collected(db, row, (1, 2), "v1")
    db.commit()
    return row


def test_refreshing_the_form_checks_the_submissions_again(client, db, survey, monkeypatch):
    _ready(db, survey)
    kobo = _Kobo(V1, ("v2", "2026-10-15T08:00:00Z", [SIZE], "h2"))
    monkeypatch.setattr(form_changes_router, "_kobo_fetcher_for_survey", lambda *_: kobo)
    asked = []
    monkeypatch.setattr(kobo_updates, "update_soon", lambda _db, s: asked.append(s.survey_id))

    body = client.post(URL.format(survey.survey_id) + "/sync").json()

    assert (body["form_updated"], body["synced_count"]) == (True, 1)
    assert [(c["kobo_version_id"], c["submissions_before"]) for c in body["changes"]] == [("v2", 2)]
    assert asked == [survey.survey_id]

    # Nothing new: nothing to check again.
    body = client.post(URL.format(survey.survey_id) + "/sync").json()
    assert (body["form_updated"], body["synced_count"]) == (False, 0)
    assert len(asked) == 1


def test_the_list_counts_versions_without_reading_the_answers(client, db, survey):
    _ready(db, survey)
    queries = []

    def note(_conn, _cursor, statement, *_):
        queries.append(statement)

    event.listen(runs_api.engine, "before_cursor_execute", note)
    try:
        body = client.get(URL.format(survey.survey_id)).json()
    finally:
        event.remove(runs_api.engine, "before_cursor_execute", note)

    assert body["submission_counts_by_version"] == {"v1": 2}
    # Asked for each time a survey is opened: never every answer of every submission.
    assert not any("submissions_current.submission_data AS" in query for query in queries)


def test_linking_another_project_logs_no_change(client, db, survey):
    row = _ready(db, survey)
    response = client.put(
        f"/api/surveys/{survey.survey_id}",
        json={"kobo_asset_id": "aOther999", "config_data": row.config_data},
    )
    assert response.status_code == 200
    db.refresh(row)

    from services.kobo_form import refresh_stored_form

    assert refresh_stored_form(row, lambda _: _asset("w1", [CROP]), db=db)
    db.commit()
    assert db.query(FormChange).count() == 0
