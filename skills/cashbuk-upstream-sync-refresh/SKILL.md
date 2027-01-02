---
name: cashbuk-upstream-sync-refresh
description: Refresh the cashbuk-upstream-sync skill whenever CashBuk customizations land on main-app. Audits fork-only and heavily customized files against upstream, updates the PROTECTED, STOP_AND_ASK and MARKERS lists in upstream_delta.py, and records them in references/protected-files.md so future upstream merges preserve CashBuk logic. Use after adding or changing CashBuk-specific files or logic, before an upstream sync, or when asked to update the upstream-sync skill.
---

# CashBuk upstream-sync skill refresh

Keep `skills/cashbuk-upstream-sync` accurate as `main-app` grows. The sync
skill is only as good as its inventory: a new CashBuk module, deployment
script, patch, asset or heavily edited upstream file that is not listed in
`upstream_delta.py` and `references/protected-files.md` can be overwritten or
silently un-branded by the next upstream ERPNext merge.

This skill **only updates the sync skill** (its script and docs). It never
edits application logic and never takes upstream changes itself.

## When to run

- After merging a CashBuk feature into `main-app` that adds files, patches,
  assets, hooks, endpoints or deployment scripts.
- Before starting `cashbuk-upstream-sync`, so the preflight knows about every
  customization that has landed since the last refresh.
- When a fork file was heavily customized and the sync skill does not mention
  it yet.
- When asked to "update/refresh the upstream-sync skill".

## Workflow

Run from the repository root. Fetch first unless you are working against
local, not-yet-pushed commits.

```bash
# 1. Audit (read-only). Use --target HEAD for local commits not pushed yet.
python skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py
python skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py --target HEAD --no-fetch

# 2. Apply the mechanical inventory updates to the sync skill files
python skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py --apply
python skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py --apply --target HEAD --no-fetch

# 3. Verify the inventory is complete (exit 0, no findings)
python skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py --check
```

The audit compares `target` (default `origin/main-app`) against the merge-base
with `source` (default `upstream/develop`), then reports:

- **fork-only files**: paths added on `main-app` that do not exist upstream.
- **modified upstream files**: paths CashBuk changed, with added/deleted line
  counts. Files at or above `--heavy-lines` (default 25) are treated as
  **heavily customized** and are added to both `PROTECTED` and
  `STOP_AND_ASK`.
- **unlisted paths**: fork-touched paths not matched by any `PROTECTED` or
  `STOP_AND_ASK` pattern.
- **marker gaps**: new fork-only files with no `MARKERS` entry, and heavily
  customized upstream files with no marker candidate taken from their added
  `def` / `class` / constants.
- **doc drift**: fork-touched paths that are not mentioned in
  `references/protected-files.md`.

`--apply` makes these changes in `skills/cashbuk-upstream-sync/`:

1. Adds missing paths/patterns to `PROTECTED` in `upstream_delta.py`.
2. Adds missing heavy or fork-only CashBuk code under `erpnext/` to
   `STOP_AND_ASK`.
3. Adds existence markers for newly tracked fork-only files and symbol
   markers from added functions/classes/constants for heavily customized
   upstream files to `MARKERS`.
4. Regenerates the `<!-- cashbuk-sync-refresh:start -->` inventory block at
   the end of `references/protected-files.md`.

Fork-only directories that do not exist upstream are collapsed to a
`dir/*` pattern (for example `skills/*`). Generated assets, lock files and
dependency churn (`erpnext/public/dist/*`, `yarn.lock`, `*.map`) are ignored.

## Manual follow-up after `--apply`

The script handles the mechanical lists. Review `git diff` and finish the
prose so the next sync has context, not just filenames:

- For any new customized logic (not just a file), add a short entry under the
  matching section of `references/protected-files.md` naming the functions,
  hooks, DocType fields or endpoints that must survive and why.
- If the customization introduces a new kind of conflict or a new stop
  condition, add it to `references/conflict-playbook.md` and the
  "Stop and ask" list in `skills/cashbuk-upstream-sync/SKILL.md`.
- If the script reports a heavily customized upstream file with no safe marker
  candidate, pick a distinctive added function/constant manually and add it
  to `MARKERS` in `upstream_delta.py`.
- Keep the old `cashbuk-upstream-sync` names and guardrails intact; do not
  revive the removed HealthBuk app-level tenancy.

## Verification

```bash
python -m py_compile skills/cashbuk-upstream-sync/scripts/upstream_delta.py
python -m py_compile skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py
git diff --check
python skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py --check
# optional: preflight still runs on the updated skill
python skills/cashbuk-upstream-sync/scripts/upstream_delta.py --no-fetch --allow-dirty
```

`--check` exits 3 when paths, markers or docs are still out of date, so it can
be used as a pre-sync gate.

## Rules

- Never edit runtime application files from this skill; only
  `skills/cashbuk-upstream-sync/**`.
- Never move the fork forward or merge upstream here. Use
  `cashbuk-upstream-sync` for that.
- Do not push to the target branch; if you commit the refresh, follow the
  repo's PR flow (`pr-push`) unless the user asks for a direct commit.
