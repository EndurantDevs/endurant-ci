"""Ensure V10 address corroboration PostgreSQL tests run with the compiled Rust scorer."""

import os
from pathlib import Path
import re
import unittest

import yaml

from tests import test_membership_refresh_ci as support

V10_TEST = "tests/test_address_corroboration_v10_postgres.py"
SCORER_BIN = "address_corroboration_score"
OPTIONAL_BINARIES = (
    "uhc_semantic_facts",
    SCORER_BIN,
)
REQUIRED_BINARIES = (
    "ptg2_scanner",
    "ptg2_provider_graph_v4",
    "raw_claim_check",
)
V10_BLOCK = (
    'if [ -f "$repository_root/' + V10_TEST + '" ]; then\n'
    + support.FUNCTIONS.split('if [ -f "$repository_root/' + V10_TEST + '" ]; then\n', 2)[2].split("\n  fi\n", 1)[0]
    + "\n  fi\n"
)


class AddressCorroborationV10Checks(unittest.TestCase):
    setUp = support.MembershipRefreshChecks.setUp
    shell = support.MembershipRefreshChecks.shell

    def _pure(self):
        stubs = "\n".join(
            f"{name}() {{ :; }}"
            for name in re.findall(r"^([a-z_]+_native_test_paths?)\(\)", support.FUNCTIONS, re.MULTILINE)
        )
        return self.shell(
            stubs
            + "\nmapfile() { capacity_tests=(tests/test_capacity_placeholder.py); }\n"
            "prepare_debug_rust_binaries() { :; }\n"
            "install_address_canon_wheel() { :; }\ntimeout() { :; }\n"
            'public_common_test_run() { printf "%s\\n" "$@" > "$SOURCE_ROOT/pure-arguments"; }\n'
            "run_python_main 0\n"
        )

    def _run_v10_block(self):
        return self.shell(
            'common_env=("HLTHPRT_PROVIDER_DIRECTORY_PROJECTION_POSTGRES_DSN=postgresql://postgres@127.0.0.1/test")\n'
            'env() { while [[ "$1" == *=* ]]; do export "$1"; shift; done; "$@"; }\n'
            'timeout() { shift 2; "$@"; }\n'
            'python() { printf "%s\\t%s\\t%s\\t%s\\n" '
            '"${HLTHPRT_PROVIDER_DIRECTORY_PROJECTION_POSTGRES_DSN:-}" '
            '"${HLTHPRT_ADDRESS_CORROBORATION_RUST_BIN:-}" '
            '"${HLTHPRT_ADDRESS_CORROBORATION_V10_POSTGRES_REQUIRED:-}" '
            '"$*" > "$SOURCE_ROOT/v10-call"; }\n'
            "run_v10_slice() {\n" + V10_BLOCK + "}\nrun_v10_slice\n"
        )

    def test_healthcare_workflow_stages_and_uploads_scorer_binary(self):
        workflow = yaml.safe_load((support.ROOT / ".github/workflows/healthcare.yml").read_text())
        hygiene = workflow["jobs"]["public-hygiene"]
        staging = next(step for step in hygiene["steps"] if step.get("name") == "Stage shared Rust test binaries")
        self.assertIn(SCORER_BIN, staging["run"])
        self.assertIn("uhc_semantic_facts", staging["run"])
        upload = next(step for step in hygiene["steps"] if step.get("name") == "Upload exact-source Rust test binaries")
        self.assertIn(f"rust-debug-binaries/{SCORER_BIN}", upload["with"]["path"].splitlines())

    def test_prepare_debug_rust_binaries_installs_optional_binaries_when_present_and_rejects_symlinks(self):
        for optional_binary in OPTIONAL_BINARIES:
            with self.subTest(optional_binary=optional_binary):
                prebuilt = self.root / f"prebuilt-{optional_binary}"
                prebuilt.mkdir()
                for name in REQUIRED_BINARIES:
                    path = prebuilt / name
                    path.write_bytes(b"#!/bin/sh\n")
                    path.chmod(0o755)
                target = self.root / "support/ptg2_scanner/target/debug" / optional_binary
                if target.exists():
                    target.unlink()
                without_optional = self.shell(
                    "prepare_debug_rust_binaries false\n",
                    CI_RUST_BINARIES=str(prebuilt),
                )
                self.assertEqual(without_optional.returncode, 0, without_optional.stderr)
                self.assertFalse(target.exists())

                binary = prebuilt / optional_binary
                binary.write_bytes(b"#!/bin/sh\n")
                binary.chmod(0o755)
                with_optional = self.shell(
                    "prepare_debug_rust_binaries false\n",
                    CI_RUST_BINARIES=str(prebuilt),
                )
                self.assertEqual(with_optional.returncode, 0, with_optional.stderr)
                self.assertTrue(target.is_file() and os.access(target, os.X_OK))

                binary.unlink()
                binary.symlink_to(prebuilt / "ptg2_scanner")
                symlinked = self.shell(
                    "prepare_debug_rust_binaries false\n",
                    CI_RUST_BINARIES=str(prebuilt),
                )
                self.assertEqual(symlinked.returncode, 2)
                self.assertIn(optional_binary, symlinked.stderr)

    def test_v10_postgres_module_ignored_in_python_main_and_enforced_in_directory_address(self):
        absent_pure = self._pure()
        self.assertEqual(absent_pure.returncode, 0, absent_pure.stderr)
        self.assertNotIn(V10_TEST, (self.root / "pure-arguments").read_text().splitlines())
        absent_db = self._run_v10_block()
        self.assertEqual(absent_db.returncode, 0, absent_db.stderr)
        self.assertFalse((self.root / "v10-call").exists())

        test_file = self.root / V10_TEST
        test_file.parent.mkdir(parents=True, exist_ok=True)
        test_file.touch()

        present_pure = self._pure()
        self.assertEqual(present_pure.returncode, 0, present_pure.stderr)
        pure_args = (self.root / "pure-arguments").read_text().splitlines()
        self.assertEqual(pure_args.count(V10_TEST), 1)
        self.assertEqual(pure_args[pure_args.index(V10_TEST) - 1], "--ignore")

        missing_bin = self._run_v10_block()
        self.assertEqual(missing_bin.returncode, 2)
        self.assertIn(SCORER_BIN, missing_bin.stderr)

        scorer_path = self.root / "support/ptg2_scanner/target/debug" / SCORER_BIN
        scorer_path.parent.mkdir(parents=True, exist_ok=True)
        scorer_path.write_bytes(b"#!/bin/sh\n")
        scorer_path.chmod(0o755)
        present_db = self._run_v10_block()
        self.assertEqual(present_db.returncode, 0, present_db.stderr)
        call_fields = (self.root / "v10-call").read_text().strip().split("\t")
        self.assertEqual(call_fields[0], "postgresql://postgres@127.0.0.1/test")
        self.assertEqual(call_fields[1], str(scorer_path))
        self.assertEqual(call_fields[2], "1")
        self.assertIn(V10_TEST, call_fields[3])


if __name__ == "__main__":
    unittest.main()
