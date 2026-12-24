#!/usr/bin/env python3
"""Read-only preflight for HealthBuk upstream sync.

Reports the incoming commit range, groups changed files by architecture impact,
compares origin/develop with upstream/develop, and previews merge conflicts.
"""

from __future__ import annotations

import argparse
import fnmatch
import subprocess
import sys
from pathlib import Path


HEALTHBUK_OWNED = (
	"erpnext/healthbuk*.py",
	"erpnext/setup/doctype/facility_module/*",
	"erpnext/patches/v17_0/setup_healthbuk_tenancy.py",
	"erpnext/patches/v17_0/align_healthbuk_facility_setup.py",
	"erpnext/tests/test_healthbuk_*.py",
	"erpnext/public/images/healthbuk-*",
	"erpnext/public/js/healthbuk_*",
	"erpnext/public/css/healthbuk-*",
)

SHARED_ARCHITECTURE = (
	"erpnext/hooks.py",
	"erpnext/setup/doctype/company/*",
	"erpnext/stock/doctype/price_list/price_list.json",
	"erpnext/stock/doctype/company_restriction/company_restriction.py",
	"erpnext/startup/boot.py",
	"erpnext/setup/setup_wizard/*",
	"erpnext/setup/install.py",
	"erpnext/patches.txt",
	"erpnext/setup/doctype/branch/*",
	"erpnext/setup/doctype/designation/*",
	"erpnext/setup/doctype/holiday_list/*",
	"erpnext/translations/*",
	"erpnext/public/*",
)

MENU_WORKSPACE_PARTS = (
	"workspace",
	"sidebar",
	"desktop_icon",
	"/report/",
	"dashboard",
	"number_card",
	"chart",
	"/page/",
)


def run(args: list[str], check: bool = True) -> subprocess.CompletedProcess:
	proc = subprocess.run(args, text=True, capture_output=True)
	if check and proc.returncode != 0:
		raise RuntimeError(
			f"Command failed: {' '.join(args)}\n{proc.stdout}\n{proc.stderr}".strip()
		)
	return proc


def git(*args: str, check: bool = True) -> str:
	return run(["git", *args], check=check).stdout.strip()


def resolve(ref: str) -> str | None:
	proc = run(["git", "rev-parse", "--verify", "--quiet", ref], check=False)
	if proc.returncode != 0:
		return None
	return proc.stdout.strip()


def matches(path: str, patterns: tuple[str, ...]) -> bool:
	return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def classify_path(path: str) -> str:
	if matches(path, HEALTHBUK_OWNED):
		return "HealthBuk-owned files"
	if matches(path, SHARED_ARCHITECTURE):
		return "Shared architecture files"
	if path.startswith("erpnext/patches/") or path.endswith(".json"):
		return "Schema / patches / DocType JSON"
	if any(part in path.lower() for part in MENU_WORKSPACE_PARTS):
		return "Menus / workspaces / reports / pages"
	if path.startswith("erpnext/tests/") or "/test_" in path or path.endswith("_test.py"):
		return "Tests"
	if path.endswith((".js", ".css", ".html", ".vue", ".scss")):
		return "Frontend / JS / CSS"
	if path.endswith((".py",)):
		if any(
			key in path
			for key in (
				"boot",
				"setup_wizard",
				"install",
				"permissions",
				"api/",
				"handler.py",
				"document.py",
			)
		):
			return "Shared architecture files"
		return "Upstream Python"
	return "Other upstream files"


def fetch_for_refs(refs: list[str]) -> None:
	remotes: dict[str, set[str]] = {}
	for ref in refs:
		if "/" not in ref:
			continue
		remote, branch = ref.split("/", 1)
		if remote in ("origin", "upstream"):
			remotes.setdefault(remote, set()).add(branch)
	for remote, branches in sorted(remotes.items()):
		print(f"Fetching {remote}: {', '.join(sorted(branches))} ...")
		proc = run(["git", "fetch", remote, *sorted(branches), "--prune"], check=False)
		if proc.returncode != 0:
			print(f"  warning: fetch failed for {remote}: {proc.stderr.strip()}")


