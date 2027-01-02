#!/usr/bin/env python3
"""Keep the CashBuk upstream-sync skill inventory in sync with main-app.

Compares the CashBuk target branch against the merge-base with upstream
ERPNext, finds fork-only files and heavily customized upstream files, and
refreshes the PROTECTED, STOP_AND_ASK and MARKERS lists in
skills/cashbuk-upstream-sync/scripts/upstream_delta.py plus the auto-tracked
inventory block in references/protected-files.md.

Exit codes: 0 = clean or applied, 2 = usage/git error,
3 = --check found unlisted paths, missing markers or doc drift.
"""

from __future__ import annotations

import argparse
import fnmatch
import importlib.util
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path


DEFAULT_TARGET = "origin/main-app"
DEFAULT_SOURCE = "upstream/develop"
DEFAULT_HEAVY_LINES = 25

SYNC_DIR = "skills/cashbuk-upstream-sync"
DELTA_SCRIPT = f"{SYNC_DIR}/scripts/upstream_delta.py"
PROTECTED_DOC = f"{SYNC_DIR}/references/protected-files.md"

IGNORE_PATTERNS = (
	"erpnext/public/dist/*",
	"islands/yarn.lock",
	"yarn.lock",
	"package-lock.json",
	"*.lock",
	"*.map",
	"node_modules/*",
)

CODE_EXTENSIONS = {".py", ".js", ".ts", ".vue", ".sh", ".ps1"}

