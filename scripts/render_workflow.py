#!/usr/bin/env python3
"""Compile reviewed shared jobs into a public repository's prefix-free CI workflow."""

import argparse
import json
from pathlib import Path
import re

import yaml


ROOT = Path(__file__).resolve().parents[1]
METADATA_ONLY = ("github.event_name == 'pull_request' && github.event.action == 'edited' "
                 "&& !github.event.changes.title && !github.event.changes.base")
GUARD = f"!({METADATA_ONLY}) && ("
REVIEWED_IMAGE_INPUTS = ("source_run_id", "source_run_attempt", "image_artifact_id",
                         "measurement_artifact_id", "native_artifact_id")


def cleanup_dispatch_step():
    return {
        "name": "Queue independent artifact cleanup",
        "if": "success() && (github.event_name == 'push' || github.event.pull_request.head.repo.full_name == github.repository)",
        "continue-on-error": True,
        "env": {"GH_TOKEN": "${{ github.token }}"},
        "run": 'timeout 15s gh api --method POST "repos/$GITHUB_REPOSITORY/actions/workflows/artifact-cleanup.yml/dispatches" '
               '-f ref=dev -f "inputs[source_run_id]=$GITHUB_RUN_ID" '
               '-f "inputs[source_run_attempt]=$GITHUB_RUN_ATTEMPT"',
    }


def job_name(label, matrix_job=None):
    if label == "${{ matrix.label }}":
        if not matrix_job or not re.fullmatch(r"[a-z0-9_-]+", matrix_job):
            raise ValueError("matrix metadata labels require a fixed job identifier")
        return "${{ " + METADATA_ONLY + f" && '{matrix_job} (metadata only)' || matrix.label " + "}}"
    if not re.fullmatch(r"[A-Za-z0-9 ()/._-]+", label):
        raise ValueError("job labels must be fixed public text")
    return "${{ " + METADATA_ONLY + f" && '{label} (metadata only)' || '{label}' " + "}}"


def publication_job(kind, revision, producer_job, measurement_job, validation_job):
    return {
        "name": "DEV image publication", "runs-on": "ubuntu-latest", "timeout-minutes": 30,
        "needs": list(dict.fromkeys(["smoke", validation_job, producer_job, measurement_job])),
        "permissions": {"contents": "read", "pull-requests": "read", "actions": "read", "packages": "write"},
        "env": {
            "CI_REVISION": revision,
            "PYTHONDONTWRITEBYTECODE": "1",
            "IMAGE_ARTIFACT_ID": "${{ needs." + producer_job + ".outputs.image_artifact_id }}",
            "MEASUREMENT_ARTIFACT_ID": "${{ needs." + measurement_job + ".outputs.measurement_artifact_id }}",
        },
        "steps": [
            {"name": "Check out trusted image publisher",
             "uses": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
             "with": {"repository": "EndurantDevs/endurant-ci", "ref": revision,
                      "path": "ci", "persist-credentials": False}},
            {"name": "Authenticate DEV image input", "id": "image",
             "env": {"GH_TOKEN": "${{ github.token }}"},
             "run": "python3 ci/scripts/source_image.py prepare"},
            {"name": "Download validated image archive", "if": "steps.image.outputs.publish == 'true'",
             "uses": "actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333",
             "with": {"artifact-ids": "${{ steps.image.outputs.artifact_id }}", "digest-mismatch": "error",
                      "path": "${{ runner.temp }}/public-image-download", "merge-multiple": True}},
            {"name": "Stage DEV image publication intent", "if": "steps.image.outputs.publish == 'true'",
             "env": {"GH_TOKEN": "${{ github.token }}"},
             "run": "python3 ci/scripts/source_image.py stage"},
            {"name": "Upload DEV image publication intent", "if": "steps.image.outputs.publish == 'true'",
             "id": "intent-artifact",
             "uses": "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",
             "with": {"name": kind + "-public-image-intent-${{ github.run_id }}-${{ github.run_attempt }}",
                      "path": "${{ runner.temp }}/public-image-intent/intent.json",
                      "if-no-files-found": "error", "retention-days": 1}},
            {"name": "Publish validated DEV image", "if": "steps.image.outputs.publish == 'true'",
             "env": {"GH_TOKEN": "${{ github.token }}",
                     "IMAGE_INTENT_ARTIFACT_ID": "${{ steps.intent-artifact.outputs.artifact-id }}"},
             "run": "python3 ci/scripts/source_image.py publish"},
            {"name": "Upload DEV image receipt", "if": "steps.image.outputs.publish == 'true'",
             "id": "receipt-artifact",
             "uses": "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",
             "with": {"name": kind + "-public-image-${{ github.run_id }}-${{ github.run_attempt }}",
                      "path": "${{ runner.temp }}/public-image-receipt/image.json",
                      "if-no-files-found": "error", "retention-days": 90}},
            {"name": "Reconcile DEV image publication", "if": "always() && steps.image.outputs.publish == 'true'",
             "env": {"GH_TOKEN": "${{ github.token }}",
                     "IMAGE_INTENT_ARTIFACT_ID": "${{ steps.intent-artifact.outputs.artifact-id }}",
                     "IMAGE_RECEIPT_ARTIFACT_ID": "${{ steps.receipt-artifact.outputs.artifact-id }}"},
             "run": "python3 ci/scripts/source_image.py reconcile"},
        ],
        "outputs": {"receipt_artifact_id": "${{ steps.receipt-artifact.outputs.artifact-id }}"},
    }


