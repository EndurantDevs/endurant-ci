#!/usr/bin/env python3
"""Transfer one DEV-tested image through a temporary artifact, without rebuilding."""

from datetime import datetime, timedelta, timezone
import base64
import gzip
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

import artifact_cleanup as artifacts
import source_identity as github

ROOT = Path(__file__).resolve().parents[1]
JOB = "DEV image publication"
IMAGES = {"EndurantDevs/healthcare-mrf-api": "ghcr.io/endurantdevs/healthcare-mrf-api-dev",
          "EndurantDevs/drug-api": "ghcr.io/endurantdevs/drug-api"}
PRODUCERS = {"EndurantDevs/healthcare-mrf-api": "Container build", "EndurantDevs/drug-api": "Tests and build"}
UPLOAD = "Upload tested DEV image"
INTENT_UPLOAD = "Upload DEV image publication intent"
RECEIPT_UPLOAD = "Upload DEV image receipt"
# Nearly 10,000 version IDs need more room than an image receipt.
INTENT_MAX_BYTES = 256 * 1024
DIGEST = re.compile(r"sha256:[0-9a-f]{64}\Z")
SLSA_PREDICATE = "https://slsa.dev/provenance/v0.2"
IDENTITY_FIELDS = ("repository", "source_sha", "base_sha", "source_branch", "pr_number")


def require_labels(configuration, identity):
    labels = configuration.get("config", {}).get("Labels") or {}
    expected = {"org.endurantdevs.public-ci.repository": identity["repository"],
                "org.endurantdevs.public-ci.run": f"{identity['run_id']}-{identity['run_attempt']}"}
    if identity["repository"] == "EndurantDevs/drug-api":
        expected["org.opencontainers.image.revision"] = identity["source_sha"]
    if any(labels.get(key) != value for key, value in expected.items()):
        raise ValueError("tested image labels do not belong to this exact source run and attempt")


def archive_identity(path, identity=None, *, require_provenance=False):
    """Read bounded metadata only; Docker and OCI loaders must select the same untagged image."""
    with tarfile.open(path, "r:gz") as archive:
        members = {}
        for item in archive:
            name = item.name.rstrip("/")
            if (len(members) >= 4096 or name in members or not (item.isfile() or item.isdir())
                    or name != PurePosixPath(name).as_posix() or PurePosixPath(name).is_absolute()
                    or ".." in PurePosixPath(name).parts or "\\" in name):
                raise ValueError("image archive has duplicate, unsafe, or excessive members")
            members[name] = item

        def contents(name):
            item = members.get(name)
            if item is None or not item.isfile() or not 0 < item.size <= 65536:
                raise ValueError("image archive metadata is missing, indirect, or oversized")
            return archive.extractfile(item).read()

        manifest = json.loads(contents("manifest.json"))
        if (not isinstance(manifest, list) or len(manifest) != 1 or manifest[0].get("RepoTags") not in (None, [])
                or not set(manifest[0]) <= {"Config", "RepoTags", "Layers", "LayerSources", "Parent"}):
            raise ValueError("image archive must contain exactly one untagged Docker image")
        config = contents(manifest[0]["Config"])
        configuration = json.loads(config)
        config_digest = "sha256:" + hashlib.sha256(config).hexdigest()
        if configuration.get("os") != "linux" or configuration.get("architecture") != "amd64":
            raise ValueError("image archive must contain the native linux/amd64 configuration")
        if identity is not None:
            require_labels(configuration, identity)
        layers = manifest[0].get("Layers")
        if (not isinstance(layers, list) or any(name not in members or not members[name].isfile() for name in layers)
                or len(layers) != len(configuration["rootfs"]["diff_ids"])):
            raise ValueError("image archive layer inventory differs from its configuration")
        identifiers = {config_digest}
        has_provenance = False
        if "index.json" in members or "oci-layout" in members:
            if json.loads(contents("oci-layout")) != {"imageLayoutVersion": "1.0.0"}:
                raise ValueError("unsupported image archive OCI layout")
            index = json.loads(contents("index.json"))
            roots = index.get("manifests", [])
            if len(roots) != 1 or not set(index) <= {"schemaVersion", "mediaType", "manifests", "annotations"}:
                raise ValueError("image archive must contain one OCI root")

            def descriptor(item):
                annotations = item.get("annotations", {})
                digest = item.get("digest", "")
                if (not set(item) <= {"mediaType", "digest", "size", "annotations", "platform", "artifactType", "urls", "data"}
                        or not DIGEST.fullmatch(digest) or any(name in annotations for name in
                        ("io.containerd.image.name", "org.opencontainers.image.ref.name"))):
                    raise ValueError("image archive OCI descriptor can introduce another tag")
                raw = contents("blobs/sha256/" + digest[7:])
                if "sha256:" + hashlib.sha256(raw).hexdigest() != digest or item.get("size") != len(raw):
                    raise ValueError("image archive OCI descriptor bytes changed")
                value = json.loads(raw)
                if not set(value) <= {"schemaVersion", "mediaType", "manifests", "config", "layers", "annotations", "artifactType", "subject"}:
                    raise ValueError("unsupported OCI manifest fields")
                return value

            root = descriptor(roots[0])
            identifiers.add(roots[0]["digest"])
            if "manifests" in root:
                native = [item for item in root["manifests"] if item.get("platform") == {"os": "linux", "architecture": "amd64"}]
                if len(native) != 1:
                    raise ValueError("image archive OCI index must select one native image")
                for item in root["manifests"]:
                    if item == native[0]:
                        continue
                    if (item.get("platform") != {"os": "unknown", "architecture": "unknown"}
                            or item.get("annotations", {}).get("vnd.docker.reference.type") != "attestation-manifest"
                            or item["annotations"].get("vnd.docker.reference.digest") != native[0]["digest"]):
                        raise ValueError("image archive contains another OCI runtime image")
                    attestation = descriptor(item)
                    layers = attestation.get("layers", [])
                    artifact_type = attestation.get("artifactType")
                    subject = attestation.get("subject")
                    if (artifact_type not in (None, "application/vnd.docker.attestation.manifest.v1+json")
                            or (subject is not None and (not isinstance(subject, dict)
                                                        or subject.get("digest") != native[0]["digest"]))
                            or len(layers) != 1
                            or layers[0].get("mediaType") != "application/vnd.in-toto+json"
                            or layers[0].get("annotations", {}).get("in-toto.io/predicate-type")
                            != SLSA_PREDICATE):
                        raise ValueError("image archive attestation is not native SLSA provenance")
                    layer = members.get("blobs/sha256/" + layers[0].get("digest", "")[7:])
                    if (not DIGEST.fullmatch(layers[0].get("digest", "")) or layer is None or not layer.isfile()
                            or layer.size != layers[0].get("size") or not 0 < layer.size <= 8 * 1024 * 1024
                            or "sha256:" + hashlib.file_digest(archive.extractfile(layer), "sha256").hexdigest()
                            != layers[0]["digest"]):
                        raise ValueError("image archive SLSA provenance bytes changed")
                    try:
                        statement = json.load(archive.extractfile(layer))
                    except (json.JSONDecodeError, UnicodeDecodeError) as error:
                        raise ValueError("image archive SLSA provenance statement is invalid") from error
                    subjects = statement.get("subject", []) if isinstance(statement, dict) else []
                    if (not isinstance(statement, dict) or statement.get("_type") not in
                            ("https://in-toto.io/Statement/v0.1", "https://in-toto.io/Statement/v1")
                            or statement.get("predicateType") != SLSA_PREDICATE or len(subjects) != 1
                            or not isinstance(subjects[0], dict)
                            or subjects[0].get("digest") != {"sha256": native[0]["digest"][7:]}):
                        raise ValueError("image archive SLSA provenance statement is not bound to the native image")
                    has_provenance = True
                root = descriptor(native[0])
            if (root.get("config", {}).get("digest") != config_digest
                    or contents("blobs/sha256/" + config_digest[7:]) != config):
                raise ValueError("Docker and OCI archive configurations differ")
        if require_provenance and not has_provenance:
            raise ValueError("image archive must preserve native SLSA provenance")
        return config_digest, identifiers


