"""Enforce new Ruff diagnostics and formatting/import order on changed Python files."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tomllib
from collections import Counter
from pathlib import Path
from typing import Any

_FULL_SHA = re.compile(r"[0-9a-f]{40}\Z")
_RUFF_CONFIG_NAMES = frozenset({".ruff.toml", "ruff.toml", "pyproject.toml"})
_FILE_LEVEL_DIAGNOSTIC_CODES = frozenset({"I001"})
_MAX_LOG_VALUE_BYTES = 500
_APPROVED_RUFF_CONFIG_BASELINES = frozenset(
    {
        (
            "EndurantDevs/healthcare-mrf-api",
            "107ec8a4f6f54ca215fd8f087f136d2ae8419712",
            "1781395447e0560fe27d20e4221a5858acbe7c0bd85604f23620e220d530a4a4",
            "pyproject.toml",
            "f9a8c2651f848736615566fed30132858863476b24e95f21c0dd90d54191277b",
        ),
        (
            "EndurantDevs/healthcare-mrf-api",
            "107ec8a4f6f54ca215fd8f087f136d2ae8419712",
            "17f7da45c1c20cc91466ddb5814ce59804eb44de9203ecbcad337af55c431423",
            "pyproject.toml",
            "f9a8c2651f848736615566fed30132858863476b24e95f21c0dd90d54191277b",
        ),
        (
            "EndurantDevs/healthcare-mrf-api",
            "107ec8a4f6f54ca215fd8f087f136d2ae8419712",
            "86fed94f6ad4cd4f7258610bb08518f5d03b93a85ab72529311bd3b84baadc34",
            "pyproject.toml",
            "f9a8c2651f848736615566fed30132858863476b24e95f21c0dd90d54191277b",
        ),
        (
            "EndurantDevs/healthcare-mrf-api",
            "107ec8a4f6f54ca215fd8f087f136d2ae8419712",
            "720f2b4f4dfd9b625cfbe4daeac454833af05568a1a0ad7883aec61ab011c241",
            "pyproject.toml",
            "f9a8c2651f848736615566fed30132858863476b24e95f21c0dd90d54191277b",
        ),
        (
            "EndurantDevs/healthcare-mrf-api",
            "107ec8a4f6f54ca215fd8f087f136d2ae8419712",
            "2ed49cef339ff8390c2a211c1bcc9ebf880789855955d65223527f26571b3ab5",
            "pyproject.toml",
            "f9a8c2651f848736615566fed30132858863476b24e95f21c0dd90d54191277b",
        ),
    }
)


def _exact_commit(revision: str) -> str:
    """Resolve one caller-supplied full SHA to an immutable commit identity."""

    if not _FULL_SHA.fullmatch(revision):
        raise ValueError("the comparison base must be a full lowercase commit SHA")
    resolved = subprocess.check_output(
        ["git", "rev-parse", "--verify", f"{revision}^{{commit}}"]
    )
    commit = resolved.decode("ascii").strip()
    if not _FULL_SHA.fullmatch(commit):
        raise RuntimeError(
            "Git did not resolve the comparison base to a full commit SHA"
        )
    return commit


def _head_commit() -> str:
    """Snapshot HEAD once so all Git reads share the same immutable source tree."""

    resolved = subprocess.check_output(
        ["git", "rev-parse", "--verify", "HEAD^{commit}"]
    )
    commit = resolved.decode("ascii").strip()
    if not _FULL_SHA.fullmatch(commit):
        raise RuntimeError("Git did not resolve HEAD to a full commit SHA")
    return commit


def _require_base_ancestor(base: str, head: str) -> None:
    """Reject comparison ranges that would make the inherited lint baseline ambiguous."""

    completed = subprocess.run(
        ["git", "merge-base", "--is-ancestor", base, head],
        check=False,
        capture_output=True,
    )
    if completed.returncode:
        raise ValueError("the comparison base must be an ancestor of HEAD")


def changed_python_files(base: str, head: str, diff_filter: str) -> list[str]:
    """Return NUL-delimited Python paths for one exact, no-rename comparison range."""

    changed = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-renames",
            f"--diff-filter={diff_filter}",
            "--name-only",
            "-z",
            f"{base}..{head}",
            "--",
            "*.py",
            "*.pyi",
        ]
    )
    return [os.fsdecode(path) for path in changed.split(b"\0") if path]


def _changed_paths(base: str, head: str) -> list[str]:
    """Return every changed path so Ruff configuration changes cannot alter their own gate."""

    changed = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-renames",
            "--name-only",
            "-z",
            f"{base}..{head}",
        ]
    )
    return [os.fsdecode(path) for path in changed.split(b"\0") if path]


def _python_change_digest(base: str, head: str) -> str:
    """Bind an approved baseline to exact Python paths, modes, and blobs."""

    changed = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-renames",
            "--raw",
            "--abbrev=40",
            "-z",
            f"{base}..{head}",
            "--",
            "*.py",
            "*.pyi",
        ]
    )
    return hashlib.sha256(changed).hexdigest()


def _source_at_revision(revision: str, path: str) -> bytes:
    """Read one tracked source blob without following a worktree path or symlink."""

    return subprocess.check_output(["git", "show", f"{revision}:{path}"])


def _source_if_present(revision: str, path: str) -> bytes | None:
    """Read a tracked blob when it exists at a revision, including additions and deletions."""

    listing = subprocess.check_output(["git", "ls-tree", "-z", revision, "--", path])
    if not listing:
        return None
    return _source_at_revision(revision, path)


def _ruff_pyproject_settings(content: bytes | None) -> dict | None:
    """Parse one pyproject blob so quoted TOML keys cannot bypass the policy guard."""

    if content is None:
        return None
    try:
        document = tomllib.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise ValueError("changed pyproject.toml is not valid TOML") from error
    tool = document.get("tool")
    return tool.get("ruff") if isinstance(tool, dict) else None


def _has_ruff_pyproject_settings(content: bytes | None) -> bool:
    return _ruff_pyproject_settings(content) is not None


def _same_setting(before: Any, after: Any) -> bool:
    """Compare TOML values without treating true, 1 and 1.0 as interchangeable."""
    if type(before) is not type(after):
        return False
    if isinstance(before, dict):
        return before.keys() == after.keys() and all(
            _same_setting(value, after[key]) for key, value in before.items()
        )
    if isinstance(before, list):
        return len(before) == len(after) and all(
            _same_setting(left, right) for left, right in zip(before, after, strict=True)
        )
    return before == after


_REVIEWED_RUFF_LINT_UPDATES = (
    (
        {"select": ["E9", "F63", "F7", "F82"]},
        {
            "select": [
                "E9",
                "F",
                "W605",
                "B006",
                "B007",
                "B904",
                "ASYNC",
                "UP",
                "RUF100",
            ],
            "ignore": ["ASYNC109", "ASYNC240"],
        },
    ),
)


def _reviewed_ruff_version_update(before: dict | None, after: dict | None) -> bool:
    """Allow the reviewed tool upgrade without changing any lint configuration."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    previous, current = dict(before), dict(after)
    versions = (
        previous.pop("required-version", None),
        current.pop("required-version", None),
    )
    return (
        versions
        in (
            ("==0.16.6", "==0.16.8"),
            ("==0.16.8", "==0.16.10"),
            ("==0.16.8", "==0.17.6"),
            ("==0.16.10", "==0.17.6"),
            ("==0.17.6", "==0.17.7"),
            ("==0.17.6", "==0.17.8"),
            ("==0.17.7", "==0.17.8"),
        )
        and _same_setting(previous, current)
    )


