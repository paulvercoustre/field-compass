# Field Compass

Data quality checks for KoboToolbox surveys, run while data collection is still under way.

Field Compass pulls submissions from a Kobo project, checks each one against the rules you set, and gives supervisors a review queue. Problems surface while the field team can still go back to the household, not after fieldwork ends.

- **Quality checks:** collection period, weekends, office hours, interview duration, outliers, "Don't know" and empty-answer rates, and collection targets. Custom checks can be written by hand or drafted by AI from the form.
- **AI review of open-text answers:** flags answers that are unreadable, off-topic or too vague.
- **Audio transcription and translation:** recordings are transcribed (ElevenLabs) and answers translated. Both can be sent back to Kobo.
- **Form check:** before fieldwork, one list of what to fix in the form and its quality checks: questions no one reaches, good answers the form refuses, missing limits and translations, checks that never fire. It knows the Food Consumption Score, the reduced Coping Strategies Index and P-codes, and says where a form departs from them. P-codes are compared with OCHA's [Global P-code List](https://data.humdata.org/dataset/global-pcodes) (CC BY-IGO), kept in `backend/linter/data`. It reads the form, then runs simulated interviews through it.
- **Test copy:** the survey filled with about 100 simulated interviews, to see every page with data in it. AI can write the simulated respondents, open answers included. The survey itself and Kobo are not touched.
- **Test your form:** at `/test-form`, anyone can upload an XLSForm for the same form check, without an account. With one, "Generate simulated responses" makes a survey from the form and opens it in the app, filled with data.
- **Review and follow-up:** approve or flag submissions (synced to Kobo's validation status), see progress against targets, and follow each enumerator's results.
- **Teams:** surveys are shared with editors and viewers by email; someone without an account is sent an invitation. AI features run on each owner's own API key, or on a monthly allowance included per user.

## Architecture

| Part | Stack | Where |
|---|---|---|
| Web app | React 19, TypeScript, Vite, Tailwind | `frontend/` |
| API | FastAPI, SQLAlchemy 2, Pydantic 2 | `backend/` |
| Background jobs | Celery workers on Redis: pulls, AI review, transcription, translation, Kobo sync | `backend/services/` |
| Database | PostgreSQL, migrated with Alembic | `backend/alembic/` |
| Production | Docker Compose on one VM behind Caddy, deployed from CI | `docker-compose.prod.yml`, `deploy/` |

## Quick start

You need Docker and Node.js 22.

```bash
cp .env.example .env
```

Then, in `.env`, replace the two placeholder secrets. The API won't start with them. Generate the values with:

```bash
openssl rand -hex 32                     # JWT_SECRET_KEY
openssl rand -base64 32 | tr '+/' '-_'   # ENCRYPTION_KEY (a Fernet key)
```

Start the API, worker, database and Redis, then the web app:

```bash
docker compose up -d          # or: make up
npm install
npm run dev
```

Open http://localhost:3000 and register. Then, under **Account settings → Kobo connection**, connect your Kobo account, and create a survey from a Kobo project link: its submissions come in by themselves. The API docs are at http://localhost:8000/docs.

Migrations run on their own: the `migrate` service runs `alembic upgrade head` before the API and worker start.

## Configuration

Every setting is an environment variable, read in one place: [`backend/settings.py`](backend/settings.py), with defaults and validation. [`.env.example`](.env.example) lists them all with notes. A malformed value stops the API and worker on startup, with a message that names the variable.

The ones you're most likely to set:

| Variable | What it does |
|---|---|
| `JWT_SECRET_KEY`, `ENCRYPTION_KEY` | Sign logins and encrypt stored API keys. Required: outside development, the API won't start with the default or example JWT secret. |
| `KOBO_ALLOW_PRIVATE_SERVERS` | Lets users connect a Kobo server on a private network or plain http, for a deployment next to its own Kobo or a local one in development. Off by default: Kobo servers must be public HTTPS addresses, as AI endpoints must (`AI_ALLOW_PRIVATE_ENDPOINTS`). |
| `OPENAI_API_KEY` | Your own key for the included AI usage. Without it, each survey owner adds their own key. |
| `ELEVENLABS_API_KEY` | The same, for transcription. |
| `AI_ALLOWANCE_*`, `TRANSCRIPTION_ALLOWANCE_*` | Included usage per user per month. |
| `AI_MONTHLY_BUDGET_USD` | What the whole service may spend on its AI keys each month; the included AI pauses for everyone once it's reached ([docs/ai-budget.md](docs/ai-budget.md)). |
| `CORS_ORIGINS`, `SITE_ADDRESS` | Production origin and domain. |
| `SMTP_HOST`, `SMTP_*`, `EMAIL_FROM` | Email for password resets, address confirmation and invitations, through Brevo in production ([docs/email.md](docs/email.md)). Without `SMTP_HOST`, development prints each email to the API log and production sends none. |
| `GOOGLE_CLIENT_*`, `MICROSOFT_CLIENT_*` | "Continue with Google / Microsoft" on the sign-in page ([docs/sign-in.md](docs/sign-in.md)). Without them, email and password only. |
| `SENTRY_DSN`, `BACKUP_HEARTBEAT_URL` | Error tracking in Sentry, and a heartbeat for the nightly backup; `/api/health` is for an uptime monitor ([docs/monitoring.md](docs/monitoring.md)). |

## Development

```bash
# Backend (from backend/)
pip install -r requirements.txt
ruff check . && ruff format --check .
pyright
DATABASE_URL=sqlite:///:memory: pytest -n auto

# Frontend (from the repository root)
npx tsc --noEmit
npx knip               # unused files, exports and dependencies
npm test
npm run format         # Prettier; CI runs format:check
```

CI runs all of these on every push. To change the schema, edit the models in `backend/database/models.py` and add a revision with `alembic revision -m "..."` in `backend/alembic/versions/`.

To use the whole app without Docker, Kobo or an AI key, on made-up surveys, run [`.claude/skills/verify/scripts/stack.sh up`](.claude/skills/verify/SKILL.md): it is what Claude checks its changes in, before a pull request.

[DEVELOPMENT.md](DEVELOPMENT.md) covers running the backend outside Docker, and Docker troubleshooting.

## Deployment

Pushes to `main` are tested and the backend image is published to GHCR. Then CI deploys that exact commit to the VM over SSH, using [`deploy/vm/deploy.sh`](deploy/vm/deploy.sh). If the health check fails afterwards, the script rolls back, schema included. The database is backed up every night, off the VM: see [docs/backups.md](docs/backups.md).

To set up the VM, follow [VM_DEPLOYMENT_AZURE.md](VM_DEPLOYMENT_AZURE.md). [DEPLOYMENT_CHECKLIST.md](DEPLOYMENT_CHECKLIST.md) lists what to check before a release.

## Further reading

- [`docs/PRODUCT.md`](docs/PRODUCT.md): what Field Compass is for, and how product choices are made
- [`docs/DESIGN.md`](docs/DESIGN.md): how it looks, reads and behaves
- [`docs/SECURITY.md`](docs/SECURITY.md): what is protected, the rules that keep it so, and how to report a weakness
- [`docs/email.md`](docs/email.md): setting up Brevo for the app's emails
- [`docs/sign-in.md`](docs/sign-in.md): setting up sign-in with Google and Microsoft
- [`docs/ai-budget.md`](docs/ai-budget.md): the monthly AI budget, its alerts, and the providers' own limits
- [`docs/monitoring.md`](docs/monitoring.md): uptime monitoring, error tracking with Sentry, and the backup's heartbeat
- [`docs/load-test.md`](docs/load-test.md): how the app holds up under load, and running the load test on the VM
- [`docs/specs/`](docs/specs): design notes for the AI providers and allowances, transcription, translation and the quality dashboard
- [`docs/code-quality-review.md`](docs/code-quality-review.md): the codebase review and what came of it

## License

[MIT](LICENSE)
