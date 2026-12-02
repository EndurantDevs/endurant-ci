#!/usr/bin/env python3
"""Remove public CI intermediates and obsolete durable evidence."""

import argparse
import hashlib
import io
import json
import os
import re
import subprocess
import time
import urllib.error
import zipfile
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Lock

import source_identity as github

KINDS = {"EndurantDevs/healthcare-mrf-api": "healthcare", "EndurantDevs/drug-api": "drug"}
CLEANUP_JOB = "CI artifact cleanup"
STALE_CLEANUP_JOB = "stale-cleanup"
STALE_CLEANUP_WORKFLOW = ".github/workflows/artifact-cleanup.yml"
COMPLETED_CLEANUP_JOB = "completed-cleanup"
RUN_FIELDS = ("id", "run_attempt", "path", "event", "head_sha", "head_branch")
ARTIFACT_FIELDS = ("id", "name", "size_in_bytes", "expired", "created_at", "expires_at", "updated_at", "digest")
TERMINAL_CONCLUSIONS = {
    "success", "failure", "neutral", "cancelled", "skipped", "timed_out", "action_required", "stale",
    "startup_failure",
}


class InventoryPending(ValueError):
    """The current attempt's job inventory has not finished updating."""


def current_run(run, expected, repository):
    completed = expected.get("completed") is True
    return bool(
        run.get("status") == ("completed" if completed else "in_progress")
        and run.get("conclusion") == ("success" if completed else None)
        and run.get("path") == ".github/workflows/ci.yml"
        and run.get("event") in {"push", "pull_request"}
        and run.get("repository", {}).get("full_name") == repository
        and run.get("head_repository", {}).get("full_name") == repository
        and type(run.get("workflow_id")) is int and run["workflow_id"] > 0
        and run["workflow_id"] == expected.get("workflow_id", run["workflow_id"])
        and all(run.get(key) == expected.get(key) for key in RUN_FIELDS)
        and (not completed or current_cleanup_run(repository, expected["cleanup_run"]))
    )


def current_cleanup_run(repository, expected):
    run = github.api(repository, f"actions/runs/{expected['id']}")
    return bool(
        run.get("status") == "in_progress" and run.get("conclusion") is None
        and run.get("path") == STALE_CLEANUP_WORKFLOW and run.get("event") == "workflow_dispatch"
        and run.get("head_branch") == "dev"
        and run.get("repository", {}).get("full_name") == repository
        and run.get("head_repository", {}).get("full_name") == repository
        and type(run.get("workflow_id")) is int and run["workflow_id"] > 0
        and run["workflow_id"] == expected.get("workflow_id", run["workflow_id"])
        and all(run.get(key) == expected.get(key) for key in RUN_FIELDS)
    )


def completed_consumers(repository, run):
    jobs = effective_jobs(repository, run)
    if run.get("completed") is True:
        required = {"portable import checks", "Coverage results", "Validation complete",
                    "Container build", "DEV image publication"}
        if not required <= {job["name"] for job in jobs} or any(
                job.get("status") != "completed" or job.get("conclusion") != "success" for job in jobs):
            raise ValueError("retained intermediates: every completed CI consumer must succeed")
        return sorted((job["id"], job["name"], job["run_attempt"], job["conclusion"]) for job in jobs)
    if len(jobs) < 2 or not any(job.get("name") == CLEANUP_JOB for job in jobs):
        raise InventoryPending("cleanup requires a complete job inventory including itself")
    if sum(job.get("name") == CLEANUP_JOB for job in jobs) != 1:
        raise ValueError("cleanup requires a complete, unique job inventory including itself")
    for job in jobs:
        own_job = job.get("name") == CLEANUP_JOB
        if job.get("status") in {"queued", "in_progress"} and job.get("conclusion") is None and (
                not own_job or job.get("status") == "queued"):
            raise InventoryPending("retained intermediates: cleanup must be the sole active job after validation")
        if not (type(job.get("id")) is int and job["id"] > 0
                and (not own_job or job.get("run_attempt") == run["run_attempt"])
                and job.get("status") == ("in_progress" if own_job else "completed")
                and (job.get("conclusion") is None if own_job
                     else job.get("conclusion") in TERMINAL_CONCLUSIONS)):
            raise ValueError("retained intermediates: cleanup must be the sole active job after validation")
    return sorted((job["id"], job["name"], job["run_attempt"], job.get("conclusion")) for job in jobs)


def stable_consumers(repository, expected):
    """Freeze three matching complete snapshots before considering any deletion."""
    previous, matching = None, 0
    for attempt in range(10):
        if not current_run(github.api(repository, f"actions/runs/{expected['id']}"), expected, repository):
            raise ValueError("retained artifacts: current workflow run or attempt changed")
        try:
            current = completed_consumers(repository, expected)
        except InventoryPending:
            previous, matching = None, 0
        else:
            matching = matching + 1 if current == previous else 1
            previous = current
            if matching == 3:
                return current
        if attempt < 9:
            time.sleep(2)
    raise ValueError("retained intermediates: validation job inventory did not stabilize")


