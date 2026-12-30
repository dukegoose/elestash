# Security Policy

## Reporting a vulnerability

Please do not report security issues in public issues, pull requests or discussions.

Use GitHub's private vulnerability reporting: open the repository's **Security** tab and choose **Report a vulnerability**. If that option is not available, contact the maintainers through GitHub and ask for a private channel, without including details of the issue.

Please include:

- A description of the problem and its impact.
- Steps to reproduce, or a proof of concept.
- The Elestash version or commit, and how you deploy it.

We aim to acknowledge reports within a few days, keep you updated while we investigate, and credit you in the release notes if you wish.

## Supported versions

Elestash has not had a stable release yet. Security fixes go to the latest `main`.

## First-run setup code

A fresh install (no users yet) requires a one-time setup code before the administrator account can be created. Elestash generates it, keeps it in memory only and prints it in the container log, so anyone who can read the container logs can see it until setup finishes. It stops working as soon as the administrator exists. A code supplied with `ELESTASH_SETUP_CODE` is never logged, but it sits in your environment or stack settings; treat it as a secret until setup is done. Wrong guesses are limited to 5 per 5 minutes per client address.

## Scope notes

Elestash is designed for self-hosting. Deployment mistakes, such as exposing the port to the internet without HTTPS or trusting an overly broad `ELESTASH_TRUSTED_PROXIES` range, are covered in the [README](README.md#security) and [docs/PORTAINER.md](docs/PORTAINER.md). Reports about the known limits listed there are still welcome.