def _reviewed_ruff_policy_update(before: dict | None, after: dict | None) -> bool:
    """Allow an exact reviewed Ruff lint rule expansion without altering other settings."""
    if not isinstance(before, dict) or not isinstance(after, dict):
        return False
    previous, current = dict(before), dict(after)
    previous_lint = previous.pop("lint", None)
    current_lint = current.pop("lint", None)
    if not isinstance(previous_lint, dict) or not isinstance(current_lint, dict):
        return False
    if not _same_setting(previous, current):
        return False
    previous_rest, current_rest = dict(previous_lint), dict(current_lint)
    previous_rules = {
        key: previous_rest.pop(key)
        for key in ("select", "ignore")
        if key in previous_rest
    }
    current_rules = {
        key: current_rest.pop(key)
        for key in ("select", "ignore")
        if key in current_rest
    }
    if not _same_setting(previous_rest, current_rest):
        return False
    return any(
        _same_setting(previous_rules, expected_before)
        and _same_setting(current_rules, expected_after)
        for expected_before, expected_after in _REVIEWED_RUFF_LINT_UPDATES
    )


def _reviewed_ruff_update(before: dict | None, after: dict | None) -> bool:
    """Allow only reviewed Ruff version upgrades or exact reviewed lint rule expansions."""
    return _reviewed_ruff_version_update(before, after) or _reviewed_ruff_policy_update(
        before, after
    )