def effective_jobs(repository, run):
    """Return GitHub's complete effective job snapshot for the current attempt."""
    if run.get("completed") is True:
        jobs = list(github.pages(repository, f"actions/runs/{run['id']}/jobs?filter=latest", "jobs"))
        if (len({job.get("id") for job in jobs}) != len(jobs)
                or len({job.get("name") for job in jobs}) != len(jobs)
                or any(type(job.get("id")) is not int or job["id"] <= 0
                       or not isinstance(job.get("name"), str) or not job["name"]
                       or job.get("run_id") != run["id"] or type(job.get("run_attempt")) is not int
                       or not 1 <= job["run_attempt"] <= run["run_attempt"]
                       or job.get("head_sha") != run["head_sha"] for job in jobs)):
            raise ValueError("workflow job inventory has ambiguous run-attempt provenance")
        return jobs
    return attempt_jobs(repository, run, run["run_attempt"])


def attempt_jobs(repository, run, attempt):
    if type(attempt) is not int or not 1 <= attempt <= run["run_attempt"]:
        raise ValueError("workflow job inventory requires an exact run attempt")
    jobs = list(github.pages(repository, f"actions/runs/{run['id']}/attempts/{attempt}/jobs", "jobs"))
    if (len({job.get("id") for job in jobs}) != len(jobs)
            or len({job.get("name") for job in jobs}) != len(jobs)
            or any(type(job.get("id")) is not int or job["id"] <= 0
                   or not isinstance(job.get("name"), str) or not job["name"]
                   or job.get("run_id") != run["id"] or type(job.get("run_attempt")) is not int
                   or job["run_attempt"] != attempt
                   or job.get("head_sha") != run["head_sha"] for job in jobs)):
        raise ValueError("workflow job inventory has ambiguous run-attempt provenance")
    return jobs


def temporary_names(kind, run):
    suffixes = tuple(f"{run['id']}-{attempt}" for attempt in range(1, run["run_attempt"] + 1))
    image = ({f"{kind}-public-image-staging-{suffix}" for suffix in suffixes}
             if run["event"] == "push" and run["head_branch"] == "dev" else set())
    if kind == "drug":
        return image | {f"drug-public-staging-{suffix}" for suffix in suffixes}
    # Native builds remain available to downstream validation until their one-day expiry.
    return {f"{name}-{suffix}" for name in (
        "mrf-rust-coverage", "mrf-python-coverage-capacity",
        *(f"mrf-python-coverage-main-{shard}" for shard in range(6)),
        *(f"mrf-python-coverage-postgres-{shard}" for shard in
          ("core-services", "core-services-2", "core-imports", "core-imports-2", "core-snapshots", "core-snapshots-2", "core-ptg",
           *(f"registry-{index}" for index in range(48)), "directory-source", "directory-source-2", "directory-storage",
           "directory-address", "profile-storage", "profile-publication", "cms-successor")),
    ) for suffix in suffixes} | image


def artifact_attempt(name, prefix, run):
    match = re.fullmatch(rf"{re.escape(prefix)}-{run['id']}-([1-9][0-9]*)", name or "")
    attempt = int(match[1]) if match else 0
    return attempt if 1 <= attempt <= run["run_attempt"] else None


def timestamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("artifact timestamps require a timezone")
    return result


def available(artifact, run):
    # The exact-run listing supplies authority when workflow_run is omitted.
    producer = artifact.get("workflow_run")
    return bool(
        type(artifact.get("id")) is int and artifact["id"] > 0
        and artifact.get("expired") is False
        and (producer is None or (producer.get("id") == run["id"]
             and producer.get("head_sha", run["head_sha"]) == run["head_sha"]))
    )


def current_evidence(artifact, run):
    return bool(
        available(artifact, run) and artifact.get("size_in_bytes", 0) > 0
        and timestamp(artifact["expires_at"]) > datetime.now(timezone.utc)
    )


def durable(artifact, run):
    return bool(
        current_evidence(artifact, run)
        and timestamp(artifact["expires_at"]) - timestamp(artifact["created_at"]) >= timedelta(days=89)
    )


def durable_parts(kind, name):
    match = re.fullmatch(
        rf"{kind}-public-(measurement|image(?:-intent)?)-([1-9][0-9]*)-([1-9][0-9]*)", name or ""
    )
    return (match[1], int(match[2]), int(match[3])) if match else None


def durable_identity(kind, name):
    parts = durable_parts(kind, name)
    return parts[1:] if parts else None