def command(*arguments, **kwargs):
    return subprocess.run(arguments, check=True, stdout=subprocess.PIPE, **kwargs).stdout


def file_digest(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def read_json(path, *, max_bytes=65536):
    with path.open("rb") as handle:
        content = handle.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise ValueError("image identity exceeds the bounded metadata limit")
    return json.loads(content)


def image_identity(image):
    values = json.loads(command("docker", "image", "inspect", image))
    if (len(values) != 1 or not DIGEST.fullmatch(values[0].get("Id", ""))
            or values[0].get("Os") != "linux" or values[0].get("Architecture") != "amd64"):
        raise ValueError("the tested image must have one exact native linux/amd64 configuration")
    return values[0]


def configure_containerd_store():
    if (os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or sys.platform != "linux"):
        raise ValueError("attested image transport requires a fresh GitHub-hosted Linux runner")
    expected = ["driver-type", "io.containerd.snapshotter.v1"]
    if expected in json.loads(command("docker", "info", "--format", "{{json .DriverStatus}}")):
        return
    daemon = Path("/etc/docker/daemon.json")
    if daemon.is_symlink():
        raise ValueError("Docker daemon configuration cannot be a symlink")
    configuration = json.loads(command("sudo", "cat", str(daemon))) if daemon.exists() else {}
    if not isinstance(configuration, dict) or not isinstance(configuration.get("features", {}), dict):
        raise ValueError("Docker daemon configuration is malformed")
    configuration.setdefault("features", {})["containerd-snapshotter"] = True
    with tempfile.NamedTemporaryFile("w", dir=os.environ["RUNNER_TEMP"], delete=False) as output:
        json.dump(configuration, output, sort_keys=True)
        candidate = Path(output.name)
    try:
        command("sudo", "dockerd", "--validate", "--config-file", str(candidate))
        command("sudo", "install", "-o", "root", "-g", "root", "-m", "0644", str(candidate), str(daemon))
        command("sudo", "systemctl", "restart", "docker")
    finally:
        candidate.unlink()
    if expected not in json.loads(command("docker", "info", "--format", "{{json .DriverStatus}}")):
        raise ValueError("Docker did not activate the containerd image store")


def queued_transfer_job(repository, run, *, producer):
    if producer:
        key, step = ({"EndurantDevs/healthcare-mrf-api": ("container-package", "Run complete validation stage"),
                      "EndurantDevs/drug-api": ("validate", "Run complete public source validation")}[repository])
        name, steps = PRODUCERS[repository], {step}
    else:
        key, name = "dev-image-publication", JOB
        steps = {"Authenticate DEV image input", "Stage DEV image publication intent",
                 "Publish validated DEV image", "Reconcile DEV image publication"}
    runner = os.environ.get("RUNNER_NAME", "")
    if os.environ.get("GITHUB_JOB") != key or not runner.strip():
        raise ValueError("queued image transfer requires its exact job and runner")
    jobs = artifacts.effective_jobs(repository, run)
    own = [job for job in jobs if job["name"] == name]
    if len(own) != 1:
        raise ValueError("queued image transfer requires one exact own job")
    expected = {"id": own[0]["id"], "name": name, "run_id": run["id"],
                "run_attempt": run["run_attempt"], "head_sha": run["head_sha"],
                "head_branch": run["head_branch"]}
    for attempt in range(10):
        if attempt:
            current = github.api(repository, f"actions/runs/{run['id']}")
            if (any(type(current.get(field)) is not int for field in ("id", "run_attempt", "workflow_id"))
                    or any(current.get(field) != run.get(field) for field in
                           ("id", "run_attempt", "workflow_id", "event", "head_sha", "head_branch", "path"))
                    or any(current.get(field, {}).get("full_name") != run[field]["full_name"]
                           for field in ("repository", "head_repository"))
                    or current.get("status") not in {"queued", "in_progress"}
                    or current.get("conclusion") is not None):
                raise ValueError("queued image transfer run or attempt changed during readback")
        job = github.api(repository, f"actions/jobs/{expected['id']}")
        active = [step for step in job.get("steps", []) if step.get("status") == "in_progress"]
        queued = job.get("status") == "queued" and not active
        if (any(type(job.get(field)) is not int for field in ("id", "run_id", "run_attempt"))
                or any(job.get(field) != value for field, value in expected.items())
                or job.get("runner_name") not in (runner, None, "")
                or (not queued and job.get("status") != "in_progress") or job.get("conclusion") is not None
                or job.get("completed_at") is not None):
            raise ValueError("queued image transfer requires its exact still-active job")
        if any(step.get("name") not in steps or step.get("conclusion") is not None for step in active):
            raise ValueError("queued image transfer requires its trusted active step")
        if job.get("runner_name") == runner and job.get("started_at") and len(active) == 1:
            return job
        if attempt < 9:
            time.sleep(2)
    raise ValueError("queued image transfer active-step readback did not settle")


def context(*, producer=False):
    repository = os.environ["GITHUB_REPOSITORY"]
    revision = os.environ["CI_REVISION"]
    if (repository not in IMAGES or not github.SHA.fullmatch(revision) or set(revision) == {"0"}
            or command("git", "-C", str(ROOT), "rev-parse", "HEAD").decode().strip() != revision):
        raise ValueError("image transfer requires its exact trusted public CI checkout")
    event = os.environ["GITHUB_EVENT_NAME"]
    payload = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
    identity = github.resolve_identity(repository, event, payload, os.environ["GITHUB_SHA"], os.environ["GITHUB_REF"])
    identifiers = [os.environ["GITHUB_RUN_ID"], os.environ["GITHUB_RUN_ATTEMPT"]]
    if any(not re.fullmatch(r"[1-9][0-9]*", value) for value in identifiers):
        raise ValueError("image transfer requires one exact run and attempt")
    identity = {key: identity[key] for key in IDENTITY_FIELDS}
    identity.update(run_id=identifiers[0], run_attempt=int(identifiers[1]), ci_revision=revision)
    expected = {"id": int(identifiers[0]), "run_attempt": int(identifiers[1]), "event": event,
                "head_sha": identity["source_sha"], "head_branch": identity["source_branch"],
                "path": ".github/workflows/ci.yml"}
    head_repository = repository
    if event == "pull_request":
        expected["head_branch"] = payload["pull_request"]["head"]["ref"]
        head_repository = payload["pull_request"]["head"]["repo"]["full_name"]
    run = github.api(repository, f"actions/runs/{identifiers[0]}")
    if not (run.get("status") in {"in_progress", "queued"} and run.get("conclusion") is None
            and type(run.get("workflow_id")) is int and run["workflow_id"] > 0
            and run.get("repository", {}).get("full_name") == repository
            and run.get("head_repository", {}).get("full_name") == head_repository
            and all(run.get(key) == value for key, value in expected.items())):
        raise ValueError("image transfer run, source, or attempt changed")
    if run["status"] == "queued":
        # A later matrix wave can queue the aggregate while this exact job is running.
        queued_transfer_job(repository, run, producer=producer)
    return identity, run


def staging_name(identity):
    return f"{artifacts.KINDS[identity['repository']]}-public-image-staging-{identity['run_id']}-{identity['run_attempt']}"


def producer_identity(expected):
    return {**expected["identity"], "run_attempt": expected["producer_run_attempt"]}


def export_image(image):
    if not DIGEST.fullmatch(image):
        raise ValueError("export requires the immutable image ID captured before testing")
    source = Path(os.environ["SOURCE_ROOT"])
    reviewed = github.reviewed_source(os.environ)
    if reviewed is None:
        identity, run = context(producer=True)
        if run["event"] != "push" or identity["source_branch"] != "dev":
            raise ValueError("image export is restricted to DEV pushes")
        schema = "public-source-image-staging-v1"
        workflow_blob_field = "caller_workflow_blob_sha"
    else:
        revision = os.environ["CI_REVISION"]
        if (not github.exact_sha(revision)
                or command("git", "-C", str(ROOT), "rev-parse", "HEAD").decode().strip() != revision):
            raise ValueError("reviewed export requires its exact trusted public CI checkout")
        github.verify_reviewed_checkout(source, reviewed)
        producer = github.reviewed_producer(os.environ)
        identity = {key: reviewed[key] for key in IDENTITY_FIELDS}
        identity.update(source_tree=reviewed["source_tree"], producer=producer, ci_revision=revision,
                        run_id=producer["run_id"], run_attempt=producer["run_attempt"])
        schema = "reviewed-source-image-staging-v1"
        workflow_blob_field = "source_workflow_blob_sha"
    if command("git", "-C", str(source), "rev-parse", "HEAD").decode().strip() != identity["source_sha"]:
        raise ValueError("tested image source checkout changed")
    caller = command("git", "-C", str(source), "rev-parse", "HEAD:.github/workflows/ci.yml").decode().strip()
    if not github.SHA.fullmatch(caller):
        raise ValueError("image export requires the exact source workflow blob")
    inspected = image_identity(image)
    if inspected["Id"] != image:
        raise ValueError("the tested immutable image identity changed")
    require_labels({"config": inspected["Config"]}, identity)
    destination = Path(os.environ["RUNNER_TEMP"]) / staging_name(identity)
    destination.mkdir(mode=0o700)  # Fresh per-job path; never reuse an earlier export.
    archive = destination / "image.tar.gz"
    with archive.open("xb") as output, gzip.GzipFile(
        fileobj=output, mode="wb", compresslevel=1, mtime=0
    ) as compressed:
        with subprocess.Popen(["docker", "image", "save", image], stdout=subprocess.PIPE) as save:
            shutil.copyfileobj(save.stdout, compressed)
            if save.wait() != 0:
                raise ValueError("tested image export failed")
    config_digest, identifiers = archive_identity(archive, identity, require_provenance=True)
    if image not in identifiers:
        raise ValueError("exported archive differs from the tested immutable image")
    record = {"schema": schema, **identity,
              workflow_blob_field: caller, "image_id": image,
              "platform": "linux/amd64", "config_digest": config_digest, "archive_sha256": file_digest(archive)}
    (destination / "producer.json").write_text(json.dumps(record, sort_keys=True) + "\n")


def snapshot(item):
    return {key: item.get(key) for key in artifacts.ARTIFACT_FIELDS}


def require_dev_ancestor(repository, source):
    commit = github.api(repository, "commits/dev")
    head = commit.get("sha") if isinstance(commit, dict) else None
    if not isinstance(head, str) or not github.SHA.fullmatch(head) or set(head) == {"0"}:
        raise ValueError("DEV head identity is missing or invalid")
    if head == source:
        return
    comparison = github.api(repository, f"compare/{source}...{head}?per_page=1")
    if not (isinstance(comparison, dict) and comparison.get("status") == "ahead"
            and all(type(comparison.get(key)) is int for key in ("ahead_by", "behind_by", "total_commits"))
            and comparison["ahead_by"] > 0 and comparison["behind_by"] == 0
            and comparison["total_commits"] == comparison["ahead_by"]
            and all(isinstance(comparison.get(key), dict) and comparison[key].get("sha") == source
                    for key in ("base_commit", "merge_base_commit"))):
        raise ValueError("image source is not a verified DEV ancestor")


def image_inputs(identity, run, jobs):
    """Authenticate the exact tested archive and measurement producer outputs."""
    repository = identity["repository"]
    items = list(github.pages(repository, f"actions/runs/{run['id']}/artifacts", "artifacts"))
    identifiers = (os.environ.get("IMAGE_ARTIFACT_ID", ""), os.environ.get("MEASUREMENT_ARTIFACT_ID", ""))
    if any(not re.fullmatch(r"[1-9][0-9]*", value) for value in identifiers):
        raise ValueError("publication requires exact image and measurement artifact outputs")
    candidates = [item for item in items if item.get("id") == int(identifiers[0])]
    finals = [item for item in items if item.get("id") == int(identifiers[1])]
    kind = artifacts.KINDS[repository]
    image = artifacts.completed_upload(repository, run, jobs, items, PRODUCERS[repository], UPLOAD, "image-staging")
    if len(candidates) != 1 or candidates[0] != image:
        raise ValueError("publication requires the exact current successful image upload")
    producer_attempt = (artifacts.artifact_attempt(candidates[0].get("name"), f"{kind}-public-image-staging", run)
                        if len(candidates) == 1 else None)
    measurement = artifacts.completed_upload(repository, run, jobs, items,
                                            "Coverage results", "Upload public measurement", "measurement")
    if len(finals) != 1 or finals[0] != measurement:
        raise ValueError("publication requires the exact current successful measurement upload")
    measurement_attempt = artifacts.artifact_attempt(measurement["name"], f"{kind}-public-measurement", run)
    producer_jobs = (jobs if producer_attempt == run["run_attempt"]
                     else artifacts.attempt_jobs(repository, run, producer_attempt))
    producer = [job for job in producer_jobs if job["name"] == PRODUCERS[repository]
                and job.get("run_attempt") == producer_attempt]
    if (len(producer) != 1 or producer[0].get("status") != "completed"
            or producer[0].get("conclusion") != "success"):
        raise ValueError("the exact image producer attempt is missing")
    uploads = [step for step in producer[0].get("steps", []) if step.get("name") == UPLOAD]
    if len(uploads) != 1 or uploads[0].get("status") != "completed" or uploads[0].get("conclusion") != "success":
        raise ValueError("the exact image producer upload must succeed")
    if (len(candidates) != 1 or not artifacts.available(candidates[0], run)
            or not DIGEST.fullmatch(candidates[0].get("digest", "")) or candidates[0].get("size_in_bytes", 0) <= 0
            or not (artifacts.timestamp(uploads[0]["started_at"]) <= artifacts.timestamp(candidates[0]["created_at"])
                    <= artifacts.timestamp(uploads[0]["completed_at"]))
            or measurement_attempt is None or not artifacts.current_evidence(finals[0], run)):
        raise ValueError("publication requires its exact completed artifact and current measurement")
    return {"artifact": snapshot(candidates[0]), "measurement": snapshot(finals[0]),
            "producer_run_attempt": producer_attempt, "measurement_run_attempt": measurement_attempt,
            "producer_job_id": producer[0]["id"]}


def _read_publisher_state(read, *args):
    for delay in (2, 5, 10, 20, 30):
        try:
            return read(*args)
        except (github.JobInventoryPending, artifacts.InventoryPending):
            time.sleep(delay)
    return read(*args)


def _publisher_job(repository, run, jobs):
    own = [job for job in jobs if job.get("name") == JOB]
    if len(own) != 1:
        raise ValueError("publication requires a unique active trusted job")
    job = own[0]
    if run.get("status") == "queued" or (job.get("status") == "queued" and job.get("conclusion") is None):
        fresh = queued_transfer_job(repository, run, producer=False)
        if fresh["id"] != job["id"]:
            raise ValueError("publication job changed during readback")
        job = fresh
    if job.get("status") != "in_progress" or job.get("conclusion") is not None:
        raise ValueError("publication requires a unique active trusted job")
    return job


def admit():
    return _read_publisher_state(_admit)


def _admit():
    if os.environ["GITHUB_JOB"] != "dev-image-publication":
        raise ValueError("publication requires its own trusted job")
    identity, run = context()
    repository = identity["repository"]
    jobs = artifacts.effective_jobs(repository, run)
    publisher = _publisher_job(repository, run, jobs)
    if publisher.get("run_attempt") != run["run_attempt"]:
        raise ValueError("publication job identity differs from its consumer attempt")
    if run["event"] != "push" or identity["source_branch"] != "dev":
        return None  # Authenticated PR/main no-op, including fork PRs; no Docker or registry access.
    require_dev_ancestor(repository, identity["source_sha"])
    for job in jobs:
        if job["name"] == JOB:
            continue
        if job["name"] == artifacts.CLEANUP_JOB and job.get("status") == "queued" and job.get("conclusion") is None:
            continue
        if job.get("status") != "completed" or job.get("conclusion") != "success":
            raise ValueError("all image consumers must pass before publication")
    inputs = image_inputs(identity, run, jobs)
    caller = github.api(repository, f"contents/.github/workflows/ci.yml?ref={identity['source_sha']}").get("sha", "")
    if not github.SHA.fullmatch(caller):
        raise ValueError("publication caller workflow identity is missing")
    identity = {**identity, "caller_workflow_blob_sha": caller}
    tag = f"dev-main-{identity['source_sha'][:8]}-{artifacts.timestamp(publisher['started_at']).astimezone(timezone.utc):%Y%m%d%H%M%S}"
    return {"identity": identity, **inputs, "image": f"{IMAGES[repository]}:{tag}",
            "workflow_id": run["workflow_id"], "publisher_job_id": publisher["id"]}


def registry_config(image, digest, environment):
    raw = command("docker", "buildx", "imagetools", "inspect", f"{image}@{digest}", "--raw", env=environment)
    if "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("published registry manifest bytes do not match their digest")
    manifest = json.loads(raw)
    if "manifests" in manifest:
        matches = [item for item in manifest["manifests"] if item.get("platform") == {"os": "linux", "architecture": "amd64"}]
        if len(matches) != 1 or not DIGEST.fullmatch(matches[0].get("digest", "")):
            raise ValueError("published registry index has no unique native image")
        raw = command("docker", "buildx", "imagetools", "inspect", f"{image}@{matches[0]['digest']}", "--raw", env=environment)
        if "sha256:" + hashlib.sha256(raw).hexdigest() != matches[0]["digest"]:
            raise ValueError("published native manifest digest changed")
        manifest = json.loads(raw)
    return manifest["config"]["digest"]


def image_present(image):
    if DIGEST.fullmatch(image):
        return image.encode() in command("docker", "image", "ls", "--all", "--quiet", "--no-trunc").splitlines()
    return bool(command("docker", "image", "ls", "--quiet", image).strip())


def remove_image(image):
    if image_present(image):
        command("docker", "image", "rm", image)
    if image_present(image):
        raise ValueError("unable to verify exact publication image cleanup")


class NoRegistryRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, *args, **kwargs):
        return None  # Expose redirects; never forward registry or GitHub credentials.