def _ruff_configuration_changes(base: str, head: str) -> bool:
    """Identify changed Ruff policy files before running either side under HEAD policy."""

    for path in _changed_paths(base, head):
        name = path.rsplit("/", 1)[-1]
        if name not in _RUFF_CONFIG_NAMES:
            continue
        if name != "pyproject.toml":
            return True
        contents = (_source_if_present(base, path), _source_if_present(head, path))
        before, after = (_ruff_pyproject_settings(content) for content in contents)
        if not _same_setting(before, after) and not _reviewed_ruff_update(before, after):
            return True
    return False


def _approved_ruff_configuration_baseline(base: str, head: str) -> bool:
    """Admit one reviewed config with its exact inherited Python baseline."""

    changes = []
    for path in _changed_paths(base, head):
        name = path.rsplit("/", 1)[-1]
        if name not in _RUFF_CONFIG_NAMES:
            continue
        if name != "pyproject.toml":
            changes.append((path, None, None))
            continue
        before = _source_if_present(base, path)
        after = _source_if_present(head, path)
        if any(_has_ruff_pyproject_settings(content) for content in (before, after)):
            changes.append((path, before, after))
    if len(changes) != 1:
        return False
    path, before, after = changes[0]
    return (
        before is None
        and after is not None
        and (
            os.environ.get("SOURCE_REPOSITORY")
            or os.environ.get("GITHUB_REPOSITORY", ""),
            base,
            _python_change_digest(base, head),
            path,
            hashlib.sha256(after).hexdigest(),
        )
        in _APPROVED_RUFF_CONFIG_BASELINES
    )


def _assert_ruff_configuration_unchanged(base: str, head: str) -> bool:
    """Keep source-controlled Ruff settings from suppressing a change's new findings."""

    if not _ruff_configuration_changes(base, head):
        return False
    if not _approved_ruff_configuration_baseline(base, head):
        raise ValueError(
            "Ruff configuration changes require a dedicated shared CI update"
        )
    return True


def _ruff_json_diagnostics(
    ruff: str,
    path: str,
    source: bytes,
    *,
    select: str | None = None,
) -> list[dict[str, Any]]:
    """Lint supplied Git-blob bytes under the clean HEAD checkout's reviewed Ruff policy."""

    command = [ruff, "check", "--no-cache", "--force-exclude", "--output-format=json"]
    if select is not None:
        command.extend(["--select", select])
    command.extend(["--stdin-filename", path, "-"])
    completed = subprocess.run(
        command,
        check=False,
        input=source,
        capture_output=True,
    )
    if completed.stderr:
        sys.stderr.buffer.write(completed.stderr)
    if completed.returncode not in {0, 1}:
        raise subprocess.CalledProcessError(
            completed.returncode,
            command,
            output=completed.stdout,
            stderr=completed.stderr,
        )
    try:
        diagnostics = json.loads(completed.stdout)
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise RuntimeError("Ruff returned malformed JSON diagnostics") from exc
    if not isinstance(diagnostics, list) or any(
        not isinstance(item, dict) for item in diagnostics
    ):
        raise RuntimeError("Ruff returned malformed JSON diagnostics")
    if (completed.returncode == 0) != (not diagnostics):
        raise RuntimeError("Ruff returned an inconsistent diagnostic result")
    return diagnostics