def public_ci_run(run, artifact, repository, identity):
    producer = artifact.get("workflow_run", {})
    status = run.get("status")
    conclusion = run.get("conclusion")
    return bool(
        type(run.get("id")) is int and run["id"] == identity[0]
        and type(run.get("run_attempt")) is int and run["run_attempt"] == identity[1]
        and type(run.get("workflow_id")) is int and run["workflow_id"] > 0
        and run.get("path") == ".github/workflows/ci.yml"
        and run.get("event") in {"push", "pull_request"}
        and isinstance(run.get("head_branch"), str) and run["head_branch"]
        and github.SHA.fullmatch(run.get("head_sha", ""))
        and run.get("repository", {}).get("full_name") == repository
        and run.get("head_repository", {}).get("full_name") == repository
        and type(producer.get("id")) is int and producer["id"] == run["id"]
        and producer.get("head_sha") == run["head_sha"]
        and status in {"queued", "in_progress", "completed"}
        and ((status == "completed" and conclusion in TERMINAL_CONCLUSIONS)
             or (status != "completed" and conclusion is None))
        and (run["event"] != "push" or run["head_branch"] in {"main", "dev"})
    )


def retained_non_candidate(run, artifact, repository, identity):
    producer = artifact.get("workflow_run", {})
    return bool(
        type(run.get("id")) is int and run["id"] == identity[0]
        and type(run.get("run_attempt")) is int and run["run_attempt"] >= identity[1]
        and type(run.get("workflow_id")) is int and run["workflow_id"] > 0
        and run.get("path") == ".github/workflows/ci.yml"
        and run.get("event") in {"push", "pull_request"}
        and github.SHA.fullmatch(run.get("head_sha", ""))
        and run.get("repository", {}).get("full_name") == repository
        and type(producer.get("id")) is int and producer["id"] == run["id"]
        and producer.get("head_sha") == run["head_sha"]
        and (run["run_attempt"] > identity[1]
             or (run["event"] == "pull_request"
                 and isinstance(run.get("head_repository", {}).get("full_name"), str)
                 and run["head_repository"]["full_name"] != repository))
    )


def artifact_pages(repository):
    # GitHub retains expired artifact records, so a busy repository can exceed
    # the generic 10,000-item page bound while using little live storage.
    for page in range(1, 601):
        result = github.api(repository, f"actions/artifacts?per_page=100&page={page}")
        values = result.get("artifacts") if isinstance(result, dict) else None
        if not isinstance(values, list):
            raise ValueError("artifact cleanup requires a complete repository artifact inventory")
        yield from values
        if len(values) < 100:
            return
    raise ValueError("artifact inventory exceeds the bounded cleanup window")


def active_heads(repository):
    metadata = github.api(repository, "")
    if not (metadata.get("full_name") == repository and metadata.get("private") is False
            and metadata.get("default_branch") == "main"):
        raise ValueError("stale cleanup requires the expected public repository")
    branches = {}
    for name in ("main", "dev"):
        branch = github.api(repository, f"branches/{name}")
        sha = branch.get("commit", {}).get("sha")
        if branch.get("name") != name or not github.SHA.fullmatch(sha or ""):
            raise ValueError("stale cleanup requires exact main and dev branch heads")
        branches[name] = sha
    heads = set(branches.values())
    for pr in github.pages(repository, "pulls?state=open"):
        sha = pr.get("head", {}).get("sha")
        if not (type(pr.get("number")) is int and pr["number"] > 0 and pr.get("state") == "open"
                and pr.get("base", {}).get("repo", {}).get("full_name") == repository
                and isinstance(pr.get("head", {}).get("repo", {}).get("full_name"), str)
                and github.SHA.fullmatch(sha or "")):
            raise ValueError("stale cleanup requires a complete open pull request inventory")
        heads.add(sha)
    return branches, heads


def current_stale_cleanup(run, expected, repository):
    return bool(
        run.get("status") == "in_progress" and run.get("conclusion") is None
        and run.get("path") == STALE_CLEANUP_WORKFLOW
        and run.get("event") in {"schedule", "workflow_dispatch"}
        and run.get("repository", {}).get("full_name") == repository
        and run.get("head_repository", {}).get("full_name") == repository
        and type(run.get("workflow_id")) is int and run["workflow_id"] > 0
        and all(run.get(key) == expected.get(key) for key in RUN_FIELDS)
    )


