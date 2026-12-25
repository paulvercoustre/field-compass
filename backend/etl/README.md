# ETL Package

Brings submissions in from KoboToolbox, keeps their history and runs the quality checks.

## A pull, step by step

`pipeline.py` (`ETLPipeline.run_pipeline`) does this for one survey:

1. **Fetch** the submissions from Kobo, and the form if it changed there.
2. For each submission:
   1. **Read its audit log**, if the form records one, for the interview times.
   2. **Merge** it into `submissions_current`. For an edited one, what changed goes in `submissions_history`.
   3. **Check** it, if it is new, changed, or was checked under other settings.
   4. **Queue** its transcriptions, translations and AI review for the background workers.
   5. **Commit**. An error in one submission is logged and counted, and the pull goes on.

## Modules

| Module | What it does |
|---|---|
| `pipeline.py` | The pull, start to finish |
| `kobo_fetcher.py` | Kobo API client: submissions, forms, audit logs, attachments, validation statuses; retries failed requests |
| `data_merger.py` | Parses Kobo's format, inserts or updates, detects edits |
| `checking.py` | Decides which submissions to check and stores the result, for a pull and for a re-check without Kobo |
| `hfc_engine.py` | The checks themselves, built-in and custom |
| `audit_processor.py`, `duration.py` | Interview times from the audit log, and how long an interview took |
| `relevance.py` | Whether a question was shown to the respondent |
| `dk_utils.py` | "Don't know" codes and answers |
| `audio.py`, `translation.py` | Which recordings and answers to transcribe or translate |

A submission counts as edited when Kobo gives it a `meta/deprecatedID` and its answers differ from the stored ones.

## Running a pull

Surveys update from Kobo on their own (`services/kobo_updates.py`). To start one yourself:

```
POST /api/etl/run/{survey_id}
```

It answers `202` with a run, and `GET /api/runs/{run_id}` reports its progress. It uses the Kobo API key saved in the caller's account.

`create_fetcher_from_env()` is for the scripts in `backend/scripts/` only. It reads `KOBO_API_TOKEN` and `KOBO_API_URL`.

## Settings and custom checks

- A survey's settings are in `survey_configs.config_data`, in sections such as `core_identifiers`, `special_values`, `global_parameters` and `quality_checks`. Defaults are in `services/survey_config.py`.
- Custom checks are in `validation_rules.rule_data`. The formula language is described in [`rules/syntax_guide.md`](../rules/syntax_guide.md).