BLOCK_START = "<!-- cashbuk-sync-refresh:start -->"
BLOCK_END = "<!-- cashbuk-sync-refresh:end -->"
BLOCK_RE = re.compile(
	re.escape(BLOCK_START) + r".*?" + re.escape(BLOCK_END) + r"\n?",
	re.DOTALL,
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


def path_exists(ref: str, path: str) -> bool:
	return run(["git", "cat-file", "-e", f"{ref}:{path}"], check=False).returncode == 0


def read_ref_file(ref: str, path: str) -> str | None:
	proc = run(["git", "show", f"{ref}:{path}"], check=False)
	if proc.returncode != 0:
		return None
	return proc.stdout


def matches(path: str, patterns: tuple[str, ...] | list[str]) -> bool:
	return any(fnmatch.fnmatch(path, pattern) for pattern in patterns)


def load_delta_module(repo: Path):
	module_path = repo / DELTA_SCRIPT
	if not module_path.exists():
		raise RuntimeError(f"Sync skill script not found: {module_path}")
	spec = importlib.util.spec_from_file_location("cashbuk_upstream_delta", module_path)
	if spec is None or spec.loader is None:
		raise RuntimeError(f"Cannot load {module_path}")
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


def missing_ancestor_pattern(path: str, source_sha: str) -> str | None:
	"""Return `dir/*` for the highest ancestor directory absent from upstream."""
	parts = Path(path).parts
	for index in range(1, len(parts)):
		directory = "/".join(parts[:index])
		if not path_exists(source_sha, directory):
			return f"{directory}/*"
	return None


def diff_numstat(base: str, target: str, path: str) -> tuple[int, int]:
	proc = run(
		["git", "diff", "--numstat", "--no-renames", base, target, "--", path],
		check=False,
	)
	if proc.returncode != 0 or not proc.stdout.strip():
		return 0, 0
	added, deleted, _ = proc.stdout.strip().splitlines()[0].split("\t", 2)
	return (0 if added == "-" else int(added)), (0 if deleted == "-" else int(deleted))


def added_symbols(base: str, target: str, path: str, source_sha: str) -> list[str]:
	proc = run(
		["git", "diff", "-U0", "--no-color", "--no-renames", base, target, "--", path],
		check=False,
	)
	if proc.returncode != 0:
		return []
	candidates: list[str] = []
	for line in proc.stdout.splitlines():
		if not line.startswith("+") or line.startswith("+++"):
			continue
		content = line[1:]
		symbol = None
		match = re.match(r"\s*(?:async\s+)?def\s+(\w+)\s*\(", content)
		if match:
			symbol = f"def {match.group(1)}"
		else:
			match = re.match(r"\s*class\s+(\w+)\b", content)
			if match:
				symbol = f"class {match.group(1)}"
			else:
				match = re.match(r"\s*function\s+(\w+)\s*\(", content)
				if match:
					symbol = f"function {match.group(1)}"
				else:
					match = re.match(r"\s*([A-Z][A-Z0-9_]{3,})\s*=", content)
					if match:
						symbol = match.group(1)
		if symbol and symbol not in candidates:
			candidates.append(symbol)

	source_text = read_ref_file(source_sha, path)
	if source_text is not None:
		candidates = [symbol for symbol in candidates if symbol not in source_text]
	return candidates[:3]


@dataclass
class PathInfo:
	path: str
	status: str
	added: int
	deleted: int
	fork_only: bool
	protected: bool
	stop: bool
	heavy: bool
	stop_candidate: bool

	@property
	def lines_changed(self) -> int:
		return self.added + self.deleted

	@property
	def diff_label(self) -> str:
		if self.added == 0 and self.deleted == 0:
			return "binary"
		return f"+{self.added}/-{self.deleted}"


def collect_fork_paths(
	base: str, target: str, source: str, module, heavy_lines: int
) -> list[PathInfo]:
	proc = run(
		["git", "diff", "--name-status", "--no-renames", f"{base}..{target}"],
		check=False,
	)
	if proc.returncode != 0:
		raise RuntimeError(proc.stderr.strip() or "git diff failed")
	changed: list[tuple[str, str]] = []
	for line in proc.stdout.splitlines():
		if not line.strip():
			continue
		status, path = line.split("\t", 1)
		changed.append((status[0], path))

	infos: list[PathInfo] = []
	for status, path in changed:
		if status == "D" or matches(path, IGNORE_PATTERNS):
			continue
		if not path_exists(target, path):
			continue
		added, deleted = diff_numstat(base, target, path)
		fork_only = not path_exists(source, path)
		lines_changed = added + deleted
		heavy = (not fork_only) and lines_changed >= heavy_lines
		under_erpnext = path.startswith("erpnext/")
		code = Path(path).suffix.lower() in CODE_EXTENSIONS
		stop_candidate = heavy or (
			fork_only and under_erpnext and code and lines_changed >= heavy_lines
		)
		infos.append(
			PathInfo(
				path=path,
				status=status,
				added=added,
				deleted=deleted,
				fork_only=fork_only,
				protected=matches(path, module.PROTECTED),
				stop=matches(path, module.STOP_AND_ASK),
				heavy=heavy,
				stop_candidate=stop_candidate,
			)
		)
	return sorted(infos, key=lambda item: item.path)


def build_additions(
	infos: list[PathInfo],
	source_sha: str,
	module,
	base: str,
	target: str,
):
	protect_patterns = list(module.PROTECTED)
	stop_patterns = list(module.STOP_AND_ASK)
	existing_marker_paths = {path for path, _, _ in module.MARKERS}
	existing_markers = set(module.MARKERS)

	new_protect: list[str] = []
	new_stop: list[str] = []
	new_markers: list[tuple[str, str | None, str]] = []
	missing_markers: list[str] = []
	marker_warnings: list[str] = []

	for info in infos:
		originally_protected = matches(info.path, module.PROTECTED)
		if not matches(info.path, protect_patterns):
			pattern = None
			if info.fork_only:
				pattern = missing_ancestor_pattern(info.path, source_sha)
			pattern = pattern or info.path
			if pattern not in new_protect:
				new_protect.append(pattern)
			protect_patterns.append(pattern)

		if info.stop_candidate and not matches(info.path, stop_patterns):
			pattern = None
			if info.fork_only:
				pattern = missing_ancestor_pattern(info.path, source_sha)
			pattern = pattern or info.path
			if not matches(info.path, stop_patterns):
				if pattern not in new_stop:
					new_stop.append(pattern)
				stop_patterns.append(pattern)

		if info.fork_only and not originally_protected and info.path not in existing_marker_paths:
			label = f"{Path(info.path).name} (CashBuk)"
			marker = (info.path, None, label)
			if marker not in existing_markers:
				new_markers.append(marker)
				existing_markers.add(marker)
				existing_marker_paths.add(info.path)
		elif info.heavy and not info.fork_only and info.path not in existing_marker_paths:
			symbols = added_symbols(base, target, info.path, source_sha)
			if not symbols:
				marker_warnings.append(
					f"{info.path}: heavily customized but no safe marker symbol detected"
				)
				continue
			for symbol in symbols:
				needle = symbol if not symbol.startswith(("def ", "class ", "function ")) else symbol
				label = f"{Path(info.path).name} {symbol}"
				marker = (info.path, needle, label)
				if marker not in existing_markers:
					new_markers.append(marker)
					existing_markers.add(marker)
			existing_marker_paths.add(info.path)

	return new_protect, new_stop, new_markers, missing_markers, marker_warnings


def doc_has_path(prose: str, path: str) -> bool:
	if path in prose:
		return True
	name = Path(path).name
	return name in prose


def render_doc_block(
	infos: list[PathInfo],
	protect_patterns: list[str],
	stop_patterns: list[str],
	prose: str,
) -> str:
	rows = []
	for info in infos:
		if info.path == PROTECTED_DOC or matches(info.path, IGNORE_PATTERNS):
			continue
		if doc_has_path(prose, info.path):
			continue
		tags = []
		if matches(info.path, protect_patterns):
			tags.append("PROTECTED")
		if matches(info.path, stop_patterns):
			tags.append("STOP-AND-ASK")
		if info.heavy:
			tags.append(f"heavy ({info.lines_changed} lines)")
		if info.fork_only:
			tags.append("fork-only")
		rows.append(
			f"| `{info.path}` | {info.status} | {info.diff_label} | {', '.join(tags) or '-'} |"
		)
	if not rows:
		return ""
	return "\n".join(
		[
			BLOCK_START,
			"## Auto-tracked CashBuk paths",
			"",
			"Detected against the upstream merge-base by the `cashbuk-upstream-sync-refresh` skill.",
			"Keep these listed when new CashBuk files or heavy customizations land.",
			"",
			"| Path | Change | Fork diff | Review |",
			"| --- | --- | --- | --- |",
			*rows,
			BLOCK_END,
		]
	)


def insert_into_tuple(text: str, name: str, entries: list[str]) -> str:
	if not entries:
		return text
	pattern = re.compile(rf"^{re.escape(name)} = \(\n", re.MULTILINE)
	match = pattern.search(text)
	if not match:
		raise RuntimeError(f"Could not find {name} = ( in {DELTA_SCRIPT}")
	close = re.search(r"^\)\n", text[match.end() :], re.MULTILINE)
	if not close:
		raise RuntimeError(f"Could not find closing ) for {name} in {DELTA_SCRIPT}")
	position = match.end() + close.start()
	addition = "".join(f"\t{entry},\n" for entry in entries)
	return text[:position] + addition + text[position:]


def apply_updates(
	repo: Path,
	module,
	base: str,
	target: str,
	source_sha: str,
	infos: list[PathInfo],
	new_protect: list[str],
	new_stop: list[str],
	new_markers: list[tuple[str, str | None, str]],
):
	delta_path = repo / DELTA_SCRIPT
	delta_text = delta_path.read_text(encoding="utf-8")

	protect_entries = [json.dumps(pattern) for pattern in new_protect]
	stop_entries = [json.dumps(pattern) for pattern in new_stop]
	marker_entries = [
		(
			f"({json.dumps(path)}, "
			f"{'None' if needle is None else json.dumps(needle)}, "
			f"{json.dumps(label)})"
		)
		for path, needle, label in new_markers
	]

	new_delta_text = delta_text
	new_delta_text = insert_into_tuple(new_delta_text, "PROTECTED", protect_entries)
	new_delta_text = insert_into_tuple(new_delta_text, "STOP_AND_ASK", stop_entries)
	new_delta_text = insert_into_tuple(new_delta_text, "MARKERS", marker_entries)

	if new_delta_text != delta_text:
		delta_path.write_text(new_delta_text, encoding="utf-8")

	protect_patterns = list(module.PROTECTED) + new_protect
	stop_patterns = list(module.STOP_AND_ASK) + new_stop

	doc_path = repo / PROTECTED_DOC
	doc_text = doc_path.read_text(encoding="utf-8")
	prose = BLOCK_RE.sub("", doc_text)
	prose = re.sub(r"\n{3,}$", "\n", prose.rstrip()) + "\n"
	block = render_doc_block(infos, protect_patterns, stop_patterns, prose)
	new_doc_text = prose
	if block:
		new_doc_text = prose.rstrip() + "\n\n" + block + "\n"
	if new_doc_text != doc_text:
		doc_path.write_text(new_doc_text, encoding="utf-8")


def main() -> int:
	parser = argparse.ArgumentParser(
		description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
	)
	parser.add_argument("--target", default=DEFAULT_TARGET, help=f"Target ref (default: {DEFAULT_TARGET})")
	parser.add_argument(
		"--source",
		default=DEFAULT_SOURCE,
		help=f"Upstream source ref (default: {DEFAULT_SOURCE})",
	)
	parser.add_argument("--no-fetch", action="store_true", help="Skip git fetch --all --prune")
	parser.add_argument(
		"--heavy-lines",
		type=int,
		default=DEFAULT_HEAVY_LINES,
		help=f"Changed lines to treat a modified upstream file as heavy (default: {DEFAULT_HEAVY_LINES})",
	)
	parser.add_argument("--apply", action="store_true", help="Update the sync skill files")
	parser.add_argument("--check", action="store_true", help="Exit 3 if the sync skill needs a refresh")
	args = parser.parse_args()

	try:
		repo = Path(git("rev-parse", "--show-toplevel"))
	except RuntimeError as exc:
		print(str(exc))
		return 2

	if args.apply and args.check:
		print("Use either --apply or --check, not both.")
		return 2

	if not args.no_fetch:
		proc = run(["git", "fetch", "--all", "--prune"], check=False)
		if proc.returncode != 0:
			print(f"warning: fetch exited {proc.returncode}: {proc.stderr.strip()}")

	target_sha = resolve(args.target)
	source_sha = resolve(args.source)
	if not target_sha:
		print(f"Target ref not found: {args.target}")
		return 2
	if not source_sha:
		print(f"Source ref not found: {args.source}")
		print("Add the upstream remote and fetch it: git remote add upstream https://github.com/frappe/erpnext.git")
		return 2

	base_proc = run(["git", "merge-base", target_sha, source_sha], check=False)
	if base_proc.returncode != 0 or not base_proc.stdout.strip():
		print("No merge base found between target and source.")
		return 2
	base_sha = base_proc.stdout.strip()

	try:
		module = load_delta_module(repo)
		infos = collect_fork_paths(base_sha, target_sha, source_sha, module, args.heavy_lines)
	except RuntimeError as exc:
		print(str(exc))
		return 2

	new_protect, new_stop, new_markers, missing_markers, marker_warnings = build_additions(
		infos, source_sha, module, base_sha, target_sha
	)

	protect_patterns_after = list(module.PROTECTED) + new_protect
	stop_patterns_after = list(module.STOP_AND_ASK) + new_stop

	doc_path = repo / PROTECTED_DOC
	doc_text = doc_path.read_text(encoding="utf-8")
	prose = BLOCK_RE.sub("", doc_text)
	expected_block = render_doc_block(infos, protect_patterns_after, stop_patterns_after, prose)
	existing_match = BLOCK_RE.search(doc_text)
	existing_block = existing_match.group(0).strip() if existing_match else ""
	doc_drift = existing_block != expected_block.strip()

	new_fork = [info for info in infos if info.fork_only]
	modified = [info for info in infos if not info.fork_only]
	heavy = [info for info in infos if info.heavy]

	print("CashBuk upstream-sync skill refresh")
	print(f"  target:     {args.target} = {target_sha[:12]}")
	print(f"  source:     {args.source} = {source_sha[:12]}")
	print(f"  merge-base: {base_sha[:12]}")
	print(
		f"  fork-touched paths: {len(infos)} "
		f"({len(new_fork)} fork-only, {len(modified)} modified upstream, {len(heavy)} heavy)"
	)

	findings: list[str] = []

	if new_protect:
		print(f"\nUnlisted PROTECTED paths ({len(new_protect)}):")
		for pattern in new_protect:
			print(f"  + {pattern}")
		findings.append(f"{len(new_protect)} path(s) missing from PROTECTED")
	else:
		print("\nPROTECTED: all fork-touched paths are covered.")

	if new_stop:
		print(f"\nUnlisted STOP_AND_ASK paths ({len(new_stop)}):")
		for pattern in new_stop:
			print(f"  + {pattern}")
		findings.append(f"{len(new_stop)} path(s) missing from STOP_AND_ASK")
	else:
		print("STOP_AND_ASK: all heavy/fork-only code paths are covered.")

	if new_markers:
		print(f"\nNew MARKERS ({len(new_markers)}):")
		for path, needle, label in new_markers:
			print(f"  + {path}: {needle if needle is not None else '(exists)'} [{label}]")
		findings.append(f"{len(new_markers)} marker(s) missing from MARKERS")
	else:
		print("MARKERS: no new marker candidates.")

	if marker_warnings:
		print("\nMarker warnings:")
		for warning in marker_warnings:
			print(f"  ! {warning}")

	if doc_drift:
		print("\nDoc drift: references/protected-files.md auto-tracked block is out of date.")
		findings.append("protected-files.md needs refresh")

	if args.apply:
		apply_updates(
			repo, module, base_sha, target_sha, source_sha, infos,
			new_protect, new_stop, new_markers,
		)
		print("\nApplied updates to the sync skill.")
		print("Review git diff and add prose for any new customized logic in references/protected-files.md.")
		return 0

	print("\nVerdict:")
	if findings:
		for finding in findings:
			print(f"  NEEDS UPDATE: {finding}")
		if args.check:
			return 3
		print("Run with --apply to update the sync skill, then review the diff.")
		return 0
	print("  OK: the sync skill inventory is current.")
	return 0


if __name__ == "__main__":
	sys.exit(main())