def ordinary_healthcare_workflow(canonical):
    """Keep dispatch-only inputs out of the flat push and pull request workflow."""
    for key in ("REVIEWED_SOURCE_SHA", "REVIEWED_BASE_SHA", "REVIEWED_SOURCE_TREE"):
        canonical["env"].pop(key)
    normal_run = "env.REVIEWED_SOURCE_SHA == ''"
    reviewed_or = "env.REVIEWED_SOURCE_SHA != '' || "
    for job in canonical["jobs"].values():
        if "COMMON_TEST_EQUIVALENCE" in job.get("env", {}):
            job["env"]["COMMON_TEST_EQUIVALENCE"] = "true"
        for step in job["steps"]:
            condition = step.get("if", "")
            if condition == normal_run:
                del step["if"]
            elif condition.endswith(f" && {normal_run}") or condition.startswith(reviewed_or):
                step["if"] = condition.removesuffix(f" && {normal_run}").removeprefix(reviewed_or)
            if "PUBLIC_CI_EXPORT_IMAGE" in step.get("env", {}):
                step["env"]["GH_TOKEN"] = "${{ github.token }}"
                step["env"]["PUBLIC_CI_EXPORT_IMAGE"] = (
                    "${{ github.event_name == 'push' && github.ref == 'refs/heads/dev' && '1' || '0' }}")
    return canonical