def stale_cleanup(repository, expected):
    if repository not in KINDS or any(type(expected.get(key)) is not int or expected[key] <= 0
                                    for key in ("id", "run_attempt")):
        raise ValueError("stale cleanup requires an allowlisted repository and exact run attempt")
    if not github.SHA.fullmatch(expected.get("head_sha", "")) or set(expected["head_sha"]) == {"0"}:
        raise ValueError("stale cleanup requires an exact source commit")
    cleanup_path = f"actions/runs/{expected['id']}"
    if not current_stale_cleanup(github.api(repository, cleanup_path), expected, repository):
        raise ValueError("stale cleanup run identity changed")
    branches, heads = active_heads(repository)
    if expected["head_sha"] != branches["main"]:
        raise ValueError("stale cleanup must run from current public main")

    kind = KINDS[repository]
    runs = {}
    durable_artifacts = []
    seen_ids = set()
    for artifact in artifact_pages(repository):
        parts = durable_parts(kind, artifact.get("name"))
        if (not parts or artifact.get("expired") is not False
                or timestamp(artifact["expires_at"]) - timestamp(artifact["created_at"]) < timedelta(days=89)):
            continue
        category, *identity = parts
        if artifact.get("id") in seen_ids:
            raise ValueError("artifact cleanup requires unique artifact identities")
        seen_ids.add(artifact.get("id"))
        if identity[0] not in runs:
            runs[identity[0]] = github.api(repository, f"actions/runs/{identity[0]}")
        run = runs[identity[0]]
        if retained_non_candidate(run, artifact, repository, identity):
            continue
        if not public_ci_run(run, artifact, repository, identity) or not durable(artifact, run):
            raise ValueError("recognized durable artifact has unauthenticated provenance")
        durable_artifacts.append((artifact, run, category))

    protected_runs = {run["id"] for _, run, _ in durable_artifacts
                      if run["head_sha"] in heads or run["status"] != "completed"}
    anchors = {}
    for branch in ("main", "dev"):
        for category in {category for _, _, category in durable_artifacts}:
            successful = [(run, artifact) for artifact, run, artifact_category in durable_artifacts
                          if artifact_category == category and run["event"] == "push"
                          and run["head_branch"] == branch and run["status"] == "completed"
                          and run["conclusion"] == "success"]
            if successful:
                anchor = max(successful, key=lambda item: (timestamp(item[0]["created_at"]), item[0]["id"]))
                protected_runs.add(anchor[0]["id"])
                anchors[(branch, category)] = anchor

    deleted = deleted_bytes = 0
    for artifact, run, category in durable_artifacts:
        if run["id"] in protected_runs or run["status"] != "completed":
            continue
        if not current_stale_cleanup(github.api(repository, cleanup_path), expected, repository):
            raise ValueError(f"stopped after {deleted} deletions: stale cleanup run changed")
        current_branches, current_heads = active_heads(repository)
        if current_branches["main"] != expected["head_sha"]:
            raise ValueError(f"stopped after {deleted} deletions: public main changed")
        if run["head_sha"] in current_heads:
            continue
        if run["event"] == "push":
            anchor = anchors.get((run["head_branch"], category))
            if anchor is None:
                continue
            anchor_run, expected_anchor = anchor
            refreshed_anchor = github.api(repository, f"actions/runs/{anchor_run['id']}")
            anchor_artifact = github.api(repository, f"actions/artifacts/{expected_anchor['id']}")
            anchor_identity = durable_identity(kind, anchor_artifact.get("name"))
            if (anchor_identity is None
                    or not public_ci_run(refreshed_anchor, anchor_artifact, repository, anchor_identity)
                    or not durable(anchor_artifact, refreshed_anchor)
                    or refreshed_anchor.get("status") != "completed"
                    or refreshed_anchor.get("conclusion") != "success"
                    or any(refreshed_anchor.get(key) != anchor_run.get(key) for key in
                           (*RUN_FIELDS, "workflow_id", "status", "conclusion", "created_at"))
                    or any(anchor_artifact.get(key) != expected_anchor.get(key)
                           for key in ARTIFACT_FIELDS)):
                raise ValueError(f"stopped after {deleted} deletions: latest branch evidence changed")
        refreshed_run = github.api(repository, f"actions/runs/{run['id']}")
        current = github.api(repository, f"actions/artifacts/{artifact['id']}")
        identity = durable_identity(kind, current.get("name"))
        if (identity is None or not public_ci_run(refreshed_run, current, repository, identity)
                or any(refreshed_run.get(key) != run.get(key) for key in
                       (*RUN_FIELDS, "workflow_id", "status", "conclusion", "created_at"))
                or any(current.get(key) != artifact.get(key) for key in ARTIFACT_FIELDS)):
            raise ValueError(f"stopped after {deleted} deletions: durable artifact provenance changed")
        github.api(repository, f"actions/artifacts/{artifact['id']}", "DELETE")
        deleted += 1
        deleted_bytes += artifact["size_in_bytes"]
        time.sleep(1)
    print(f"Deleted {deleted} obsolete durable artifacts ({deleted_bytes} bytes); preserved current branches, open PRs, latest successful branch evidence, and unknown artifacts.")
    return deleted


def publication_record(repository, artifact):
    """Decode only the exact immutable, bounded publication receipt ZIP."""
    if (not isinstance(artifact.get("digest"), str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["digest"])
            or not 0 < artifact.get("size_in_bytes", 0) <= 131072):
        raise ValueError("publication receipt has invalid immutable metadata")
    raw = subprocess.run(
        ["gh", "api", f"repos/{repository}/actions/artifacts/{artifact['id']}/zip"],
        check=True, capture_output=True, timeout=30,
    ).stdout
    if len(raw) > 131072 or "sha256:" + hashlib.sha256(raw).hexdigest() != artifact["digest"]:
        raise ValueError("publication receipt bytes changed")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if (len(entries) != 1 or entries[0].filename != "image.json"
                or not 0 < entries[0].file_size <= 65536
                or (entries[0].external_attr >> 16) & 0o170000 == 0o120000):
            raise ValueError("publication receipt has unexpected files")
        return json.loads(archive.read(entries[0]))


