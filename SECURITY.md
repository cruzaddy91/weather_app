# Security

## Reporting a vulnerability

Please use GitHub's private vulnerability reporting (the **Report a vulnerability** button under
the repository's **Security** tab). Do not open a public issue. Expect a reply within 7 days.

## What protects this repository

| Control | Where |
| :-- | :-- |
| Secret scanning and push protection | GitHub repository settings |
| Static analysis (CodeQL, security-extended queries) | [codeql.yml](.github/workflows/codeql.yml), on every push and pull request and weekly |
| Dependency updates, 14-day cooldown | [dependabot.yml](.github/dependabot.yml) |
| Actions pinned to commit SHAs, read-only token | [ci.yml](.github/workflows/ci.yml) |
| `main` takes changes only through pull requests with green checks | repository ruleset |
| Cloud controls (KMS, least-privilege IAM, TLS only, no public buckets) | [docs/DEPLOY.md](docs/DEPLOY.md) |

The 2025 course build in `legacy/` is kept for comparison, is not deployed, and is out of scope.
