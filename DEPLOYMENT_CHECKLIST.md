# Deployment Checklist

Use this checklist to ensure all deployment steps are completed.

## Pre-Deployment

### Code Readiness
- [x] Security vulnerability fixed (eval() → simpleeval)
- [x] User authentication system implemented
- [x] Per-user Kobo API key management (encrypted)
- [x] CI/CD pipeline with automated tests
- [ ] Code reviewed and tested locally
- [ ] All environment variables documented
- [ ] Database migrations tested (`alembic upgrade head`, then again to
      confirm the second run is a no-op)

### Azure Setup (VM Demo Deployment)
- [ ] Azure account and subscription ready
- [ ] Resource group created
- [ ] Ubuntu VM created (ports 22/80/443 -- port 80 is required for
      Let's Encrypt certificate challenges, not just redirects)
- [ ] Docker + docker compose installed on VM
- [ ] Repo deployed to VM
- [ ] `docker-compose.prod.yml` running (caddy + backend + postgres + redis + worker + backup + frontend build)
- [ ] Backups going off the VM: `BACKUP_UPLOAD_URL` set, see [docs/backups.md](docs/backups.md)

### Configuration
- [ ] VM `.env` configured:
  - [ ] `POSTGRES_PASSWORD` (strong password)
  - [ ] `DATABASE_URL` (points to `postgres` service in compose)
  - [ ] `ENVIRONMENT` (`production`)
  - [ ] `LOG_LEVEL`
  - [ ] `CORS_ORIGINS` (your domain/IP)
  - [ ] `VITE_API_URL` (leave EMPTY when served through the bundled Caddy proxy)
  - [ ] `BACKEND_IMAGE` (the published image for the deployed commit --
        `deploy/vm/deploy.sh` maintains it after the first manual start)
  - [ ] `SMTP_*`, `EMAIL_FROM`, `EMAIL_REPLY_TO`, `APP_URL` for Brevo, and
        `scripts/send_test_email.py` delivers: see [docs/email.md](docs/email.md).
        Without them there are no password resets or invitations, and
        sharing reaches existing accounts only
  - [ ] `API_WORKERS`: the VM's number of CPUs (2 by default); see
        [docs/load-test.md](docs/load-test.md)
  - [ ] `SENTRY_DSN` (EU region) and `BACKUP_HEARTBEAT_URL`, and an uptime
        monitor on `/api/health`: see [docs/monitoring.md](docs/monitoring.md)
  - [ ] `AI_MONTHLY_BUDGET_USD`, `USAGE_ADMIN_EMAILS` for its alerts, and the
        OpenAI and ElevenLabs accounts' own limits: see [docs/ai-budget.md](docs/ai-budget.md).
        Surveys update from Kobo by themselves, AI reviews of new answers
        included, so the budget is the ceiling on what that spends
  - [ ] `AUTO_UPDATES_ENABLED`: empty keeps automatic updates from Kobo on
        (`false` turns them off for every survey); see `backend/services/kobo_updates.py`
  - [ ] `GOOGLE_CLIENT_ID`/`_SECRET` and `MICROSOFT_CLIENT_ID`/`_SECRET` if
        people may sign in with them: see [docs/sign-in.md](docs/sign-in.md).
        The Microsoft secret expires: note its date

### Deploy mechanics
- [ ] `/usr/local/bin/field-compass-deploy` reinstalled from
      `deploy/vm/deploy.sh` -- a `git pull` does NOT update the installed copy,
      and the script and `docker-compose.prod.yml` now depend on each other
- [ ] VM can `docker pull` the backend image from ghcr.io (no credentials
      needed while the package is public)
- [ ] `alembic upgrade head` verified against a copy of the production
      database, not only against an empty one
- [ ] Postgres volume backed up before the first deploy that carries a
      migration -- a failed deploy steps the schema back too, which can drop
      what the migration added (VM_DEPLOYMENT_AZURE.md, "What a deploy does")

### Security
- [ ] Database firewall rules configured
- [ ] Strong database password set
- [ ] Secrets stored securely (not in code)
- [ ] HTTPS enforced (NOT automatic -- requires a DOMAIN in `SITE_ADDRESS`;
      there is no Azure component in front of this VM. With a bare IP the
      app is plain HTTP and passwords travel in clear. See VM_DEPLOYMENT_AZURE.md section 8)
- [ ] CORS configured correctly

## Deployment

### Backend
- [ ] Containers started
- [ ] Health check endpoint working: `http://<VM_IP>/health`
- [ ] API docs accessible: `http://<VM_IP>/docs`
- [ ] Database connection verified
- [ ] Container logs reviewed (no errors)

### Frontend
- [ ] Frontend builds successfully via `docker-compose.prod.yml`
- [ ] Frontend loads without errors at `http://<VM_IP>/`
- [ ] API calls from frontend working (`/api/*`)

### Integration Testing
- [ ] Can access frontend URL
- [ ] Can create a survey
- [ ] Can view submissions
- [ ] ETL pipeline can be triggered
- [ ] Data appears correctly in UI
- [ ] No CORS errors in browser console

## Post-Deployment

### Monitoring
- [ ] Logging working correctly
- [ ] Health check monitoring set up
- [ ] Error alerts configured in Sentry ([docs/monitoring.md](docs/monitoring.md))

### Documentation
- [ ] Deployment URL documented
- [ ] Environment variables documented
- [ ] Access credentials stored securely
- [ ] Team notified of deployment

### Backup & Recovery
- [ ] Storage account, expiry rules and add-only key set up ([docs/backups.md](docs/backups.md))
- [ ] `docker compose -f docker-compose.prod.yml ps backup` shows `healthy`
- [ ] One practice restore into a scratch database done
- [ ] A copy of the VM's `.env` kept in a password manager (`ENCRYPTION_KEY` is needed to use a restored database)
- [ ] Reminder set to renew the backup key before it expires

## Optional Enhancements

- [ ] CI/CD pipeline configured (GitHub Actions)
- [ ] Custom domain configured
- [ ] SSL certificate configured (if custom domain)
- [ ] IP restrictions configured (if needed)
- [ ] Performance monitoring set up
- [ ] Cost monitoring/alerts configured

## Rollback Plan

If deployment fails:
1. [ ] Document the issue
2. [ ] Check application logs
3. [ ] Verify environment variables
4. [ ] Test database connectivity
5. [ ] The deploy rolls back by itself when its health check fails; to do it by hand, see VM_DEPLOYMENT_AZURE.md, "Rolling back by hand"
6. [ ] Fix issues and redeploy

## Notes

- **Authentication**: ✅ Fully implemented with JWT tokens, user registration, and login.
- **Kobo API Keys**: ✅ Per-user encrypted storage (no longer uses global ENV variable).
- **Testing**: Backend and frontend tests run in CI on every pull request, and before every deploy.
- **Monitoring**: Uptime, errors and the nightly backup: see [docs/monitoring.md](docs/monitoring.md).

---

**Deployed By**: ________________
**Deployment Date**: ________________