def registry_read(image, reference, *, blob=False):
    reviewed_tag = image == IMAGES[github.HEALTHCARE] and re.fullmatch(
        r"reviewed-[0-9a-f]{8}-[1-9][0-9]{0,18}-[1-9][0-9]{0,8}", reference,
    )
    if image not in IMAGES.values() or not (DIGEST.fullmatch(reference)
            or not blob and (re.fullmatch(r"dev-main-[0-9a-f]{8}-[0-9]{14}", reference) or reviewed_tag)):
        raise ValueError("registry read is outside the fixed DEV image scope")
    scope = image.removeprefix("ghcr.io/")
    opener = urllib.request.build_opener(NoRegistryRedirect)
    credential = base64.b64encode(f"{os.environ['GITHUB_ACTOR']}:{os.environ['GH_TOKEN']}".encode()).decode()
    query = urllib.parse.urlencode({"service": "ghcr.io", "scope": f"repository:{scope}:pull"})
    request = urllib.request.Request("https://ghcr.io/token?" + query, headers={"Authorization": "Basic " + credential})
    with opener.open(request, timeout=30) as response:
        body = response.read(65537)
        if response.status != 200 or len(body) > 65536:
            raise ValueError("registry read authority is missing or oversized")
        token = json.loads(body).get("token", "")
    if not isinstance(token, str) or not token or any(c.isspace() for c in token):
        raise ValueError("registry read token is missing or malformed")
    request = urllib.request.Request(f"https://ghcr.io/v2/{scope}/{'blobs' if blob else 'manifests'}/{reference}", headers={
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, "
                  "application/vnd.docker.distribution.manifest.list.v2+json, application/vnd.docker.distribution.manifest.v2+json"})
    try:
        with opener.open(request, timeout=30) as response:
            body = response.read(65537)
            if response.status != 200 or len(body) > 65536:
                raise ValueError("registry metadata response is missing or oversized")
            return body
    except urllib.error.HTTPError as error:
        with error:
            body = error.read(65537)
        if blob and error.code in (302, 307):
            location = error.headers.get("Location", "")
            parsed = urllib.parse.urlsplit(location)
            if (len(location) > 8192 or parsed.scheme != "https" or parsed.hostname != "pkg-containers.githubusercontent.com"
                    or parsed.username or parsed.password or parsed.port not in (None, 443)):
                raise ValueError("registry configuration redirect is outside its fixed blob host") from None
            # Signed blob transport needs no registry credential. A second redirect fails closed.
            with opener.open(urllib.request.Request(location), timeout=30) as response:
                body = response.read(65537)
                if response.status != 200 or len(body) > 65536:
                    raise ValueError("registry configuration is missing or oversized")
                return body
        if (error.code != 404 or len(body) > 65536
                or blob or DIGEST.fullmatch(reference)
                or [item.get("code") for item in json.loads(body).get("errors", [])] != ["MANIFEST_UNKNOWN"]):
            raise ValueError("registry tag absence could not be authenticated") from None
        return None


