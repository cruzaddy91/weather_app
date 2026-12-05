# Weather dashboard: Sprint Log

Append-only record of what each sprint did, how it was verified, and how to undo it.
Rollback for every sprint is stated before the sprint starts. Errors live in
[ERROR_LOG.md](ERROR_LOG.md); the retrospective is in [DEBRIEF_LOG.md](DEBRIEF_LOG.md).

AWS and GitHub commands are run by Addy and read back from the TFR folder; local build and test
commands are run by Claude.

```mermaid
flowchart LR
  classDef done fill:#152a1d,stroke:#5fd98d,color:#ece9df
  classDef next fill:#2a2718,stroke:#e0b155,color:#ece9df

  s0[S0<br/>Before preserved]:::done --> s1[S1<br/>Gold repo shell]:::done
  s1 --> s2[S2<br/>FastAPI service]:::next
  s2 --> s3[S3<br/>Next.js front end]
  s3 --> s4[S4<br/>Model selection]
  s4 --> s5[S5<br/>AWS hosting]
  s5 --> s6[S6<br/>Gold controls]
  s6 --> s7[S7<br/>Before and after page]
```

## S0: Before preserved (2026-12-05)

- **Did.** Fixed the two bugs that stopped the course build running (ERROR_LOG E1, E2). Tagged
  `v0.1.0-course` (as presented) and `v0.1.1` (with the fixes). Moved the app to `legacy/`, saved
  the before screenshot, wrote `docs/PLAN.md`.
- **Verified.** Streamlit's test harness ran `legacy/weather_app.py` for Salt Lake City, Boise, and
  Seattle with no error boxes or exceptions; a browser render in Chromium and WebKit showed the
  forecast table and the real wind speed.
- **Rollback.** `git reset --hard v0.1.1`.

## S1: Gold repo shell (2026-12-05)

- **Did.** README from the workspace template, portable Makefile (`venv`, `legacy`,
  `legacy-check`, `verify`), `.python-version` 3.12.11, `.nvmrc` 22, a stack-matched
  `.gitignore`, and these three logs.
- **Verified.** `make help` and `make verify`.
- **Rollback.** `git revert` the S1 commit; nothing outside the repo changed.