def _diagnostic_identity(
    diagnostic: dict[str, Any], source: bytes
) -> tuple[str, str, bytes]:
    """Identify a finding by source lines, except count-only file-level diagnostics."""

    code = diagnostic.get("code")
    message = diagnostic.get("message")
    location = diagnostic.get("location")
    end_location = diagnostic.get("end_location")
    if not isinstance(code, str) or not isinstance(message, str):
        raise TypeError("Ruff returned a malformed diagnostic")
    if not isinstance(location, dict) or not isinstance(end_location, dict):
        raise TypeError("Ruff returned a malformed diagnostic")
    start_row = location.get("row")
    start_column = location.get("column")
    end_row = end_location.get("row")
    end_column = end_location.get("column")
    values = (start_row, start_column, end_row, end_column)
    if any(
        isinstance(value, bool) or not isinstance(value, int) or value < 1
        for value in values
    ):
        raise TypeError("Ruff returned a malformed diagnostic")
    if end_row < start_row or (end_row == start_row and end_column < start_column):
        raise ValueError("Ruff returned a malformed diagnostic")
    lines = source.splitlines(keepends=True)
    if start_row > len(lines) or end_row > len(lines):
        raise ValueError("Ruff returned a malformed diagnostic")
    if code in _FILE_LEVEL_DIAGNOSTIC_CODES:
        return code, message, b""
    return code, message, b"".join(lines[start_row - 1 : min(end_row, len(lines))])


def _new_diagnostics(
    current: list[dict[str, Any]],
    current_source: bytes,
    baseline: list[dict[str, Any]],
    baseline_source: bytes,
) -> list[dict[str, Any]]:
    """Return source-line findings absent from the inherited baseline, retaining duplicate counts."""

    baseline_identities = Counter(
        _diagnostic_identity(item, baseline_source) for item in baseline
    )
    new_items: list[dict[str, Any]] = []
    for item in current:
        identity = _diagnostic_identity(item, current_source)
        if baseline_identities[identity]:
            baseline_identities[identity] -= 1
            continue
        new_items.append(item)
    return new_items


def _log_safe(value: str) -> str:
    """Render a bounded diagnostic fragment without allowing path or message log injection."""

    escaped = value.encode("unicode_escape", errors="backslashreplace")
    if len(escaped) > _MAX_LOG_VALUE_BYTES:
        escaped = escaped[:_MAX_LOG_VALUE_BYTES] + b"..."
    return escaped.decode("ascii")


def _fail_for_new_diagnostics(
    ruff: str, path: str, diagnostics: list[dict[str, Any]]
) -> None:
    """Print only log-safe introduced diagnostics before failing the quality stage."""

    for diagnostic in diagnostics:
        location = diagnostic["location"]
        print(
            f"{_log_safe(path)}:{location['row']}:{location['column']}: "
            f"{_log_safe(diagnostic['code'])} {_log_safe(diagnostic['message'])}",
            file=sys.stderr,
        )
    raise subprocess.CalledProcessError(
        1, [ruff, "check", "--stdin-filename", path, "-"]
    )


def _check_modified_file(ruff: str, base: str, head: str, path: str) -> None:
    """Reject lint introduced by a modified blob while retaining its exact prior-debt baseline."""

    current_source = _source_at_revision(head, path)
    baseline_source = _source_at_revision(base, path)
    current = _ruff_json_diagnostics(ruff, path, current_source)
    baseline = _ruff_json_diagnostics(ruff, path, baseline_source)
    diagnostics = _new_diagnostics(current, current_source, baseline, baseline_source)
    if diagnostics:
        _fail_for_new_diagnostics(ruff, path, diagnostics)
    _check_source_style(ruff, path, current_source)


def _format_added_source(ruff: str, path: str, source: bytes) -> None:
    """Require an added blob to match the pinned Ruff formatter without reading its path."""

    command = [
        ruff,
        "format",
        "--check",
        "--no-cache",
        "--force-exclude",
        "--stdin-filename",
        path,
        "-",
    ]
    completed = subprocess.run(
        command,
        check=False,
        input=source,
        capture_output=True,
    )
    if completed.returncode:
        if completed.stderr:
            sys.stderr.buffer.write(completed.stderr)
        print(f"{_log_safe(path)}: Ruff format check failed", file=sys.stderr)
        raise subprocess.CalledProcessError(
            completed.returncode,
            command,
            output=completed.stdout,
            stderr=completed.stderr,
        )


