# Field Compass

Data quality checks for KoboToolbox surveys, run while data collection is still under way. [README.md](README.md) covers the stack and layout, [DEVELOPMENT.md](DEVELOPMENT.md) running it locally.

## Read before you build

| Changing | Read first |
|---|---|
| What a feature does, or proposing one | [docs/PRODUCT.md](docs/PRODUCT.md) |
| A screen, a chart, or any wording a user sees | [docs/DESIGN.md](docs/DESIGN.md) |
| Access, survey data, AI prompts, assistant tools, logs, outgoing calls | [docs/SECURITY.md](docs/SECURITY.md) |

In PRODUCT and DESIGN, rules marked **Decided** are Paul's: follow them. **Built** and **Inferred** rules are the default until Paul says otherwise. When Paul makes a decision that outlives the task, add it to the right file in the same pull request, with its date.

This repository is public. Never write an unfixed weakness, a secret or real survey data in it, in issues and pull requests included.

## Before a pull request

- Backend, from `backend/`: `ruff check .`, `ruff format --check .`, `pyright`, `pytest -n auto`
- Frontend, from the root: `npm run format:check`, `npx tsc --noEmit`, `npx knip`, `npm test`
- Before you open or update a pull request that changes what the app does or shows, check it in the running app with the `verify` skill, if `.claude/skills/verify` exists.