def require_absent_registry_tag(target):
    image, tag = target.rsplit(":", 1)
    if registry_read(image, tag) is not None:
        raise ValueError("publication cannot overwrite an existing registry tag")


def package_api(image, suffix="", method="GET"):
    if (image not in IMAGES.values() or method not in {"GET", "DELETE"}
            or not re.fullmatch(r"(?:/versions(?:/[1-9][0-9]*|\?per_page=100&page=[1-9][0-9]*)?)?", suffix)
            or method == "DELETE" and not re.fullmatch(r"/versions/[1-9][0-9]*", suffix)):
        raise ValueError("package request is outside the fixed DEV image scope")
    name = image.rsplit("/", 1)[1]
    request = urllib.request.Request(f"https://api.github.com/orgs/EndurantDevs/packages/container/{name}{suffix}",
        method=method, headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}",
        "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
    with urllib.request.build_opener(NoRegistryRedirect).open(request, timeout=30) as response:
        if method == "DELETE":
            if response.status != 204:
                raise ValueError("exact package version deletion did not return 204")
            return None
        body = response.read(16 * 1024 * 1024 + 1)
        if response.status != 200 or len(body) > 16 * 1024 * 1024:
            raise ValueError("package response is missing or oversized")
        return json.loads(body)


def package_versions(image):
    versions = []
    for page in range(1, 101):
        batch = package_api(image, f"/versions?per_page=100&page={page}")
        if not isinstance(batch, list) or len(batch) > 100:
            raise ValueError("package version inventory is malformed")
        versions.extend(batch)
        if len(batch) < 100:
            ids = [item.get("id") for item in versions]
            if any(type(value) is not int or value <= 0 for value in ids) or len(set(ids)) != len(ids):
                raise ValueError("package version inventory is ambiguous")
            return versions
    raise ValueError("package version inventory exceeds complete pagination")