def render_workflow(kind, revision, caller):
    if kind not in {"healthcare", "drug"} or not re.fullmatch(r"[0-9a-f]{40}", revision) or set(revision) == {"0"}:
        raise ValueError("an approved workflow kind and exact nonzero package revision are required")
    workflow = yaml.safe_load(caller.read_text())
    workflow["on"] = workflow.pop(True) if True in workflow else workflow["on"]
    if kind == "healthcare":
        workflow["on"]["merge_group"] = {"types": ["checks_requested"], "branches": ["dev"]}
    canonical = yaml.safe_load((ROOT / ".github/workflows" / f"{kind}.yml").read_text())
    if kind == "healthcare":
        canonical = ordinary_healthcare_workflow(canonical)
    canonical = json.loads(json.dumps(canonical).replace("${{ inputs.ci_revision }}", revision))
    workflow["permissions"] = canonical["permissions"]
    if canonical.get("env"):
        workflow["env"] = canonical["env"]
    workflow["run-name"] = "${{ " + METADATA_ONLY + " && 'CI metadata update' || 'CI' }}"
    workflow["concurrency"] = {
        "group": "${{ " + METADATA_ONLY + " && format('ci-metadata-{0}', github.event.pull_request.number) || "
                 "github.event_name == 'push' && format('ci-push-{0}', github.run_id) || format('ci-{0}', github.ref) }}",
        "cancel-in-progress": "${{ github.event_name == 'pull_request' }}",
    }
    workflow["jobs"] = {"smoke": workflow["jobs"]["smoke"], **canonical["jobs"]}
    if kind == "drug":
        publish = workflow["jobs"]["publish"]
        publish["if"] = "!cancelled()"
        for step in publish["steps"]:
            condition = step.get("if", "success()").removeprefix("${{").removesuffix("}}").strip()
            step["if"] = "${{ " + GUARD + condition + ") }}"
        healthcare = yaml.safe_load((ROOT / ".github/workflows/healthcare.yml").read_text())
        validation = healthcare["jobs"]["source-validation"]["steps"][0]
        validation["run"] = validation["run"].replace("SECONDS + 2400", "SECONDS + 540")
        publish["steps"].insert(0, validation)
    smoke_steps = workflow["jobs"]["smoke"]["steps"]
    if any(step.get("name") == "Install pinned uv" for step in smoke_steps):
        smoke_steps[:] = [step for step in smoke_steps if not step.get("uses", "").startswith("actions/setup-python@")
                          and step.get("name") != "Install uv-managed Python"]
    for index, step in enumerate(smoke_steps):
        if step.get("name") == "Install pinned uv":
            step.clear()
            step.update({
                "name": "Install pinned uv",
                "run": (ROOT / "scripts/install_uv").read_text(),
            })
            smoke_steps.insert(index + 1, {
                "name": "Install uv-managed Python",
                "run": (ROOT / "scripts/setup_python").read_text(),
            })
            break
    producer_job = "container-package" if kind == "healthcare" else "validate"
    measurement_job = "measurement" if kind == "healthcare" else "publish"
    validation_job = "source-validation" if kind == "healthcare" else "publish"
    # Source execution remains read-only; privileged jobs execute pinned helpers only.
    workflow["jobs"]["dev-image-publication"] = publication_job(
        kind, revision, producer_job, measurement_job, validation_job)
    if kind == "healthcare":
        workflow["jobs"]["dev-image-publication"]["permissions"]["actions"] = "write"
        workflow["jobs"]["dev-image-publication"]["steps"].append(cleanup_dispatch_step())
    if kind == "drug":
        workflow["jobs"]["artifact-cleanup"] = {
            "name": "CI artifact cleanup", "runs-on": "ubuntu-latest", "timeout-minutes": 10,
            "needs": ["dev-image-publication", producer_job, measurement_job],
            "if": "success()",
            "permissions": {"contents": "read", "actions": "write"},
            "steps": [
                {"name": "Check out trusted cleanup helper",
                 "uses": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
                 "with": {"repository": "EndurantDevs/endurant-ci", "ref": revision,
                          "path": "ci", "persist-credentials": False}},
                {"name": "Remove validated CI intermediates",
                 "env": {"GH_TOKEN": "${{ github.token }}", "PYTHONDONTWRITEBYTECODE": "1",
                         "IMAGE_ARTIFACT_ID": "${{ needs." + producer_job + ".outputs.image_artifact_id }}",
                         "MEASUREMENT_ARTIFACT_ID": "${{ needs." + measurement_job + ".outputs.measurement_artifact_id }}",
                         "IMAGE_RECEIPT_ARTIFACT_ID": "${{ needs.dev-image-publication.outputs.receipt_artifact_id }}"},
                 "run": "python3 ci/scripts/artifact_cleanup.py"},
            ],
        }
    for job_id in ("dev-image-publication", "artifact-cleanup"):
        if job_id not in workflow["jobs"]:
            continue
        workflow["jobs"][job_id]["steps"][1:1] = [
            {"name": "Install pinned uv", "run": 'bash ci/scripts/install_uv'},
            {"name": "Install uv-managed Python", "run": 'bash ci/scripts/setup_python'},
        ]
    for job_id, job in workflow["jobs"].items():
        label = job["name"]
        if label == "${{ matrix.label }}":
            matrix = job.get("strategy", {}).get("matrix", {})
            rows = matrix.get("include", [])
            if set(matrix) != {"include"} or not isinstance(rows, list) or not rows:
                raise ValueError("matrix labels must come from fixed include rows")
            labels = [row.get("label", "") for row in rows]
            if len(labels) != len(set(labels)):
                raise ValueError("matrix job labels must be unique")
            for value in labels:
                job_name(value)
        elif label.startswith("${{"):
            match = re.search(r" \|\| '([^']+)' }}$", label)
            if not match or job_name(match[1]) != label:
                raise ValueError("existing job label is not the fixed metadata expression")
            label = match[1]
        job["name"] = job_name(label, job_id)
        condition = job.get("if", "success()")
        if condition.startswith("${{") and condition.endswith("}}"):
            condition = condition[3:-2].strip()
        if condition.startswith(GUARD) and condition.endswith(")"):
            condition = condition[len(GUARD):-1]
        if kind == "healthcare" and job_id == "dev-image-publication":
            condition = "github.event_name != 'merge_group' && " + condition
        # Required checks must exist in the latest PR suite, including metadata edits.
        metadata_required = job_id == "smoke" or (kind, job_id) in {
            ("healthcare", "source-validation"), ("drug", "publish"),
        }
        if metadata_required:
            job["name"] = label
            job["if"] = "${{ " + condition + " }}"
        else:
            job["if"] = "${{ " + GUARD + condition + ") }}"
    return "# Generated from the pinned Endurance CI workflow; refresh with scripts/render_workflow.py.\n" + yaml.safe_dump(workflow, sort_keys=False, width=120)