def _check_source_style(ruff: str, path: str, source: bytes) -> None:
    """Require changed source to have sorted imports and match the pinned formatter."""
    diagnostics = _ruff_json_diagnostics(ruff, path, source, select="I")
    if diagnostics:
        _fail_for_new_diagnostics(ruff, path, diagnostics)
    _format_added_source(ruff, path, source)


def _check_added_file(ruff: str, head: str, path: str) -> None:
    """Apply default lint, import-order lint, and format checks to one new source blob."""

    source = _source_at_revision(head, path)
    diagnostics = _ruff_json_diagnostics(ruff, path, source)
    if diagnostics:
        _fail_for_new_diagnostics(ruff, path, diagnostics)
    _check_source_style(ruff, path, source)


def check_changed_files(base: str) -> None:
    """Compare modified blobs to inherited debt and fully check every added Python blob."""

    base_commit = _exact_commit(base)
    head_commit = _head_commit()
    _require_base_ancestor(base_commit, head_commit)
    if _assert_ruff_configuration_unchanged(base_commit, head_commit):
        print("Exact reviewed Ruff configuration baseline retained.")
        return
    modified = changed_python_files(base_commit, head_commit, "M")
    added = changed_python_files(base_commit, head_commit, "A")
    if not modified and not added:
        print(
            "No added or modified Python files; existing lint remains governed by readability policy."
        )
        return

    ruff = str(Path(sys.executable).with_name("ruff"))
    for path in modified:
        _check_modified_file(ruff, base_commit, head_commit, path)
    for path in added:
        _check_added_file(ruff, head_commit, path)


def _repo_root() -> Path:
    """Resolve the enclosing Git repository root once so subdirectory runs stay consistent."""

    resolved = subprocess.check_output(["git", "rev-parse", "--show-toplevel"])
    return Path(os.fsdecode(resolved).strip()).resolve()


def _working_tree_changed_paths(base: str) -> list[str]:
    """Return every tracked path changed between `base` and the working tree."""

    changed = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-renames",
            "--name-only",
            "-z",
            base,
        ]
    )
    return [os.fsdecode(path) for path in changed.split(b"\0") if path]


def _untracked_paths() -> list[str]:
    """Return all untracked non-ignored paths relative to the repository root."""

    untracked = subprocess.check_output(
        [
            "git",
            "ls-files",
            "--others",
            "--exclude-standard",
            "--full-name",
            "-z",
        ]
    )
    return [os.fsdecode(path) for path in untracked.split(b"\0") if path]


def _working_tree_python_files(base: str, diff_filter: str) -> list[str]:
    """Return NUL-delimited tracked Python paths changed between `base` and the working tree."""

    changed = subprocess.check_output(
        [
            "git",
            "diff",
            "--no-renames",
            f"--diff-filter={diff_filter}",
            "--name-only",
            "-z",
            base,
            "--",
            "*.py",
            "*.pyi",
        ]
    )
    return [os.fsdecode(path) for path in changed.split(b"\0") if path]


def _untracked_python_files() -> list[str]:
    """Return NUL-delimited untracked non-ignored Python paths relative to the repository root."""

    untracked = subprocess.check_output(
        [
            "git",
            "ls-files",
            "--others",
            "--exclude-standard",
            "--full-name",
            "-z",
            "--",
            "*.py",
            "*.pyi",
        ]
    )
    return [os.fsdecode(path) for path in untracked.split(b"\0") if path]


def _read_working_tree_source(repo_root: Path, path: str) -> bytes:
    """Read one regular non-symlink working-tree file inside `repo_root`."""

    target = repo_root / path
    if target.is_symlink() or not target.resolve().is_relative_to(repo_root):
        raise ValueError(f"Refusing non-local or symlink working-tree path: {_log_safe(path)}")
    return target.read_bytes()