def package_id(image):
    value = package_api(image)
    if (type(value.get("id")) is not int or value["id"] <= 0 or value.get("package_type") != "container"
            or value.get("name") != image.rsplit("/", 1)[1]):
        raise ValueError("package identity changed")
    return value["id"]


def active_publisher(expected):
    """Same-job authority survives source advancement and earlier step failures."""
    return _read_publisher_state(_active_publisher, expected)


def _active_publisher(expected):
    identity, run = context()
    if (os.environ["GITHUB_JOB"] != "dev-image-publication" or run["event"] != "push"
            or identity["source_branch"] != "dev" or expected["workflow_id"] != run["workflow_id"]
            or any(expected["identity"].get(key) != value for key, value in identity.items())):
        raise ValueError("publication no longer belongs to this active DEV run")
    repository = identity["repository"]
    publisher = _publisher_job(repository, run, artifacts.effective_jobs(repository, run))
    if publisher["id"] != expected["publisher_job_id"]:
        raise ValueError("cleanup requires its exact unique still-active publisher job")
    tag = f"dev-main-{identity['source_sha'][:8]}-{artifacts.timestamp(publisher['started_at']).astimezone(timezone.utc):%Y%m%d%H%M%S}"
    if expected["image"] != f"{IMAGES[repository]}:{tag}":
        raise ValueError("publication target does not belong to its exact publisher")
    return run, publisher


def proof_name(identity, intent=False, *, recovery=False, reviewed=False):
    prefix = "reviewed-" if reviewed else "recovery-" if recovery else ""
    return f"{artifacts.KINDS[identity['repository']]}-public-image-{prefix}{'intent-' if intent else ''}{identity['run_id']}-{identity['run_attempt']}"


class UploadPending(ValueError):
    """A completed upload has not reached the job and artifact readback APIs."""


def uploaded_payload(expected, run, job, *, intent=False):
    """Wait for the exact run, job, step and artifact views to converge."""
    repository = expected["identity"]["repository"]
    pointer = os.environ.get("IMAGE_INTENT_ARTIFACT_ID" if intent else "IMAGE_RECEIPT_ARTIFACT_ID")
    if pointer and not re.fullmatch(r"[1-9][0-9]{0,19}", pointer):
        raise ValueError("invalid publication upload artifact ID")
    observed = {"id": int(pointer)} if pointer else {}
    upload_step(job, intent, observed)
    deadline = time.monotonic() + 180
    delay = 2
    while True:
        fresh = github.api(repository, f"actions/jobs/{job['id']}")
        if (any(type(fresh.get(key)) is not int for key in ("id", "run_id", "run_attempt"))
                or fresh.get("id") != job["id"] or fresh.get("run_id") != run["id"]
                or fresh.get("run_attempt") != run["run_attempt"] or fresh.get("head_sha") != run["head_sha"]
                or fresh.get("conclusion") is not None or fresh.get("completed_at") is not None
                or fresh.get("status") not in {"queued", "in_progress"}):
            raise ValueError("publication upload requires its exact still-active publisher job")
        try:
            if fresh["status"] == "queued":
                if (any(step.get("status") == "in_progress" for step in fresh.get("steps", []))
                        or any(job.get(key) and fresh.get(key) not in (None, "", job[key])
                               for key in ("name", "head_branch", "runner_name", "started_at"))):
                    raise ValueError("queued readback conflicts with the exact still-active publisher job")
                upload_step(fresh, intent, observed)
                raise UploadPending("publication job has not reached in-progress status")
            return upload_snapshot(expected, run, fresh, intent=intent, observed=observed, has_pointer=bool(pointer))
        except UploadPending:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise
            time.sleep(min(delay, remaining))
            delay = min(15, delay * 2)


def observe_upload(observed, field, value):
    if value is not None and observed.setdefault(field, value) != value:
        raise ValueError(f"publication upload changed its {field}")


def upload_step(job, intent, observed):
    steps = [step for step in job.get("steps", []) if step.get("name") == (INTENT_UPLOAD if intent else RECEIPT_UPLOAD)]
    if len(steps) > 1:
        raise ValueError("current publication upload is ambiguous")
    step = steps[0] if steps else {}
    observe_upload(observed, "step number", step.get("number"))
    if step.get("status") == "completed":
        observe_upload(observed, "step conclusion", step.get("conclusion"))
        for field in ("started_at", "completed_at"):
            observe_upload(observed, field, step.get(field))
    return step


