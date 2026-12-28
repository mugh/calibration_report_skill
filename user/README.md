# `user/` — user-owned configuration and aliases

This folder is for configuration that belongs to the user/environment, not to
the skill's locked core.

- Not hashed by `release.lock.json`, `profile.lock.json`, or `template.lock.json`.
- Preserved across skill updates/reinstalls; excluded from package zips (only
  this README and `standards_source.example.md` ship as examples).
- Never store credentials, API keys, passwords, or tokens here. Keep secrets in
  your MCP client/database configuration.

Folders and files used by the skill (templates and profiles in `user/` are
locked for production after review by you / your lab's authorized reviewer;
configuration files stay unlocked; core `release.lock.json` is locked only by
the skill maintainer/owner):

| File | Purpose |
|---|---|
| `standards_source.md` | User's standards data source configuration (manual/file/MCP/SQL) and canonical field mappings. Created by the AI during onboarding (`references/onboarding.md`). |
| `local_naming.txt` | Optional user aliases for TXT terms. Loaded automatically when present; a file beside the input TXT or `--local-naming` takes precedence. There is no bundled alias default. |
| `preferences.json` | Optional user report preferences. `{"date_format": "%d-%m-%y"}` sets the certificate/calculation date format (`strftime` pattern, e.g. `%d/%m/%Y`, `%Y-%m-%d`); default `%d-%m-%y`. Created by onboarding. |
| `templates/<id>/` | User-owned general templates: `template.tex` + `template.lock.json` (created via `template.py new`, checked/previewed/locked). |
| `profiles/<name>/` | User-owned profiles: `profile.json`, `hooks.py`, `templates/<id>/`, tests, notes, `profile.lock.json`. |

Start from `standards_source.example.md` and ask the AI to run onboarding; it
will fill `standards_source.md` and confirm a dry run with you.
