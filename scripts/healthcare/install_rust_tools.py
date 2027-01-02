#!/usr/bin/env python3
"""Install checksum-pinned upstream tools on the public Linux x86_64 runner."""

import hashlib
import io
import platform
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

TOOLS = (
    (
        "https://github.com/taiki-e/cargo-llvm-cov/releases/download/v0.9.4/"
        "cargo-llvm-cov-x86_64-unknown-linux-gnu.tar.gz",
        "d01fe75620737e7319bedcee93cd3a44d312ed0c0702cff6d4ea3e1a1f98b482",
        "cargo-llvm-cov",
    ),
    (
        "https://github.com/rustsec/rustsec/releases/download/cargo-audit/v0.23.0/"
        "cargo-audit-x86_64-unknown-linux-gnu-v0.23.0.tgz",
        "b77993532b253fcbf550996d7716465ec3d734d4e74e7f87bfb65a19add0fb59",
        "cargo-audit-x86_64-unknown-linux-gnu-v0.23.0/cargo-audit",
    ),
)


def install_archive(data, checksum, member_name, destination):
    if hashlib.sha256(data).hexdigest() != checksum:
        raise ValueError("Rust tool archive checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        member = archive.getmember(member_name)
        if not member.isfile():
            raise ValueError("Rust tool archive member must be a regular file")
        # Copy only the reviewed member; archive paths and links are never extracted.
        binary = destination / Path(member_name).name
        with binary.open("xb") as output:
            output.write(archive.extractfile(member).read())
        binary.chmod(0o755)


def _download_archive(url):
    with TemporaryDirectory(prefix="rust-tool-download-") as directory:
        archive = Path(directory) / "archive.tar.gz"
        subprocess.run(
            ["curl", "--disable", "--fail", "--location", "--proto-redir", "=https",
             "--retry", "2", "--retry-delay", "1", "--retry-max-time", "60",
             "--connect-timeout", "10", "--max-time", "30", "--output", str(archive), url],
            check=True, timeout=95,
        )
        return archive.read_bytes()


def main(destination):
    if (platform.system(), platform.machine()) != ("Linux", "x86_64"):
        raise ValueError("Rust validation tools require native Linux x86_64")
    destination.mkdir(parents=True, exist_ok=True)
    for url, checksum, member in TOOLS:
        install_archive(_download_archive(url), checksum, member, destination)
        print(f"Installed {Path(member).name} from verified archive sha256:{checksum}")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