def render_common_test_update(kind, revision, caller):
    """Keep an existing database/release recipe while adding common-test proof."""
    if kind != "healthcare":
        raise ValueError("preserving stage contracts requires the healthcare workflow")
    original = yaml.safe_load(caller.read_text())
    original["on"] = original.pop(True) if True in original else original["on"]
    updated = yaml.safe_load(render_workflow(kind, revision, caller))
    python_job = original["jobs"].get("python-tests", {})
    expected_python = updated["jobs"]["python-tests"]
    python_downloads = []
    for workflow in (original, updated):
        downloads = [step for step in workflow["jobs"].get("measurement", {}).get("steps", [])
                     if step.get("name") == "Download immutable measurement artifacts"]
        if len(downloads) != 1:
            raise ValueError("Python measurement topology differs; regenerate the complete workflow")
        artifact_ids = re.sub(r"\s+", "", downloads[0].get("with", {}).get("artifact-ids", ""))
        python_downloads.append(re.findall(r"\$\{\{needs\.python-tests\.outputs\.[^}]*\}\}", artifact_ids))
    if (python_job.get("strategy", {}).get("matrix") != expected_python["strategy"]["matrix"]
            or python_job.get("outputs") != expected_python["outputs"]
            or python_downloads[0] != python_downloads[1]):
        raise ValueError("Python measurement topology differs; regenerate the complete workflow")
    original["jobs"].pop("artifact-cleanup", None)
    original["permissions"].pop("checks", None)
    for identifier in ("python-tests", "capacity-evidence"):
        original["jobs"][identifier] = updated["jobs"][identifier]
        original["jobs"][identifier].setdefault("env", {})["CI_REVISION"] = revision
    for identifier in ("python-tests", "capacity-evidence", "measurement"):
        job = original["jobs"][identifier]
        job["permissions"] = {**original["permissions"], **job.get("permissions", {}), "checks": "read"}
    steps = original["jobs"]["measurement"]["steps"]
    steps[:] = [step for step in steps if step.get("name") not in {
        "Check out pinned common test verifier", "Refresh current and original native test provenance"}]
    index = next(index for index, step in enumerate(steps)
                 if step.get("name") == "Download immutable measurement artifacts")
    steps[index:index] = [
        {"name": "Check out pinned common test verifier",
         "uses": "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
         "with": {"repository": "EndurantDevs/endurant-ci", "ref": revision,
                  "path": "common-ci", "persist-credentials": False}},
        {"name": "Refresh current and original native test provenance",
         "env": {"GH_TOKEN": "${{ github.token }}"}, "working-directory": "${{ github.workspace }}",
         "run": 'python3 common-ci/scripts/common_test_verify.py --source-repository "$SOURCE_REPOSITORY" '
                '--source-sha "$SOURCE_SHA" --output "$RUNNER_TEMP/common-test-current-verification.json"'},
    ]
    for step in original["jobs"]["dev-image-publication"]["steps"]:
        if step.get("name") == "Upload DEV image receipt":
            step["with"]["retention-days"] = 90
    publication = original["jobs"]["dev-image-publication"]
    publication["permissions"]["actions"] = "write"
    publication["steps"][:] = [step for step in publication["steps"]
                              if step.get("name") != "Queue independent artifact cleanup"]
    publication["steps"].append(cleanup_dispatch_step())
    return "# Generated service validation with independently pinned common-test verification.\n" + yaml.safe_dump(
        original, sort_keys=False, width=120)


