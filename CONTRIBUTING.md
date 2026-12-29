# Contributing to Elestash

Thanks for your interest in Elestash. This guide covers how to set up a development environment and what we look for in a pull request.

## Ground rules

- Be kind. This project follows the [Code of Conduct](CODE_OF_CONDUCT.md).
- Report security problems privately, not in issues. See [SECURITY.md](SECURITY.md).
- Elestash is privacy-first. Changes must keep per-user data isolation, avoid sending content to third parties by default, and never log secrets or note content.

## Getting started

Requirements: Python 3.14, [uv](https://docs.astral.sh/uv/), Node 26, and ffmpeg (for media processing).

```bash
uv sync
cd frontend && npm ci && npm run build && cd ..
ELESTASH_DATA_DIR=./data uv run python -m backend.main   # http://localhost:27246
```

For frontend work, `npm run dev` in `frontend/` starts the Vite dev server.

## Tests

```bash
uv run pytest -q
cd frontend && npm run build
```

Tests use a fake embedder and transcriber, so they do not download models or need network access. Add or update tests for any behavior change. CI runs both commands on every pull request.

## Pull requests

1. Open an issue first for anything larger than a small fix, so we can agree on the approach.
2. Branch from `main` and keep each pull request focused on one change.
3. Update documentation (README, `docs/`, `.env.example`) when you change behavior, settings or deployment.
4. Add a line to the `Unreleased` section of [CHANGELOG.md](CHANGELOG.md) for user-visible changes.
5. Make sure tests and the frontend build pass, then fill in the pull request template.

## Style

- Follow the existing code style; see `.editorconfig` for whitespace settings.
- Keep changes small and avoid new dependencies unless they are clearly worth it.
- Never commit secrets, `.env` files or real user data.

## License

Elestash is licensed under the Apache License, Version 2.0 ([LICENSE](LICENSE)). Unless you explicitly state otherwise, any contribution you submit for inclusion is licensed under the same license, as described in section 5 of that license.
