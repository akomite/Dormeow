"""Coordinate an offline, all-database backup of a local Dormeow Compose project."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
FILES = {"postgres.tar.gz", "quote-journal.tar.gz"}
KEEP = 7
IDENTIFIER = re.compile(r"\d{8}T\d{12}Z-[a-f0-9]{8}")
HEAD = re.compile(r"[a-f0-9]{64}\n")
DB_SNAPSHOT = """
before=$(sha256sum /snapshot/global/pg_control)
pg_controldata /snapshot | grep -Eq '^Database cluster state:[[:space:]]+shut down$'
tar -czf - -C /snapshot .
test "$before" = "$(sha256sum /snapshot/global/pg_control)"
pg_controldata /snapshot | grep -Eq '^Database cluster state:[[:space:]]+shut down$'
"""


class BackupError(Exception):
    pass


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def archive_info(path, required, *, exact=False):
    with tarfile.open(path, "r:gz") as archive:
        names = set()
        for member in archive:
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                raise BackupError("Archive contains an unsupported path or file type.")
            if member.isfile():
                if name.as_posix() in names:
                    raise BackupError("Archive contains a duplicate file.")
                names.add(name.as_posix())
        if not required <= names or (exact and required != names):
            raise BackupError("Archive is missing required files or has unexpected journal files.")
        member = archive.extractfile("head") if exact else None
        if member is not None:
            with member:
                head = member.read(66).decode("ascii")
            if not HEAD.fullmatch(head):
                raise BackupError("Invalid journal head.")
            return head.strip()
    return None


def verify(directory):
    raw = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if (
        not isinstance(raw, dict)
        or raw.get("schema") != 1
        or raw.get("id") != directory.name
        or not IDENTIFIER.fullmatch(directory.name)
        or raw.get("databases") != ["dormeow_auth", "dormeow_finance", "dormeow_quotes"]
        or not isinstance(raw.get("files"), dict)
        or set(raw["files"]) != FILES
    ):
        raise BackupError("Invalid or incomplete manifest.")
    for name, expected in raw["files"].items():
        path = directory / name
        if not path.is_file() or path.is_symlink() or digest(path) != expected:
            raise BackupError(f"Checksum mismatch: {name}")
    archive_info(directory / "postgres.tar.gz", {"PG_VERSION", "global/pg_control"})
    head = archive_info(directory / "quote-journal.tar.gz", {"head", "deletions.jsonl"}, exact=True)
    if head != raw.get("deletion_journal_head"):
        raise BackupError("Journal head does not match manifest.")
    return raw


def rotate(root, project):
    good = []
    for directory in sorted(root.iterdir(), reverse=True):
        if (
            not IDENTIFIER.fullmatch(directory.name)
            or not directory.is_dir()
            or directory.is_symlink()
            or directory.resolve().parent != root.resolve()
        ):
            continue
        try:
            if verify(directory).get("compose_project") != project:
                continue
        except (BackupError, EOFError, OSError, ValueError, tarfile.TarError):
            continue
        good.append(directory)
    for expired in good[KEEP:]:
        shutil.rmtree(expired)


def compose(args, *command, output=None):
    operation = command[0]
    command = [
        "docker", "compose", "--env-file", str(args.env_file), "-p", args.project, *command,
    ]
    result = subprocess.run(
        command, cwd=ROOT, stdout=output if output is not None else subprocess.PIPE,
        stderr=subprocess.PIPE, check=False, timeout=600,
    )
    if result.returncode:
        # Keep captured container output private. The operation and exit status suffice here.
        raise BackupError(f"Compose {operation} failed (exit {result.returncode}).")
    return result.stdout.decode().strip() if result.stdout is not None else None


def sync_directory(path):
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def docker(*command):
    result = subprocess.run(["docker", *command], capture_output=True, check=False, timeout=120)
    if result.returncode:
        raise BackupError(f"Docker {command[0]} failed (exit {result.returncode}).")
    return result.stdout.decode().strip()


def capture(args, directory):
    running = set(compose(args, "ps", "--status", "running", "--services").splitlines())
    if not {"backend", "db"} <= running:
        raise BackupError("The source backend and PostgreSQL must be running before backup.")
    image = compose(args, "images", "-q", "backend")
    database = compose(args, "images", "-q", "db")
    backend_id = compose(args, "ps", "-q", "backend")
    database_id = compose(args, "ps", "-q", "db")
    try:
        # Stop ingress, APScheduler and queued work before draining PostgreSQL. SIGTERM
        # starts smart shutdown: new sessions denied, open sessions drained.
        compose(args, "stop", "backend")
        if docker("inspect", "--format", "{{.State.ExitCode}}", backend_id) not in {"0", "143"}:
            raise BackupError("Backend did not stop gracefully.")
        docker("stop", "--signal", "SIGTERM", "--timeout", "90", database_id)
        for name, service, command in (
            ("postgres.tar.gz", "backup-db", [DB_SNAPSHOT]),
            ("quote-journal.tar.gz", "backup-journal", ["--stream"]),
        ):
            with (directory / name).open("xb") as stream:
                compose(args, "run", "--rm", "--no-deps", "-T", service, *command, output=stream)
                stream.flush()
                os.fsync(stream.fileno())
        if "db" in compose(args, "ps", "--status", "running", "--services").splitlines():
            raise BackupError("PostgreSQL was restarted during backup.")
    finally:
        compose(args, "up", "-d", "--no-build", "--no-deps", "--no-recreate", "--wait", "--wait-timeout", "120", "db")
        compose(args, "start", "backend")
    return image, database


def snapshot(args):
    root = args.output.resolve()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt" and root.stat().st_mode & 0o077:
        raise BackupError("Set the backup directory mode to 0700.")
    locks = ROOT / "backups"
    locks.mkdir(mode=0o700, exist_ok=True)
    lock = locks / ("." + args.project + "-backup.lock")
    try:
        lock.mkdir(mode=0o700)
    except FileExistsError:
        raise BackupError("Project backup lock is present.") from None
    try:
        now = datetime.now(UTC)
        bundle = now.strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid4().hex[:8]
        with TemporaryDirectory(prefix=".staging-", dir=root) as temporary:
            staging = Path(temporary) / bundle
            staging.mkdir(mode=0o700)
            backend_image, database_image = capture(args, staging)
            head = archive_info(staging / "quote-journal.tar.gz", {"head", "deletions.jsonl"}, exact=True)
            manifest = {
                "schema": 1,
                "id": bundle,
                "created_at": now.isoformat(),
                "app_version": args.version,
                "compose_project": args.project,
                "backend_image_id": backend_image,
                "postgres_image_id": database_image,
                "postgres_major": 17,
                "databases": ["dormeow_auth", "dormeow_finance", "dormeow_quotes"],
                "deletion_journal_head": head,
                "files": {name: digest(staging / name) for name in sorted(FILES)},
            }
            with (staging / "manifest.json").open("x", encoding="utf-8") as stream:
                json.dump(manifest, stream, indent=2)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            verify(staging)
            sync_directory(staging)
            final = root / bundle
            staging.rename(final)
            sync_directory(root)
        rotate(root, args.project)
        return final
    finally:
        lock.rmdir()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    save = commands.add_parser("snapshot")
    save.add_argument("--project", required=True)
    save.add_argument("--env-file", type=Path, default=ROOT / ".env")
    save.add_argument("--output", type=Path, required=True)
    save.add_argument("--version", required=True)
    check = commands.add_parser("verify")
    check.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.command == "snapshot" and not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", args.project):
        parser.error("Invalid Compose project name.")
    try:
        if args.command == "snapshot":
            args.env_file = args.env_file.resolve()
            print(snapshot(args))
        else:
            print("Verified backup " + verify(args.directory)["id"])
    except (BackupError, EOFError, OSError, ValueError, tarfile.TarError, subprocess.TimeoutExpired) as error:
        parser.exit(1, f"Backup failed: {error}\n")


if __name__ == "__main__":
    main()