def merge_conflicts(target: str, source: str) -> tuple[str, list[str]]:
	proc = run(["git", "merge-tree", "--write-tree", "--name-only", target, source], check=False)
	if proc.returncode == 0:
		return "clean", []
	if proc.returncode not in (0, 1):
		return f"unknown (merge-tree exit {proc.returncode})", []
	lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
	# Drop the tree OID at the top when present and informational lines.
	conflicts = []
	for line in lines:
		if len(line) >= 40 and all(c in "0123456789abcdef" for c in line[:40]) and len(line) == 40:
			continue
		if line.startswith(("Auto-merging", "CONFLICT", "hint:", "warning:")):
			if line.startswith("CONFLICT") or "conflict" in line.lower():
				conflicts.append(line)
			continue
		conflicts.append(line)
	return "conflicts", conflicts


def main() -> int:
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--target", default="origin/main", help="Target ref (default: origin/main)")
	parser.add_argument(
		"--source", default="origin/develop", help="Source ref (default: origin/develop)"
	)
	parser.add_argument(
		"--upstream", default="upstream/develop", help="Upstream ref to compare (default: upstream/develop)"
	)
	parser.add_argument("--fetch", action="store_true", help="Fetch target/source/upstream first")
	parser.add_argument(
		"--require-clean", action="store_true", help="Exit non-zero when working tree is dirty"
	)
	parser.add_argument("--limit", type=int, default=30, help="Max paths to show per group")
	args = parser.parse_args()

	try:
		run(["git", "rev-parse", "--is-inside-work-tree"])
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
		if args.require_clean:
			return 2
	else:
		print("Working tree is clean.")

	print(f"Current branch: {git('branch', '--show-current') or '(detached)'}")

	if args.fetch:
		fetch_for_refs([args.target, args.source, args.upstream])

	target_sha = resolve(args.target)
	source_sha = resolve(args.source)
	upstream_sha = resolve(args.upstream)
	if not target_sha:
		print(f"Target ref not found: {args.target}")
		return 2
	if not source_sha:
		print(f"Source ref not found: {args.source}")
		return 2

	print()
	print("Refs:")
	print(f"  target   {args.target} = {target_sha}")
	print(f"  source   {args.source} = {source_sha}")
	if upstream_sha:
		print(f"  upstream {args.upstream} = {upstream_sha}")
	else:
		print(f"  upstream {args.upstream} = (not found)")

	if upstream_sha and upstream_sha != source_sha:
		ahead = git("rev-list", "--count", f"{source_sha}..{upstream_sha}", check=False)
		behind = git("rev-list", "--count", f"{upstream_sha}..{source_sha}", check=False)
		print(
			f"  Note: {args.upstream} is {ahead or '?'} commit(s) ahead and "
			f"{behind or '?'} behind {args.source}."
		)
		if ahead and ahead != "0":
			print(f"  Consider --source {args.upstream} or refresh {args.source} first.")
	else:
		print(f"  {args.upstream} matches {args.source}.")

	base_proc = run(["git", "merge-base", target_sha, source_sha], check=False)
	if base_proc.returncode != 0:
		print("No merge base found between target and source.")
		return 2
	base_sha = base_proc.stdout.strip()
	print(f"  merge-base = {base_sha}")

	commit_count = git("rev-list", "--count", f"{base_sha}..{source_sha}")
	print(f"\nIncoming commits from source since merge-base: {commit_count}")

	status_out = git("diff", "--name-status", f"{base_sha}..{source_sha}")
	changed = [line for line in status_out.splitlines() if line.strip()]
	print(f"Changed files in source delta: {len(changed)}")

	groups: dict[str, list[str]] = {}
	for line in changed:
		parts = line.split("\t")
		status = parts[0]
		path = parts[-1]
		groups.setdefault(classify_path(path), []).append(f"{status}\t{path}")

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
	if conflicts:
		for item in conflicts[: args.limit]:
			print(f"  {item}")
		if len(conflicts) > args.limit:
			print(f"  ... and {len(conflicts) - args.limit} more")
		print("Review conflicts using references/conflict-playbook.md before resolving.")

	print("\nNext steps:")
	print("  1. Review the groups above and read references/architecture-invariants.md.")
	print("  2. Create sync/develop-to-main-YYYYMMDD from origin/main.")
	print("  3. Merge the chosen source with --no-ff --no-commit.")
	print("  4. Apply conflict/classification playbooks and run verification.")
	print("  5. Open a PR targeting main; do not push directly to main.")
	return 0


if __name__ == "__main__":
	sys.exit(main())