def observe_artifact(observed, item, name, run, max_bytes):
    """Remember immutable fields as the list and exact-ID records become visible."""
    identifier, size, digest = (item.get(key) for key in ("id", "size_in_bytes", "digest"))
    if (item.get("name") not in (None, name) or (item.get("expired") is not None and item["expired"] is not False)
            or (identifier is not None and (type(identifier) is not int or identifier <= 0))
            or (size is not None and (type(size) is not int or not 0 <= size <= 2 * max_bytes))
            or (digest not in (None, "") and (not isinstance(digest, str) or not DIGEST.fullmatch(digest)))):
        raise ValueError("invalid publication artifact metadata")
    producer = item.get("workflow_run") or {}
    if (producer.get("id") not in (None, run["id"]) or producer.get("head_sha") not in (None, run["head_sha"])):
        raise ValueError("publication artifact belongs to another run")
    if item.get("expires_at") and artifacts.timestamp(item["expires_at"]) <= datetime.now(timezone.utc):
        raise ValueError("publication artifact expired")
    for field in ("id", "size_in_bytes", "digest", "created_at"):
        if item.get(field):
            observe_upload(observed, field, item[field])


def upload_snapshot(expected, run, job, *, intent, observed, has_pointer):
    """Authenticate the immutable uploaded ZIP and its single bounded JSON payload."""
    identity = expected.get("publisher", expected["identity"])
    repository = identity["repository"]
    max_bytes = INTENT_MAX_BYTES if intent else 65536
    name = proof_name(identity, intent, recovery="publisher" in expected, reviewed="reviewed_approval" in expected)
    listing = f"actions/runs/{run['id']}/artifacts?name={urllib.parse.quote(name, safe='')}"
    items = [item for item in github.pages(repository, listing, "artifacts") if item.get("name") == name]
    step = upload_step(job, intent, observed)
    if len(items) > 1:
        raise ValueError("current publication upload is ambiguous")
    listed = items[0] if items else {}
    observe_artifact(observed, listed, name, run, max_bytes)
    if step.get("status") == "completed":
        conclusion = step.get("conclusion")
        # A failed upload cannot satisfy the consumer, even if its backend kept a file.
        if not intent and not has_pointer and conclusion in {"failure", "cancelled"}:
            return None
        if not intent and conclusion == "skipped" and not items and "id" not in observed:
            return None
        if conclusion not in (None, "success"):
            raise ValueError("current publication upload did not succeed")
    if "id" not in observed:
        raise UploadPending("publication artifact ID is not yet visible")
    try:
        detail = github.api(repository, f"actions/artifacts/{observed['id']}")
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        error.close()
        raise UploadPending("publication artifact detail is not yet visible") from error
    observe_artifact(observed, detail, name, run, max_bytes)
    if any(listed.get(key) and detail.get(key) and listed[key] != detail[key] for key in ("updated_at", "expires_at")):
        raise ValueError("durable publication artifact identity changed")
    if not listed.get("id"):
        raise UploadPending("publication artifact is not yet identified in its exact run listing")
    if (not all(detail.get(key) for key in ("name", "digest", "size_in_bytes", "created_at", "expires_at"))
            or not artifacts.current_evidence(detail, run)):
        raise UploadPending("publication artifact detail is incomplete")
    if (step.get("status") != "completed" or step.get("conclusion") != "success"
            or not step.get("started_at") or not step.get("completed_at")):
        raise UploadPending("publication upload step is missing or incomplete")
    if not (artifacts.timestamp(step["started_at"]) <= artifacts.timestamp(detail["created_at"])
            <= artifacts.timestamp(step["completed_at"])):
        raise ValueError("artifact creation is outside its completed upload step")
    return download_artifact_payload(repository, detail, "intent.json" if intent else "image.json", max_bytes)


def artifact_payload(repository, item, filename, max_bytes):
    """Read one digest-bound inert JSON artifact without source execution."""
    if snapshot(github.api(repository, f"actions/artifacts/{item['id']}")) != snapshot(item):
        raise ValueError("durable publication artifact identity changed")
    return download_artifact_payload(repository, item, filename, max_bytes)


def download_artifact_payload(repository, item, filename, max_bytes):
    raw = command("gh", "api", f"repos/{repository}/actions/artifacts/{item['id']}/zip")
    if len(raw) > 2 * max_bytes or "sha256:" + hashlib.sha256(raw).hexdigest() != item["digest"]:
        raise ValueError("durable publication artifact bytes changed")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if (len(entries) != 1 or entries[0].filename != filename
                or not 0 < entries[0].file_size <= max_bytes or (entries[0].external_attr >> 16) & 0o170000 == 0o120000):
            raise ValueError("durable publication artifact has unexpected files")
        return json.loads(archive.read(entries[0]))


def transfer_record(expected, directory, *, schema="public-source-image-staging-v1"):
    if set(path.name for path in directory.iterdir()) != {"producer.json", "image.tar.gz"} or any(
            not path.is_file() or path.is_symlink() for path in directory.iterdir()):
        raise ValueError("unexpected files in the image transfer artifact")
    record = read_json(directory / "producer.json")
    if "prior_producer" in expected and expected["prior_producer"] != record:
        raise ValueError("retained image differs from its original publication intent")
    metadata = {"schema": schema, **producer_identity(expected), "platform": "linux/amd64"}
    if (set(record) != set(metadata) | {"image_id", "config_digest", "archive_sha256"}
            or any(record.get(key) != value for key, value in metadata.items())
            or not DIGEST.fullmatch(record.get("config_digest", ""))
            or not re.fullmatch(r"[0-9a-f]{64}", record.get("archive_sha256", ""))
            or file_digest(directory / "image.tar.gz") != record["archive_sha256"]):
        raise ValueError("image archive is not bound to this exact source and producer")
    config_digest, identifiers = archive_identity(
        directory / "image.tar.gz", producer_identity(expected), require_provenance=True)
    if record["config_digest"] != config_digest or record["image_id"] not in identifiers:
        raise ValueError("archive configuration differs from the tested immutable image")
    return record, identifiers


class PublicationAuthority:
    """Keep source admission separate from the shared image transfer operations."""

    def admit(self):
        return admit()

    def active_publisher(self, expected):
        return active_publisher(expected)

    def publication_receipt(self, expected, record, digest):
        return publication_receipt(expected, record, digest)

    def transfer_record(self, expected, directory):
        return transfer_record(expected, directory)


def stage(expected, directory, *, authority=None):
    authority = authority or PublicationAuthority()
    if authority.admit() != expected:
        raise ValueError("publication authority changed before durable intent")
    record, _ = authority.transfer_record(expected, directory)
    created = datetime.now(timezone.utc)
    image = IMAGES[expected["identity"]["repository"]]
    identifier = package_id(image)
    versions = package_versions(image)
    require_absent_registry_tag(expected["image"])
    intent = {"schema": "public-source-image-intent-v1", "publication": expected, "producer": record,
              "package_id": identifier, "prior_version_ids": sorted(item["id"] for item in versions),
              "created_at": created.isoformat(), "expires_at": (created + timedelta(minutes=30)).isoformat()}
    content = json.dumps(intent, sort_keys=True, separators=(",", ":")) + "\n"
    if len(content.encode()) > INTENT_MAX_BYTES:
        raise ValueError("complete publication intent exceeds its metadata bound")
    destination = Path(os.environ["RUNNER_TEMP"]) / "public-image-intent"
    destination.mkdir(mode=0o700)
    (destination / "intent.json").write_text(content)


