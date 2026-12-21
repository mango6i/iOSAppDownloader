"""Prepare ipatool 2.8.2 with a reproducible app-private Apple-root fix."""
import argparse
import hashlib
import io
import os
from contextlib import contextmanager
from pathlib import Path
import tarfile
import tempfile

VERSION = "2.8.2"
URL = f"https://github.com/majd/ipatool/releases/download/v{VERSION}/ipatool-{VERSION}-windows-amd64.tar.gz"
ARCHIVE_SHA256 = "20f7fdcb7a819ebfc16ce316ed5a92173a1da37dbaf6db561dadad1aa37b4db7"
EXE_SHA256 = "48c9a86900d3b2d98960e588b65c4d2d7d4766a32964b6315ed91daf70d7e554"
UPSTREAM_EXE_SHA256 = "d7c10a96197ab18bcf3ccbdebfa7621899a076d9de7aaab7a627ef4575ff639c"
MEMBER = f"bin/ipatool-{VERSION}-windows-amd64.exe"


def unpack_verified(data):
    if hashlib.sha256(data).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("Official engine archive checksum mismatch")
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        member = archive.getmember(MEMBER)
        if not member.isfile() or member.size > 64 * 1024 * 1024:
            raise ValueError("Unexpected engine archive entry")
        with archive.extractfile(member) as source:
            binary = source.read()
    if hashlib.sha256(binary).hexdigest() != UPSTREAM_EXE_SHA256:
        raise ValueError("Official engine executable checksum mismatch")
    return binary


@contextmanager
def build_workspace():
    # Go's module cache contains deep fixture paths. Use normal paths for Go
    # but keep the extended Windows path for Python's recursive cleanup.
    root = os.path.abspath(tempfile.gettempdir())
    native = root
    if os.name == "nt":
        slash = chr(92)
        prefix = slash * 2 + "?" + slash
        if not root.startswith(prefix):
            native = (prefix + "UNC" + slash + root[2:]) if root.startswith(slash * 2) else prefix + root
    with tempfile.TemporaryDirectory(prefix="ipa-b-", dir=native) as directory:
        yield Path(root) / Path(directory).name


def prepare(root, archive_path=None, go=None):
    target = Path(root) / "ipatool" / "majd" / "ipatool.exe"
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == EXE_SHA256:
        return target
    from build_engine import build
    with build_workspace() as workspace:
        built = build(root, workspace, source_archive=archive_path, go=go)
        binary = built.read_bytes()
    actual_digest = hashlib.sha256(binary).hexdigest()
    if actual_digest != EXE_SHA256:
        raise ValueError("Compatible engine executable checksum mismatch: expected "
                         + EXE_SHA256 + ", got " + actual_digest)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as temporary:
        temporary.write(binary)
        staged = Path(temporary.name)
    try:
        staged.replace(target)
    finally:
        staged.unlink(missing_ok=True)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, help="Use the pinned upstream source archive")
    parser.add_argument("--go", type=Path, help="Use an existing Go 1.27.4 executable (build-time only)")
    arguments = parser.parse_args()
    print(prepare(Path(__file__).resolve().parent, arguments.archive, arguments.go))