def render_metadata_recovery(kind, revision):
    if kind not in {"healthcare", "drug"} or not re.fullmatch(r"[0-9a-f]{40}", revision) or set(revision) == {"0"}:
        raise ValueError("an approved workflow kind and exact nonzero package revision are required")
    eligible = ("github.event.workflow_run.event == 'pull_request' && "
                "github.event.workflow_run.conclusion == 'success' && github.event.workflow_run.display_title == 'CI' && "
                "github.event.workflow_run.name == 'CI' && github.event.workflow_run.path == '.github/workflows/ci.yml' && "
                "github.event.workflow_run.pull_requests[0].number > 0 && !github.event.workflow_run.pull_requests[1] && "
                "github.event.workflow_run.workflow_id > 0 && "
                "github.event.workflow_run.repository.full_name == github.repository && "
                "github.event.workflow_run.head_repository.full_name == github.repository && "
                "github.event.workflow_run.head_sha && "
                "github.event.workflow_run.head_sha == github.event.workflow_run.pull_requests[0].head.sha && "
                "github.event.workflow_run.pull_requests[0].base.sha && "
                "(github.event.workflow_run.pull_requests[0].base.ref == 'main' || "
                "github.event.workflow_run.pull_requests[0].base.ref == 'dev')")
    workflow = {
        "name": "Metadata validation recovery",
        "on": {"workflow_run": {"workflows": ["CI"], "types": ["completed"]}},
        "permissions": {"contents": "read", "pull-requests": "read", "actions": "write"},
        "concurrency": {
            "group": "metadata-recovery-${{ " + eligible + " && format('{0}-{1}-{2}-{3}-{4}', "
                     "github.event.workflow_run.pull_requests[0].number, github.event.workflow_run.head_sha, "
                     "github.event.workflow_run.pull_requests[0].base.sha, "
                     "github.event.workflow_run.pull_requests[0].base.ref, github.event.workflow_run.workflow_id)"
                     " || format('skip-{0}', github.event.workflow_run.id) }}",
            "cancel-in-progress": False,
        },
        "jobs": {"recover": {
            "if": "${{ " + eligible + " }}",
            "uses": "EndurantDevs/endurant-ci/.github/workflows/metadata-recovery.yml@" + revision,
            "with": {"ci_revision": revision, "kind": kind},
        }},
    }
    return "# Generated from the pinned metadata recovery helper.\n" + yaml.safe_dump(workflow, sort_keys=False, width=120)