def authenticated_intent(expected, *, authority=None):
    authority = authority or PublicationAuthority()
    path = Path(os.environ["RUNNER_TEMP"]) / "public-image-intent/intent.json"
    if path.is_symlink() or not path.is_file():
        raise ValueError("publication requires its fresh local intent")
    intent = read_json(path, max_bytes=INTENT_MAX_BYTES)
    run, job = authority.active_publisher(expected)
    now = datetime.now(timezone.utc)
    if (intent.get("schema") != "public-source-image-intent-v1" or intent.get("publication") != expected
            or not (artifacts.timestamp(job["started_at"]) <= artifacts.timestamp(intent["created_at"]) <= now
                    < artifacts.timestamp(intent["expires_at"]) <= artifacts.timestamp(intent["created_at"]) + timedelta(minutes=30))
            or type(intent.get("package_id")) is not int or intent["package_id"] <= 0
            or not isinstance(intent.get("prior_version_ids"), list)
            or any(type(value) is not int or value <= 0 for value in intent["prior_version_ids"])
            or sorted(set(intent["prior_version_ids"])) != intent["prior_version_ids"]
            or uploaded_payload(expected, run, job, intent=True) != intent
            or datetime.now(timezone.utc) >= artifacts.timestamp(intent["expires_at"])):
        raise ValueError("publication intent is not its exact authenticated durable record")
    return intent, run, job


def publication_receipt(expected, record, digest):
    if not DIGEST.fullmatch(digest):
        raise ValueError("publication receipt requires an exact manifest digest")
    return {"schema": "public-source-image-v1", **expected["identity"],
            "producer_run_attempt": expected["producer_run_attempt"],
            "measurement_run_attempt": expected["measurement_run_attempt"],
            "producer_artifact": {key: expected["artifact"][key] for key in ("id", "name", "digest")},
            "archive_sha256": record["archive_sha256"], "platform": "linux/amd64",
            "config_digest": record["config_digest"], "image": expected["image"], "manifest_digest": digest}


def publish(expected, directory, *, authority=None):
    authority = authority or PublicationAuthority()
    if authority.admit() != expected:
        raise ValueError("publication authority changed after download authorization")
    record, identifiers = authority.transfer_record(expected, directory)
    intent, _, _ = authenticated_intent(expected, authority=authority)
    if intent["producer"] != record:
        raise ValueError("tested image differs from its durable pre-push intent")
    configure_containerd_store()
    repository = expected["identity"]["repository"]
    target = expected["image"]
    for name in (*sorted(identifiers), target):
        if image_present(name):
            raise ValueError("publication cannot replace a pre-existing local image")
    loaded = tagged = False
    try:
        loaded = True
        output = command("docker", "image", "load", "--quiet", "--input", str(directory / "image.tar.gz"))
        restored = re.findall(rb"^Loaded image ID: (sha256:[0-9a-f]{64})$", output, re.MULTILINE)
        if (len(restored) != 1 or restored[0].decode() not in identifiers
                or output.strip() != b"Loaded image ID: " + restored[0]):
            raise ValueError("Docker did not restore the single validated image")
        image = restored[0].decode()
        if image_identity(image)["Id"] != image:
            raise ValueError("loaded immutable image identity changed")
        tagged = True
        command("docker", "image", "tag", image, target)
        if authority.admit() != expected:
            raise ValueError("publication authority changed before registry push")
        if authenticated_intent(expected, authority=authority)[0] != intent:
            raise ValueError("durable intent changed before registry push")
        with tempfile.TemporaryDirectory(prefix="public-image-auth-", dir=os.environ["RUNNER_TEMP"]) as authentication:
            environment = {**os.environ, "DOCKER_CONFIG": authentication}
            command("docker", "login", "ghcr.io", "--username", os.environ["GITHUB_ACTOR"], "--password-stdin",
                    input=os.environ["GH_TOKEN"].encode(), env=environment)
            require_absent_registry_tag(target)
            if authority.admit() != expected:
                raise ValueError("publication authority changed after upload readback")
            command("docker", "image", "push", target, env=environment)
            digest = command("docker", "buildx", "imagetools", "inspect", target,
                             "--format", '{{printf "%s" .Manifest.Digest}}', env=environment).decode().strip()
            if digest != record["image_id"]:
                raise ValueError("published registry graph differs from the tested image")
            # The exact root retains the native manifest and its SLSA child; config binds runtime bytes.
            if registry_config(IMAGES[repository], digest, environment) != record["config_digest"]:
                raise ValueError("published registry image differs from the tested configuration")
        if authority.admit() != expected:
            raise ValueError("publication authority changed before its receipt")
        result = authority.publication_receipt(expected, record, digest)
    finally:
        failure = None
        for name, owned in [(target, tagged), *((identifier, loaded) for identifier in sorted(identifiers))]:
            if owned:
                try:
                    remove_image(name)
                except (ValueError, subprocess.CalledProcessError) as error:
                    failure = error
        if failure:
            raise ValueError("unable to verify exact publication image cleanup") from failure
    destination = Path(os.environ["RUNNER_TEMP"]) / "public-image-receipt"
    destination.mkdir(mode=0o700)
    (destination / "image.json").write_text(json.dumps(result, sort_keys=True) + "\n")


def registry_publication(intent):
    """Resolve only the owned native/attestation graph and its exact raw configuration."""
    expected = intent["publication"]
    image, tag = expected["image"].rsplit(":", 1)
    raw = registry_read(image, tag)
    if raw is None:
        return None
    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    if "reviewed_approval" in expected and digest != intent["producer"]["image_id"]:
        raise ValueError("reviewed publication registry digest differs from its tested image")
    graph = [digest]
    manifest = json.loads(raw)
    if "manifests" in manifest:
        children = manifest["manifests"]
        native = [item for item in children if item.get("platform") == {"os": "linux", "architecture": "amd64"}]
        if len(native) != 1 or not 1 <= len(children) <= 32:
            raise ValueError("retained publication: index has no unique native runtime image")
        for child in children:
            child_digest = child.get("digest", "")
            if not DIGEST.fullmatch(child_digest) or child_digest in graph:
                raise ValueError("retained publication: index graph has ambiguous manifest identities")
            if child != native[0] and (child.get("platform") != {"os": "unknown", "architecture": "unknown"}
                    or child.get("annotations", {}).get("vnd.docker.reference.type") != "attestation-manifest"
                    or child["annotations"].get("vnd.docker.reference.digest") != native[0]["digest"]):
                raise ValueError("retained publication: attestation does not belong to the owned native image")
            raw = registry_read(image, child_digest)
            if "sha256:" + hashlib.sha256(raw).hexdigest() != child_digest or child.get("size") != len(raw):
                raise ValueError("registry child manifest bytes changed")
            value = json.loads(raw)
            if "manifests" in value or not DIGEST.fullmatch(value.get("config", {}).get("digest", "")):
                raise ValueError("retained publication: nested or malformed child manifest")
            graph.append(child_digest)
            if child == native[0]:
                manifest = value
    config = intent["producer"]["config_digest"]
    if manifest.get("config", {}).get("digest") != config or not DIGEST.fullmatch(config):
        raise ValueError("registry manifest differs from the tested image configuration")
    raw = registry_read(image, config, blob=True)
    if "sha256:" + hashlib.sha256(raw).hexdigest() != config:
        raise ValueError("registry raw configuration bytes changed")
    configuration = json.loads(raw)
    if configuration.get("os") != "linux" or configuration.get("architecture") != "amd64":
        raise ValueError("registry configuration has another runtime platform")
    require_labels(configuration, producer_identity(expected))
    return graph


