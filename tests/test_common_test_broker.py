"""Prepared read-only evidence supports offline reuse or complete stock execution."""

import copy
import hashlib
import http.client
import io
import json
import os
import runpy
import shutil
import ssl
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import zipfile
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import common_test_broker as broker

sys.path.pop(0)
common = broker.common


class Distribution:
    version = "1.0"

    def __init__(self):
        self.metadata = {"Name": "example-dependency"}
        self.files = []

    @staticmethod
    def read_text(name):
        return "example_dependency.py,sha256=example,10\n" if name == "RECORD" else None


class CommonTestBrokerIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.temporary = Path(temporary.name).resolve()
        self.source = self.temporary / "source"
        (self.source / "scripts").mkdir(parents=True)
        for name in ("common_test_result.py", "result_equivalence.py"):
            shutil.copyfile(SCRIPTS / name, self.source / "scripts" / name)
        (self.source / "tests").mkdir()
        (self.source / "tests/test_example.py").write_text(
            "# Complete synthetic test inventory\n"
        )
        (self.source / "pyproject.toml").write_text(
            "[project]\nname='example'\nversion='1.0'\n"
        )
        (self.source / ".github/workflows").mkdir(parents=True)
        (self.source / ".github/workflows/ci.yml").write_text("name: CI\n")
        self.git("init", "-q", "--template=")
        self.git("remote", "add", "origin", "https://github.com/example/project.git")
        self.git("add", ".")
        self.commit("Add synthetic source")
        self.original_sha = self.git("rev-parse", "HEAD")
        self.tree = self.git("rev-parse", "HEAD^{tree}")
        self.measurements = self.temporary / "measurements"
        self.executions = self.temporary / "executions.jsonl"
        command = [
            sys.executable,
            "-c",
            (
                "from pathlib import Path; import json, os; "
                "tokens={k:os.environ[k] for k in ('GH_TOKEN','GITHUB_TOKEN','SOURCE_TOKEN') if k in os.environ}; "
                "assert not tokens, 'Application received a workflow token'; "
                f"log=Path({str(self.executions)!r}); "
                "log.open('a').write(json.dumps({'tokens':tokens})+'\\n'); "
                "p=Path('count'); p.write_text(str(int(p.read_text())+1) if p.exists() else '1'); "
                "Path('report.json').write_text(json.dumps({'covered':10}))"
            ),
        ]
        self.arguments = common.parser().parse_args(
            [
                "--source-root",
                str(self.source),
                "--source-repository",
                "example/project",
                "--recipe-root",
                str(self.source),
                "--recipe-file",
                "@tracked",
                "--scope",
                "unit/full",
                "--step",
                "Run complete unit tests",
                "--output-file",
                "count",
                "--output-file",
                "report.json",
                "--measurements",
                str(self.measurements),
                "--",
                *command,
            ]
        )
        self.arguments.command = self.arguments.command[1:]
        self.arguments.data_root = self.source
        self.key = hashlib.sha256(self.arguments.scope.encode()).hexdigest()
        self.original_producer = {
            "repository_id": 10,
            "commit": self.original_sha,
            "workflow": ".github/workflows/ci.yml",
            "run_id": 20,
            "run_attempt": 1,
            "job_id": 30,
            "step": self.arguments.step,
        }
        now = datetime.now(timezone.utc).isoformat()
        self.original_run = {
            "id": 20,
            "run_attempt": 1,
            "head_sha": self.original_sha,
            "path": self.original_producer["workflow"],
            "repository": {"id": 10, "full_name": "example/project"},
            "head_repository": {"id": 10},
            "event": "push",
            "status": "completed",
            "conclusion": "success",
            "check_suite_id": 40,
            "created_at": now,
        }
        self.original_job = {
            "id": 30,
            "run_id": 20,
            "run_attempt": 1,
            "head_sha": self.original_sha,
            "name": "Complete unit tests",
            "status": "completed",
            "conclusion": "success",
            "started_at": now,
            "completed_at": now,
            "labels": ["ubuntu-latest"],
            "runner_id": 10,
            "runner_name": "runner-example",
            "check_run_url": "https://api.github.com/repos/example/project/check-runs/31",
            "steps": [
                {
                    "name": self.arguments.step,
                    "number": 2,
                    "status": "completed",
                    "conclusion": "success",
                },
                {
                    "name": common.UPLOAD_STEP,
                    "number": 3,
                    "status": "completed",
                    "conclusion": "success",
                    "started_at": now,
                    "completed_at": now,
                },
            ],
        }
        self.original_check = {
            "id": 31,
            "name": self.original_job["name"],
            "head_sha": self.original_sha,
            "app": {"id": 15368},
            "check_suite": {"id": 40},
            "status": "completed",
            "conclusion": "success",
            "details_url": "https://github.com/example/project/actions/runs/20/job/30",
        }
        environment = patch.dict(
            os.environ,
            {
                "GH_TOKEN": "synthetic-read-only-token",
                "GITHUB_TOKEN": "synthetic-read-only-token",
                "SOURCE_TOKEN": "synthetic-read-only-token",
                "GITHUB_REPOSITORY": "example/project",
                "GITHUB_RUN_ID": "20",
                "GITHUB_RUN_ATTEMPT": "1",
                "GITHUB_SHA": self.original_sha,
                "RUNNER_NAME": "example-runner",
                "RUNNER_OS": "Linux",
                "RUNNER_ARCH": "X64",
                "ImageOS": "example-linux",
                "ImageVersion": "1",
                "GITHUB_ENV": str(self.temporary / "github-env"),
                "GITHUB_OUTPUT": str(self.temporary / "github-output"),
            },
        )
        environment.start()
        self.addCleanup(environment.stop)
        helper = patch.object(
            common, "__file__", str(self.source / "scripts/common_test_result.py")
        )
        helper.start()
        self.addCleanup(helper.stop)
        distributions = patch.object(
            common.equivalent.importlib.metadata,
            "distributions",
            return_value=[Distribution()],
        )
        distributions.start()
        self.addCleanup(distributions.stop)
        with (
            patch.object(
                common,
                "current_producer",
                return_value=(self.original_producer, self.original_run),
            ),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(
                common.execute_isolated(
                    self.arguments,
                    read=lambda *_: {"id": 10},
                    choose=lambda *_: (None, None),
                ),
                0,
            )
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            for path in self.measurements.rglob("*"):
                if path.is_file():
                    archive.writestr(
                        path.relative_to(self.measurements).as_posix(),
                        path.read_bytes(),
                    )
        self.archive = data.getvalue()
        self.artifact = {
            "id": 50,
            "name": common.artifact_name(self.original_producer),
            "expired": False,
            "digest": "sha256:" + hashlib.sha256(self.archive).hexdigest(),
            "created_at": now,
            "workflow_run": {"id": 20, "head_sha": self.original_sha},
        }
        self.current_sha = self.git("rev-parse", "HEAD")
        self.current_run = {
            **self.original_run,
            "id": 21,
            "run_attempt": 2,
            "head_sha": self.current_sha,
            "status": "in_progress",
            "conclusion": None,
        }
        self.current_job = {
            "id": 32,
            "run_id": 21,
            "run_attempt": 2,
            "head_sha": self.current_sha,
            "name": self.original_job["name"],
            "runner_name": "example-runner",
            "status": "in_progress",
            "steps": [
                {
                    "name": "Prepare read-only common-test evidence",
                    "number": 1,
                    "status": "in_progress",
                },
                {"name": self.arguments.step, "number": 2, "status": "pending"},
                {"name": common.UPLOAD_STEP, "number": 3, "status": "pending"},
            ],
        }
        self.broker_arguments = SimpleNamespace(
            source_root=self.source,
            source_repository="example/project",
            step=self.arguments.step,
            directory=self.temporary / "evidence",
            source_authority=None,
            source_authority_sha256=None,
        )
        os.environ.update(
            GITHUB_RUN_ID="21", GITHUB_RUN_ATTEMPT="2", GITHUB_SHA=self.current_sha
        )
        self.original_run_jobs = None
        self.api_calls = []

    def git(self, *arguments):
        return subprocess.check_output(
            ["git", "-C", str(self.source), *arguments], text=True
        ).strip()

    def commit(self, message, *arguments):
        self.git(
            "-c",
            "user.name=Example",
            "-c",
            "user.email=example@example.invalid",
            "commit",
            "-qm",
            message,
            *arguments,
        )

    def read(self, repository, path):
        self.api_calls.append((repository, path))
        self.assertEqual(repository, "example/project")
        responses = {
            "": {"id": 10},
            "actions/runs/21": self.current_run,
            "actions/runs/21/attempts/2/jobs?per_page=100": {
                "jobs": [self.current_job],
                "total_count": 1,
            },
            "actions/jobs/32": self.current_job,
            "actions/workflows/ci.yml/runs?status=success&per_page=30": {
                "workflow_runs": [self.current_run, self.original_run]
            },
            "actions/runs/20": self.original_run,
            "actions/runs/20/attempts/1/jobs?per_page=100": {
                "jobs": [self.original_job],
                "total_count": 1,
            },
            "actions/runs/20/artifacts?per_page=100": {"artifacts": [self.artifact]},
            "actions/jobs/30": self.original_job,
            "check-runs/31": self.original_check,
            "git/commits/" + self.original_sha: {
                "sha": self.original_sha,
                "tree": {"sha": self.tree},
            },
        }
        if path == "git/trees/" + self.tree + "?recursive=1":
            entries = []
            for line in self.git("ls-tree", "-r", self.tree).splitlines():
                metadata, name = line.split("\t")
                mode, kind, sha = metadata.split()
                entries.append({"path": name, "mode": mode, "type": kind, "sha": sha})
            return {"sha": self.tree, "truncated": False, "tree": entries}
        if (
            path == "actions/runs/20/jobs?filter=all&per_page=50&page=1"
            and self.original_run_jobs is not None
        ):
            return {
                "jobs": copy.deepcopy(self.original_run_jobs),
                "total_count": len(self.original_run_jobs),
            }
        self.assertIn(path, responses, "Unexpected read-only evidence path")
        return copy.deepcopy(responses[path])

    def prepare(self):
        with (
            patch.object(common, "api", side_effect=self.read),
            patch.object(common, "download", return_value=self.archive) as download,
        ):
            document = broker.prepare(self.broker_arguments)
        self.arguments.evidence_directory = self.broker_arguments.directory
        self.bind_evidence()
        return document, download

    def bind_evidence(self, document=None):
        path = self.broker_arguments.directory / "evidence.json"
        if document is not None:
            path.write_bytes(common.equivalent.encoded(document) + b"\n")
        self.arguments.evidence_sha256 = hashlib.sha256(path.read_bytes()).hexdigest()

    def consume(self):
        with patch.dict(os.environ):
            for name in ("GH_TOKEN", "GITHUB_TOKEN", "SOURCE_TOKEN"):
                os.environ.pop(name, None)
            with (
                patch.object(
                    common,
                    "api",
                    side_effect=AssertionError(
                        "Application attempted live evidence API"
                    ),
                ),
                patch.object(
                    common,
                    "download",
                    side_effect=AssertionError(
                        "Application attempted live artifact download"
                    ),
                ),
                patch.object(
                    common,
                    "current_producer",
                    side_effect=AssertionError("Offline evidence was not used"),
                ),
                patch.object(
                    common.urllib.request,
                    "urlopen",
                    side_effect=AssertionError(
                        "Application attempted network evidence"
                    ),
                ),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(common.execute_isolated(self.arguments), 0)

    def assert_stock(self):
        self.assertEqual((self.source / "count").read_text(), "2")
        self.assertEqual(
            json.loads(self.executions.read_text().splitlines()[-1]), {"tokens": {}}
        )
        record = self.measurements / self.key / "measurement.json"
        if record.exists():
            value = json.loads(record.read_bytes())
            self.assertTrue(value["measurement"]["executed"])
            self.assertIsNone(value["origin"])

    def test_broker_binds_source_tree_current_attempt_and_immutable_archive_without_source_tokens(
        self,
    ):
        original_archive = self.archive
        document, download = self.prepare()
        self.assertEqual(
            document["source"],
            {"repository_id": 10, "commit": self.current_sha, "tree": self.tree},
        )
        self.assertEqual(
            document["producer"],
            {
                **self.original_producer,
                "commit": self.current_sha,
                "run_id": 21,
                "run_attempt": 2,
                "job_id": 32,
            },
        )
        self.assertEqual(
            document["archives"],
            {
                "50": {
                    "file": "50.zip",
                    "sha256": hashlib.sha256(self.archive).hexdigest(),
                }
            },
        )
        download.assert_called_once_with("example/project", 50)
        exports = (self.temporary / "github-env").read_text()
        self.assertIn(
            "COMMON_TEST_EVIDENCE_DIRECTORY=" + str(self.broker_arguments.directory),
            exports,
        )
        self.assertIn(
            "COMMON_TEST_EVIDENCE_SHA256=" + self.arguments.evidence_sha256, exports
        )
        self.consume()
        self.assertEqual((self.source / "count").read_text(), "1")
        self.assertEqual(len(self.executions.read_text().splitlines()), 1)
        value = json.loads(
            (self.measurements / self.key / "measurement.json").read_bytes()
        )
        self.assertFalse(value["measurement"]["executed"])
        self.assertEqual(
            value["origin"]["origin"]["source"]["commit"], self.original_sha
        )
        self.assertEqual(value["measurement"]["source"]["commit"], self.current_sha)
        self.assertEqual(
            value["origin"]["archive_sha256"],
            hashlib.sha256(original_archive).hexdigest(),
        )
        self.assertEqual(self.archive, original_archive)

    def test_controller_broker_retains_native_commit_for_verified_offline_reuse(self):
        original_controller, current_controller = "a" * 40, "b" * 40
        self.arguments.source_repository = "example/source"
        self.broker_arguments.source_repository = "example/source"
        for item in (self.original_run, self.original_job, self.original_check):
            item["head_sha"] = original_controller
        for item in (self.current_run, self.current_job):
            item["head_sha"] = current_controller
        self.artifact["workflow_run"]["head_sha"] = original_controller
        output = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(self.archive)) as source,
            zipfile.ZipFile(output, "w") as target,
        ):
            for name in source.namelist():
                data = source.read(name)
                if name.endswith("/measurement.json"):
                    document = json.loads(data)
                    document["measurement"]["source"]["repository_id"] = 11
                    document["measurement"]["producer"]["commit"] = original_controller
                    data = common.equivalent.encoded(document)
                target.writestr(name, data)
        self.archive = output.getvalue()
        self.artifact["digest"] = "sha256:" + hashlib.sha256(self.archive).hexdigest()
        authority = self.temporary / "authority.json"
        authority.write_bytes(common.equivalent.encoded({
            "schema": "common-test-source-authority-v1",
            "source_repository_id": 11,
            "consumer": {
                "source_sha": self.current_sha,
                "source_tree": self.tree,
                "run_id": 21,
                "run_attempt": 2,
                "controller_sha": current_controller,
            },
            "origins": [{
                "source_sha": self.original_sha,
                "source_tree": self.tree,
                "run_id": 20,
                "run_attempt": 1,
                "controller_sha": original_controller,
            }],
        }))
        for arguments in (self.arguments, self.broker_arguments):
            arguments.source_authority = authority
            arguments.source_authority_sha256 = hashlib.sha256(
                authority.read_bytes()
            ).hexdigest()
        original_read = self.read
        native_path = "git/commits/" + original_controller

        def read(repository, path):
            if path == native_path:
                self.assertEqual(repository, "example/project")
                self.api_calls.append((repository, path))
                return {"sha": original_controller, "tree": {"sha": self.tree}}
            return original_read(repository, path)

        self.read = read
        prepared, _ = self.prepare()
        self.consume()
        self.assertEqual((self.source / "count").read_text(), "1")
        self.assertEqual(len(self.executions.read_text().splitlines()), 1)
        result = json.loads(
            (self.measurements / self.key / "measurement.json").read_bytes()
        )
        self.assertFalse(result["measurement"]["executed"])
        self.assertEqual(result["measurement"]["producer"]["commit"], current_controller)
        original = result["origin"]["origin"]
        self.assertEqual(original["producer"]["commit"], original_controller)
        self.assertEqual(original["source"]["commit"], self.original_sha)
        self.assertEqual(original["source"]["repository_id"], 11)
        self.assertEqual(self.api_calls.count(("example/project", native_path)), 1)
        for mismatch in ("missing", "tree"):
            with self.subTest(mismatch=mismatch):
                document = copy.deepcopy(prepared)
                key = "example/project/" + native_path
                if mismatch == "missing":
                    del document["responses"][key]
                else:
                    document["responses"][key]["tree"]["sha"] = "c" * 40
                self.bind_evidence(document)
                (self.source / "count").write_text("1")
                self.consume()
                self.assert_stock()

    def test_evidence_schema_time_current_source_and_attempt_changes_run_stock(self):
        original, _ = self.prepare()
        changes = (
            ("schema", "unknown"),
            (
                "created_at",
                (datetime.now(timezone.utc) - timedelta(minutes=46)).isoformat(),
            ),
            (
                "created_at",
                (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
            ),
            ("source", {**original["source"], "commit": "a" * 40}),
            ("source", {**original["source"], "tree": "e" * 40}),
            ("source", {**original["source"], "repository_id": 11}),
            ("producer", {**original["producer"], "run_id": 22}),
            ("producer", {**original["producer"], "run_attempt": 1}),
            ("producer", {**original["producer"], "step": "Another step"}),
            ("responses", {}),
        )
        for name, value in changes:
            with self.subTest(field=name, value=value):
                (self.source / "count").write_text("1")
                self.bind_evidence({**copy.deepcopy(original), name: value})
                self.consume()
                self.assert_stock()

    def test_broker_also_accepts_a_queued_future_complete_step(self):
        self.current_job["steps"][1]["status"] = "queued"
        document, _ = self.prepare()
        self.assertIn("50", document["archives"])
        self.consume()
        self.assertEqual((self.source / "count").read_text(), "1")

    def test_original_job_after_first_page_keeps_verified_offline_reuse(self):
        original_read = self.read

        def read(repository, path):
            if path == "actions/runs/20/attempts/1/jobs?per_page=100":
                return {
                    "jobs": [
                        {
                            **self.original_job,
                            "id": 100 + index,
                            "name": f"Other test {index}",
                        }
                        for index in range(100)
                    ],
                    "total_count": 101,
                }
            if path == "actions/runs/20/attempts/1/jobs?per_page=100&page=2":
                return {"jobs": [self.original_job], "total_count": 101}
            return original_read(repository, path)

        with patch.object(self, "read", side_effect=read):
            document, _ = self.prepare()
        self.assertIn("50", document["archives"])
        self.assertIn(
            "example/project/actions/runs/20/attempts/1/jobs?per_page=100&page=2",
            document["responses"],
        )
        self.consume()
        self.assertEqual((self.source / "count").read_text(), "1")

    def test_declared_stock_scopes_avoid_history_but_keep_the_complete_command(self):
        self.broker_arguments.scope = ["unit/full", "another/full"]
        document, download = self.prepare()
        self.assertEqual(document["archives"], {})
        download.assert_not_called()
        self.assertEqual(
            [path for _, path in self.api_calls],
            [
                "actions/runs/21",
                "actions/runs/21/attempts/2/jobs?per_page=100",
            ],
        )
        with (
            patch.object(common, "api", side_effect=AssertionError("Unexpected API")),
            patch.object(
                common, "download", side_effect=AssertionError("Unexpected download")
            ),
        ):
            self.assertEqual(common.execute(self.arguments), 0)
            self.assertEqual(
                common.execute(
                    self.arguments,
                    run=lambda *args, **kwargs: subprocess.CompletedProcess(args, 17),
                ),
                17,
            )
        self.assert_stock()
        self.assertFalse((self.measurements / self.key).exists())

    def test_merge_queue_run_prepares_identity_without_history_for_a_same_commit_record(self):
        self.current_run["event"] = "merge_group"
        document, download = self.prepare()
        self.assertEqual(document["archives"], {})
        download.assert_not_called()
        self.assertEqual(
            [path for _, path in self.api_calls],
            ["actions/runs/21", "actions/runs/21/attempts/2/jobs?per_page=100"],
        )
        # A stock scope still records nothing; an enrolled scope records its original offline.
        self.arguments.scope = "healthcare-python-main-0"
        with (
            patch.object(common, "api", side_effect=AssertionError("Unexpected API")),
            patch.object(common, "download", side_effect=AssertionError("Unexpected download")),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(common.execute(self.arguments), 0)
        key = hashlib.sha256(self.arguments.scope.encode()).hexdigest()
        record = json.loads((self.measurements / key / "measurement.json").read_bytes())
        self.assertTrue(record["measurement"]["executed"])
        self.assertIsNone(record["origin"])
        self.assertEqual(record["measurement"]["inputs"]["execution_profile"], "same-commit-v1")
        self.assertEqual(record["measurement"]["producer"]["run_id"], 21)

    def test_declared_content_scopes_keep_authenticated_discovery(self):
        for index, scopes in enumerate(
            (
                [common.CONTENT_SCOPE],
                [common.PYTEST_CONTENT_SCOPE],
                ["unit/full", common.CONTENT_SCOPE],
                ["healthcare-python-main-0"],
                ["same-tree-unit-0"],
            )
        ):
            with self.subTest(scopes=scopes):
                self.broker_arguments.directory = (
                    self.temporary / f"content-evidence-{index}"
                )
                self.broker_arguments.scope = scopes
                document, download = self.prepare()
                self.assertIn("50", document["archives"])
                download.assert_called_once_with("example/project", 50)
                self.consume()
                self.assertEqual((self.source / "count").read_text(), "1")

    def test_empty_history_metadata_is_read_once_per_run_without_job_or_detail_reads(
        self,
    ):
        original_read = self.read
        history = [
            {**self.original_run, "id": identifier} for identifier in range(100, 130)
        ]

        def read(repository, path):
            if path == "actions/workflows/ci.yml/runs?status=success&per_page=30":
                self.api_calls.append((repository, path))
                return {"workflow_runs": copy.deepcopy(history)}
            if any(
                path == f"actions/runs/{run['id']}/artifacts?per_page=100"
                for run in history
            ):
                self.api_calls.append((repository, path))
                return {"artifacts": []}
            return original_read(repository, path)

        self.read = read
        for index, (scopes, expected_reads) in enumerate(
            (([], 33), ([common.CONTENT_SCOPE], 33), (["unit/full"], 2))
        ):
            with self.subTest(scopes=scopes):
                self.broker_arguments.directory = (
                    self.temporary / f"empty-evidence-{index}"
                )
                self.broker_arguments.scope = scopes
                self.api_calls.clear()
                document, download = self.prepare()
                self.assertEqual(len(self.api_calls), expected_reads)
                self.assertEqual(document["archives"], {})
                download.assert_not_called()

    def test_expired_or_foreign_artifact_does_not_fetch_original_run_or_job(self):
        original = copy.deepcopy(self.artifact)
        for index, artifact in enumerate(
            (
                {**original, "expired": True},
                {**original, "name": "common-tests-99-1-30"},
            )
        ):
            with self.subTest(artifact=artifact["name"]):
                self.artifact = artifact
                self.broker_arguments.directory = (
                    self.temporary / f"absent-evidence-{index}"
                )
                self.api_calls.clear()
                document, download = self.prepare()
                self.assertEqual(len(self.api_calls), 4)
                self.assertEqual(document["archives"], {})
                download.assert_not_called()

    def test_artifact_prefilter_keeps_complete_pagination_and_selected_proof(self):
        original_read = self.read

        def read(repository, path):
            if path == "actions/runs/20/artifacts?per_page=100":
                self.api_calls.append((repository, path))
                return {
                    "artifacts": [
                        {"id": identifier, "name": "unrelated"}
                        for identifier in range(100, 200)
                    ]
                }
            if path == "actions/runs/20/artifacts?per_page=100&page=2":
                self.api_calls.append((repository, path))
                return {"artifacts": [copy.deepcopy(self.artifact)]}
            return original_read(repository, path)

        self.read = read
        document, download = self.prepare()
        self.assertIn("50", document["archives"])
        download.assert_called_once_with("example/project", 50)
        self.assertEqual(
            self.api_calls.count(
                ("example/project", "actions/runs/20/artifacts?per_page=100&page=2")
            ),
            1,
        )
        self.consume()
        self.assertEqual((self.source / "count").read_text(), "1")

    def test_declared_stock_scope_still_rejects_a_changed_current_checkout_tree(self):
        original_read = self.read
        self.current_run["head_sha"] = "e" * 40
        self.broker_arguments.scope = ["unit/full"]

        def read(repository, path):
            if path == "git/commits/" + "e" * 40:
                return {"sha": "e" * 40, "tree": {"sha": "f" * 40}}
            return original_read(repository, path)

        with (
            patch.object(common, "api", side_effect=read),
            self.assertRaisesRegex(
                ValueError, "Current executed checkout tree differs"
            ),
        ):
            broker.prepare(self.broker_arguments)
        self.assertFalse((self.broker_arguments.directory / "evidence.json").exists())

    def test_unadmitted_run_is_not_inspected_and_changed_run_identity_is_not_retained(
        self,
    ):
        authority = self.temporary / "authority.json"
        authority.write_text(json.dumps({"source_repository_id": 10, "origins": []}))
        self.broker_arguments.source_authority = authority
        self.broker_arguments.source_authority_sha256 = hashlib.sha256(
            authority.read_bytes()
        ).hexdigest()
        document, download = self.prepare()
        self.assertEqual(document["archives"], {})
        self.assertEqual(len(self.api_calls), 3)
        download.assert_not_called()

        self.broker_arguments.source_authority = None
        self.broker_arguments.directory = self.temporary / "changed-run-evidence"
        original_read = self.read

        def read(repository, path):
            result = original_read(repository, path)
            if path == "actions/runs/20":
                result["id"] = 22
            return result

        self.read = read
        document, download = self.prepare()
        self.assertEqual(document["archives"], {})
        download.assert_not_called()

    def test_tampered_or_malformed_broker_metadata_runs_stock_and_removes_stale_measurements(
        self,
    ):
        self.prepare()
        path = self.broker_arguments.directory / "evidence.json"
        path.write_text("{malformed evidence")
        stale = self.measurements / self.key / "stale-marker"
        stale.write_text("Never publish this record")
        self.consume()
        self.assert_stock()
        self.assertFalse(stale.exists())
        self.assertFalse(stale.parent.exists())
        (self.source / "count").write_text("1")
        self.bind_evidence()
        self.consume()
        self.assert_stock()

    def test_tampered_or_redirected_raw_archive_requires_complete_execution(self):
        original, _ = self.prepare()
        archive = self.broker_arguments.directory / "50.zip"
        original_bytes = archive.read_bytes()
        for kind in ("bytes", "digest", "path"):
            with self.subTest(kind=kind):
                archive.write_bytes(
                    original_bytes + b"tampered" if kind == "bytes" else original_bytes
                )
                document = copy.deepcopy(original)
                if kind == "digest":
                    document["archives"]["50"]["sha256"] = "e" * 64
                if kind == "path":
                    document["archives"]["50"]["file"] = "../50.zip"
                self.bind_evidence(document)
                (self.source / "count").write_text("1")
                self.consume()
                self.assert_stock()

    def test_original_failed_partial_foreign_or_superseded_native_proof_cannot_be_reused(
        self,
    ):
        original, _ = self.prepare()
        cases = (
            ("actions/runs/20", "conclusion", "failure"),
            ("actions/runs/20", "run_attempt", 2),
            ("actions/runs/20", "head_repository", {"id": 11}),
            ("actions/jobs/30", "conclusion", "skipped"),
            ("actions/jobs/30", "run_attempt", 2),
            (
                "actions/jobs/30",
                "steps",
                [
                    {**self.original_job["steps"][0], "conclusion": "skipped"},
                    self.original_job["steps"][1],
                ],
            ),
            (
                "actions/runs/20/artifacts?per_page=100",
                "artifacts",
                [{**self.artifact, "expired": True}],
            ),
            ("check-runs/31", "app", {"id": 99}),
            ("check-runs/31", "head_sha", "e" * 40),
            ("check-runs/31", "details_url", "https://example.invalid/"),
        )
        for path, field, value in cases:
            with self.subTest(path=path, field=field):
                document = copy.deepcopy(original)
                document["responses"]["example/project/" + path][field] = value
                self.bind_evidence(document)
                (self.source / "count").write_text("1")
                self.consume()
                self.assert_stock()

    def test_prefetched_reused_measurement_is_not_an_original_complete_execution(self):
        output = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(self.archive)) as source,
            zipfile.ZipFile(output, "w") as target,
        ):
            for name in source.namelist():
                data = source.read(name)
                if name.endswith("/measurement.json"):
                    document = json.loads(data)
                    document["measurement"]["executed"] = False
                    data = common.equivalent.encoded(document)
                target.writestr(name, data)
        self.archive = output.getvalue()
        self.artifact["digest"] = "sha256:" + hashlib.sha256(self.archive).hexdigest()
        self.api_calls.clear()
        document, _ = self.prepare()
        self.assertEqual(document["archives"], {})
        self.assertNotIn(("example/project", "check-runs/31"), self.api_calls)
        # Even if a reused archive is injected into offline evidence, consume() rejects it.
        (self.broker_arguments.directory / "50.zip").write_bytes(self.archive)
        document["archives"]["50"] = {
            "file": "50.zip",
            "sha256": hashlib.sha256(self.archive).hexdigest(),
        }
        document["responses"][
            "example/project/actions/workflows/ci.yml/runs?status=success&per_page=30"
        ] = {"workflow_runs": [self.original_run]}
        document["responses"]["example/project/actions/jobs/30"] = self.original_job
        document["responses"]["example/project/check-runs/31"] = self.original_check
        document["responses"][
            "example/project/git/commits/" + self.original_sha
        ] = {"sha": self.original_sha, "tree": {"sha": self.tree}}
        self.bind_evidence(document)
        self.consume()
        self.assert_stock()

    def test_broker_rejects_changed_archive_digest_before_retaining_candidate(self):
        self.artifact["digest"] = "sha256:" + "e" * 64
        document, download = self.prepare()
        self.assertEqual(document["archives"], {})
        self.assertEqual(
            document["responses"][
                "example/project/actions/workflows/ci.yml/runs?status=success&per_page=30"
            ],
            {"workflow_runs": []},
        )
        download.assert_called_once_with("example/project", 50)
        self.consume()
        self.assert_stock()

    def test_source_changed_after_preparation_cannot_consume_previous_current_snapshot(
        self,
    ):
        self.prepare()
        self.commit("Another current commit", "--allow-empty")
        self.consume()
        self.assert_stock()

    def test_preparation_requires_one_future_complete_step_after_active_broker(self):
        original = copy.deepcopy(self.current_job["steps"])
        cases = (
            [original[0]],
            [*original, copy.deepcopy(original[1])],
            [*original, copy.deepcopy(original[0])],
            [original[1], original[2]],
            [{**original[0], "status": "pending"}, *original[1:]],
            [
                original[0],
                {**original[1], "status": "completed", "conclusion": "success"},
                original[2],
            ],
            [original[0], {**original[1], "status": "in_progress"}, original[2]],
            [original[0], {**original[1], "status": "unknown"}, original[2]],
            [original[0], {**original[1], "number": 1}, original[2]],
            [original[0], {**original[1], "number": 0}, original[2]],
        )
        for index, steps in enumerate(cases):
            with self.subTest(steps=steps):
                self.current_job["steps"] = steps
                self.broker_arguments.directory = (
                    self.temporary / f"invalid-evidence-{index}"
                )
                with (
                    patch.object(common, "api", side_effect=self.read),
                    patch.object(common, "download", return_value=self.archive),
                    self.assertRaises(ValueError),
                ):
                    broker.prepare(self.broker_arguments)

    def test_partial_or_malformed_optional_archive_is_not_retained(self):
        for index, error in enumerate(
            (
                http.client.IncompleteRead(b"partial", 10),
                AttributeError("Malformed archive"),
            )
        ):
            with self.subTest(error=type(error).__name__):
                self.broker_arguments.directory = (
                    self.temporary / f"unavailable-{index}"
                )
                with (
                    patch.object(broker.time, "sleep") as slept,
                    patch.object(common, "api", side_effect=self.read),
                    patch.object(common, "download", side_effect=error) as download,
                ):
                    document = broker.prepare(self.broker_arguments)
                transient = isinstance(error, http.client.IncompleteRead)
                self.assertEqual(download.call_count, 4 if transient else 1)
                self.assertEqual(slept.call_count, 3 if transient else 0)
                self.assertEqual(document["archives"], {})
                self.assertEqual(
                    document["responses"][
                        "example/project/actions/workflows/ci.yml/runs?status=success&per_page=30"
                    ],
                    {"workflow_runs": []},
                )
                self.assertFalse(list(self.broker_arguments.directory.glob("*.zip")))

    def test_cli_evidence_failure_does_not_abort_the_required_complete_step(self):
        for index, error in enumerate(
            (
                http.client.IncompleteRead(b"partial", 10),
                AttributeError("Malformed API response"),
            )
        ):
            directory = self.temporary / f"cli-unavailable-{index}"
            output = io.StringIO()
            with (
                self.subTest(error=type(error).__name__),
                patch.object(common, "current_producer", side_effect=error),
                patch.object(
                    sys,
                    "argv",
                    [
                        str(SCRIPTS / "common_test_broker.py"),
                        "--source-root",
                        str(self.source),
                        "--source-repository",
                        "example/project",
                        "--step",
                        self.arguments.step,
                        "--scope",
                        "unit/full",
                        "--scope",
                        "another/full",
                        "--directory",
                        str(directory),
                    ],
                ),
                patch.object(sys, "pycache_prefix", sys.pycache_prefix),
                patch.object(sys, "dont_write_bytecode", sys.dont_write_bytecode),
                redirect_stdout(output),
            ):
                runpy.run_path(
                    str(SCRIPTS / "common_test_broker.py"), run_name="__main__"
                )
            self.assertIn("Full common-test execution required:", output.getvalue())
            self.assertFalse((directory / "evidence.json").exists())

    def test_retained_unchanged_original_job_from_earlier_attempt_is_reused_offline(
        self,
    ):
        self.original_run["run_attempt"] = 2
        self.original_run_jobs = [
            copy.deepcopy(self.original_job),
            {
                **copy.deepcopy(self.original_job),
                "id": 39,
                "run_attempt": 2,
                "steps": [],
            },
        ]
        document, download = self.prepare()
        self.assertIn("50", document["archives"])
        download.assert_called_once_with("example/project", 50)
        self.consume()
        self.assertEqual((self.source / "count").read_text(), "1")
        record = json.loads(
            (self.measurements / self.key / "measurement.json").read_bytes()
        )
        self.assertFalse(record["measurement"]["executed"])
        self.assertEqual(record["origin"]["origin"]["producer"]["run_attempt"], 1)

    def test_merge_queue_same_tree_scope_discovers_pr_history_and_skips_mismatched_trees(
        self,
    ):
        self.arguments.scope = "same-tree-unit-0"
        self.original_run["event"] = "pull_request"
        self.current_run["event"] = "merge_group"
        self.commit("Same-tree merge queue candidate", "--allow-empty")
        queue_sha = self.git("rev-parse", "HEAD")
        self.current_run["head_sha"] = queue_sha
        self.current_job["head_sha"] = queue_sha
        os.environ["GITHUB_SHA"] = queue_sha

        reused_archive_io = io.BytesIO()
        with (
            zipfile.ZipFile(io.BytesIO(self.archive)) as src,
            zipfile.ZipFile(reused_archive_io, "w") as dst,
        ):
            for entry in src.infolist():
                payload = src.read(entry.filename)
                if entry.filename.endswith("/measurement.json"):
                    parsed = json.loads(payload)
                    parsed["measurement"]["executed"] = False
                    payload = common.equivalent.encoded(parsed)
                dst.writestr(entry.filename, payload)
        reused_bytes = reused_archive_io.getvalue()
        wrong_tree_run = {
            **self.original_run,
            "id": 99,
            "head_sha": "f" * 40,
            "head_commit": {"id": "f" * 40, "tree_id": "0" * 40},
        }
        reused_runs = [
            {
                **self.original_run,
                "id": 98 - offset,
                "head_commit": {"id": self.original_sha, "tree_id": self.tree},
            }
            for offset in range(7)
        ]
        matching_run = {
            **self.original_run,
            "head_commit": {"id": self.original_sha, "tree_id": self.tree},
        }
        original_read = self.read
        original_archive = self.archive

        def read_with_noise(repository, path):
            if path == "actions/workflows/ci.yml/runs?status=success&per_page=30":
                self.api_calls.append((repository, path))
                return {"workflow_runs": [wrong_tree_run, *reused_runs, matching_run]}
            for run in reused_runs:
                rid = run["id"]
                if path == f"actions/runs/{rid}":
                    return copy.deepcopy(run)
                if path == f"actions/runs/{rid}/attempts/1/jobs?per_page=100":
                    return {"jobs": [self.original_job], "total_count": 1}
                if path == f"actions/runs/{rid}/artifacts?per_page=100":
                    return {
                        "artifacts": [
                            {
                                **self.artifact,
                                "id": rid * 10,
                                "name": f"common-tests-{rid}-1-30",
                                "digest": "sha256:" + hashlib.sha256(reused_bytes).hexdigest(),
                            }
                        ]
                    }
            return original_read(repository, path)

        self.broker_arguments.scope = ["same-tree-unit-0"]
        with (
            patch.object(common, "api", side_effect=read_with_noise),
            patch.object(
                common,
                "download",
                side_effect=lambda _repo, aid: reused_bytes if aid >= 900 else original_archive,
            ),
        ):
            document = broker.prepare(self.broker_arguments)
        self.arguments.evidence_directory = self.broker_arguments.directory
        self.bind_evidence()
        self.assertIn("50", document["archives"])
        self.assertNotIn("980", document["archives"])
        self.assertNotIn("970", document["archives"])
        self.assertFalse(
            any("/runs/99/" in path for _, path in self.api_calls),
            "Mismatched head_commit.tree_id should skip artifact/job API reads",
        )
        # Re-record original with same-tree-unit-0 scope so fingerprints match.
        (self.source / "count").unlink()
        self.measurements = self.temporary / "same-tree-measurements"
        self.arguments.measurements = self.measurements
        self.arguments.evidence_directory = None
        self.arguments.evidence_sha256 = None
        with (
            patch.dict(os.environ, {"GITHUB_SHA": self.original_sha, "GITHUB_RUN_ID": "20", "GITHUB_RUN_ATTEMPT": "1"}),
            patch.object(common, "current_producer", return_value=(self.original_producer, self.original_run)),
            redirect_stdout(io.StringIO()),
        ):
            self.git("checkout", "-q", self.original_sha)
            self.assertEqual(
                common.execute_isolated(
                    self.arguments,
                    read=lambda *_: {"id": 10},
                    choose=lambda *_: (None, None),
                ),
                0,
            )
            self.git("checkout", "-q", queue_sha)
        new_zip = io.BytesIO()
        with zipfile.ZipFile(new_zip, "w") as dst:
            for path in self.measurements.rglob("*"):
                if path.is_file():
                    dst.writestr(path.relative_to(self.measurements).as_posix(), path.read_bytes())
        new_bytes = new_zip.getvalue()
        self.artifact["digest"] = "sha256:" + hashlib.sha256(new_bytes).hexdigest()
        (self.source / "count").unlink()
        os.environ["GITHUB_RUN_ID"] = "21"
        os.environ["GITHUB_RUN_ATTEMPT"] = "2"
        os.environ["GITHUB_SHA"] = queue_sha
        self.broker_arguments.directory = self.temporary / "same-tree-evidence"
        with (
            patch.object(common, "api", side_effect=read_with_noise),
            patch.object(
                common,
                "download",
                side_effect=lambda _repo, aid: reused_bytes if aid >= 900 else new_bytes,
            ),
        ):
            broker.prepare(self.broker_arguments)
        self.arguments.evidence_directory = self.broker_arguments.directory
        self.bind_evidence()
        self.key = hashlib.sha256(self.arguments.scope.encode()).hexdigest()
        self.consume()
        self.assertEqual((self.source / "count").read_text(), "1")
        result = json.loads((self.measurements / self.key / "measurement.json").read_bytes())
        self.assertFalse(result["measurement"]["executed"])
        self.assertEqual(result["origin"]["origin"]["source"]["commit"], self.original_sha)

    def test_superseded_original_job_in_retried_run_is_skipped_by_broker(self):
        self.original_run["run_attempt"] = 2
        self.original_run_jobs = [
            copy.deepcopy(self.original_job),
            {
                **copy.deepcopy(self.original_job),
                "id": 39,
                "run_attempt": 2,
                "conclusion": "failure",
            },
        ]
        document, download = self.prepare()
        self.assertEqual(document["archives"], {})
        download.assert_not_called()
        (self.source / "count").write_text("1")
        self.consume()
        self.assert_stock()

    def test_broker_retries_transient_api_and_download_errors_without_dropping_reuse(self):
        runs_calls, jobs_calls, artifacts_calls, dl_calls = 0, 0, 0, 0

        def flaky_read(repository, path):
            nonlocal runs_calls, jobs_calls, artifacts_calls
            if path == "actions/workflows/ci.yml/runs?status=success&per_page=30":
                runs_calls += 1
                if runs_calls == 1:
                    raise urllib.error.HTTPError(
                        f"https://api.github.com/repos/{repository}/{path}",
                        502,
                        "Bad Gateway",
                        None,
                        io.BytesIO(),
                    )
            if path == "actions/runs/20/attempts/1/jobs?per_page=100":
                jobs_calls += 1
                if jobs_calls == 1:
                    raise urllib.error.HTTPError(
                        f"https://api.github.com/repos/{repository}/{path}",
                        502,
                        "Bad Gateway",
                        None,
                        io.BytesIO(),
                    )
            if path == "actions/runs/20/artifacts?per_page=100":
                artifacts_calls += 1
                if artifacts_calls == 1:
                    raise ConnectionResetError("connection reset by peer")
            return self.read(repository, path)

        def flaky_download(_repository, _identifier):
            nonlocal dl_calls
            dl_calls += 1
            if dl_calls == 1:
                raise urllib.error.HTTPError(
                    "https://api.github.com/repos/example/project/actions/artifacts/50/zip",
                    503,
                    "Service Unavailable",
                    None,
                    io.BytesIO(),
                )
            if dl_calls == 2:
                raise urllib.error.URLError("temporary failure in name resolution")
            return self.archive

        with (
            patch.object(broker.time, "sleep") as slept,
            patch.object(common, "api", side_effect=flaky_read),
            patch.object(common, "download", side_effect=flaky_download),
        ):
            document = broker.prepare(self.broker_arguments)
        self.assertEqual(runs_calls, 2)
        self.assertEqual(jobs_calls, 2)
        self.assertEqual(artifacts_calls, 2)
        self.assertEqual(dl_calls, 3)
        self.assertEqual(slept.call_count, 5)
        self.assertIn(str(self.artifact["id"]), document["archives"])
        self.arguments.evidence_directory = self.broker_arguments.directory
        self.bind_evidence()
        (self.source / "count").write_text("1")
        self.consume()
        key = hashlib.sha256(self.arguments.scope.encode()).hexdigest()
        result = json.loads((self.measurements / key / "measurement.json").read_bytes())
        self.assertFalse(result["measurement"]["executed"])

    def test_broker_does_not_retry_non_transient_http_errors(self):
        calls = 0

        def not_found():
            nonlocal calls
            calls += 1
            raise urllib.error.HTTPError(
                "https://api.github.com/repos/example/project/actions/runs/20/jobs",
                404,
                "Not Found",
                None,
                io.BytesIO(),
            )

        with patch.object(broker.time, "sleep") as slept:
            with self.assertRaises(urllib.error.HTTPError) as raised:
                broker._with_transient_retry(not_found)
        try:
            self.assertEqual(raised.exception.code, 404)
        finally:
            raised.exception.close()
        self.assertEqual(calls, 1)
        slept.assert_not_called()

    def test_broker_does_not_retry_tls_certificate_errors_and_retries_incomplete_read(self):
        cert_calls = 0

        def bad_cert():
            nonlocal cert_calls
            cert_calls += 1
            raise urllib.error.URLError(ssl.SSLCertVerificationError("certificate verify failed"))

        with patch.object(broker.time, "sleep") as slept:
            with self.assertRaises(urllib.error.URLError):
                broker._with_transient_retry(bad_cert)
        self.assertEqual(cert_calls, 1)
        slept.assert_not_called()

        read_calls = 0

        def flaky_incomplete():
            nonlocal read_calls
            read_calls += 1
            if read_calls == 1:
                raise http.client.IncompleteRead(b"part", 4)
            return b"complete"

        with patch.object(broker.time, "sleep") as slept:
            self.assertEqual(broker._with_transient_retry(flaky_incomplete), b"complete")
        self.assertEqual(read_calls, 2)
        self.assertEqual(slept.call_count, 1)

    def test_broker_aborts_without_evidence_when_deadline_expires(self):
        with (
            patch.object(broker, "BROKER_DEADLINE_SECONDS", 0),
            patch.object(common, "api", side_effect=self.read),
            patch.object(common, "download", return_value=self.archive),
            self.assertRaisesRegex(TimeoutError, "deadline exceeded"),
        ):
            broker.prepare(self.broker_arguments)
        self.assertFalse(list(self.broker_arguments.directory.glob("*.zip")))
        self.assertFalse((self.broker_arguments.directory / "evidence.json").exists())


if __name__ == "__main__":
    unittest.main()
