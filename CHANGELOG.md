# Changelog

All notable changes to Elestash are listed here, newest first. The project version is `0.1.0` (see `pyproject.toml`); no releases have been tagged yet, so entries are grouped by change rather than by version.

## Unreleased

### Added license and public documentation
- Elestash is now licensed under the Apache License, Version 2.0. Copyright 2026 onefortyseven creations llc.
- Expanded the README and added screenshots, contributing guidelines, a code of conduct, a security policy, and contribution templates.

### Added trusted proxy settings, optional API docs, and CI test gate
- `ELESTASH_TRUSTED_PROXIES` and `ELESTASH_CLIENT_IP_HEADER` let Elestash see the real visitor address behind a reverse proxy or Cloudflare Tunnel, so login rate limiting works per visitor.
- The interactive API docs are now off by default; enable them with `ELESTASH_ENABLE_API_DOCS=true`.
- The image is built and published only after the test suite passes.

### Hardened security, optimized performance, and added custom date range filter
- Security hardening across the API and connectors.
- Faster search and listing.
- Search can be limited to a custom date range.

### Added chat account pairing and Slack Socket Mode connector
- Each person links their own Telegram or Slack account with a one-time pairing code (Settings → Stash from Chat).
- New Slack connector using Socket Mode: DM the app or use the "Stash in Elestash" message shortcut. No public URL needed.

### Added multi-user support with private libraries and admin user management
- One instance can serve several people, each with a private library.
- The first account is the administrator and manages users; there is no public sign-up.
- Existing single-user installs are migrated automatically, with a backup written first.

### Changed the default port to 27246 and allowed a host port override
- Default port is now 27246; set `ELESTASH_HOST_PORT` to publish on another host port.

### Made Elestash deployable
- Fixed the Docker health check, added a GitHub Actions workflow that publishes an amd64 image to ghcr.io, and added a Portainer/unRaid stack.
- Added a filtering proxy that restricts video downloads (yt-dlp) to public addresses.
- Checklist editing and wording fixes.

### Initial release
- Self-hosted searchable capture app for notes, links, photos, voice, video, PDFs, email and Telegram messages, with keyword and semantic search.
