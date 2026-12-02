"""The flat graph preserves validation and isolates non-source PR metadata edits."""

import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import yaml


ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("render_workflow", ROOT / "scripts/render_workflow.py")
RENDERER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RENDERER)


class RenderWorkflowChecks(unittest.TestCase):
    def test_retained_image_workflow_has_separate_manual_authority_and_original_artifact_download(self):
        workflow = yaml.safe_load(RENDERER.render_image_recovery("healthcare", "1" * 40))
        trigger = workflow.get("on", workflow.get(True))
        self.assertEqual(set(trigger), {"workflow_dispatch"})
        self.assertEqual(set(trigger["workflow_dispatch"]["inputs"]),
                         {"source_run_id", "source_run_attempt", "image_artifact_id", "measurement_artifact_id"})
        self.assertEqual(workflow["run-name"], "Retained DEV image ${{ inputs.source_run_id }}-${{ inputs.source_run_attempt }}")
        self.assertEqual(list(workflow["jobs"]), ["dev-image-publication"])
        job = workflow["jobs"]["dev-image-publication"]
        self.assertNotIn("needs", job)
        self.assertEqual(job["permissions"]["packages"], "write")
        self.assertIn("refs/heads/dev", job["if"])
        steps = {step["name"]: step for step in job["steps"]}
        self.assertEqual(steps["Check out trusted image publisher"]["with"]["ref"], "1" * 40)
        self.assertEqual(steps["Download validated image archive"]["with"]["run-id"], "${{ inputs.source_run_id }}")
        self.assertEqual(steps["Download validated image archive"]["with"]["github-token"], "${{ github.token }}")
        self.assertIn("--require-hashes", steps["Install locked publisher dependencies"]["run"])
        self.assertIn("source_image_recovery.py prepare", steps["Authenticate retained DEV image input"]["run"])
        self.assertEqual(steps["Upload DEV image receipt"]["with"]["name"],
                         "healthcare-public-image-recovery-${{ github.run_id }}-${{ github.run_attempt }}")
        self.assertEqual(steps["Reconcile DEV image publication"]["if"], "always() && steps.image.outputs.publish == 'true'")
        self.assertFalse(workflow["concurrency"]["cancel-in-progress"])

    def test_retained_image_generator_cli_preserves_normal_caller(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            caller.write_text("unchanged caller\n")
            subprocess.run([sys.executable, str(ROOT / "scripts/render_workflow.py"), "healthcare", "1" * 40,
                            str(caller), "--image-recovery"], check=True)
            self.assertEqual(caller.read_text(), "unchanged caller\n")
            self.assertEqual((caller.parent / "publish-retained-image.yml").read_text(),
                             RENDERER.render_image_recovery("healthcare", "1" * 40))

    def test_retained_image_generator_rejects_unknown_family_or_revision(self):
        for kind, revision in (("drug", "1" * 40), ("healthcare", "0" * 40), ("healthcare", "main")):
            with self.subTest(kind=kind, revision=revision), self.assertRaises(ValueError):
                RENDERER.render_image_recovery(kind, revision)

    def test_merge_queue_validates_without_publishing_candidate_images(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            caller.write_text(yaml.safe_dump({"on": {"pull_request": {}, "push": {"branches": ["main", "dev"]}},
                "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                    "steps": [{"run": "true"}]}}}))
            workflow = yaml.safe_load(RENDERER.render_workflow("healthcare", "1" * 40, caller))
            self.assertEqual(workflow["on"]["merge_group"], {"types": ["checks_requested"], "branches": ["dev"]})
            self.assertEqual(workflow["concurrency"]["cancel-in-progress"], "${{ github.event_name == 'pull_request' }}")
            jobs = workflow["jobs"]
            self.assertIn("github.event_name != 'merge_group'", jobs["dev-image-publication"]["if"])
            self.assertEqual(jobs["source-validation"]["if"], "${{ !cancelled() }}")
            for name in ("smoke", "measurement", "container-package", "python-tests", "address-canonical-db-tests"):
                self.assertNotIn("merge_group", jobs[name]["if"])
            self.assertNotIn("container-package", jobs["measurement"]["needs"])
            self.assertIn("container-package", jobs["source-validation"]["needs"])
            drug = yaml.safe_load(RENDERER.render_workflow("drug", "1" * 40, caller))
            self.assertNotIn("merge_group", drug["on"])

    def test_uv_bootstrap_is_the_checksum_pinned_script_without_an_external_action(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            caller.write_text(yaml.safe_dump({
                "on": {"push": {"branches": ["dev"]}},
                "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                    "steps": [{"name": "Install Python", "uses": "actions/setup-python@" + "a" * 40},
                                              {"name": "Install pinned uv", "run": "old bootstrap"}]}},
            }))
            for kind in ("healthcare", "drug"):
                workflow = yaml.safe_load(RENDERER.render_workflow(kind, "1" * 40, caller))
                self.assertEqual(workflow["jobs"]["smoke"]["steps"], [
                    {"name": "Install pinned uv", "run": (ROOT / "scripts/install_uv").read_text()},
                    {"name": "Install uv-managed Python", "run": (ROOT / "scripts/setup_python").read_text()},
                ])

    def test_common_test_update_preserves_existing_database_and_release_stages(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            caller.write_text(yaml.safe_dump({"on": {"push": {"branches": ["main"]}}, "jobs": {
                "smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest", "steps": [{"run": "true"}]}}}))
            caller.write_text(RENDERER.render_workflow("healthcare", "1" * 40, caller))
            original = yaml.safe_load(caller.read_text())
            original["jobs"]["python-tests"]["strategy"]["fail-fast"] = True
            original["jobs"]["artifact-cleanup"] = {
                "name": RENDERER.job_name("CI artifact cleanup"), "needs": "dev-image-publication",
                "runs-on": "ubuntu-latest", "steps": [{"run": "python3 ci/scripts/artifact_cleanup.py"}],
            }
            database = original["jobs"]["address-canonical-db-tests"]
            database["strategy"]["matrix"]["include"] = [row for row in database["strategy"]["matrix"]["include"]
                if not row["shard"].startswith("registry-") and not row["shard"].startswith("core-snapshots")]
            download = next(step for step in original["jobs"]["measurement"]["steps"]
                            if step.get("name") == "Download immutable measurement artifacts")
            native_outputs = {row["output"] for row in database["strategy"]["matrix"]["include"]}
            selectors = []
            for selector in download["with"]["artifact-ids"].split(","):
                native_output = re.search(r"needs\.address-canonical-db-tests\.outputs\.([a-z_0-9]+)", selector)
                if native_output is None or native_output[1] in native_outputs:
                    selectors.append(selector)
            download["with"]["artifact-ids"] = ",".join(selectors).replace("${{ needs.python-tests", "${{\n  needs.python-tests")
            caller.write_text(yaml.safe_dump(original, sort_keys=False))
            result = yaml.safe_load(RENDERER.render_common_test_update("healthcare", "2" * 40, caller))
            python = result["jobs"]["python-tests"]
            self.assertFalse(python["strategy"]["fail-fast"])
            self.assertEqual(python["strategy"]["matrix"], original["jobs"]["python-tests"]["strategy"]["matrix"])
            self.assertEqual(python["outputs"], original["jobs"]["python-tests"]["outputs"])
            self.assertEqual(set(result["jobs"]), set(original["jobs"]) - {"artifact-cleanup"})
            for identifier, job in original["jobs"].items():
                if identifier not in {"python-tests", "capacity-evidence", "measurement", "dev-image-publication", "artifact-cleanup"}:
                    self.assertEqual(result["jobs"][identifier], job, identifier)
            for identifier in ("python-tests", "capacity-evidence"):
                self.assertEqual(result["jobs"][identifier]["env"]["CI_REVISION"], "2" * 40)
                self.assertEqual(result["jobs"][identifier]["steps"][0]["with"]["ref"], "2" * 40)
            self.assertNotIn("checks", result["permissions"])
            for identifier in ("python-tests", "capacity-evidence", "measurement"):
                self.assertEqual(result["jobs"][identifier]["permissions"], {
                    **result["permissions"], "checks": "read",
                })
            self.assertEqual(result["env"]["CI_REVISION"], "1" * 40)
            steps = result["jobs"]["measurement"]["steps"]
            self.assertEqual([step for step in steps if step.get("name") not in {
                "Check out pinned common test verifier", "Refresh current and original native test provenance"}],
                [step for step in original["jobs"]["measurement"]["steps"]
                 if step.get("name") != "Refresh current and original native test provenance"])
            verifier = next(step for step in steps if step.get("name") == "Check out pinned common test verifier")
            self.assertEqual(verifier["with"]["ref"], "2" * 40)
            caller.write_text(yaml.safe_dump(result, sort_keys=False))
            self.assertEqual(yaml.safe_load(RENDERER.render_common_test_update("healthcare", "2" * 40, caller)), result)

    def test_common_test_update_rejects_historical_python_topology(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            caller.write_text(yaml.safe_dump({"on": {"push": {"branches": ["main"]}}, "jobs": {
                "smoke": {"name": "portable checks", "runs-on": "ubuntu-latest", "steps": [{"run": "true"}]}}}))
            original = yaml.safe_load(RENDERER.render_workflow("healthcare", "1" * 40, caller))
            for inventory in ("matrix", "outputs", "both", "downloads", "duplicate-selector", "selector-order",
                              "missing-download", "duplicate-download"):
                with self.subTest(inventory=inventory):
                    legacy = json.loads(json.dumps(original))
                    job = legacy["jobs"]["python-tests"]
                    if inventory in ("matrix", "both"):
                        rows = job["strategy"]["matrix"]["include"][:4]
                        for index, row in enumerate(rows):
                            row["label"] = f"Python tests ({index + 1}/4)"
                        job["strategy"]["matrix"]["include"] = rows
                    if inventory in ("outputs", "both"):
                        for index in (4, 5):
                            job["outputs"].pop(f"artifact_{index}")
                    steps = legacy["jobs"]["measurement"]["steps"]
                    download = next(step for step in steps if step.get("name") == "Download immutable measurement artifacts")
                    selectors = re.findall(r"\$\{\{\s*needs\.python-tests\.outputs\.artifact_[0-9]+\s*\}\}",
                                           download["with"]["artifact-ids"])
                    if inventory == "downloads":
                        download["with"]["artifact-ids"] = ",".join(
                            selector for selector in download["with"]["artifact-ids"].split(",")
                            if selector.strip() not in selectors[4:])
                    elif inventory == "duplicate-selector":
                        download["with"]["artifact-ids"] += "," + selectors[-1]
                    elif inventory == "selector-order":
                        download["with"]["artifact-ids"] = download["with"]["artifact-ids"].replace(
                            selectors[0], "selector-placeholder"
                        ).replace(selectors[1], selectors[0]).replace("selector-placeholder", selectors[1])
                    elif inventory == "missing-download":
                        steps.remove(download)
                    elif inventory == "duplicate-download":
                        steps.append(download)
                    caller.write_text(yaml.safe_dump(legacy, sort_keys=False))
                    with self.assertRaisesRegex(ValueError, "regenerate the complete workflow"):
                        RENDERER.render_common_test_update("healthcare", "2" * 40, caller)

    def test_legacy_pip_smoke_preserves_its_only_python_setup(self):
        steps = [{"uses": "actions/setup-python@" + "a" * 40, "with": {"python-version": "3.13"}},
                 {"run": "python -m pip install example-package"}, {"run": "python -m pytest -q tests"}]
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            caller.write_text(yaml.safe_dump({"on": {"push": {"branches": ["main"]}}, "jobs": {
                "smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest", "steps": steps}}}))
            rendered = yaml.safe_load(RENDERER.render_workflow("drug", "1" * 40, caller))
        self.assertEqual(rendered["jobs"]["smoke"]["steps"], steps)

    def test_only_thin_final_json_and_image_receipts_get_durable_retention(self):
        healthcare = yaml.safe_load((ROOT / ".github/workflows/healthcare.yml").read_text())
        drug = yaml.safe_load((ROOT / ".github/workflows/drug.yml").read_text())
        def uploads(workflow):
            return {step["name"]: step["with"]["retention-days"]
                    for job in workflow["jobs"].values() for step in job.get("steps", [])
                    if step.get("uses", "").startswith("actions/upload-artifact@")}
        self.assertEqual(uploads(drug)["Upload public measurement"], 90)
        self.assertTrue(all(value == 1 for name, value in uploads(drug).items() if name != "Upload public measurement"))
        self.assertTrue(all(value == 1 for value in uploads(healthcare).values()))

    def test_flat_graph_keeps_every_gate_and_metadata_edits_have_separate_contexts(self):
        original = {"name": "CI", "on": {"pull_request": {"types": ["opened", "synchronize", "reopened", "edited"]},
                                          "push": {"branches": ["main"]}},
                    "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                        "steps": [{"run": "python -m pytest -q tests/test_imports.py"}]}}}
        with tempfile.TemporaryDirectory() as temporary:
            caller = Path(temporary) / "ci.yml"
            for kind in ("healthcare", "drug"):
                with self.subTest(kind=kind):
                    caller.write_text(yaml.safe_dump(original))
                    canonical = yaml.safe_load((ROOT / ".github/workflows" / f"{kind}.yml").read_text())
                    rendered = RENDERER.render_workflow(kind, "1" * 40, caller)
                    workflow = yaml.safe_load(rendered)
                    if kind == "healthcare":
                        self.assertNotIn("REVIEWED_SOURCE_", rendered)
                        self.assertNotIn("inputs.reviewed_", rendered)
                        canonical = RENDERER.ordinary_healthcare_workflow(canonical)
                        self.assertFalse(workflow["jobs"]["python-tests"]["strategy"]["fail-fast"])
                        self.assertEqual(sum(len(job.get("strategy", {}).get("matrix", {}).get("include", [None]))
                                             for job in workflow["jobs"].values()), 82)
                    expected_events = dict(original["on"])
                    if kind == "healthcare":
                        expected_events["merge_group"] = {"types": ["checks_requested"], "branches": ["dev"]}
                    self.assertEqual(workflow["on"], expected_events)
                    expected_jobs = {"smoke", "dev-image-publication", *canonical["jobs"]}
                    if kind == "drug":
                        expected_jobs.add("artifact-cleanup")
                    self.assertEqual(set(workflow["jobs"]), expected_jobs)
                    self.assertNotIn("${{ inputs.ci_revision }}", rendered)
                    for job_id, job in workflow["jobs"].items():
                        self.assertNotIn("uses", job)
                        self.assertEqual(job["runs-on"], "ubuntu-latest")
                        if job_id in {"artifact-cleanup", "dev-image-publication"}:
                            continue  # Its complete privilege and execution contract is checked below.
                        template = original["jobs"][job_id] if job_id == "smoke" else canonical["jobs"][job_id]
                        expected = json.loads(json.dumps(template).replace("${{ inputs.ci_revision }}", "1" * 40))
                        if (kind, job_id) == ("drug", "publish"):
                            # The complete export contract and the reused gate are checked below.
                            expected["if"] = "!cancelled()"
                            expected["steps"] = job["steps"]
                        metadata_required = job_id == "smoke" or (kind, job_id) in {
                            ("healthcare", "source-validation"), ("drug", "publish"),
                        }
                        if not metadata_required:
                            expected["name"] = RENDERER.job_name(expected["name"], job_id)
                        condition = expected.get("if", "success()").removeprefix("${{").removesuffix("}}").strip()
                        expected["if"] = (
                            "${{ " + condition + " }}"
                            if metadata_required
                            else "${{ " + RENDERER.GUARD + condition + ") }}"
                        )
                        self.assertEqual(job, expected)
                        for step in job.get("steps", []):
                            if step.get("with", {}).get("repository") == "EndurantDevs/endurant-ci":
                                self.assertEqual(step["with"]["ref"], "1" * 40)
                    self.assertIn(RENDERER.METADATA_ONLY, workflow["run-name"])
                    self.assertIn("format('ci-metadata-{0}', github.event.pull_request.number)",
                                  workflow["concurrency"]["group"])
                    self.assertIn("format('ci-{0}', github.ref)", workflow["concurrency"]["group"])
                    self.assertIn("github.event_name == 'push' && format('ci-push-{0}', github.run_id)",
                                  workflow["concurrency"]["group"])
                    self.assertEqual(workflow["concurrency"]["cancel-in-progress"],
                                     "${{ github.event_name == 'pull_request' }}")
                    caller.write_text(rendered)
                    self.assertEqual(RENDERER.render_workflow(kind, "1" * 40, caller), rendered)
                    refreshed = yaml.safe_load(RENDERER.render_workflow(kind, "2" * 40, caller))
                    self.assertEqual(refreshed["jobs"]["smoke"], workflow["jobs"]["smoke"])

    def test_catalog_integration_is_rendered_as_a_conditional_required_job_outside_coverage(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            caller.write_text(yaml.safe_dump({"on": {"push": {"branches": ["main"]}}, "jobs": {
                "smoke": {"name": "portable checks", "runs-on": "ubuntu-latest", "steps": [{"run": "true"}]}}}))
            workflow = yaml.safe_load(RENDERER.render_workflow("healthcare", "1" * 40, caller))
        jobs = workflow["jobs"]
        job = jobs["fhir-catalog-integration"]
        self.assertEqual(job["timeout-minutes"], 30)
        self.assertNotIn("strategy", job)
        self.assertNotIn("continue-on-error", job)
        self.assertEqual(job["services"], jobs["address-canonical-db-tests"]["services"])
        self.assertEqual(job["env"]["CI_SHARD"], "fhir-catalog-integration")
        steps = job["steps"]
        self.assertEqual(steps[0]["with"]["ref"], "1" * 40)
        self.assertEqual(steps[1]["uses"], "./ci/scripts/healthcare/setup")
        self.assertEqual(steps[2], {
            "name": "Check catalog integration capability", "id": "catalog-capability",
            "run": 'bash "$CI_ROOT/scripts/healthcare/check" fhir-catalog-capability >> "$GITHUB_OUTPUT"',
        })
        gate = "steps.catalog-capability.outputs.present == 'true'"
        for step in steps[3:]:
            # The cache save adds its own hit and staging conditions behind the capability gate.
            if step["name"] == "Save PostgreSQL client packages":
                self.assertTrue(step["if"].startswith(gate + " && "), step["if"])
            elif step["name"] == "Upload verified common-test measurements":
                self.assertEqual(step["if"], f"{gate} && success() && env.COMMON_TEST_ARTIFACT_NAME != ''")
            else:
                self.assertEqual(step["if"], gate)
        self.assertIn('postgres "$CI_SHARD"', steps[-3]["run"])
        self.assertEqual(steps[-3]["env"]["COMMON_TEST_POSTGRES_CONTAINER"], "${{ job.services.postgres.id }}")
        self.assertEqual(steps[-2]["with"]["if-no-files-found"], "error")
        self.assertEqual(steps[-1]["name"], "Upload verified common-test measurements")
        self.assertIn("fhir-catalog-integration", jobs["measurement"]["needs"])
        measurement = jobs["measurement"]["steps"]
        self.assertIn('all(. == "success")', measurement[0]["run"])
        download = next(step for step in measurement if step.get("name") == "Download immutable measurement artifacts")
        self.assertNotIn("fhir-catalog-integration", download["with"]["artifact-ids"])
        self.assertNotIn("fhir-catalog-integration", {
            row["shard"] for row in jobs["address-canonical-db-tests"]["strategy"]["matrix"]["include"]
        })

    def test_only_trusted_publication_and_drug_final_cleanup_get_write_access(self):
        with tempfile.TemporaryDirectory() as directory:
            caller = Path(directory) / "ci.yml"
            for kind in ("healthcare", "drug"):
                caller.write_text(yaml.safe_dump({"on": {"push": {"branches": ["dev"]}},
                    "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                       "steps": [{"run": "echo synthetic"}]}}}))
                workflow = yaml.safe_load(RENDERER.render_workflow(kind, "1" * 40, caller))
                self.assertEqual(workflow["permissions"], {
                    "contents": "read", "pull-requests": "read", "actions": "read",
                    **({"checks": "read"} if kind == "drug" else {}),
                })
                producer = "container-package" if kind == "healthcare" else "validate"
                measurement = "measurement" if kind == "healthcare" else "publish"
                if kind == "healthcare":
                    self.assertNotIn("artifact-cleanup", workflow["jobs"])
                else:
                    cleanup_job = workflow["jobs"]["artifact-cleanup"]
                    self.assertEqual(cleanup_job, {
                        "name": RENDERER.job_name("CI artifact cleanup"), "runs-on": "ubuntu-latest", "timeout-minutes": 10,
                        "needs": ["dev-image-publication", producer, measurement],
                        "if": "${{ " + RENDERER.GUARD + "success()) }}",
                        "permissions": {"contents": "read", "actions": "write"},
                        "steps": [{"name": "Check out trusted cleanup helper",
                                   "uses": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
                                   "with": {"repository": "EndurantDevs/endurant-ci", "ref": "1" * 40,
                                            "path": "ci", "persist-credentials": False}},
                                  {"name": "Install pinned uv", "run": "bash ci/scripts/install_uv"},
                                  {"name": "Install uv-managed Python", "run": "bash ci/scripts/setup_python"},
                                  {"name": "Remove validated CI intermediates",
                                   "env": {"GH_TOKEN": "${{ github.token }}", "PYTHONDONTWRITEBYTECODE": "1",
                                           "IMAGE_ARTIFACT_ID": "${{ needs." + producer + ".outputs.image_artifact_id }}",
                                           "MEASUREMENT_ARTIFACT_ID": "${{ needs." + measurement + ".outputs.measurement_artifact_id }}",
                                           "IMAGE_RECEIPT_ARTIFACT_ID": "${{ needs.dev-image-publication.outputs.receipt_artifact_id }}"},
                                   "run": "python3 ci/scripts/artifact_cleanup.py"}],
                    })
                    ancestors = set()
                    pending = list(cleanup_job["needs"])
                    while pending:
                        identifier = pending.pop()
                        if identifier in ancestors:
                            continue
                        ancestors.add(identifier)
                        needs = workflow["jobs"][identifier].get("needs", [])
                        pending.extend([needs] if isinstance(needs, str) else needs)
                    self.assertEqual(ancestors, set(workflow["jobs"]) - {"artifact-cleanup"})
                for identifier, job in workflow["jobs"].items():
                    if identifier not in {"dev-image-publication", "artifact-cleanup"}:
                        self.assertTrue(all(value == "read" for value in job.get("permissions", {}).values()))
                publisher = workflow["jobs"]["dev-image-publication"]
                self.assertEqual(publisher["permissions"], {"contents": "read", "pull-requests": "read", "actions": "write" if kind == "healthcare" else "read", "packages": "write"})
                expected_needs = ["smoke", "source-validation", producer, measurement] if kind == "healthcare" else ["smoke", "publish", producer]
                self.assertEqual(publisher["needs"], expected_needs)
                self.assertEqual(publisher["env"], {
                    "CI_REVISION": "1" * 40,
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "IMAGE_ARTIFACT_ID": "${{ needs." + producer + ".outputs.image_artifact_id }}",
                    "MEASUREMENT_ARTIFACT_ID": "${{ needs." + measurement + ".outputs.measurement_artifact_id }}",
                })
                self.assertEqual(publisher["outputs"], {"receipt_artifact_id": "${{ steps.receipt-artifact.outputs.artifact-id }}"})
                self.assertEqual(publisher["steps"][0]["with"], {"repository": "EndurantDevs/endurant-ci", "ref": "1" * 40,
                                 "path": "ci", "persist-credentials": False})
                self.assertNotIn("if", publisher["steps"][3])
                self.assertEqual(publisher["steps"][3]["run"], "python3 ci/scripts/source_image.py prepare")
                self.assertEqual(publisher["steps"][3]["env"], {"GH_TOKEN": "${{ github.token }}"})
                steps = {step["name"]: step for step in publisher["steps"]}
                self.assertEqual(len(steps), len(publisher["steps"]))
                self.assertEqual(steps["Stage DEV image publication intent"]["run"], "python3 ci/scripts/source_image.py stage")
                self.assertEqual(steps["Publish validated DEV image"]["run"], "python3 ci/scripts/source_image.py publish")
                self.assertEqual(steps["Upload DEV image publication intent"]["id"], "intent-artifact")
                self.assertEqual(steps["Publish validated DEV image"]["env"]["IMAGE_INTENT_ARTIFACT_ID"],
                                 "${{ steps.intent-artifact.outputs.artifact-id }}")
                for step in publisher["steps"][4:(-2 if kind == "healthcare" else -1)]:
                    self.assertEqual(step["if"], "steps.image.outputs.publish == 'true'")
                self.assertEqual(publisher["steps"][4]["with"], {"artifact-ids": "${{ steps.image.outputs.artifact_id }}",
                    "digest-mismatch": "error", "path": "${{ runner.temp }}/public-image-download", "merge-multiple": True})
                self.assertEqual(steps["Upload DEV image receipt"]["with"], {
                    "name": kind + "-public-image-${{ github.run_id }}-${{ github.run_attempt }}",
                    "path": "${{ runner.temp }}/public-image-receipt/image.json",
                    "if-no-files-found": "error", "retention-days": 90})
                self.assertEqual(steps["Upload DEV image receipt"]["id"], "receipt-artifact")
                if kind == "healthcare":
                    dispatch = publisher["steps"][-1]
                    self.assertTrue(dispatch["continue-on-error"])
                    self.assertTrue(dispatch["run"].startswith("timeout 15s gh api --method POST "))
                    self.assertIn("-f ref=dev", dispatch["run"])
                    self.assertIn("inputs[source_run_id]=$GITHUB_RUN_ID", dispatch["run"])
                    self.assertIn("inputs[source_run_attempt]=$GITHUB_RUN_ATTEMPT", dispatch["run"])
                    self.assertIn("head.repo.full_name == github.repository", dispatch["if"])
                    self.assertNotIn("watch", dispatch["run"])
                else:
                    self.assertFalse(any(step.get("name") == "Queue independent artifact cleanup" for step in publisher["steps"]))
                publication_condition = "github.event_name != 'merge_group' && " if kind == "healthcare" else ""
                self.assertEqual(publisher["if"], "${{ " + RENDERER.GUARD + publication_condition + "success()) }}")
                self.assertEqual(steps["Upload DEV image publication intent"]["with"], {
                    "name": kind + "-public-image-intent-${{ github.run_id }}-${{ github.run_attempt }}",
                    "path": "${{ runner.temp }}/public-image-intent/intent.json",
                    "if-no-files-found": "error", "retention-days": 1})
                self.assertLess(list(steps).index("Upload DEV image publication intent"),
                                list(steps).index("Publish validated DEV image"))
                self.assertEqual(publisher["steps"][-2 if kind == "healthcare" else -1], {
                    "name": "Reconcile DEV image publication",
                    "if": "always() && steps.image.outputs.publish == 'true'",
                    "env": {"GH_TOKEN": "${{ github.token }}",
                            "IMAGE_INTENT_ARTIFACT_ID": "${{ steps.intent-artifact.outputs.artifact-id }}",
                            "IMAGE_RECEIPT_ARTIFACT_ID": "${{ steps.receipt-artifact.outputs.artifact-id }}"},
                    "run": "python3 ci/scripts/source_image.py reconcile"})

    def test_existing_metadata_skipped_smoke_becomes_a_real_static_required_check(self):
        smoke = {"name": "portable import checks", "runs-on": "ubuntu-latest",
                 "steps": [{"name": "Run synthetic import checks", "run": "python -m pytest -q tests/test_imports.py"}]}
        previous = {**smoke, "name": RENDERER.job_name(smoke["name"]),
                    "if": "${{ " + RENDERER.GUARD + "success()) }}"}
        with tempfile.TemporaryDirectory() as temporary:
            caller = Path(temporary) / "ci.yml"
            for kind in ("healthcare", "drug"):
                with self.subTest(kind=kind):
                    caller.write_text(yaml.safe_dump({"name": "CI", "on": {"pull_request": {}},
                                                     "jobs": {"smoke": previous}}))
                    rendered = RENDERER.render_workflow(kind, "1" * 40, caller)
                    workflow = yaml.safe_load(rendered)
                    self.assertEqual(workflow["jobs"]["smoke"], {**smoke, "if": "${{ success() }}"})
                    self.assertEqual(workflow["permissions"], {
                        "contents": "read", "pull-requests": "read", "actions": "read",
                        **({"checks": "read"} if kind == "drug" else {}),
                    })
                    self.assertIn("CI metadata update", workflow["run-name"])
                    for job_id, job in workflow["jobs"].items():
                        metadata_required = job_id == "smoke" or (kind, job_id) in {
                            ("healthcare", "source-validation"), ("drug", "publish"),
                        }
                        if not metadata_required:
                            self.assertIn(RENDERER.GUARD, job["if"])
                            self.assertIn("(metadata only)", job["name"])
                    caller.write_text(rendered)
                    self.assertEqual(RENDERER.render_workflow(kind, "1" * 40, caller), rendered)

    def test_drug_metadata_edits_keep_required_coverage_context_without_bypassing_validation(self):
        original = {"name": "CI", "on": {"pull_request": {}},
                    "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                       "steps": [{"run": "echo synthetic"}]}}}
        with tempfile.TemporaryDirectory() as temporary:
            caller = Path(temporary) / "ci.yml"
            caller.write_text(yaml.safe_dump(original))
            workflow = yaml.safe_load(RENDERER.render_workflow("drug", "1" * 40, caller))
        jobs = workflow["jobs"]
        required_contexts = {"portable import checks", "Coverage results"}
        self.assertTrue(required_contexts <= {job["name"] for job in jobs.values()})
        self.assertEqual(jobs["publish"]["name"], "Coverage results")
        self.assertEqual(jobs["publish"]["needs"], "validate")
        self.assertEqual(jobs["publish"]["if"], "${{ !cancelled() }}")
        self.assertEqual(jobs["publish"]["timeout-minutes"], 10)
        self.assertNotIn("continue-on-error", jobs["publish"])
        canonical = yaml.safe_load((ROOT / ".github/workflows/drug.yml").read_text())
        expected_steps = json.loads(json.dumps(canonical["jobs"]["publish"]["steps"]).replace(
            "${{ inputs.ci_revision }}", "1" * 40))
        for step in expected_steps:
            step["if"] = "${{ " + RENDERER.GUARD + "success()) }}"
        self.assertEqual(jobs["publish"]["steps"][1:], expected_steps)
        healthcare = yaml.safe_load((ROOT / ".github/workflows/healthcare.yml").read_text())
        expected_gate = healthcare["jobs"]["source-validation"]["steps"][0]
        expected_gate["run"] = expected_gate["run"].replace("SECONDS + 2400", "SECONDS + 540")
        self.assertEqual(jobs["publish"]["steps"][0], expected_gate)
        self.assertEqual(jobs["validate"]["if"], "${{ " + RENDERER.GUARD + "success()) }}")
        self.assertEqual(jobs["dev-image-publication"]["needs"], ["smoke", "publish", "validate"])
        self.assertEqual(jobs["dev-image-publication"]["if"], "${{ " + RENDERER.GUARD + "success()) }}")

    def test_healthcare_metadata_edits_keep_required_validation_context(self):
        original = {"name": "CI", "on": {"pull_request": {}},
                    "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                       "steps": [{"run": "echo synthetic"}]}}}
        with tempfile.TemporaryDirectory() as temporary:
            caller = Path(temporary) / "ci.yml"
            caller.write_text(yaml.safe_dump(original))
            workflow = yaml.safe_load(RENDERER.render_workflow("healthcare", "1" * 40, caller))
        source_validation = workflow["jobs"]["source-validation"]
        self.assertEqual(workflow["jobs"]["measurement"]["if"],
                         "${{ " + RENDERER.GUARD + "!cancelled()) }}")
        self.assertEqual(source_validation["name"], "Validation complete")
        self.assertEqual(source_validation["timeout-minutes"], 45)
        self.assertEqual(source_validation["if"], "${{ !cancelled() }}")
        self.assertEqual(source_validation["permissions"], {"actions": "read"})
        step = source_validation["steps"][0]
        self.assertEqual(step["env"], {
            "GH_TOKEN": "${{ github.token }}",
            "METADATA_ONLY": "${{ " + RENDERER.METADATA_ONLY + " }}",
            "PR_NUMBER": "${{ github.event.pull_request.number || '' }}",
            "SOURCE_SHA": "${{ github.event.pull_request.head.sha || github.sha }}",
            "BASE_SHA": "${{ github.event.pull_request.base.sha || '' }}",
            "RESULTS": "${{ toJSON(needs.*.result) }}",
        })
        self.assertEqual(step["run"], (
            "if [ \"$METADATA_ONLY\" != true ]; then\n"
            "  jq -e 'length > 0 and all(. == \"success\")' <<< \"$RESULTS\"\n"
            "  exit 0\n"
            "fi\n\n"
            "deadline=$((SECONDS + 2400))\n"
            "while :; do\n"
            "  if ! validation_state=\"$(\n"
            "    set -o pipefail\n"
            "    gh api --paginate --slurp \\\n"
            "      \"repos/$GITHUB_REPOSITORY/actions/workflows/ci.yml/runs?event=pull_request&head_sha=$SOURCE_SHA&per_page=100\" | jq --raw-output '[.[] | .workflow_runs[]\n"
            "        | select(.name == \"CI\" and .display_title == \"CI\")\n"
            "        | select(any(.pull_requests[]?; .number == (env.PR_NUMBER | tonumber) and .head.sha == env.SOURCE_SHA and .base.sha == env.BASE_SHA))\n"
            "        | {run_started_at, created_at, id, run_attempt, status, conclusion}]\n"
            "        | sort_by([(.run_started_at // .created_at), .id, .run_attempt])\n"
            "        | last\n"
            "        | if . == null then \"pending\"\n"
            "          elif .status != \"completed\" then \"pending\"\n"
            "          elif .conclusion == \"success\" then \"success\"\n"
            "          else \"failed\"\n"
            "          end'\n"
            "  )\"; then\n"
            "    validation_state=pending\n"
            "  fi\n"
            "  case \"$validation_state\" in\n"
            "    success) exit 0 ;;\n"
            "    failed)\n"
            "      printf 'METADATA_VALIDATION_DEPENDENCY_FAILED source=%s base=%s\\n' \"$SOURCE_SHA\" \"$BASE_SHA\" >&2\n"
            "      printf 'No successful full validation exists for source %s at base %s.\\n' \"$SOURCE_SHA\" \"$BASE_SHA\" >&2\n"
            "      exit 1\n"
            "      ;;\n"
            "    pending)\n"
            "      if (( SECONDS >= deadline )); then\n"
            "        printf 'METADATA_VALIDATION_DEPENDENCY_FAILED source=%s base=%s\\n' \"$SOURCE_SHA\" \"$BASE_SHA\" >&2\n"
            "        printf 'Timed out waiting for full validation of source %s at base %s.\\n' \"$SOURCE_SHA\" \"$BASE_SHA\" >&2\n"
            "        exit 1\n"
            "      fi\n"
            "      sleep 15\n"
            "      ;;\n"
            "    *)\n"
            "      printf 'Unexpected full-validation state: %s.\\n' \"$validation_state\" >&2\n"
            "      exit 1\n"
            "      ;;\n"
            "  esac\n"
            "done\n"
        ))

    def test_metadata_validation_uses_the_latest_matching_full_run(self):
        original = {"name": "CI", "on": {"pull_request": {}},
                    "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                       "steps": [{"run": "echo synthetic"}]}}}
        with tempfile.TemporaryDirectory() as temporary:
            caller = Path(temporary) / "ci.yml"
            caller.write_text(yaml.safe_dump(original))
            queries = []
            for kind, job in (("healthcare", "source-validation"), ("drug", "publish")):
                workflow = yaml.safe_load(RENDERER.render_workflow(kind, "1" * 40, caller))
                run = workflow["jobs"][job]["steps"][0]["run"]
                queries.append(re.search(r"jq --raw-output '(.+?)'\n\s+\)\"", run, re.DOTALL).group(1))
        self.assertEqual(queries[0], queries[1])
        query = queries[0]

        def full_run(*, started_at, identifier, attempt=1, status="completed", conclusion="success",
                     title="CI", number=17, head="source", base="base", created_at=None):
            return {
                "name": "CI", "display_title": title, "head_sha": head,
                "run_started_at": started_at, "created_at": created_at or started_at,
                "id": identifier, "run_attempt": attempt, "status": status, "conclusion": conclusion,
                "pull_requests": [{"number": number, "head": {"sha": head}, "base": {"sha": base}}],
            }

        def state(*pages):
            result = subprocess.run(
                ["jq", "--raw-output", query],
                input=json.dumps([{"workflow_runs": page} for page in pages]),
                text=True, capture_output=True, check=False,
                env={**os.environ, "PR_NUMBER": "17", "SOURCE_SHA": "source", "BASE_SHA": "base"},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        old_success = full_run(started_at="2026-01-01T10:00:00Z", identifier=10)
        later_failure = full_run(started_at="2026-01-01T11:00:00Z", identifier=11, conclusion="failure")
        later_cancelled = full_run(started_at="2026-01-01T11:00:00Z", identifier=11, conclusion="cancelled")
        rerun_success = full_run(started_at="2026-01-01T12:00:00Z", identifier=10, attempt=2,
                                 created_at="2026-01-01T09:00:00Z")
        in_progress = full_run(started_at="2026-01-01T13:00:00Z", identifier=12,
                               status="in_progress", conclusion=None)
        metadata = full_run(started_at="2026-01-01T14:00:00Z", identifier=13,
                            title="CI metadata update", conclusion="failure")
        wrong_pr = full_run(started_at="2026-01-01T15:00:00Z", identifier=14, number=18)
        wrong_head = full_run(started_at="2026-01-01T15:00:00Z", identifier=15, head="other-source")
        wrong_base = full_run(started_at="2026-01-01T15:00:00Z", identifier=16, base="other-base")

        with self.subTest("latest full failure blocks"):
            self.assertEqual(state([old_success, later_failure]), "failed")
        with self.subTest("latest full cancellation blocks"):
            self.assertEqual(state([old_success, later_cancelled]), "failed")
        with self.subTest("latest attempt blocks a previous success"):
            failed_rerun = {**old_success, "run_attempt": 2, "conclusion": "failure"}
            self.assertEqual(state([old_success, failed_rerun]), "failed")
        with self.subTest("newer rerun succeeds"):
            self.assertEqual(state([later_failure, rerun_success]), "success")
        with self.subTest("in-progress full run waits"):
            self.assertEqual(state([old_success, in_progress]), "pending")
        with self.subTest("metadata run is ignored"):
            self.assertEqual(state([old_success, metadata]), "success")
        with self.subTest("full validation remains visible beyond a metadata-only page"):
            metadata_page = [full_run(started_at="2026-01-01T14:00:00Z", identifier=100 + index,
                                      title="CI metadata update", conclusion="failure")
                             for index in range(100)]
            self.assertEqual(state(metadata_page, [old_success]), "success")
        with self.subTest("wrong identity is ignored"):
            self.assertEqual(state([wrong_pr, wrong_head, wrong_base]), "pending")
        with self.subTest("no full run waits"):
            self.assertEqual(state([]), "pending")

    def test_required_validation_fails_closed_and_retries_an_api_failure(self):
        original = {"name": "CI", "on": {"pull_request": {}},
                    "jobs": {"smoke": {"name": "portable import checks", "runs-on": "ubuntu-latest",
                                       "steps": [{"run": "echo synthetic"}]}}}
        with tempfile.TemporaryDirectory() as temporary:
            caller = Path(temporary) / "ci.yml"
            caller.write_text(yaml.safe_dump(original))
            commands = Path(temporary) / "commands"
            commands.mkdir()
            counter = Path(temporary) / "gh-count"
            response = Path(temporary) / "gh-response.json"
            gh = commands / "gh"
            gh.write_text(
                "#!/bin/sh\n"
                "count=0\n"
                "if [ -f \"$FAKE_GH_COUNT\" ]; then count=$(cat \"$FAKE_GH_COUNT\"); fi\n"
                "count=$((count + 1))\n"
                "printf '%s' \"$count\" > \"$FAKE_GH_COUNT\"\n"
                "case \"$*\" in *--paginate*--slurp*) ;; *) exit 2;; esac\n"
                "case \"$*\" in *--jq*) exit 2;; esac\n"
                "if [ \"$FAKE_GH_FAILURE\" = always ] || { [ \"$FAKE_GH_FAILURE\" = first ] && [ \"$count\" -eq 1 ]; }; then\n"
                "  printf '%s\\n' 'synthetic API failure' >&2\n"
                "  exit 1\n"
                "fi\n"
                "cat \"$FAKE_GH_RESPONSE\"\n"
            )
            sleep = commands / "sleep"
            sleep.write_text("#!/bin/sh\nexit 0\n")
            gh.chmod(0o755)
            sleep.chmod(0o755)
            environment = {
                **os.environ, "PATH": str(commands) + os.pathsep + os.environ["PATH"],
                "FAKE_GH_COUNT": str(counter), "FAKE_GH_RESPONSE": str(response),
                "GH_TOKEN": "synthetic", "METADATA_ONLY": "true", "PR_NUMBER": "17",
                "SOURCE_SHA": "source", "BASE_SHA": "base", "GITHUB_REPOSITORY": "owner/repository",
                "RESULTS": "[]",
            }
            successful = {
                "name": "CI", "display_title": "CI", "id": 1, "run_attempt": 1,
                "status": "completed", "conclusion": "success",
                "pull_requests": [{"number": 17, "head": {"sha": "source"}, "base": {"sha": "base"}}],
            }
            scenarios = (
                ("transient API failure", "first", [successful], 0, "2"),
                ("persistent API failure", "always", [successful], 1, "1"),
                ("failed full run", "none", [{**successful, "conclusion": "failure"}], 1, "1"),
                ("cancelled full run", "none", [{**successful, "conclusion": "cancelled"}], 1, "1"),
                ("pending full run", "none", [{**successful, "status": "in_progress", "conclusion": None}], 1, "1"),
                ("metadata run alone", "none", [{**successful, "display_title": "CI metadata update"}], 1, "1"),
                ("wrong source identity", "none", [{**successful, "pull_requests": []}], 1, "1"),
                ("no full run", "none", [], 1, "1"),
            )
            for kind, job in (("healthcare", "source-validation"), ("drug", "publish")):
                workflow = yaml.safe_load(RENDERER.render_workflow(kind, "1" * 40, caller))
                run = workflow["jobs"][job]["steps"][0]["run"]
                syntax = subprocess.run(["bash", "-n"], input=run, text=True, capture_output=True, check=False)
                self.assertEqual(syntax.returncode, 0, syntax.stderr)
                for results in (["success"], ["failure"], ["cancelled"], ["skipped"], [], ["success", "failure"]):
                    with self.subTest(kind=kind, results=results):
                        counter.unlink(missing_ok=True)
                        result = subprocess.run(
                            ["bash", "-e", "-o", "pipefail", "-c", run], text=True, capture_output=True,
                            check=False, timeout=10,
                            env={**environment, "METADATA_ONLY": "false", "RESULTS": json.dumps(results)},
                        )
                        self.assertEqual(result.returncode, 0 if results == ["success"] else 1, result.stderr)
                        self.assertFalse(counter.exists(), "full validation must use its own dependency result")
                        self.assertNotIn("METADATA_VALIDATION_DEPENDENCY_FAILED", result.stderr)
                for label, failure, runs, expected_status, expected_calls in scenarios:
                    with self.subTest(kind=kind, scenario=label):
                        counter.unlink(missing_ok=True)
                        response.write_text(json.dumps([{"workflow_runs": runs}]))
                        bounded_run = run if failure == "first" else re.sub(r"SECONDS \+ \d+", "SECONDS + 0", run)
                        result = subprocess.run(
                            ["bash", "-e", "-o", "pipefail", "-c", bounded_run],
                            text=True, capture_output=True, check=False, timeout=10,
                            env={**environment, "FAKE_GH_FAILURE": failure},
                        )
                        self.assertEqual(result.returncode, expected_status, result.stderr)
                        self.assertEqual(counter.read_text(), expected_calls)
                        marker = "METADATA_VALIDATION_DEPENDENCY_FAILED source=source base=base"
                        self.assertEqual(marker in result.stderr, expected_status == 1)

    def test_revision_and_job_labels_cannot_inject_expressions(self):
        for label in ("${{ inputs.name }}", "bad' || true || '"):
            with self.subTest(label=label), self.assertRaises(ValueError):
                RENDERER.job_name(label)
        for revision in ("main", "0" * 40, "1" * 39, "${{ github.sha }}"):
            with self.subTest(revision=revision), self.assertRaises(ValueError):
                RENDERER.render_workflow("healthcare", revision, Path("unused"))
        with self.assertRaises(ValueError):
            RENDERER.job_name("${{ matrix.label }}")
        matrix_names = [RENDERER.job_name("${{ matrix.label }}", name)
                        for name in ("python-tests", "address-canonical-db-tests")]
        self.assertEqual(len(set(matrix_names)), 2)
        for name in matrix_names:
            self.assertIn("(metadata only)' || matrix.label", name)


if __name__ == "__main__":
    unittest.main()