def render_image_recovery(kind, revision):
    if kind != "healthcare" or not re.fullmatch(r"[0-9a-f]{40}", revision) or set(revision) == {"0"}:
        raise ValueError("Healthcare image recovery requires an exact nonzero package revision")
    job = publication_job(kind, revision, "container-package", "measurement", "source-validation")
    job.pop("needs")
    job["if"] = "github.repository == 'EndurantDevs/healthcare-mrf-api' && github.ref == 'refs/heads/dev'"
    inputs = ("source_run_id", "source_run_attempt", "image_artifact_id", "measurement_artifact_id")
    for name in inputs:
        job["env"][name.upper()] = "${{ inputs." + name + " }}"
    job["steps"][1:1] = [
        {"name": "Install pinned uv", "run": "bash ci/scripts/install_uv"},
        {"name": "Install uv-managed Python", "run": "bash ci/scripts/setup_python"},
        {"name": "Install locked publisher dependencies",
         "run": "uv --no-config pip install --require-hashes --only-binary=:all: -r ci/scripts/requirements-python-quality.lock"},
    ]
    for step in job["steps"]:
        if step.get("name") == "Authenticate DEV image input":
            step["name"] = "Authenticate retained DEV image input"
        if step.get("run", "").startswith("python3 ci/scripts/source_image.py "):
            mode = step["run"].rsplit(" ", 1)[1]
            step["run"] = "python3 ci/scripts/source_image_recovery.py " + mode
        if step.get("name") == "Download validated image archive":
            step["with"].update({"run-id": "${{ inputs.source_run_id }}", "github-token": "${{ github.token }}"})
        if step.get("name") in {"Upload DEV image publication intent", "Upload DEV image receipt"}:
            step["with"]["name"] = step["with"]["name"].replace("public-image-", "public-image-recovery-", 1)
    workflow = {
        "name": "Retained DEV image publication",
        "run-name": "Retained DEV image ${{ inputs.source_run_id }}-${{ inputs.source_run_attempt }}",
        "on": {"workflow_dispatch": {"inputs": {name: {"required": True, "type": "string"} for name in inputs}}},
        "permissions": {"contents": "read", "actions": "read"},
        "concurrency": {"group": "retained-dev-image-${{ inputs.source_run_id }}-${{ inputs.source_run_attempt }}",
                        "cancel-in-progress": False},
        "jobs": {"dev-image-publication": job},
    }
    return "# Generated from the pinned retained image publisher.\n" + yaml.safe_dump(workflow, sort_keys=False, width=120)


