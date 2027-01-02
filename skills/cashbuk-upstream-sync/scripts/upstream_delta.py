#!/usr/bin/env python3
"""Read-only preflight for CashBuk upstream sync.

Reports the working tree state, refs, merge-base, ahead/behind and incoming
commit count, groups incoming files by ownership, flags CashBuk-owned files
touched by the delta, checks branding and HealthManager markers on the target,
and previews conflicts with git merge-tree. It never changes the worktree or refs.

Exit codes: 0 = safe to start the merge, 2 = usage or ref error,
3 = stop and ask (oversized delta, conflicts in stop-and-ask files, or a broken target baseline).
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys


DEFAULT_TARGET = "origin/main-app"
DEFAULT_SOURCE = "upstream/develop"
DEFAULT_MAX_COMMITS = 400

# CashBuk-owned paths. Upstream edits here are flagged; conflicts are resolved by re-applying CashBuk.
PROTECTED = (
	"erpnext/public/images/cashbuk-*",
	"erpnext/public/css/cashbuk-*",
	"erpnext/public/js/cashbuk_version.js",
	"erpnext/templates/includes/login/cashbuk_auth.html",
	"erpnext/www/login.*",
	"erpnext/www/complete_signup.*",
	"erpnext/www/switch-account.*",
	"erpnext/www/switch_account.py",
	"erpnext/www/update-password.*",
	"erpnext/www/update_password.py",
	"erpnext/templates/includes/footer/footer_powered.html",
	"erpnext/desktop_icon/erpnext*.json",
	"erpnext/hooks.py",
	"erpnext/setup/install.py",
	"erpnext/setup/doctype/company/company.js",
	"erpnext/cashbuk_setup.py",
	"erpnext/healthbuk_erp_api.py",
	"erpnext/tests/test_cashbuk_erp_setup.py",
	"deployment/*",
	"scripts/refresh-cashbuk-docker.sh",
	".github/workflows/deploy-aws.yml",
	".github/workflows/deploy-docker.yml",
	".gitignore",
	"erpnext/patches.txt",
	"erpnext/patches/v17_0/backfill_cashbuk_bill_type.py",
	"erpnext/public/js/setup_wizard.js",
	"skills/cashbuk-upstream-sync-refresh/*",
	"skills/cashbuk-upstream-sync/*",
)

# Upstream-owned paths where a conflict means a human decision, not a mechanical resolution.
STOP_AND_ASK = (
	"erpnext/hooks.py",
	"erpnext/setup/install.py",
	"erpnext/setup/setup_wizard/*",
	"erpnext/public/js/setup_wizard.js",
	"erpnext/setup/doctype/company/*",
	"erpnext/startup/boot.py",
	"erpnext/templates/includes/login/*",
	"erpnext/www/login.*",
	"erpnext/www/complete_signup.*",
	"erpnext/www/switch*",
	"erpnext/www/update*",
	"erpnext/cashbuk_setup.py",
	"erpnext/healthbuk_erp_api.py",
	"deployment/*",
	"erpnext/tests/test_cashbuk_erp_setup.py",
)

GROUP_RULES = (
	("CashBuk branding / auth", (
		"erpnext/public/images/cashbuk-*",
		"erpnext/public/css/cashbuk-*",
		"erpnext/public/js/cashbuk_version.js",
		"erpnext/templates/includes/login/*",
		"erpnext/www/login.*",
		"erpnext/www/complete_signup.*",
		"erpnext/www/switch*",
		"erpnext/www/update*",
		"erpnext/templates/includes/footer/footer_powered.html",
		"erpnext/desktop_icon/erpnext*.json",
	)),
	("Hooks / setup / Company", (
		"erpnext/hooks.py",
		"erpnext/setup/install.py",
		"erpnext/setup/setup_wizard/*",
		"erpnext/public/js/setup_wizard.js",
		"erpnext/setup/doctype/company/*",
		"erpnext/startup/boot.py",
	)),
	("ERP integration (HealthManager)", (
		"erpnext/cashbuk_setup.py",
		"erpnext/healthbuk_erp_api.py",
		"erpnext/tests/test_cashbuk_erp_setup.py",
	)),
	("Deployment", (
		"deployment/*",
		"scripts/*cashbuk*",
	)),
	("Migrations / patches", (
		"erpnext/patches/*",
		"erpnext/patches.txt",
	)),
	("Translations", (
		"erpnext/translations/*",
	)),
	("Built assets (rebuild, never hand-merge)", (
		"erpnext/public/dist/*",
	)),
	("Tests", (
		"*/tests/*",
		"*/test_*.py",
		"*_test.py",
	)),
	("Schema / DocType JSON", (
		"*.json",
	)),
	("Frontend / templates / styles", (
		"*.js",
		"*.css",
		"*.html",
		"*.vue",
		"*.scss",
		"*.ts",
	)),
	("Python (upstream)", (
		"*.py",
	)),
)

# Each marker is (path, substring or None, label). None means the path must exist.
MARKERS = (
	("erpnext/hooks.py", 'app_title = "CashBuk"', "app title"),
	("erpnext/hooks.py", "cashbuk-splash.css", "splash CSS include"),
	("erpnext/hooks.py", "cashbuk_version.js", "version JS include"),
	("erpnext/hooks.py", "erpnext.cashbuk_setup.after_setup_wizard", "setup wizard complete hook"),
	("erpnext/hooks.py", "erpnext.setup.install.apply_cashbuk_branding", "branding after_migrate hook"),
	("erpnext/hooks.py", "erpnext.cashbuk_setup.on_company_update", "Company on_update hook"),
	("erpnext/setup/install.py", "def apply_cashbuk_branding", "branding function"),
	("erpnext/setup/doctype/company/company.js", "get_integration_credentials", "Company integration credentials action"),
	("erpnext/cashbuk_setup.py", "def get_integration_credentials", "integration credentials endpoint"),
	("erpnext/cashbuk_setup.py", "def ensure_bill_type_fields", "bill type field bootstrap"),
	("erpnext/cashbuk_setup.py", "def backfill_bill_types", "bill type backfill"),
	("erpnext/patches/v17_0/backfill_cashbuk_bill_type.py", None, "bill type backfill patch"),
	("erpnext/healthbuk_erp_api.py", "def get_logged_in_identity", "identity endpoint"),
	("erpnext/healthbuk_erp_api.py", "def get_lookups", "lookups endpoint"),
	("erpnext/healthbuk_erp_api.py", "def create_branch", "create_branch endpoint"),
	("erpnext/healthbuk_erp_api.py", "def create_cost_center", "create_cost_center endpoint"),
	("erpnext/healthbuk_erp_api.py", "def create_item", "create_item endpoint"),
	("erpnext/healthbuk_erp_api.py", "def create_sales_invoice", "create_sales_invoice endpoint"),
	("erpnext/healthbuk_erp_api.py", "def create_purchase_invoice", "create_purchase_invoice endpoint"),
	("erpnext/healthbuk_erp_api.py", "def create_payment_entry", "create_payment_entry endpoint"),
	("erpnext/healthbuk_erp_api.py", "BILL_TYPE_FIELD", "bill type response/field"),
	("erpnext/www/login.py", "hb-auth-page", "auth body class"),
	("erpnext/public/images/cashbuk-logo.png", None, "logo asset"),
	("erpnext/public/images/cashbuk-favicon.png", None, "favicon asset"),
	("erpnext/public/css/cashbuk-auth.css", None, "auth CSS asset"),
	("erpnext/public/css/cashbuk-splash.css", None, "splash CSS asset"),
	("erpnext/public/js/cashbuk_version.js", None, "version JS asset"),
	("erpnext/templates/includes/login/cashbuk_auth.html", None, "auth template"),
	("deployment/native/new-site.sh", None, "native new-site script"),
	("deployment/native/MULTITENANT-PRODUCTION.md", None, "native multi-tenant production guide"),
	(".github/workflows/deploy-aws.yml", None, "deploy-aws.yml (CashBuk)"),
	(".github/workflows/deploy-docker.yml", None, "deploy-docker.yml (CashBuk)"),
	("skills/cashbuk-upstream-sync-refresh/SKILL.md", None, "SKILL.md (CashBuk)"),
	("skills/cashbuk-upstream-sync-refresh/scripts/refresh_sync_skill.py", None, "refresh_sync_skill.py (CashBuk)"),
	("skills/cashbuk-upstream-sync/SKILL.md", None, "SKILL.md (CashBuk)"),
	("skills/cashbuk-upstream-sync/references/conflict-playbook.md", None, "conflict-playbook.md (CashBuk)"),
	("skills/cashbuk-upstream-sync/references/protected-files.md", None, "protected-files.md (CashBuk)"),
	("skills/cashbuk-upstream-sync/references/verification.md", None, "verification.md (CashBuk)"),
	("skills/cashbuk-upstream-sync/scripts/upstream_delta.py", None, "upstream_delta.py (CashBuk)"),
)

# Removed HealthBuk tenancy line. Must not exist on this branch unless explicitly requested.
DO_NOT_REVIVE = (
	"erpnext/healthbuk_tenancy.py",
	"erpnext/healthbuk_modules.py",
	"erpnext/healthbuk_doctype_registry.py",
	"erpnext/healthbuk_install.py",
	"erpnext/healthbuk_integration.py",
	"erpnext/setup/doctype/facility_module/facility_module.json",
)


def run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
	proc = subprocess.run(
		args, text=True, encoding="utf-8", errors="replace", capture_output=True
	)
	if check and proc.returncode != 0:
		raise RuntimeError(
			f"Command failed: {' '.join(args)}\n{proc.stdout}\n{proc.stderr}".strip()
		)
	return proc


def git(*args: str, check: bool = True) -> str:
	return run(["git", *args], check=check).stdout.strip()


def resolve(ref: str) -> str | None:
	proc = run(["git", "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], check=False)
	if proc.returncode != 0:
		return None
	return proc.stdout.strip()


def matches(path: str, patterns: tuple[str, ...]) -> bool:
	return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def classify_path(path: str) -> str:
	for group, patterns in GROUP_RULES:
		if matches(path, patterns):
			return group
	return "Other upstream files"


def path_exists(ref: str, path: str) -> bool:
	return run(["git", "cat-file", "-e", f"{ref}:{path}"], check=False).returncode == 0


def missing_markers(ref: str) -> list[str]:
	missing = []
	for path, needle, label in MARKERS:
		if needle is None:
			ok = path_exists(ref, path)
		else:
			proc = run(["git", "show", f"{ref}:{path}"], check=False)
			ok = proc.returncode == 0 and needle in proc.stdout
		if not ok:
			missing.append(f"{path}: {label}")
	return missing


def revived_files(ref: str) -> list[str]:
	return [path for path in DO_NOT_REVIVE if path_exists(ref, path)]


def merge_conflicts(target: str, source: str) -> tuple[str, list[str]]:
	proc = run(
		["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", target, source],
		check=False,
	)
	if proc.returncode == 0:
		return "clean", []
	if proc.returncode != 1:
		return f"unknown (merge-tree exit {proc.returncode}: {proc.stderr.strip()})", []
	lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
	return "conflicts", lines[1:]


def tags_for(path: str) -> str:
	tags = []
	if matches(path, PROTECTED):
		tags.append("PROTECTED")
	if matches(path, STOP_AND_ASK):
		tags.append("STOP-AND-ASK")
	return f" [{', '.join(tags)}]" if tags else ""


def main() -> int:
	parser = argparse.ArgumentParser(
		description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
	)
	parser.add_argument("--target", default=DEFAULT_TARGET, help=f"Target ref (default: {DEFAULT_TARGET})")
	parser.add_argument("--source", default=DEFAULT_SOURCE, help=f"Source ref (default: {DEFAULT_SOURCE})")
	parser.add_argument("--no-fetch", action="store_true", help="Skip 'git fetch --all --prune'")
	parser.add_argument("--allow-dirty", action="store_true", help="Do not fail on a dirty working tree")
	parser.add_argument(
		"--max-commits", type=int, default=DEFAULT_MAX_COMMITS,
		help=f"Stop when incoming commits exceed this (default: {DEFAULT_MAX_COMMITS})",
	)
	parser.add_argument("--allow-large", action="store_true", help="Do not stop on a large delta")
	parser.add_argument("--limit", type=int, default=30, help="Max paths to show per group")
	args = parser.parse_args()

	try:
		git("rev-parse", "--is-inside-work-tree")
	except RuntimeError as exc:
		print(str(exc))
		return 2

	dirty = [line for line in git("status", "--porcelain").splitlines() if line.strip()]
	if dirty:
		print(f"Working tree is NOT clean ({len(dirty)} changed path(s)):")
		for line in dirty[:20]:
			print(f"  {line}")
		if len(dirty) > 20:
			print(f"  ... {len(dirty) - 20} more")
		if not args.allow_dirty:
			print("Commit or stash changes first (or pass --allow-dirty to preview anyway).")
			return 2
	else:
		print("Working tree is clean.")
	print(f"Current branch: {git('branch', '--show-current') or '(detached)'}")

	if not args.no_fetch:
		print("\nFetching all remotes (git fetch --all --prune) ...")
		proc = run(["git", "fetch", "--all", "--prune"], check=False)
		if proc.returncode != 0:
			print(f"  warning: fetch exited {proc.returncode}: {proc.stderr.strip()}")

	target_sha = resolve(args.target)
	source_sha = resolve(args.source)
	if not target_sha:
		print(f"Target ref not found: {args.target}")
		return 2
	if not source_sha:
		print(f"Source ref not found: {args.source}")
		return 2

	base_proc = run(["git", "merge-base", target_sha, source_sha], check=False)
	if base_proc.returncode != 0 or not base_proc.stdout.strip():
		print("No merge base found between target and source.")
		return 2
	base_sha = base_proc.stdout.strip()

	target_only, source_only = git(
		"rev-list", "--left-right", "--count", f"{target_sha}...{source_sha}"
	).split()

	print("\nRefs:")
	print(f"  target       {args.target} = {target_sha[:12]}")
	print(f"  source       {args.source} = {source_sha[:12]}")
	print(f"  merge-base   {base_sha[:12]}")
	print(f"  CashBuk-only commits (target ahead of source): {target_only}")
	print(f"  incoming commits (source ahead of target):     {source_only}")

	incoming = int(git("rev-list", "--count", f"{base_sha}..{source_sha}"))
	print(f"  incoming commits since merge-base:             {incoming}")

	stops: list[str] = []
	if incoming > args.max_commits and not args.allow_large:
		stops.append(
			f"incoming delta is {incoming} commits (limit {args.max_commits}); confirm the range first"
		)

	changed = [
		line for line in git("diff", "--no-renames", "--name-status", f"{base_sha}..{source_sha}").splitlines()
		if line.strip()
	]
	print(f"\nChanged files in source delta: {len(changed)}")

	protected_hits = []
	groups: dict[str, list[str]] = {}
	for line in changed:
		status, path = line.split("\t", 1)
		groups.setdefault(classify_path(path), []).append(f"{status}\t{path}{tags_for(path)}")
		if matches(path, PROTECTED):
			protected_hits.append(f"{status}\t{path}")

	if protected_hits:
		print(f"\nIncoming changes to CashBuk-owned paths ({len(protected_hits)}); review before merge:")
		for item in protected_hits[: args.limit]:
			print(f"  {item}")
		if len(protected_hits) > args.limit:
			print(f"  ... and {len(protected_hits) - args.limit} more")

	print("\nChanged files by ownership / impact:")
	for group in sorted(groups):
		items = groups[group]
		print(f"\n[{group}] ({len(items)})")
		for item in items[: args.limit]:
			print(f"  {item}")
		if len(items) > args.limit:
			print(f"  ... and {len(items) - args.limit} more")

	merge_state, conflicts = merge_conflicts(target_sha, source_sha)
	print(f"\nConflict preview (merge-tree): {merge_state}")
	for path in conflicts[: args.limit]:
		print(f"  {path}{tags_for(path)}")
	if len(conflicts) > args.limit:
		print(f"  ... and {len(conflicts) - args.limit} more")
	stop_conflicts = [path for path in conflicts if matches(path, STOP_AND_ASK)]
	if stop_conflicts:
		stops.append(f"{len(stop_conflicts)} conflict(s) in stop-and-ask files: {', '.join(stop_conflicts)}")

	print("\nBrand / integration markers on target (missing = broken baseline):")
	target_missing = missing_markers(target_sha)
	if target_missing:
		for item in target_missing:
			print(f"  MISSING {item}")
		stops.append(f"{len(target_missing)} CashBuk marker(s) missing on target; fix the baseline first")
	else:
		print(f"  all {len(MARKERS)} markers present")
	source_missing = missing_markers(source_sha)
	print(
		f"  source has {len(MARKERS) - len(source_missing)}/{len(MARKERS)} markers "
		"(upstream ERPNext branding is expected to be missing; CashBuk must be re-applied after merge)"
	)

	revived = revived_files(source_sha) + [
		path for path in revived_files(target_sha) if path not in revived_files(source_sha)
	]
	if revived:
		print("\nHealthBuk tenancy files present (do not revive):")
		for path in revived:
			print(f"  {path}")
		stops.append("HealthBuk tenancy files exist on the source or target; confirm before merging")

	print("\nVerdict:")
	if stops:
		for reason in stops:
			print(f"  STOP: {reason}")
		print("Stop and ask the user. See references/conflict-playbook.md.")
		return 3
	print("  OK to create the sync branch and merge with --no-ff --no-commit.")
	print("\nNext steps:")
	print("  1. Read references/protected-files.md and review the PROTECTED entries above.")
	print("  2. git switch -c sync/upstream-YYYYMMDD <target>")
	print(f"  3. git merge --no-ff --no-commit {args.source}")
	print("  4. Resolve per references/conflict-playbook.md; re-apply CashBuk markers.")
	print("  5. Run references/verification.md; open a PR into the target branch (never push to it).")
	return 0


if __name__ == "__main__":
	sys.exit(main())
