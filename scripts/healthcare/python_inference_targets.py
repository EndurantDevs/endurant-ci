"""Fail-closed tracked and added-file target discovery for healthcare ty inference."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

_FULL_SHA = re.compile(r"[0-9a-f]{40}\Z")
_REGULAR_FILE_MODES = frozenset({"100644", "100755"})
_PRODUCT_ROOT_PREFIXES = (
    "api/",
    "db/",
    "process/",
    "public_evidence/",
    "service/",
    "scripts/",
    "support/",
)


def _is_product_python_path(path: str) -> bool:
    if not path.endswith((".py", ".pyi")):
        return False
    return path == "main.py" or path.startswith(_PRODUCT_ROOT_PREFIXES)


def _verify_regular_worktree_file(repo_root: Path, path: str) -> None:
    target = repo_root / path
    if target.is_symlink() or not target.is_file():
        raise ValueError(f"Python inference target is missing or a symlink: {path}")
    if not target.resolve().is_relative_to(repo_root):
        raise ValueError(f"Python inference target escapes repository root: {path}")


def _tracked_package_files(repo_root: Path, package: str) -> list[str]:
    package_path = repo_root / package
    if package_path.is_symlink():
        raise ValueError(f"Python inference package target must not be a symlink: {package}")
    output = subprocess.check_output(
        ["git", "ls-files", "--stage", "-z", "--", package],
        cwd=repo_root,
    )
    files: list[str] = []
    for entry in output.split(b"\0"):
        if not entry:
            continue
        meta, sep, raw_path = entry.partition(b"\t")
        if not sep:
            raise RuntimeError("git ls-files returned malformed stage entry")
        mode = meta.decode("ascii").split(" ", 1)[0]
        path = os.fsdecode(raw_path)
        if not path.endswith((".py", ".pyi")):
            continue
        if mode not in _REGULAR_FILE_MODES:
            raise ValueError(
                f"Python inference package target contains non-regular path ({mode}): {path}"
            )
        _verify_regular_worktree_file(repo_root, path)
        files.append(path)
    return sorted(dict.fromkeys(files))


def discover_package_targets(
    repo_root: Path,
    required_packages: list[str],
    optional_packages: list[str],
) -> list[str]:
    """Return tracked regular Python files for all enrolled inference packages."""
    resolved_root = repo_root.resolve()
    targets: list[str] = []
    for package in required_packages:
        package_path = resolved_root / package
        if package_path.is_symlink() or not package_path.is_dir():
            raise ValueError(f"Python inference package target is missing: {package}")
        files = _tracked_package_files(resolved_root, package)
        if not files:
            raise ValueError(f"Python inference package target has no tracked Python files: {package}")
        targets.extend(files)
    for package in optional_packages:
        package_path = resolved_root / package
        if package_path.is_symlink():
            raise ValueError(f"Python inference package target must not be a symlink: {package}")
        if not package_path.exists():
            continue
        if not package_path.is_dir():
            raise ValueError(f"Python inference package target is not a directory: {package}")
        files = _tracked_package_files(resolved_root, package)
        if not files:
            raise ValueError(f"Python inference package target has no tracked Python files: {package}")
        targets.extend(files)
    return list(dict.fromkeys(targets))


def discover_added_targets(repo_root: Path, base_sha: str) -> list[str]:
    """Return verified regular product Python files added or type-changed since base_sha."""
    resolved_root = repo_root.resolve()
    if not _FULL_SHA.fullmatch(base_sha):
        raise ValueError(
            f"BASE_SHA must be a full lowercase commit SHA for added-file inference: {base_sha}"
        )
    verify = subprocess.run(
        ["git", "rev-parse", "--verify", f"{base_sha}^{{commit}}"],
        cwd=resolved_root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if verify.returncode:
        raise ValueError(f"BASE_SHA commit is unavailable for added-file inference: {base_sha}")
    ancestor = subprocess.run(
        ["git", "merge-base", "--is-ancestor", base_sha, "HEAD"],
        cwd=resolved_root,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if ancestor.returncode:
        raise ValueError(f"BASE_SHA must be an ancestor of HEAD for added-file inference: {base_sha}")

    raw = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-renames",
            "--diff-filter=AT",
            "--raw",
            "--abbrev=40",
            "-z",
            f"{base_sha}..HEAD",
            "--",
            "*.py",
            "*.pyi",
        ],
        cwd=resolved_root,
    )
    tokens = [token for token in raw.split(b"\0") if token]
    if len(tokens) % 2 != 0:
        raise RuntimeError("git diff --raw returned unpaired entries")
    targets: list[str] = []
    for index in range(0, len(tokens), 2):
        header = tokens[index].decode("ascii")
        path = os.fsdecode(tokens[index + 1])
        if not _is_product_python_path(path):
            continue
        fields = header.lstrip(":").split()
        if len(fields) < 5:
            raise RuntimeError(f"git diff --raw returned malformed header: {header}")
        new_mode = fields[1]
        if new_mode not in _REGULAR_FILE_MODES:
            raise ValueError(
                f"Added or type-changed Python inference target has non-regular mode ({new_mode}): {path}"
            )
        _verify_regular_worktree_file(resolved_root, path)
        targets.append(path)
    return list(dict.fromkeys(targets))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    packages_parser = subparsers.add_parser("packages")
    packages_parser.add_argument("--required", action="append", default=[])
    packages_parser.add_argument("--optional", action="append", default=[])

    added_parser = subparsers.add_parser("added")
    added_parser.add_argument("--base", required=True)

    args = parser.parse_args(argv)
    try:
        if args.command == "packages":
            paths = discover_package_targets(Path.cwd(), args.required, args.optional)
        else:
            paths = discover_added_targets(Path.cwd(), args.base)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    for path in paths:
        sys.stdout.buffer.write(os.fsencode(path) + b"\0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