def require_tested_archive(repository, expected, artifacts, measurement, publication):
    """A durable publication binds an absent archive; conflicting presence never does."""
    record = publication_record(repository, publication)
    producer = record.get("producer_artifact") if isinstance(record, dict) else None
    if not isinstance(producer, dict):
        raise ValueError("publication receipt does not bind the exact tested image")
    kind = KINDS[repository]
    producer_attempt = artifact_attempt(producer.get("name"), f"{kind}-public-image-staging", expected)
    if (not isinstance(record, dict) or record.get("schema") != "public-source-image-v1"
            or record.get("repository") != repository or record.get("source_sha") != expected["head_sha"]
            or record.get("source_branch") != expected["head_branch"]
            or record.get("run_id") != str(expected["id"])
            or type(record.get("run_attempt")) is not int
            or record["run_attempt"] != artifact_attempt(publication["name"], f"{kind}-public-image", expected)
            or type(record.get("producer_run_attempt")) is not int
            or record["producer_run_attempt"] != producer_attempt or producer_attempt is None
            or type(record.get("measurement_run_attempt")) is not int
            or record["measurement_run_attempt"] != artifact_attempt(
                measurement["name"], f"{kind}-public-measurement", expected)
            or set(producer) != {"id", "name", "digest"}
            or type(producer.get("id")) is not int or producer["id"] != expected["image_artifact_id"]
            or not isinstance(producer.get("digest"), str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", producer["digest"])):
        raise ValueError("publication receipt does not bind the exact tested image")
    matches = [item for item in artifacts
               if item.get("id") == producer["id"] or item.get("name") == producer["name"]]
    if matches:
        if (len(matches) != 1 or not available(matches[0], expected)
                or any(matches[0].get(key) != producer[key] for key in producer)):
            raise ValueError("present tested image conflicts with its publication receipt")
        return
    try:
        github.api(repository, f"actions/artifacts/{producer['id']}")
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        error.close()
        return
    raise ValueError("tested image is present outside the exact run artifact inventory")


def deletion_snapshot(executor, repository, expected, artifact, proofs):
    """Read independent mutable guards concurrently, inspecting every result before deletion."""
    futures = [executor.submit(completed_consumers, repository, expected)]
    futures.extend(executor.submit(github.api, repository, f"actions/artifacts/{item['id']}")
                   for item in (artifact, *proofs))
    wait(futures)
    values, failures = [], []
    for index, future in enumerate(futures):
        error = future.exception()
        if error is None:
            values.append(future.result())
        else:
            if index == 1 and isinstance(error, urllib.error.HTTPError) and error.code == 404:
                error.close()
                values.append(None)  # This exact allowlisted ID was observed in the complete run inventory.
            else:
                values.append(None)
                failures.append(error)
    if failures:
        for error in failures:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
        raise failures[0]
    return values


def completed_upload(repository, expected, jobs, artifacts, job_name, step_name, prefix):
    """Find the exact completed upload, retaining original carried-attempt evidence."""
    kind = KINDS[repository]
    producers = [job for job in jobs if job["name"] == job_name]
    if (len(producers) != 1 or producers[0].get("status") != "completed"
            or producers[0].get("conclusion") != "success"):
        raise ValueError("completed cleanup requires its exact successful artifact producer")
    producer = producers[0]
    steps = [step for step in producer.get("steps", []) if step.get("name") == step_name]
    if not steps or (len(steps) == 1 and steps[0].get("status") in {"queued", "in_progress"}
                     and steps[0].get("conclusion") is None and steps[0].get("completed_at") is None):
        raise InventoryPending("successful producer's upload step is not yet visible as completed")
    if (len(steps) != 1 or steps[0].get("status") != "completed"
            or steps[0].get("conclusion") != "success"):
        raise ValueError("completed cleanup requires its exact successful artifact upload")
    # Carried jobs can be relabeled with a newer attempt while retaining the original upload window.
    matches = [item for item in artifacts
               if 0 < (artifact_attempt(item.get("name"), f"{kind}-public-{prefix}", expected) or 0)
               <= producer["run_attempt"]
               and timestamp(steps[0]["started_at"]) <= timestamp(item["created_at"])
               <= timestamp(steps[0]["completed_at"])]
    limit = (128 if kind == "healthcare" else 64) * 1024 * 1024 if prefix == "measurement" else 131072
    if prefix == "image-staging":
        limit = None
    if (len(matches) != 1 or type(matches[0].get("size_in_bytes")) is not int
            or matches[0]["size_in_bytes"] <= 0
            or limit is not None and matches[0]["size_in_bytes"] > limit
            or not current_evidence(matches[0], expected)
            or not isinstance(matches[0].get("digest"), str)
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", matches[0]["digest"])
            or matches[0]["digest"] == "sha256:" + "0" * 64):
        raise ValueError("completed cleanup requires its exact successful artifact upload")
    attempt = artifact_attempt(matches[0]["name"], f"{kind}-public-{prefix}", expected)
    if attempt != producer["run_attempt"]:
        originals = [job for job in attempt_jobs(repository, expected, attempt) if job["name"] == job_name]
        uploads = [step for job in originals for step in job.get("steps", []) if step.get("name") == step_name]
        fields = ("name", "status", "conclusion", "started_at", "completed_at")
        if (len(originals) != 1 or originals[0].get("status") != "completed"
                or originals[0].get("conclusion") != "success" or len(uploads) != 1
                or any(uploads[0].get(field) != steps[0].get(field) for field in fields)):
            raise ValueError("carried artifact upload differs from its original successful execution")
    return matches[0]


def completed_artifact_ids(repository, expected, artifacts):
    """Recover exact successful upload identities, including reused producer attempts."""
    jobs = effective_jobs(repository, expected)
    kind = KINDS[repository]

    measurement = completed_upload(repository, expected, jobs, artifacts,
                                   "Coverage results", "Upload public measurement", "measurement")
    identifiers = {"measurement_artifact_id": measurement["id"]}
    if expected["event"] == "push" and expected["head_branch"] == "dev":
        receipt = completed_upload(repository, expected, jobs, artifacts,
                                   "DEV image publication", "Upload DEV image receipt", "image")
        record = publication_record(repository, receipt)
        producer = record.get("producer_artifact") if isinstance(record, dict) else None
        if (not isinstance(producer, dict) or type(producer.get("id")) is not int or producer["id"] <= 0
                or record.get("measurement_run_attempt") != artifact_attempt(
                    measurement["name"], f"{kind}-public-measurement", expected)):
            raise ValueError("publication receipt differs from the effective measurement producer")
        identifiers.update(image_artifact_id=producer["id"], image_receipt_artifact_id=receipt["id"])
    return identifiers


def cleanup(repository, expected):
    if repository not in KINDS or any(type(expected.get(key)) is not int or expected[key] <= 0
                                    for key in ("id", "run_attempt")):
        raise ValueError("cleanup requires an allowlisted repository and exact run attempt")
    if not github.SHA.fullmatch(expected.get("head_sha", "")) or set(expected["head_sha"]) == {"0"}:
        raise ValueError("cleanup requires an exact source commit")
    run_path = f"actions/runs/{expected['id']}"
    run = github.api(repository, run_path)
    if not current_run(run, expected, repository):
        raise ValueError("retained artifacts: current workflow run or attempt changed")
    expected = {**expected, "workflow_id": run["workflow_id"]}
    consumers = stable_consumers(repository, expected)
    # Complete pagination before deletion can shift numbered pages.
    artifacts = list(github.pages(repository, f"{run_path}/artifacts", "artifacts"))
    if expected.get("completed") is True:
        expected = {**expected, **completed_artifact_ids(repository, expected, artifacts)}
    kind = KINDS[repository]
    finals = [artifact for artifact in artifacts
              if artifact.get("id") == expected.get("measurement_artifact_id")]
    candidates = [artifact for artifact in artifacts
                  if artifact.get("name") in temporary_names(kind, expected) and available(artifact, expected)]
    successful = all(conclusion == "success" for _, name, _, conclusion in consumers if name != CLEANUP_JOB)
    if not successful:
        print("Retained intermediates for a failed-only rerun.")
        return 0
    proofs = []
    if (len(finals) != 1 or sum(item.get("name") == finals[0].get("name") for item in artifacts) != 1
            or artifact_attempt(finals[0].get("name"), f"{kind}-public-measurement", expected) is None
            or not current_evidence(finals[0], expected)):
        raise ValueError("retained intermediates: exact current public measurement is missing or invalid")
    proofs.append(finals[0])
    image_candidates = [item for item in candidates
                        if artifact_attempt(item.get("name"), f"{kind}-public-image-staging", expected)]
    if expected.get("image_artifact_id"):
        if not image_candidates and not (expected["event"] == "push" and expected["head_branch"] == "dev"):
            raise ValueError("retained image archive: exact tested image artifact is missing")
        receipts = [item for item in artifacts
                    if item.get("id") == expected.get("image_receipt_artifact_id")]
        if (len(receipts) != 1
                or artifact_attempt(receipts[0].get("name"), f"{kind}-public-image", expected) is None
                or not current_evidence(receipts[0], expected)):
            raise ValueError("retained image archive: current publication receipt is missing or invalid")
        proofs.append(receipts[0])
        require_tested_archive(repository, expected, artifacts, finals[0], receipts[0])
    if not candidates:
        print("No retained intermediates to remove.")
        return 0
    deleted = 0
    stopped, deletion_lock = Event(), Lock()
    print(f"Validating {len(candidates)} cleanup candidates with two bounded workers.", flush=True)
    futures, primary = [], None
    try:
        with ThreadPoolExecutor(max_workers=4) as executor, ThreadPoolExecutor(max_workers=2) as workers:
            def remove(artifact):
                nonlocal deleted
                if stopped.is_set():
                    return
                try:
                    remove_validated(artifact)
                except BaseException:
                    stopped.set()
                    raise

            def remove_validated(artifact):
                nonlocal deleted
                # Every guard remains fresh for each delete; only independent requests overlap.
                jobs, current, *fresh_proofs = deletion_snapshot(executor, repository, expected, artifact, proofs)
                if jobs != consumers:
                    raise ValueError("retained intermediates: validation job inventory changed")
                if current is not None and (not available(current, expected)
                        or any(current.get(key) != artifact.get(key) for key in ARTIFACT_FIELDS)):
                    raise ValueError("retained intermediates: artifact identity changed")
                for proof, measurement in zip(proofs, fresh_proofs):
                    if not current_evidence(measurement, expected) or any(measurement.get(key) != proof.get(key) for key in ARTIFACT_FIELDS):
                        raise ValueError("retained intermediates: current measurement or publication changed")
                with deletion_lock:
                    if stopped.is_set():
                        return
                    if not current_run(github.api(repository, run_path), expected, repository):
                        raise ValueError(f"stopped after {deleted} deletions: producing run changed")
                    if current is not None and not stopped.is_set():
                        github.api(repository, f"actions/artifacts/{artifact['id']}", "DELETE")
                        deleted += 1
                        print(f"Deleted {deleted} validated intermediates.", flush=True)
                        time.sleep(1)

            try:
                for artifact in candidates:
                    futures.append(workers.submit(remove, artifact))
                for future in futures:
                    if not future.cancelled():
                        future.result()
            except BaseException as error:
                primary = error
                raise
            finally:
                stopped.set()
                for future in futures:
                    try:
                        future.cancel()
                    except BaseException as error:
                        if primary is None:
                            primary = error
    except BaseException as error:
        stopped.set()
        if primary is None:
            primary = error
    finally:
        for future in futures:
            while True:
                try:
                    future.result()
                    break
                except BaseException as error:
                    if primary is None and not future.cancelled():
                        primary = error
                    if future.done():
                        break
    if primary is not None:
        raise primary
    print(f"Deleted {deleted} validated intermediates; preserved final measurement and unknown artifacts.")
    return deleted


def completed_main():
    payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    repository = os.environ["GITHUB_REPOSITORY"]
    if not (repository == "EndurantDevs/healthcare-mrf-api"
            and os.environ["GITHUB_EVENT_NAME"] == "workflow_dispatch"
            and os.environ["GITHUB_JOB"] == COMPLETED_CLEANUP_JOB
            and os.environ["GITHUB_REF"] == "refs/heads/dev"
            and os.environ.get("GITHUB_WORKFLOW_REF") == f"{repository}/{STALE_CLEANUP_WORKFLOW}@refs/heads/dev"
            and payload.get("repository", {}).get("full_name") == repository
            and payload["repository"].get("private") is False):
        raise ValueError("completed cleanup requires its protected public workflow")
    inputs = payload.get("inputs", {})
    if (not isinstance(inputs, dict) or any(not isinstance(inputs.get(key), str)
            or not re.fullmatch(r"[1-9][0-9]*", inputs[key]) for key in ("source_run_id", "source_run_attempt"))):
        raise ValueError("completed cleanup requires an exact source run and attempt")
    for attempt in range(60):
        source = github.api(repository, f"actions/runs/{inputs['source_run_id']}")
        if source.get("id") != int(inputs["source_run_id"]) or source.get("run_attempt") != int(inputs["source_run_attempt"]):
            raise ValueError("retained artifacts: dispatched source run or attempt changed")
        if source.get("status") == "completed":
            break
        if source.get("status") not in {"queued", "in_progress"}:
            raise ValueError("retained artifacts: source run has an unexpected status")
        if attempt == 59:
            raise ValueError("retained artifacts: source CI did not finish within two minutes")
        time.sleep(2)
    if (source.get("conclusion") != "success" or source.get("display_title") != "CI"
            or source.get("head_repository", {}).get("full_name") != repository):
        print("Retained artifacts for unsuccessful, metadata-only or fork CI.")
        return
    if not (source.get("name") == "CI" and source.get("path") == ".github/workflows/ci.yml"
            and source.get("status") == "completed" and source.get("event") in {"push", "pull_request"}
            and all(type(source.get(key)) is int and source[key] > 0
                    for key in ("id", "run_attempt", "workflow_id"))
            and source.get("repository", {}).get("full_name") == repository
            and github.SHA.fullmatch(source.get("head_sha", "")) and set(source["head_sha"]) != {"0"}
            and isinstance(source.get("head_branch"), str) and source["head_branch"]
            and (source["event"] != "push" or source["head_branch"] in {"main", "dev"})):
        raise ValueError("completed source CI identity is invalid")
    cleanup_run = {
        "id": int(os.environ["GITHUB_RUN_ID"]), "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
        "path": STALE_CLEANUP_WORKFLOW, "event": "workflow_dispatch", "head_branch": "dev",
        "head_sha": os.environ["GITHUB_SHA"],
    }
    if (any(cleanup_run[key] <= 0 for key in ("id", "run_attempt"))
            or cleanup_run["id"] == source["id"]
            or not github.SHA.fullmatch(cleanup_run["head_sha"]) or set(cleanup_run["head_sha"]) == {"0"}):
        raise ValueError("completed cleanup execution identity is invalid")
    own = github.api(repository, f"actions/runs/{cleanup_run['id']}")
    cleanup_run["workflow_id"] = own.get("workflow_id")
    if not current_cleanup_run(repository, cleanup_run):
        raise ValueError("completed cleanup workflow identity changed")
    cleanup(repository, {**{key: source[key] for key in (*RUN_FIELDS, "workflow_id")},
                         "completed": True, "cleanup_run": cleanup_run})


def main():
    payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    repository = os.environ["GITHUB_REPOSITORY"]
    event = os.environ["GITHUB_EVENT_NAME"]
    if not (repository in KINDS and event in {"push", "pull_request"}
            and os.environ["GITHUB_JOB"] == "artifact-cleanup"
            and payload.get("repository", {}).get("full_name") == repository
            and payload["repository"].get("private") is False):
        raise ValueError("cleanup requires its own public source CI job and event")
    if event == "pull_request":
        pr = payload["pull_request"]
        if not (type(pr.get("number")) is int and pr["number"] > 0
                and os.environ["GITHUB_REF"] == f"refs/pull/{pr['number']}/merge"
                and pr["base"]["repo"]["full_name"] == repository
                and pr["base"]["ref"] in {"main", "dev"}):
            raise ValueError("cleanup pull request identity differs from its source event")
        if pr["head"]["repo"]["full_name"] != repository:
            print("Retained fork PR artifacts for their one-day expiry; no write token is required.")
            return
        source, branch = pr["head"]["sha"], pr["head"]["ref"]
    else:
        if not (os.environ["GITHUB_REF"] == payload.get("ref")
                and payload["ref"] in {"refs/heads/main", "refs/heads/dev"}
                and os.environ["GITHUB_SHA"] == payload.get("after") and not payload.get("deleted")):
            raise ValueError("cleanup push identity differs from its source event")
        source, branch = payload["after"], payload["ref"].removeprefix("refs/heads/")
    identifiers = {name: os.environ.get(variable, "") for name, variable in (
        ("measurement_artifact_id", "MEASUREMENT_ARTIFACT_ID"),
        ("image_artifact_id", "IMAGE_ARTIFACT_ID"),
        ("image_receipt_artifact_id", "IMAGE_RECEIPT_ARTIFACT_ID"),
    )}
    if not re.fullmatch(r"[1-9][0-9]*", identifiers["measurement_artifact_id"]):
        raise ValueError("cleanup requires the exact current measurement artifact")
    if event == "push" and branch == "dev" and any(
            not re.fullmatch(r"[1-9][0-9]*", identifiers[name])
            for name in ("image_artifact_id", "image_receipt_artifact_id")):
        raise ValueError("DEV cleanup requires exact image and receipt artifacts")
    cleanup(repository, {"id": int(os.environ["GITHUB_RUN_ID"]),
                         "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
                         "event": event, "head_sha": source, "head_branch": branch,
                         "path": ".github/workflows/ci.yml",
                         **{name: int(value) for name, value in identifiers.items() if value}})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stale", action="store_true", help="remove obsolete durable public evidence")
    mode.add_argument("--completed", action="store_true", help="remove intermediates after successful source CI")
    arguments = parser.parse_args()
    if arguments.stale:
        repository = os.environ["GITHUB_REPOSITORY"]
        payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        event = os.environ["GITHUB_EVENT_NAME"]
        if not (repository in KINDS and event in {"schedule", "workflow_dispatch"}
                and os.environ["GITHUB_JOB"] == STALE_CLEANUP_JOB
                and os.environ["GITHUB_REF"] == "refs/heads/main"
                and payload.get("repository", {}).get("full_name") == repository
                and payload["repository"].get("private") is False):
            raise ValueError("stale cleanup requires its protected public workflow")
        stale_cleanup(repository, {"id": int(os.environ["GITHUB_RUN_ID"]),
                                   "run_attempt": int(os.environ["GITHUB_RUN_ATTEMPT"]),
                                   "event": event, "head_sha": os.environ["GITHUB_SHA"],
                                   "head_branch": "main", "path": STALE_CLEANUP_WORKFLOW})
    elif arguments.completed:
        completed_main()
    else:
        main()