def reconcile(expected, *, authority=None):
    authority = authority or PublicationAuthority()
    intent, run, job = authenticated_intent(expected, authority=authority)
    # A successful receipt or uncertain upload prevents deletion. Terminal failed
    # uploads cannot satisfy the private consumer's success-bound receipt contract.
    receipt = uploaded_payload(expected, run, job)
    if receipt is not None:
        if receipt != authority.publication_receipt(expected, intent["producer"], receipt.get("manifest_digest", "")):
            raise ValueError("retained publication: uploaded receipt identity is ambiguous")
        print("Preserved publication with its durable receipt.")
        return False
    image, tag = expected["image"].rsplit(":", 1)
    if package_id(image) != intent["package_id"]:
        raise ValueError("retained publication: package identity changed")
    graph = registry_publication(intent)
    if graph is None:
        # An interrupted index push can commit children before its final tagged root.
        new = [item for item in package_versions(image) if item["id"] not in intent["prior_version_ids"]]
        if new:
            print("Unresolved publication versions: " + json.dumps(
                [{"id": item["id"], "digest": item.get("name")} for item in new], sort_keys=True))
            raise ValueError("retained publication: tag is absent but new package versions require ownership review")
        print("Authenticated registry tag is absent and no new package versions remain.")
        return False
    versions = [item for item in package_versions(image) if item.get("name") in graph
                or tag in item.get("metadata", {}).get("container", {}).get("tags", [])]
    if len(versions) != len(graph) or {item.get("name") for item in versions} != set(graph):
        raise ValueError("retained publication: registry graph and package versions are ambiguous")
    versions = sorted(versions, key=lambda item: graph.index(item["name"]))
    for index, version in enumerate(versions):
        if (version["id"] in intent["prior_version_ids"]
                or version.get("metadata", {}).get("container", {}).get("tags") != ([tag] if index == 0 else [])
                or not (artifacts.timestamp(intent["created_at"]) <= artifacts.timestamp(version["created_at"])
                        <= artifacts.timestamp(version["updated_at"]) <= datetime.now(timezone.utc))):
            raise ValueError("retained publication: graph version is existing, shared, or outside this publication")
    def require_exclusive_graph(remaining):
        current = [item for item in package_versions(image) if item["id"] not in intent["prior_version_ids"]]
        if {item["id"] for item in current} != {item["id"] for item in remaining}:
            # Untagged children can be shared by another newly published index.
            print("Unresolved publication versions: " + json.dumps(
                [{"id": item["id"], "digest": item.get("name")} for item in current], sort_keys=True))
            raise ValueError("retained publication: versions outside the owned graph may share its children")

    # Validate the whole graph before deleting anything. Its run labels prevent ordinary
    # cross-attempt digest reuse; no existing or tagged child version can be removed.
    require_exclusive_graph(versions)
    current_intent, run, job = authenticated_intent(expected, authority=authority)
    if (current_intent != intent or uploaded_payload(expected, run, job) is not None
            or package_id(image) != intent["package_id"]
            or any(package_api(image, f"/versions/{item['id']}") != item for item in versions)
            or registry_publication(intent) != graph):
        raise ValueError("retained publication: final receipt, version, or ownership changed")
    # Keep the complete bounded plan in the run log, including if cancellation interrupts
    # cleanup after the root is gone. No generic registry scan or subsequent retry runs here.
    print("Exact unreceipted publication cleanup graph: " + json.dumps(
        [{"id": item["id"], "digest": item["name"]} for item in versions], sort_keys=True))
    for index, version in enumerate(versions):
        endpoint = f"/versions/{version['id']}"
        if index:
            require_exclusive_graph(versions[index:])
            current_intent, run, job = authenticated_intent(expected, authority=authority)
            if (current_intent != intent or uploaded_payload(expected, run, job) is not None
                    or package_id(image) != intent["package_id"] or package_api(image, endpoint) != version):
                raise ValueError("remaining publication graph retained: ownership changed after root cleanup")
            require_absent_registry_tag(expected["image"])
        try:
            package_api(image, endpoint, "DELETE")  # One attempt per exact version, even on uncertainty.
        except (urllib.error.URLError, TimeoutError, ValueError) as error:
            if isinstance(error, urllib.error.HTTPError):
                error.close()
        try:
            package_api(image, endpoint)
        except urllib.error.HTTPError as error:
            code = error.code
            error.close()
            if code == 404 and package_id(image) == intent["package_id"]:
                print(f"Deleted and verified absent exact unreceipted publication version {version['id']}.")
                continue
            raise ValueError("exact publication version deletion could not be verified") from None
        raise ValueError("exact publication version remains; deletion is not retried")
    return True


def main():
    mode = sys.argv[1]
    path = Path(os.environ["RUNNER_TEMP"]) / "public-image-publication.json"
    if mode == "export":
        export_image(sys.argv[2])
    elif mode == "prepare-engine":
        configure_containerd_store()
    elif mode == "prepare":
        expected = admit()
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as output:
            output.write(f"publish={'true' if expected else 'false'}\n")
            if expected:
                output.write(f"artifact_id={expected['artifact']['id']}\n")
        if expected:
            path.write_text(json.dumps(expected, sort_keys=True) + "\n")
        else:
            print("Authenticated source CI event does not publish a DEV image.")
    elif mode == "publish":
        publish(read_json(path), Path(os.environ["RUNNER_TEMP"]) / "public-image-download")
    elif mode == "stage":
        stage(read_json(path), Path(os.environ["RUNNER_TEMP"]) / "public-image-download")
    elif mode == "reconcile":
        if not (Path(os.environ["RUNNER_TEMP"]) / "public-image-intent/intent.json").exists():
            print("No staged publication intent; no registry push was authorized.")
            return
        try:
            reconcile(read_json(path))
        except ValueError as error:
            raise ValueError(f"Publication retained or cleanup unresolved: {error}") from None
        except (KeyError, TypeError, OSError, subprocess.CalledProcessError, zipfile.BadZipFile):
            raise ValueError("Publication retained or cleanup unresolved: exact same-job ownership could not be verified.") from None
    else:
        raise ValueError("expected export, prepare, stage, publish, or reconcile")


if __name__ == "__main__":
    main()
