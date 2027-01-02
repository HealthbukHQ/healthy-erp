---
name: cashbuk-upstream-sync
description: Merge upstream ERPNext (frappe/erpnext) into the CashBuk fork without losing CashBuk branding, auth pages, single-site facility bootstrap, the HealthManager API contract, or CashBuk deployment. Use when updating this repo or branch from upstream ERPNext develop or a version branch, or when reviewing incoming upstream changes for CashBuk impact.
---

# CashBuk upstream sync

Integrate upstream ERPNext into the CashBuk fork as an **architecture-aware integration**, not a blind merge.

Upstream fixes are valuable. Accept them. But upstream also ships ERPNext branding, login pages, setup wizard text, hooks and Company logic that CashBuk has replaced on purpose. After every merge, CashBuk must still look, boot and integrate the way it did before.

This skill is about three things:
- **Branding**: CashBuk name, logo, favicon, splash, auth pages and email/footer text.
- **Fork customizations**: single-site-per-facility bootstrap, the setup wizard defaults, and the HealthManager integration contract.
- **ERPNext upgrade safety**: patches, hooks, generated assets and database compatibility.

## Repository facts (verified)

- `origin` = `HealthbukHQ/healthy-erp`. `upstream` = `frappe/erpnext`. Keep both remotes. Do not rename them.
- Current CashBuk line: `main-app`. Default target: `origin/main-app`. Make it configurable with `--target`.
- Default source: `upstream/develop`. Pin a version branch (for example `upstream/version-16`) with `--source` when you standardize on one.
- The old `main` branch is the HealthBuk multi-tenant line. It is **not** the base for CashBuk syncs. Its files are listed under "Do not revive".
- Each facility is one site. Local stack uses site `frontend`. The native production bench uses Frappe's DNS multitenancy (one bench, one Postgres DB per site, site name = hostname), so a single server can host `cb.healthbuk.com`, `client1.cb.healthbuk.com`, and so on. That is infrastructure-level site isolation, not the old HealthBuk app-level tenancy; there is still no tenant registry or module gating.
- Local stack: Docker Compose through `deployment/cashbuk-compose.sh`, Postgres by default (`deployment/compose.postgres.yml`), repo bind-mounted at `apps/erpnext`.
- Production stack: bare-metal Ubuntu + Postgres + nginx + supervisor bench documented in `deployment/native/MULTITENANT-PRODUCTION.md`; `deployment/native/new-site.sh` creates a site, build, nginx, SSL and restarts services. Keep that path working during syncs.

## Non-negotiable rules

- **Fetch first, always.** `git fetch --all --prune`. The preflight script does this unless you pass `--no-fetch`.
- **Never push to the target branch.** Create `sync/upstream-YYYYMMDD` and open a PR. Use the `pr-push` skill to open it.
- **Use `git merge --no-ff --no-commit <source>`.** Keep the upstream merge as a merge commit. Do not rebase or squash it, so later `merge-base` calculations stay meaningful. This overrides the generic "do not merge into a PR branch" rule in `AGENTS.md`: that rule protects Mergify backports to ERPNext upstream, which do not apply to this fork.
- **No blind resolution.** Never run `-X theirs`, `-X ours`, or "accept incoming" on any file in `references/protected-files.md`.
- **Brand markers survive the merge.** The preflight checks them on the target. After the merge, re-check them on the result.
- **Never edit an applied patch.** Add a new patch under `erpnext/patches/v<N>_<M>/` and append it to `erpnext/patches.txt`. Never reorder applied entries.
- **Keep license and copyright headers.** Do not remove ERPNext or Frappe legal notices.
- **Keep MariaDB and Postgres compatible.** Any changed query must run on both. Prefer Frappe Query Builder.
- **Keep the HealthManager contract.** Method names, argument names, payload keys and `integration_id` idempotency are fixed. Do not rename them in a sync. Bill type is derived server-side (`healthbuk_bill_type`) from synced service items; do not require a HealthManager payload change.
- **Do not revive HealthBuk tenancy.** Do not add app-level tenancy, module gating, a tenant registry or facility-role permission overrides unless the user explicitly asks. Keep the native one-bench, multi-site deployment (Frappe DNS multitenancy, one DB per site) as documented in `deployment/native/MULTITENANT-PRODUCTION.md`; do not confuse it with the removed HealthBuk tenancy code.

## Workflow

### 1. Preflight (read-only)

Run from the repo root. It requires a clean tree unless you pass `--allow-dirty`.

```bash
python skills/cashbuk-upstream-sync/scripts/upstream_delta.py
# Explicit refs:
python skills/cashbuk-upstream-sync/scripts/upstream_delta.py --target origin/main-app --source upstream/develop
```

