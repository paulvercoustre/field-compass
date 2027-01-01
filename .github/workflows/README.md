# CI/CD Workflows

This directory contains GitHub Actions workflows for continuous integration and deployment.

## Workflows

### `ci-cd.yml` - Main CI/CD Pipeline

This workflow runs on:
- Pushes to `main` and `develop` branches
- Pull requests to `main` and `develop` branches
- Manual trigger via `workflow_dispatch`

#### Pipeline Stages

The first three jobs run at the same time. A new push to a pull request cancels the checks still running on its previous one.

1. **Test & Lint** (Job: `test-and-lint`)
   - Lints and format-checks the backend with ruff
   - Type-checks it with pyright
   - Runs its unit tests with pytest, with a coverage report

2. **Frontend typecheck & build** (Job: `frontend`)
   - Checks formatting (Prettier) and types (tsc)
   - Finds unused files, exports and dependencies (knip)
   - Runs the unit tests (vitest) and the build

3. **Build Docker Image and test it** (Job: `build-docker`)
   - Builds Docker image from `backend/Dockerfile`
   - Builds a PostgreSQL database from `schema.sql` and applies the migrations twice
   - Checks the API's health, then registers, signs in and reads the account
   - Pushes the image to GitHub Container Registry (GHCR), except for pull requests

4. **Deploy to VM** (Job: `deploy`)
   - Only on a push to `main`, once every job above has passed. **Merging a pull request deploys it.**
   - Deploys that commit to the VM over SSH, then checks the site from outside (see section 9 of `VM_DEPLOYMENT_AZURE.md`)

5. **Verify the marketing site** (Job: `verify-marketing-site`)
   - Only on a push to `main`. Cloudflare publishes `site/` on its own; this checks what is live.

#### Image Tagging Strategy

Images are tagged based on context:
- **Main branch**: `main`, `main-<short sha>`, `latest`, and `sha-<full sha>`, the one production runs
- **PRs**: built and tested, never published
- **Other branches**: `<branch-name>`, `<branch-name>-<sha>`

#### Required Secrets

- `VM_SSH_PRIVATE_KEY`, and the variables `VM_HOST`, `VM_USER`, `VM_SSH_KNOWN_HOSTS` and `SITE_URL`, for the deploy: see section 9 of `VM_DEPLOYMENT_AZURE.md`.
- Docker images are pushed to GHCR using `GITHUB_TOKEN`.

#### Required Permissions

The workflow needs:
- `contents: read` - Read repository code
- `packages: write` - Push Docker images to GHCR

These are automatically granted via `GITHUB_TOKEN`.

## Docker Images

Docker images are stored in GitHub Container Registry:
- Registry: `ghcr.io`
- Image: `ghcr.io/<owner>/<repo>/field-compass-backend`

To pull an image locally:
```bash
docker pull ghcr.io/<owner>/<repo>/field-compass-backend:latest
```

## Local Testing

To test the workflow locally:

1. **Run linting:**
   ```bash
   cd backend
   ruff check .
   ruff format --check .
   pyright
   ```

2. **Run tests:**
   ```bash
   cd backend
   DATABASE_URL="sqlite:///:memory:" pytest tests/ -n auto -v
   ```

   And the frontend, from the repository root:
   ```bash
   npm run format:check && npx tsc --noEmit && npx knip && npm test && npm run build
   ```

3. **Build Docker image:**
   ```bash
   cd backend
   docker build -t field-compass-backend .
   ```

4. **Test Docker container:**
   ```bash
   docker run -p 8000:8000 \
     -e DATABASE_URL="postgresql://user:pass@host:5432/db" \
     field-compass-backend
   ```

## Troubleshooting

### Tests fail in Docker but pass locally
- Check environment variables are set correctly
- Verify database connection string format
- Check container logs: `docker logs <container-id>`

### Docker build fails
- Check Dockerfile syntax
- Verify all dependencies in `requirements.txt`
- Check for missing system dependencies

### Deployment notes
- The deploy script rolls back if the health check fails afterwards: see `deploy/vm/deploy.sh`.

## Workflow Status

View workflow runs at:
`https://github.com/<owner>/<repo>/actions`

## Modifying the Workflow

When modifying the workflow:
1. Test changes in a feature branch first
2. Use `workflow_dispatch` to test manually
3. Check workflow logs for errors
4. Update this README if adding new jobs/steps



