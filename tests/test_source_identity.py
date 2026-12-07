"""Tests for source_identity rate-limit metadata, ETag 304 reuse, and fanout identity checks."""

from contextlib import redirect_stdout
from email.message import Message
import importlib.util
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


IDENTITY = _load("source_identity_under_test", "scripts/source_identity.py")
COMMON = _load("common_test_result_under_test", "scripts/common_test_result.py")

SOURCE = "a" * 40
BASE = "b" * 40
REVISION = "c" * 40
REPO = "EndurantDevs/healthcare-mrf-api"


class _FakeResponse:
    def __init__(self, body=b"{}", *, status=200, headers=None):
        self._body = body
        self.status = status
        msg = Message()
        for key, value in (headers or {}).items():
            msg[key] = value
        self.headers = msg

    def read(self, _limit=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


def _http_error(url, code, headers=None, body=b"sensitive-body"):
    msg = Message()
    for key, value in (headers or {}).items():
        msg[key] = value
    return urllib.error.HTTPError(url, code, f"HTTP {code}", msg, io.BytesIO(body))


class SourceIdentityQuotaTests(unittest.TestCase):
    def setUp(self):
        IDENTITY._clear_etag_cache()
        COMMON._clear_etag_cache()

    def tearDown(self):
        IDENTITY._clear_etag_cache()
        COMMON._clear_etag_cache()

    def test_api_annotates_allowlisted_numeric_rate_limit_headers_without_reading_body(self):
        error = _http_error(
            f"https://api.github.com/repos/{REPO}/pulls/1",
            403,
            headers={
                "X-RateLimit-Limit": "15000",
                "X-RateLimit-Remaining": "0",
                "X-RateLimit-Used": "15000",
                "X-RateLimit-Reset": "1796650000",
                "Retry-After": "120",
                "X-Other": "secret",
            },
        )
        with patch.dict(os.environ, {"GH_TOKEN": "tok-1"}), \
                patch.object(urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(urllib.error.HTTPError) as raised:
                IDENTITY.api(REPO, "pulls/1")
        notes = getattr(raised.exception, "__notes__", [])
        self.assertEqual(
            notes,
            [
                "HTTP response numeric metadata: X-RateLimit-Limit=15000, "
                "X-RateLimit-Remaining=0, X-RateLimit-Used=15000, "
                "X-RateLimit-Reset=1796650000, Retry-After=120"
            ],
        )
        self.assertEqual(error.read(), b"sensitive-body")
        error.close()

    def test_api_reuses_etag_on_304_isolates_tokens_and_evicts_on_delete(self):
        seen_headers = []

        def fake_urlopen(request, timeout=30):
            seen_headers.append((
                request.get_method(),
                request.full_url,
                request.get_header("Authorization"),
                request.get_header("If-none-match"),
            ))
            if request.get_method() == "DELETE":
                return _FakeResponse(b"", status=204)
            if request.get_header("If-none-match") == 'W/"abc"':
                raise _http_error(
                    request.full_url,
                    304,
                    headers={"X-RateLimit-Limit": "15000", "X-RateLimit-Remaining": "14999"},
                )
            return _FakeResponse(
                b'{"id": 1, "items": [1]}',
                headers={
                    "ETag": 'W/"abc"',
                    "X-RateLimit-Limit": "15000",
                    "X-RateLimit-Remaining": "14999",
                },
            )

        with patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
            with patch.dict(os.environ, {"GH_TOKEN": "tok-a"}):
                first = IDENTITY.api(REPO, "actions/runs/9/artifacts?per_page=100")
                first["items"].append(2)
                second = IDENTITY.api(REPO, "actions/runs/9/artifacts?per_page=100")
                self.assertEqual(second, {"id": 1, "items": [1]})
                IDENTITY.api(REPO, "actions/artifacts/5", method="DELETE")
                IDENTITY.api(REPO, "actions/runs/9/artifacts?per_page=100")
            with patch.dict(os.environ, {"GH_TOKEN": "tok-b"}):
                IDENTITY.api(REPO, "actions/runs/9/artifacts?per_page=100")

        self.assertIsNone(seen_headers[0][3])
        self.assertEqual(seen_headers[1][3], 'W/"abc"')
        self.assertEqual(seen_headers[2][0], "DELETE")
        self.assertIsNone(seen_headers[3][3])  # evicted after artifact delete
        self.assertIsNone(seen_headers[4][3])  # isolated by token
        self.assertIn("X-RateLimit-Limit=15000", IDENTITY.last_rate_limit_metadata())

    def test_spurious_304_without_cache_still_raises(self):
        error = _http_error(f"https://api.github.com/repos/{REPO}/pulls/1", 304)
        with patch.dict(os.environ, {"GH_TOKEN": "tok-1"}), \
                patch.object(urllib.request, "urlopen", side_effect=error), \
                self.assertRaises(urllib.error.HTTPError):
            IDENTITY.api(REPO, "pulls/1")
        error.close()

    def test_common_json_request_reuses_etag_on_304_and_records_rate_limit(self):
        calls = []

        def fake_urlopen(request, timeout=30):
            calls.append(request.get_header("If-none-match"))
            if request.get_header("If-none-match") == '"v1"':
                raise _http_error(
                    request.full_url,
                    304,
                    headers={"X-RateLimit-Limit": "15000", "X-RateLimit-Remaining": "14950"},
                )
            return _FakeResponse(
                b'{"ok": true}',
                headers={
                    "ETag": '"v1"',
                    "X-RateLimit-Limit": "15000",
                    "X-RateLimit-Remaining": "14950",
                },
            )

        with patch.object(urllib.request, "urlopen", side_effect=fake_urlopen):
            req1 = urllib.request.Request(
                f"https://api.github.com/repos/{REPO}/actions/runs/1",
                headers={"Authorization": "Bearer tok"},
            )
            req2 = urllib.request.Request(
                f"https://api.github.com/repos/{REPO}/actions/runs/1",
                headers={"Authorization": "Bearer tok"},
            )
            self.assertEqual(COMMON.json_request(req1), {"ok": True})
            self.assertEqual(COMMON.json_request(req2), {"ok": True})
        self.assertEqual(calls, [None, '"v1"'])
        self.assertIn("X-RateLimit-Limit=15000", COMMON.last_rate_limit_metadata())

    def test_fanout_event_identity_skips_live_api_only_for_allowlisted_jobs(self):
        pr_payload = {
            "repository": {"full_name": REPO, "private": False},
            "pull_request": {
                "number": 42,
                "state": "open",
                "title": "fix(test): sample title",
                "head": {"sha": SOURCE},
                "base": {"sha": BASE, "ref": "dev", "repo": {"full_name": REPO}},
            },
        }
        with patch.object(IDENTITY, "api", side_effect=AssertionError("unexpected API call")):
            resolved = IDENTITY.resolve_identity(
                REPO, "pull_request", pr_payload, SOURCE, "refs/pull/42/merge", verify_live=False
            )
        self.assertEqual(resolved["source_sha"], SOURCE)
        self.assertEqual(resolved["base_sha"], BASE)
        self.assertEqual(resolved["pr_number"], "42")

        mg_payload = {
            "action": "checks_requested",
            "repository": {"full_name": REPO, "private": False},
            "merge_group": {
                "head_sha": SOURCE,
                "base_sha": BASE,
                "head_ref": f"refs/heads/gh-readonly-queue/dev/pr-42-{BASE[:12]}",
                "base_ref": "refs/heads/dev",
            },
        }
        with patch.object(IDENTITY, "api", side_effect=AssertionError("unexpected API call")):
            resolved = IDENTITY.resolve_identity(
                REPO,
                "merge_group",
                mg_payload,
                SOURCE,
                mg_payload["merge_group"]["head_ref"],
                verify_live=False,
            )
        self.assertEqual((resolved["source_sha"], resolved["base_sha"]), (SOURCE, BASE))

        push_single = {
            "repository": {"full_name": REPO, "private": False},
            "ref": "refs/heads/dev",
            "after": SOURCE,
            "before": BASE,
            "deleted": False,
            "commits": [{"id": SOURCE}],
        }
        with patch.object(IDENTITY, "api", side_effect=AssertionError("unexpected API call")):
            resolved = IDENTITY.resolve_identity(
                REPO, "push", push_single, SOURCE, "refs/heads/dev", verify_live=False
            )
        self.assertEqual(resolved["single_parent"], "1")

        # Multi-commit push falls back to live API verification even when verify_live=False.
        push_multi = {**push_single, "commits": [{"id": BASE}, {"id": SOURCE}]}
        with patch.object(
            IDENTITY,
            "api",
            return_value={"sha": SOURCE, "parents": [{"sha": BASE}]},
        ) as api_mock:
            resolved = IDENTITY.resolve_identity(
                REPO, "push", push_multi, SOURCE, "refs/heads/dev", verify_live=False
            )
        api_mock.assert_called_once_with(REPO, f"commits/{SOURCE}")
        self.assertNotIn("single_parent", resolved)

        # main() skips live API only for allowlisted Healthcare fanout jobs.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            event_path = root / "event.json"
            event_path.write_text(json.dumps(push_single))
            env_file = root / "env"
            out_file = root / "out"
            base_env = {
                "CI_REVISION": REVISION,
                "GITHUB_REPOSITORY": REPO,
                "GITHUB_EVENT_NAME": "push",
                "GITHUB_EVENT_PATH": str(event_path),
                "GITHUB_SHA": SOURCE,
                "GITHUB_REF": "refs/heads/dev",
                "RUNNER_TEMP": str(root),
                "GITHUB_ENV": str(env_file),
                "GITHUB_OUTPUT": str(out_file),
                "SOURCE_IDENTITY_FANOUT": "1",
            }
            with patch.dict(os.environ, {**base_env, "GITHUB_JOB": "python-tests"}, clear=True), \
                    patch.object(IDENTITY, "api", side_effect=AssertionError("unexpected API call")), \
                    patch.object(sys, "argv", ["source_identity.py"]):
                IDENTITY.main()
            self.assertIn("SOURCE_IDENTITY_SINGLE_PARENT=1\n", env_file.read_text())

            for live_job in ("python-quality", "measurement", "public-hygiene", "unknown-job"):
                env_file.write_text("")
                out_file.write_text("")
                with patch.dict(os.environ, {**base_env, "GITHUB_JOB": live_job}, clear=True), \
                        patch.object(
                            IDENTITY,
                            "api",
                            return_value={"sha": SOURCE, "parents": [{"sha": BASE}]},
                        ) as live_api, \
                        patch.object(sys, "argv", ["source_identity.py"]), \
                        redirect_stdout(io.StringIO()):
                    IDENTITY.main()
                live_api.assert_called_once()
                self.assertNotIn("SOURCE_IDENTITY_SINGLE_PARENT=1", env_file.read_text())


if __name__ == "__main__":
    unittest.main()