The script reports:
- merge-base, CashBuk-only and incoming commit counts, and the incoming commit total since the merge-base
- incoming changes grouped by ownership: branding/auth, hooks/setup/Company, ERP integration, deployment, patches, translations, built assets, tests, schema, frontend, Python
- incoming changes to `PROTECTED` paths, and conflicts tagged `PROTECTED` or `STOP-AND-ASK`
- whether all CashBuk brand and integration markers are present on the target
- whether any HealthBuk tenancy file exists on the source or target
- a verdict: `OK` (exit 0) or `STOP` (exit 3)

Stop and report when the verdict is `STOP`. Do not create the branch until the user answers. For the meaning of each stop reason, see `references/conflict-playbook.md`.

Review the delta size against what the user expects. The script stops above 400 incoming commits unless you pass `--allow-large`. If upstream is much further ahead than you planned, ask whether to pin a version branch.

### 2. Create the sync branch

```bash
git switch -c sync/upstream-YYYYMMDD <target>
```

Never work on the target branch itself.

### 3. Merge without committing

```bash
git merge --no-ff --no-commit <source>
```

Then work through the conflicts file by file using `references/conflict-playbook.md`. Keep a list of every resolved conflict for the PR body.

### 4. Re-apply CashBuk where upstream overwrote it

Even clean merges can un-brand. Check each item in `references/protected-files.md` on the working tree:

- `erpnext/hooks.py` still has the CashBuk values (`app_title`, `app_logo_url`, the splash and version includes, the setup wizard and branding `after_migrate` hooks).
- `erpnext/setup/install.py` still has `apply_cashbuk_branding`.
- Login and auth templates still carry the CashBuk layout and the `hb-auth-page` body class.
- The CashBuk assets still exist.
- Company Integration tab actions still work (copy/view/regenerate credentials) without forcing a form reload.
- The HealthManager endpoints still exist with the same names, and `healthbuk_bill_type` is still derived/filterable on Sales/Purchase Invoices.

Check the working tree with the marker `git grep` in `references/verification.md` section 1. The preflight reads committed refs only, so it cannot check a half-resolved merge.

### 5. Review upstream additions

For each new upstream DocType, report, page, workspace or API route:
- check for visible "ERPNext" wording that CashBuk shows to users. Do not rename internal identifiers.
- check whether the new feature should be exposed in the CashBuk desk. Hide or keep it according to the fork's decision, and record that decision in the PR.
- check whether any new hook needs CashBuk wiring.

There is no per-facility classification step in this fork. The question is branding and product scope, not tenancy.

### 6. Verify

Follow `references/verification.md`. At minimum:
- static checks on changed files (`git diff --check`, `ruff`, `node --check`, JSON validity)
- `bench migrate` if patches, DocType JSON, or hooks changed
- `bench build --app erpnext` and cache clear if frontend changed
- `test_cashbuk_erp_setup` plus the tests for the merged upstream feature
- the runtime smoke list, including `/login`, `/update-password`, `/desk/home`, CashBuk assets, the setup wizard text, and the HealthManager identity and lookup endpoints

### 7. Commit and open the PR

- Keep the merge commit as-is. Put adaptation fixes in separate commits (`fix(setup): ...`, `fix(branding): ...`, `chore(sync): ...`).
- Push `sync/upstream-YYYYMMDD` and open the PR with the `pr-push` skill, targeting `main-app` (or the chosen target).
- The PR body lists the upstream range (merge-base to source), conflicts resolved and how, CashBuk files re-applied, migrations added, tests run and the smoke result.

Do not merge the PR yourself. Merging is the user's decision.

## Stop and ask

Stop, report, and wait for the user when:

- upstream rewrote the auth flow (login, signup, password reset, account switching), not just fixed a bug in it
- upstream redesigned the setup wizard (stages, first screens, defaults)
- upstream changed Company or account bootstrap (Company schema, default accounts, Company hooks)
- upstream changed `hooks.py` in a way that conflicts with a CashBuk value or removes a hook
- a conflict touches `deployment/*` or the compose, native bare-metal, nginx/supervisor or Postgres wiring
- a migration needs to change existing facility data, or a new DocType or field needs a CashBuk decision
- the merge touches HealthManager code (`cashbuk_setup.py`, `healthbuk_erp_api.py`) in a way that changes a payload, idempotency, bill-type derivation, or Company integration credential behavior
- the upstream range is unexpectedly large, or it is a Frappe or Python major-version jump

## Reference files

- `../cashbuk-upstream-sync-refresh/SKILL.md`: companion skill that audits `main-app` and refreshes this skill's `PROTECTED`, `STOP_AND_ASK`, `MARKERS` and protected-files inventory when new CashBuk files or heavy customizations land
- `references/protected-files.md`: the inventory of CashBuk-owned files and values, verified against `main-app`
- `references/conflict-playbook.md`: file-by-file resolution rules and stop conditions
- `references/verification.md`: static checks, migrate, build, tests, runtime smoke, and HealthManager token checks
- `scripts/upstream_delta.py`: read-only preflight. Groups the delta, flags protected and stop-and-ask files, checks brand markers and previews conflicts
