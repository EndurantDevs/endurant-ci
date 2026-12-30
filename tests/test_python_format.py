"""Changed-file Ruff checks preserve an exact inherited baseline and fail closed."""

import hashlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location(
    "python_format", Path(__file__).resolve().parents[1] / "scripts/python_format.py"
)
FORMAT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(FORMAT)


def _diagnostic(
    code: str = "F401", message: str = "unused import", row: int = 1
) -> dict[str, object]:
    return {
        "code": code,
        "message": message,
        "location": {"row": row, "column": 1},
        "end_location": {"row": row, "column": 2},
    }


def _ruff_result(
    diagnostics: list[dict[str, object]], returncode: int = 1
) -> subprocess.CompletedProcess[bytes]:
    return subprocess.CompletedProcess(
        args=["ruff"],
        returncode=returncode,
        stdout=json.dumps(diagnostics).encode("utf-8"),
        stderr=b"",
    )


class PythonFormattingTests(unittest.TestCase):
    def test_exact_commit_rejects_non_sha_input_before_git(self):
        with (
            patch.object(FORMAT.subprocess, "check_output") as output,
            self.assertRaisesRegex(ValueError, "full lowercase commit SHA"),
        ):
            FORMAT._exact_commit("HEAD")
        output.assert_not_called()

    def test_exact_commit_resolves_a_full_commit(self):
        sha = "a" * 40
        with patch.object(
            FORMAT.subprocess, "check_output", return_value=(sha + "\n").encode("ascii")
        ) as output:
            self.assertEqual(FORMAT._exact_commit(sha), sha)
        self.assertEqual(
            output.call_args.args[0],
            ["git", "rev-parse", "--verify", sha + "^{commit}"],
        )

    def test_non_ancestor_base_is_rejected(self):
        with (
            patch.object(
                FORMAT.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(["git"], 1, b"", b""),
            ),
            self.assertRaisesRegex(ValueError, "ancestor"),
        ):
            FORMAT._require_base_ancestor("a" * 40, "b" * 40)

    def test_changed_python_files_uses_nul_safe_exact_range_and_no_rename_detection(
        self,
    ):
        base = "a" * 40
        head = "b" * 40
        names = b"has space.py\0-dash.py\0newline\nname.pyi\0"
        with patch.object(
            FORMAT.subprocess, "check_output", return_value=names
        ) as diff:
            self.assertEqual(
                FORMAT.changed_python_files(base, head, "A"),
                ["has space.py", "-dash.py", "newline\nname.pyi"],
            )
        self.assertEqual(
            diff.call_args.args[0],
            [
                "git",
                "diff",
                "--no-renames",
                "--diff-filter=A",
                "--name-only",
                "-z",
                base + ".." + head,
                "--",
                "*.py",
                "*.pyi",
            ],
        )

    def test_ruff_configuration_changes_are_guarded_before_lint(self):
        with (
            patch.object(FORMAT, "_changed_paths", return_value=["nested/.ruff.toml"]),
            patch.object(FORMAT, "_source_if_present") as source,
        ):
            self.assertTrue(FORMAT._ruff_configuration_changes("a" * 40, "b" * 40))
        source.assert_not_called()

    def test_python_change_digest_uses_full_object_ids(self):
        with patch.object(
            FORMAT.subprocess, "check_output", return_value=b"exact raw diff"
        ) as output:
            self.assertEqual(
                FORMAT._python_change_digest("a" * 40, "b" * 40),
                hashlib.sha256(b"exact raw diff").hexdigest(),
            )
        self.assertIn("--abbrev=40", output.call_args.args[0])

    def test_pyproject_without_ruff_settings_does_not_trip_the_configuration_guard(
        self,
    ):
        with (
            patch.object(FORMAT, "_changed_paths", return_value=["pyproject.toml"]),
            patch.object(
                FORMAT,
                "_source_if_present",
                side_effect=[b"[project]\nname = 'x'\n", b"[project]\nname = 'y'\n"],
            ),
        ):
            self.assertFalse(FORMAT._ruff_configuration_changes("a" * 40, "b" * 40))

    def test_pyproject_with_ruff_settings_trips_the_configuration_guard(self):
        with (
            patch.object(FORMAT, "_changed_paths", return_value=["pyproject.toml"]),
            patch.object(
                FORMAT,
                "_source_if_present",
                side_effect=[b"[tool.ruff]\n", b"[tool.ruff.lint]\n"],
            ),
        ):
            self.assertTrue(FORMAT._ruff_configuration_changes("a" * 40, "b" * 40))

    def test_dependency_changes_preserve_unchanged_ruff_policy(self):
        before = b'[project]\ndependencies = ["example==1"]\n[tool.ruff]\nline-length = 120\n'
        after = before.replace(b"example==1", b"example==2")
        with (
            patch.object(FORMAT, "_changed_paths", return_value=["pyproject.toml"]),
            patch.object(FORMAT, "_source_if_present", side_effect=[before, after]),
        ):
            self.assertFalse(FORMAT._ruff_configuration_changes("a" * 40, "b" * 40))

    def test_dependency_changes_cannot_hide_changed_ruff_rules(self):
        before = b'[project]\ndependencies = ["example==1"]\n[tool.ruff.lint]\nselect = ["F"]\n'
        after = before.replace(b"example==1", b"example==2").replace(b'["F"]', b'[]')
        with (
            patch.object(FORMAT, "_changed_paths", return_value=["pyproject.toml"]),
            patch.object(FORMAT, "_source_if_present", side_effect=[before, after]),
        ):
            self.assertTrue(FORMAT._ruff_configuration_changes("a" * 40, "b" * 40))

    def test_ruff_setting_type_changes_require_review_even_during_an_upgrade(self):
        before = b'[tool.ruff]\nrequired-version = "==0.17.6"\nline-length = 1\n'
        for version in (b"0.17.6", b"0.17.7", b"0.17.8"):
            for value in (b"true", b"1.0"):
                after = before.replace(b"0.17.6", version).replace(b"= 1", b"= " + value)
                with (
                    self.subTest(version=version, value=value),
                    patch.object(FORMAT, "_changed_paths", return_value=["pyproject.toml"]),
                    patch.object(FORMAT, "_source_if_present", side_effect=[before, after]),
                ):
                    self.assertTrue(FORMAT._ruff_configuration_changes("a" * 40, "b" * 40))
        self.assertFalse(FORMAT._same_setting({"nested": [1]}, {"nested": [True]}))

    def test_reviewed_tool_upgrade_preserves_every_other_policy_setting(self):
        for previous, current in (
            ("0.16.6", "0.16.8"),
            ("0.16.8", "0.16.10"),
            ("0.16.8", "0.17.6"),
            ("0.16.10", "0.17.6"),
            ("0.17.6", "0.17.7"),
            ("0.17.6", "0.17.8"),
            ("0.17.7", "0.17.8"),
        ):
            with self.subTest(previous=previous, current=current):
                before = {"required-version": f"=={previous}", "lint": {"select": ["F"]}}
                after = {**before, "required-version": f"=={current}"}
                self.assertTrue(FORMAT._reviewed_ruff_version_update(before, after))
                for changed in (
                    {**after, "lint": {"select": []}},
                    {**after, "required-version": f">={current}"},
                    {**after, "required-version": "==0.16.9"},
                    {**after, "extend-exclude": ["*.py"]},
                    None,
                ):
                    with self.subTest(changed=changed):
                        self.assertFalse(FORMAT._reviewed_ruff_version_update(before, changed))
                self.assertFalse(FORMAT._reviewed_ruff_version_update(after, before))
        for unapproved in ("0.16.10", "0.17.6", "0.17.7", "0.17.8"):
            self.assertFalse(
                FORMAT._reviewed_ruff_version_update(
                    {"required-version": "==0.16.6"},
                    {"required-version": f"=={unapproved}"},
                )
            )

    def test_reviewed_ruff_policy_expansion_preserves_every_other_setting(self):
        before = {
            "line-length": 120,
            "required-version": "==0.17.8",
            "lint": {
                "select": ["E9", "F63", "F7", "F82"],
                "isort": {"known-first-party": ["api", "db"]},
            },
        }
        after = {
            **before,
            "lint": {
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
                "isort": {"known-first-party": ["api", "db"]},
            },
        }
        self.assertTrue(FORMAT._reviewed_ruff_policy_update(before, after))
        self.assertTrue(FORMAT._reviewed_ruff_update(before, after))
        self.assertFalse(FORMAT._reviewed_ruff_policy_update(after, before))
        for bad_after in (
            {**after, "line-length": 100},
            {**after, "extend-exclude": ["*.py"]},
            {
                **after,
                "lint": {**after["lint"], "ignore": ["ASYNC109", "ASYNC240", "F401"]},
            },
            {
                **after,
                "lint": {**after["lint"], "per-file-ignores": {"*.py": ["F401"]}},
            },
            {
                **after,
                "lint": {
                    **after["lint"],
                    "isort": {"known-first-party": ["api"]},
                },
            },
            None,
        ):
            with self.subTest(bad_after=bad_after):
                self.assertFalse(FORMAT._reviewed_ruff_policy_update(before, bad_after))
                self.assertFalse(FORMAT._reviewed_ruff_update(before, bad_after))

    def test_quoted_or_inline_ruff_pyproject_settings_trip_the_configuration_guard(self):
        for contents in (
            b'[tool."ruff".lint]\nignore = ["F821"]\n',
            b'[tool]\nruff = { lint = { ignore = ["F821"] } }\n',
        ):
            with self.subTest(contents=contents), patch.object(
                FORMAT, "_changed_paths", return_value=["nested/pyproject.toml"]
            ), patch.object(
                FORMAT, "_source_if_present", side_effect=[None, contents]):
                self.assertTrue(FORMAT._ruff_configuration_changes("a" * 40, "b" * 40))

    def test_malformed_changed_pyproject_fails_closed(self):
        with patch.object(FORMAT, "_changed_paths", return_value=["pyproject.toml"]), patch.object(
            FORMAT, "_source_if_present", side_effect=[None, b"[tool.ruff\n"]
        ), self.assertRaisesRegex(ValueError, "not valid TOML"):
            FORMAT._ruff_configuration_changes("a" * 40, "b" * 40)

    def test_exact_reviewed_first_ruff_configuration_is_approved(self):
        contents = b"[tool.ruff]\nline-length = 120\n"
        transition = (
            "example/repository",
            "a" * 40,
            "c" * 64,
            "pyproject.toml",
            hashlib.sha256(contents).hexdigest(),
        )
        with (
            patch.dict(
                FORMAT.os.environ,
                {
                    "SOURCE_REPOSITORY": transition[0],
                    "GITHUB_REPOSITORY": "example/shared-ci",
                },
                clear=True,
            ),
            patch.object(
                FORMAT, "_APPROVED_RUFF_CONFIG_BASELINES", frozenset({transition})
            ),
            patch.object(FORMAT, "_changed_paths", return_value=[transition[3]]),
            patch.object(FORMAT, "_source_if_present", side_effect=[None, contents]),
            patch.object(FORMAT, "_python_change_digest", return_value=transition[2]),
        ):
            self.assertTrue(
                FORMAT._approved_ruff_configuration_baseline("a" * 40, "b" * 40)
            )

    def test_reviewed_ruff_configuration_transition_fails_closed(self):
        contents = b"[tool.ruff]\nline-length = 120\n"
        transition = (
            "example/repository",
            "a" * 40,
            "c" * 64,
            "pyproject.toml",
            hashlib.sha256(contents).hexdigest(),
        )
        cases = (
            ("another/repository", [transition[3]], None, contents, transition[2]),
            (transition[0], [transition[3]], b"[tool.ruff]\n", contents, transition[2]),
            (transition[0], [transition[3]], None, contents + b"ignore = []\n", transition[2]),
            (transition[0], [transition[3], ".ruff.toml"], None, contents, transition[2]),
            (transition[0], [transition[3]], None, contents, "d" * 64),
        )
        for repository, paths, before, after, digest in cases:
            with (
                self.subTest(repository=repository, paths=paths),
                patch.dict(
                    FORMAT.os.environ,
                    {"SOURCE_REPOSITORY": repository},
                    clear=True,
                ),
                patch.object(
                    FORMAT, "_APPROVED_RUFF_CONFIG_BASELINES", frozenset({transition})
                ),
                patch.object(FORMAT, "_changed_paths", return_value=paths),
                patch.object(FORMAT, "_source_if_present", side_effect=[before, after]),
                patch.object(FORMAT, "_python_change_digest", return_value=digest),
            ):
                self.assertFalse(
                    FORMAT._approved_ruff_configuration_baseline("a" * 40, "b" * 40)
                )

    def test_empty_diff_does_not_expand_to_the_whole_repository(self):
        sha = "a" * 40
        with (
            patch.object(FORMAT, "_exact_commit", return_value=sha),
            patch.object(FORMAT, "_head_commit", return_value=sha),
            patch.object(FORMAT, "_require_base_ancestor") as ancestor,
            patch.object(
                FORMAT, "_assert_ruff_configuration_unchanged", return_value=False
            ) as configuration,
            patch.object(
                FORMAT, "changed_python_files", side_effect=[[], []]
            ) as changed,
            patch.object(FORMAT, "_check_modified_file") as modified,
            patch.object(FORMAT, "_check_added_file") as added,
        ):
            FORMAT.check_changed_files(sha)
        ancestor.assert_called_once_with(sha, sha)
        configuration.assert_called_once_with(sha, sha)
        self.assertEqual(changed.call_args_list[0].args, (sha, sha, "M"))
        self.assertEqual(changed.call_args_list[1].args, (sha, sha, "A"))
        modified.assert_not_called()
        added.assert_not_called()

    def test_check_routes_modified_and_added_paths_to_blob_only_checks(self):
        base = "a" * 40
        head = "b" * 40
        with (
            patch.object(FORMAT, "_exact_commit", return_value=base),
            patch.object(FORMAT, "_head_commit", return_value=head),
            patch.object(FORMAT, "_require_base_ancestor"),
            patch.object(
                FORMAT, "_assert_ruff_configuration_unchanged", return_value=False
            ),
            patch.object(
                FORMAT,
                "changed_python_files",
                side_effect=[["changed.py"], ["added.py"]],
            ),
            patch.object(FORMAT, "_check_modified_file") as modified,
            patch.object(FORMAT, "_check_added_file") as added,
        ):
            FORMAT.check_changed_files(base)
        modified.assert_called_once_with(
            str(Path(FORMAT.sys.executable).with_name("ruff")), base, head, "changed.py"
        )
        added.assert_called_once_with(
            str(Path(FORMAT.sys.executable).with_name("ruff")), head, "added.py"
        )

    def test_modified_file_accepts_a_moved_preexisting_diagnostic(self):
        with (
            patch.object(
                FORMAT,
                "_source_at_revision",
                side_effect=[b"\nimport unused\n", b"import unused\n"],
            ),
            patch.object(
                FORMAT.subprocess,
                "run",
                side_effect=[
                    _ruff_result([_diagnostic(row=2)]),
                    _ruff_result([_diagnostic(row=1)]),
                ],
            ) as run,
            patch.object(FORMAT, "_check_source_style") as style,
        ):
            FORMAT._check_modified_file("ruff", "a" * 40, "b" * 40, "has space.py")
        style.assert_called_once_with("ruff", "has space.py", b"\nimport unused\n")
        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            run.call_args_list[0].args[0][-3:],
            ["--stdin-filename", "has space.py", "-"],
        )
        self.assertEqual(run.call_args_list[0].kwargs["input"], b"\nimport unused\n")

    def test_modified_file_rejects_a_new_diagnostic(self):
        stderr = io.StringIO()
        with (
            patch.object(
                FORMAT,
                "_source_at_revision",
                side_effect=[b"import unused\n", b"import used\n"],
            ),
            patch.object(
                FORMAT.subprocess,
                "run",
                side_effect=[
                    _ruff_result([_diagnostic()]),
                    _ruff_result([], returncode=0),
                ],
            ),
            patch.object(FORMAT.sys, "stderr", stderr),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            FORMAT._check_modified_file("ruff", "a" * 40, "b" * 40, "changed.py")
        self.assertIn("changed.py:1:1: F401 unused import", stderr.getvalue())

    def test_diagnostic_counter_rejects_one_new_duplicate(self):
        source = b"import unused\nimport unused\n"
        current = [_diagnostic(row=1), _diagnostic(row=2)]
        baseline = [_diagnostic(row=1)]
        self.assertEqual(
            FORMAT._new_diagnostics(current, source, baseline, source),
            [_diagnostic(row=2)],
        )

    def test_file_level_import_diagnostic_retains_only_its_baseline_count(self):
        baseline = [
            _diagnostic(code="I001", message="Import block is un-sorted", row=1)
        ]
        current = [_diagnostic(code="I001", message="Import block is un-sorted", row=2)]
        self.assertEqual(
            FORMAT._new_diagnostics(
                current, b"import b\nimport a\n", baseline, b"import a\nimport b\n"
            ),
            [],
        )

    def test_diagnostic_identity_rejects_malformed_locations(self):
        malformed = _diagnostic()
        malformed["location"] = {"row": 1, "column": 0}
        with self.assertRaisesRegex(TypeError, "malformed diagnostic"):
            FORMAT._diagnostic_identity(malformed, b"import unused\n")

        malformed = _diagnostic()
        malformed["end_location"] = {"row": 2, "column": 1}
        with self.assertRaisesRegex(ValueError, "malformed diagnostic"):
            FORMAT._diagnostic_identity(malformed, b"import unused\n")

    def test_log_safe_failure_output_escapes_control_characters(self):
        stderr = io.StringIO()
        with (
            patch.object(FORMAT.sys, "stderr", stderr),
            self.assertRaises(subprocess.CalledProcessError),
        ):
            FORMAT._fail_for_new_diagnostics(
                "ruff", "bad\npath.py", [_diagnostic(message="bad\nmessage")]
            )
        self.assertEqual(stderr.getvalue(), "bad\\npath.py:1:1: F401 bad\\nmessage\n")

    def test_ruff_json_rejects_malformed_or_inconsistent_results(self):
        malformed = subprocess.CompletedProcess(["ruff"], 1, b"not-json", b"")
        inconsistent = _ruff_result([_diagnostic()], returncode=0)
        with patch.object(
            FORMAT.subprocess, "run", side_effect=[malformed, inconsistent]
        ):
            with self.assertRaisesRegex(RuntimeError, "malformed JSON"):
                FORMAT._ruff_json_diagnostics("ruff", "changed.py", b"import unused\n")
            with self.assertRaisesRegex(RuntimeError, "inconsistent diagnostic"):
                FORMAT._ruff_json_diagnostics("ruff", "changed.py", b"import unused\n")

    def test_added_file_runs_default_import_and_format_checks_on_the_head_blob(self):
        source = b"import example\n"
        with (
            patch.object(FORMAT, "_source_at_revision", return_value=source) as blob,
            patch.object(
                FORMAT, "_ruff_json_diagnostics", side_effect=[[], []]
            ) as lint,
            patch.object(FORMAT, "_format_added_source") as format_check,
        ):
            FORMAT._check_added_file("ruff", "b" * 40, "added.py")
        blob.assert_called_once_with("b" * 40, "added.py")
        self.assertEqual(lint.call_args_list[0].kwargs.get("select"), None)
        self.assertEqual(lint.call_args_list[1].kwargs["select"], "I")
        format_check.assert_called_once_with("ruff", "added.py", source)

    def test_format_added_source_passes_blob_bytes_through_standard_input(self):
        source = b"x = 1\n"
        with patch.object(
            FORMAT.subprocess,
            "run",
            return_value=subprocess.CompletedProcess(["ruff"], 0, b"", b""),
        ) as run:
            FORMAT._format_added_source("ruff", "-added.py", source)
        self.assertEqual(
            run.call_args.args[0][-3:], ["--stdin-filename", "-added.py", "-"]
        )
        self.assertEqual(run.call_args.kwargs["input"], source)
        self.assertFalse(run.call_args.kwargs["check"])

    def test_working_tree_checks_modified_and_untracked_python_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            subdir = root / "pkg"
            subdir.mkdir()
            (subdir / "changed.py").write_text("import os\n", encoding="utf-8")
            (root / "new_file.py").write_text("x = 1\n", encoding="utf-8")
            old_cwd = Path.cwd()
            os.chdir(subdir)
            try:
                with (
                    patch.object(FORMAT, "_repo_root", return_value=root),
                    patch.object(FORMAT, "_exact_commit", return_value="a" * 40),
                    patch.object(FORMAT, "_head_commit", return_value="b" * 40),
                    patch.object(FORMAT, "_require_base_ancestor"),
                    patch.object(FORMAT, "_working_tree_changed_paths", return_value=["pkg/changed.py"]),
                    patch.object(FORMAT, "_untracked_paths", return_value=["new_file.py"]),
                    patch.object(
                        FORMAT,
                        "_working_tree_python_files",
                        side_effect=[["pkg/changed.py"], []],
                    ),
                    patch.object(FORMAT, "_untracked_python_files", return_value=["new_file.py"]),
                    patch.object(FORMAT, "_source_at_revision", return_value=b"x = 0\n"),
                    patch.object(
                        FORMAT,
                        "_ruff_json_diagnostics",
                        side_effect=[[], [], [], [], []],
                    ) as lint,
                    patch.object(FORMAT, "_format_added_source") as fmt,
                ):
                    FORMAT.main(["--working-tree", "a" * 40])
                self.assertEqual(lint.call_count, 5)
                self.assertEqual(fmt.call_count, 2)
                self.assertEqual(fmt.call_args_list[0].args[1], "pkg/changed.py")
                self.assertEqual(fmt.call_args_list[1].args[1], "new_file.py")

                # Uncommitted Ruff config edits must be rejected before linting Python files.
                (root / "pyproject.toml").write_text('[tool.ruff]\nignore = ["F841"]\n', encoding="utf-8")
                with (
                    patch.object(FORMAT, "_repo_root", return_value=root),
                    patch.object(FORMAT, "_exact_commit", return_value="a" * 40),
                    patch.object(FORMAT, "_head_commit", return_value="b" * 40),
                    patch.object(FORMAT, "_require_base_ancestor"),
                    patch.object(FORMAT, "_working_tree_changed_paths", return_value=["pyproject.toml"]),
                    patch.object(FORMAT, "_untracked_paths", return_value=[]),
                    patch.object(FORMAT, "_source_if_present", return_value=b"[tool.ruff]\n"),
                    self.assertRaisesRegex(ValueError, "Ruff configuration changes"),
                ):
                    FORMAT.main(["--working-tree", "a" * 40])
                (root / "pyproject.toml").unlink()

                # Ignored untracked Ruff config files in ancestor directories must also be rejected.
                (subdir / ".ruff.toml").write_text('ignore = ["F401"]\n', encoding="utf-8")
                with (
                    patch.object(FORMAT, "_repo_root", return_value=root),
                    patch.object(FORMAT, "_exact_commit", return_value="a" * 40),
                    patch.object(FORMAT, "_head_commit", return_value="b" * 40),
                    patch.object(FORMAT, "_require_base_ancestor"),
                    patch.object(FORMAT, "_working_tree_changed_paths", return_value=["pkg/changed.py"]),
                    patch.object(FORMAT, "_untracked_paths", return_value=[]),
                    patch.object(FORMAT, "_source_if_present", return_value=None),
                    self.assertRaisesRegex(ValueError, "Ruff configuration changes"),
                ):
                    FORMAT.main(["--working-tree", "a" * 40])
            finally:
                os.chdir(old_cwd)

        with self.assertRaises(SystemExit):
            FORMAT.main(["--working-tree"])


if __name__ == "__main__":
    unittest.main()
