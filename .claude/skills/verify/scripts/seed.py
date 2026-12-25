"""
The accounts and surveys a verification starts from, made through the API as
people make them. Run by `stack.sh up`; what is already there is left alone.

    seed.py API_URL APP_URL MOCK_URL SITE_URL SEED_FILE

Writes SEED_FILE, which browser.cjs reads: the addresses, the accounts with a
session each, and the surveys.
"""

import json
import sys
import time

import requests
from sqlalchemy import text

from schemas import SurveyFormResponse
from services import new_surveys
from services.database import engine

API, APP, MOCK, SITE, SEED_FILE = sys.argv[1:]
PASSWORD = "verify-pass-123"
KOBO_PROJECT = "aSynthHH2026Demo0000001"  # docs/ui-ux-review/fixtures/mock_services.py
KOBO_SURVEY = "Kobo: household resilience"
ACCOUNTS = {
    "owner": "Olive Owner",
    "editor": "Eddie Editor",
    "viewer": "Vera Viewer",
    "newcomer": "Nico Newcomer",
    "admin": "Ada Admin",
}
# AI and sharing wait for a confirmed address. Everyone's is but the
# newcomer's, who has just signed up.
UNCONFIRMED = "newcomer"

http = requests.Session()
http.trust_env = False  # never through a proxy
# Its own address, so the API's hourly limits stay free for the check itself.
http.headers["X-Forwarded-For"] = "198.18.0.1"


def call(method, path, token=None, **kwargs):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = http.request(method, f"{API}/api{path}", headers=headers, timeout=60, **kwargs)
    if not response.ok:
        sys.exit(f"seed: {method} {path} answered {response.status_code}: {response.text[:500]}")
    return response.json()


def session(name, previous):
    """A session for the account, which is made now if it doesn't exist."""
    email = f"{name}@example.org"
    token = previous.get("accounts", {}).get(name, {}).get("token")
    if token:
        headers = {"Authorization": f"Bearer {token}"}
        if http.get(f"{API}/api/users/me", headers=headers, timeout=60).ok:
            return token
    address = {"email": email}
    with engine.begin() as db:
        known = db.execute(text("select 1 from users where email = :email"), address).first()
    if not known:
        account = {"email": email, "username": name, "full_name": ACCOUNTS[name]}
        account |= {"password": PASSWORD, "accept_terms": True}
        call("POST", "/auth/register", json=account)
        if name != UNCONFIRMED:
            confirm = text("update users set email_verified_at = now() where email = :email")
            with engine.begin() as db:
                db.execute(confirm, address)
    credentials = {"username": email, "password": PASSWORD}
    return call("POST", "/auth/login", data=credentials)["access_token"]


def connect_kobo(token):
    if not call("GET", "/users/me", token)["has_kobo_api_key"]:
        connection = {"kobo_api_url": f"{MOCK}/api/v2", "kobo_api_token": "synthetic-token"}
        call("PUT", "/users/me/kobo-connection", token, json=connection)


def add_kobo_survey(token):
    """A survey of the stand-in Kobo, set up as the New survey page sets one up."""
    form = SurveyFormResponse(**call("GET", f"/kobo/assets/{KOBO_PROJECT}/form", token))
    survey = {
        "survey_name": KOBO_SURVEY,
        "kobo_asset_id": KOBO_PROJECT,
        "config_data": new_surveys.default_config(form),
    }
    return call("POST", "/surveys", token, json=survey)


def share(survey_id, token):
    for name in ("editor", "viewer"):
        person = {"email": f"{name}@example.org", "permission_level": name}
        call("POST", f"/surveys/{survey_id}/access", token, json=person)


def wait_until_checked(survey_ids):
    """Until no pull or check is under way or due: before that, counts still change."""
    busy = text(
        "select (select count(*) from runs"
        " where survey_id::text = any(:ids) and status in ('queued', 'running'))"
        " + (select count(*) from update_schedules"
        " where survey_id::text = any(:ids) and recheck_at is not null)"
    )
    deadline = time.time() + 180
    quiet = 0
    while quiet < 3:
        if time.time() > deadline:
            sys.exit(
                "seed: the surveys are still being checked after 3 minutes: stack.sh logs worker"
            )
        with engine.connect() as db:
            quiet = 0 if db.execute(busy, {"ids": survey_ids}).scalar() else quiet + 1
        time.sleep(0.5)
    with engine.connect() as db:
        for survey_id in survey_ids:
            stored = text("select count(*) from submissions_current where survey_id::text = :id")
            if not db.execute(stored, {"id": survey_id}).scalar():
                sys.exit(f"seed: survey {survey_id} has no submissions: stack.sh logs worker")


def main():
    try:
        with open(SEED_FILE) as file:
            previous = json.load(file)
    except (OSError, ValueError):
        previous = {}

    tokens = {name: session(name, previous) for name in ACCOUNTS}
    owner = tokens["owner"]
    # An editor's decisions go to Kobo with the editor's own key.
    for name in ("owner", "editor"):
        connect_kobo(tokens[name])
    surveys = call("GET", "/surveys", owner)
    ids = {}
    for key, found, add in (
        ("sample", lambda s: s["is_sample"], lambda: call("POST", "/surveys/sample", owner)),
        ("kobo", lambda s: s["survey_name"] == KOBO_SURVEY, lambda: add_kobo_survey(owner)),
    ):
        survey = next(filter(found, surveys), None)
        if survey is None:
            survey = add()
            share(survey["survey_id"], owner)
        ids[key] = survey["survey_id"]
    wait_until_checked(list(ids.values()))

    accounts = {n: {"email": f"{n}@example.org", "token": t} for n, t in tokens.items()}
    seed = {
        "app": APP,
        "api": API,
        "mock": MOCK,
        "site": SITE,
        "password": PASSWORD,
        "accounts": accounts,
        "surveys": ids,
    }
    with open(SEED_FILE, "w") as file:
        json.dump(seed, file, indent=2)

    print(f"Field Compass is running at {APP} (API {API}, website {SITE})")
    print(f"Accounts: {', '.join(ACCOUNTS)} (@example.org), password {PASSWORD}")
    for key, survey_id in ids.items():
        print(f"{key} survey: {APP}/surveys/{survey_id}/submissions")


main()