def render_reviewed_image_publisher(revision, app_id, validation_blob):
    if (not re.fullmatch(r"[0-9a-f]{40}", revision) or set(revision) == {"0"}
            or not re.fullmatch(r"[0-9a-f]{40}", validation_blob) or set(validation_blob) == {"0"}
            or type(app_id) is not int or app_id <= 0):
        raise ValueError("reviewed image publication requires exact package, validation workflow and App identity")
    job = publication_job("healthcare", revision, "container-package", "measurement", "source-validation")
    del job["needs"]
    job["permissions"]["checks"] = "read"
    job["if"] = ("github.repository == 'EndurantDevs/healthcare-mrf-api' "
                 "&& github.ref == 'refs/heads/dev' && github.ref_protected")
    for name in REVIEWED_IMAGE_INPUTS:
        job["env"][name.upper()] = "${{ inputs." + name + " }}"
    job["env"]["REVIEWED_IMAGE_APPROVAL_APP_ID"] = str(app_id)
    job["env"]["REVIEWED_VALIDATION_WORKFLOW_BLOB"] = validation_blob
    job["steps"][1:1] = [
        {"name": "Install pinned uv", "run": "bash ci/scripts/install_uv"},
        {"name": "Install uv-managed Python", "run": "bash ci/scripts/setup_python"},
        {"name": "Install locked publisher dependencies",
         "run": "uv --no-config pip install --require-hashes --only-binary=:all: -r ci/scripts/requirements-python-quality.lock"},
    ]
    for step in job["steps"]:
        if step.get("run", "").startswith("python3 ci/scripts/source_image.py "):
            step["run"] = step["run"].replace("source_image.py", "publish_reviewed_image.py")
        if step.get("name") == "Authenticate DEV image input":
            step["name"] = "Authenticate reviewed image input"
        if step.get("name") == "Download validated image archive":
            step["with"].update({"run-id": "${{ inputs.source_run_id }}", "github-token": "${{ github.token }}"})
        if step.get("name") in {"Upload DEV image publication intent", "Upload DEV image receipt"}:
            step["with"]["name"] = step["with"]["name"].replace("public-image-", "public-image-reviewed-", 1)
    index, download = next((index, step) for index, step in enumerate(job["steps"])
                           if step["name"] == "Download validated image archive")
    job["steps"].insert(index + 1, {
        **download, "name": "Download validated coverage measurement",
        "with": {**download["with"], "artifact-ids": "${{ steps.image.outputs.measurement_artifact_id }}",
                 "path": "${{ runner.temp }}/reviewed-measurement-download"},
    })
    workflow = {
        "name": "Reviewed source image publication",
        "run-name": "Reviewed source image ${{ inputs.source_run_id }}-${{ inputs.source_run_attempt }}",
        "on": {"workflow_dispatch": {"inputs": {
            name: {"required": True, "type": "string"} for name in REVIEWED_IMAGE_INPUTS
        }}},
        "permissions": {"contents": "read", "actions": "read", "checks": "read"},
        "concurrency": {"group": "reviewed-source-image-${{ inputs.source_run_id }}-${{ inputs.source_run_attempt }}",
                        "cancel-in-progress": False},
        "jobs": {"dev-image-publication": job},
    }
    return "# Generated from the pinned reviewed image publisher.\n" + yaml.safe_dump(workflow, sort_keys=False, width=120)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("healthcare", "drug"))
    parser.add_argument("revision")
    parser.add_argument("caller", type=Path)
    parser.add_argument("--image-recovery", action="store_true",
                        help="write only the trusted sibling publish-retained-image.yml workflow")
    parser.add_argument("--reviewed-image-app-id", type=int,
                        help="write only the trusted sibling publish-reviewed-source.yml workflow")
    parser.add_argument("--reviewed-validation-workflow-blob",
                        help="exact Git blob of the protected reviewed validation workflow")
    parser.add_argument("--metadata-recovery", action="store_true",
                        help="write only the trusted sibling metadata-recovery.yml workflow")
    parser.add_argument("--preserve-stage-contracts", action="store_true",
                        help="keep existing database and release stages when updating common test proof")
    args = parser.parse_args()
    if args.reviewed_image_app_id is not None or args.reviewed_validation_workflow_blob is not None:
        if args.kind != "healthcare" or args.reviewed_image_app_id is None or args.reviewed_validation_workflow_blob is None:
            parser.error("Healthcare reviewed image publication requires the approval App ID and validation workflow blob")
        args.caller.with_name("publish-reviewed-source.yml").write_text(
            render_reviewed_image_publisher(args.revision, args.reviewed_image_app_id, args.reviewed_validation_workflow_blob))
    elif args.image_recovery:
        args.caller.with_name("publish-retained-image.yml").write_text(render_image_recovery(args.kind, args.revision))
    elif args.metadata_recovery:
        args.caller.with_name("metadata-recovery.yml").write_text(render_metadata_recovery(args.kind, args.revision))
    elif args.preserve_stage_contracts:
        args.caller.write_text(render_common_test_update(args.kind, args.revision, args.caller))
    else:
        args.caller.write_text(render_workflow(args.kind, args.revision, args.caller))
