---
name: healthbuk-upstream-sync
description: Sync upstream ERPNext develop updates into HealthBuk main without breaking the HealthBuk rebrand, tenant isolation, facility module entitlements, facility-admin setup/menu architecture, or deployment modes. Use when merging develop into main or integrating incoming upstream updates.
---

# HealthBuk upstream sync

Integrate updates from `develop` into `main` as an **architecture-aware integration**, not a blind merge.

This repository is a fork of ERPNext with major HealthBuk changes on top. Upstream changes often touch the same files as the HealthBuk architecture. Preserve the HealthBuk behavior, adapt upstream improvements into the existing structure, and verify with the repository's architecture tests.

## Non-negotiable rules

- **Target only `origin/main`.** Never push directly to `main`; integrate on a sync branch and open a PR targeting `main` using the `pr-push` skill.
- **Never blindly resolve conflicts.** Do not run `-X theirs`, `-X ours`, or "accept all incoming changes" on architecture files.
- **Never edit an already-applied migration patch.** Preserve applied patch content and add a new patch if existing data or permissions need correction.
- **Never weaken tenant isolation or menu filtering to make an upstream feature pass.** Classify new DocTypes, fields, pages, reports, and APIs first.
- **Use merge commits (`--no-ff`)**, not squash/rebase, when integrating updates into the sync branch so future `git merge-base` calculations remain meaningful.
- **Stop and ask** when an upstream update introduces an ambiguous DocType, menu/workspace, permission, or production-data decision.

## Source and target

Check remotes before syncing:

```bash
git remote -v
```

In the canonical repository:
- `origin` = `HealthbukHQ/healthy-erp`
- `upstream` = `frappe/erpnext`
- target = `origin/main`
- default source = `origin/develop`

Always fetch and report if `upstream/develop` is ahead of the chosen source. If the incoming range is much larger than expected, ask whether to sync from `origin/develop` or `upstream/develop` before starting.

## Workflow

### 1. Dry-run and inspect

Require a clean working tree, fetch the remotes, and inspect the delta before changing branches:

```bash
python skills/healthbuk-upstream-sync/scripts/upstream_delta.py --fetch
# Optional explicit source/target:
python skills/healthbuk-upstream-sync/scripts/upstream_delta.py --fetch \
  --source origin/develop --target origin/main
```

Review the report grouped by ownership category:
- HealthBuk-owned files
- shared architecture files
- hooks / permissions / API / boot / menu files
- migrations and patches
- translation, frontend and branding files
- new DocTypes / fields / workspaces / reports
- tests

If the script reports a large range, conflicts in architecture files, or new DocTypes/menus, state the impact before proceeding.

### 2. Create the sync branch

```bash
git switch -c sync/develop-to-main-YYYYMMDD origin/main
```

Never work directly on `main` and never force-push.

### 3. Merge with review

```bash
git merge --no-ff --no-commit <source-ref>
```

Resolve conflicts using:
- `references/conflict-playbook.md`
- `references/architecture-invariants.md`

For every upstream change that is not a pure upstream file, check whether it needs HealthBuk adaptation before resolving.

### 4. Classify upstream additions

For new DocTypes, fields, menus, reports, pages, dashboards, or API routes, follow:
- `references/classification-playbook.md`

Key defaults:
- New non-child DocType without classification must fail the classification test.
- New DocType with `company` field → evaluate for facility ownership, not automatically shared.
- New platform logs/jobs/system config → platform-only, denied to facility roles.
- New supporting shared master → shared read-only, hidden from facility menus.
- New print/email template → optional company ownership.
- New menu/workspace/report/page → hidden from facility roles until explicitly classified.
- New API v1/v2 route or method → update request guards and list read/write semantics.

### 5. Apply HealthBuk adaptations

Check the upstream diff for:
- visible ERPNext/Company labels that need HealthBuk/Facility rebranding
- new hooks that must be merged into our list-form hooks
- changes to `Company`, `Price List`, setup wizard, boot, or installation
- new schema fields requiring migration or classification
- new workspace/sidebar/report content that could leak platform data
- changes to raw SQL/query behavior that affect MariaDB or PostgreSQL
- duplicate custom fields if upstream adds `company` to a template DocType

Use `references/architecture-invariants.md` as the checklist.

### 6. Verify

Follow `references/verification.md`.

Minimum requirements:
- validate changed Python, JSON and JS
- run `bench migrate` when schema/patches changed
- run the HealthBuk tenancy tests and deployment tests
- run targeted upstream tests for changed features
- build assets if frontend JS/CSS changed
- clear `bootinfo` cache and restart backend/queues/scheduler when Python hooks/boot/server behavior changed
- inspect `git diff --check` and the final architecture diff

### 7. Commit and open PR

- Keep a merge commit for the upstream integration.
- Add focused adaptation commits if classification/permission/menu fixes were needed.
- Push the sync branch.
- Open a PR targeting `main` with the `pr-push` skill.
- Include upstream range, resolved conflicts, DocType/menu classifications, migrations, and tests in the PR body.

Do not merge the PR into `main` automatically. After merge to `main`, production deploy runs via GitHub Actions (`.github/workflows/deploy-aws.yml` → `deployment/native/deploy.sh` on the native server); for manual/server-side deploy use `bash deployment/native/deploy.sh main` as `frappe`.

## Stop conditions

Stop and ask the user when:
- a new DocType is not clearly facility-owned, reference, optional template, or platform-only
- a new sidebar/workspace/report/page is added without a clear facility policy
- an upstream conflict touches security/tenancy/permission logic in a way that changes behavior
- a migration would modify existing HealthBuk/Arena data or permissions without a safe rollback
- the source branch contains unrelated/conflicting deployment changes
- the upstream range is unexpectedly large or includes a dependency/framework upgrade

## Reference files

- `references/architecture-invariants.md` — protected files, hooks, fields, tenancy and menu invariants
- `references/classification-playbook.md` — how to classify new DocTypes, fields, menus and APIs
- `references/conflict-playbook.md` — file-by-file resolution guidance
- `references/verification.md` — commands and manual smoke checks
- `scripts/upstream_delta.py` — read-only preflight, file grouping and conflict preview