def _ancestor_ruff_config_paths(repo_root: Path, paths: list[str]) -> list[str]:
    """Discover existing Ruff config files (including ignored ones) along changed paths' ancestors."""

    discovered: list[str] = []
    visited_dirs: set[Path] = set()
    for rel_path in paths:
        current = (repo_root / rel_path).parent
        while current.is_relative_to(repo_root):
            if current in visited_dirs:
                break
            visited_dirs.add(current)
            for config_name in sorted(_RUFF_CONFIG_NAMES):
                candidate = current / config_name
                if candidate.exists() or candidate.is_symlink():
                    discovered.append(candidate.relative_to(repo_root).as_posix())
            if current == repo_root:
                break
            current = current.parent
    return discovered


def _assert_working_tree_ruff_configuration_unchanged(repo_root: Path, base: str) -> None:
    """Reject uncommitted Ruff configuration changes before linting working-tree Python files."""

    changed_and_untracked = list(dict.fromkeys(_working_tree_changed_paths(base) + _untracked_paths()))
    candidates = list(
        dict.fromkeys(
            changed_and_untracked + _ancestor_ruff_config_paths(repo_root, changed_and_untracked)
        )
    )
    for path in candidates:
        name = path.rsplit("/", 1)[-1]
        if name not in _RUFF_CONFIG_NAMES:
            continue
        if name != "pyproject.toml":
            before_non_pyproject = _source_if_present(base, path)
            target = repo_root / path
            current_non_pyproject = (
                _read_working_tree_source(repo_root, path)
                if target.exists() or target.is_symlink()
                else None
            )
            if before_non_pyproject != current_non_pyproject:
                raise ValueError(
                    "Ruff configuration changes require an independent baseline review"
                )
            continue
        target = repo_root / path
        current_bytes = (
            _read_working_tree_source(repo_root, path) if target.exists() or target.is_symlink() else None
        )
        before = _ruff_pyproject_settings(_source_if_present(base, path))
        after = _ruff_pyproject_settings(current_bytes)
        if not _same_setting(before, after) and not _reviewed_ruff_update(before, after):
            raise ValueError(
                "Ruff configuration changes require an independent baseline review"
            )


def check_working_tree(base: str) -> None:
    """Check uncommitted working-tree Python edits against `base` using the same Ruff gates."""

    repo_root = _repo_root()
    previous_cwd = Path.cwd()
    os.chdir(repo_root)
    try:
        base_commit = _exact_commit(base)
        head_commit = _head_commit()
        _require_base_ancestor(base_commit, head_commit)
        _assert_working_tree_ruff_configuration_unchanged(repo_root, base_commit)
        modified = _working_tree_python_files(base_commit, "M")
        added = list(
            dict.fromkeys(
                _working_tree_python_files(base_commit, "A") + _untracked_python_files()
            )
        )
        if not modified and not added:
            print(
                "No added or modified Python files in working tree; existing lint remains governed by readability policy."
            )
            return

        ruff = str(Path(sys.executable).with_name("ruff"))
        for path in modified:
            current_source = _read_working_tree_source(repo_root, path)
            baseline_source = _source_at_revision(base_commit, path)
            current = _ruff_json_diagnostics(ruff, path, current_source)
            baseline = _ruff_json_diagnostics(ruff, path, baseline_source)
            diagnostics = _new_diagnostics(current, current_source, baseline, baseline_source)
            if diagnostics:
                _fail_for_new_diagnostics(ruff, path, diagnostics)
            _check_source_style(ruff, path, current_source)
        for path in added:
            source = _read_working_tree_source(repo_root, path)
            diagnostics = _ruff_json_diagnostics(ruff, path, source)
            if diagnostics:
                _fail_for_new_diagnostics(ruff, path, diagnostics)
            _check_source_style(ruff, path, source)
    finally:
        os.chdir(previous_cwd)


def main(argv: list[str] | None = None) -> None:
    """Dispatch committed-range CI validation or local --working-tree validation."""

    args = sys.argv[1:] if argv is None else list(argv)
    if len(args) == 2 and args[0] == "--working-tree":
        check_working_tree(args[1])
    elif len(args) == 1 and not args[0].startswith("-"):
        check_changed_files(args[0])
    else:
        raise SystemExit("Usage: python_format.py [--working-tree] <base-sha>")


if __name__ == "__main__":
    main()
