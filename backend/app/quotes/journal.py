import json
import os
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO
from uuid import UUID, uuid4

from backend.app.quotes.domain import JournalUnavailable

EMPTY_HEAD = "0" * 64


def sync_directory(directory: Path) -> None:
    if os.name != "nt":
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def lock_file(stream: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
    else:
        import fcntl

        fcntl.flock(stream.fileno(), fcntl.LOCK_EX)


class Journal:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.log_path = directory / "deletions.jsonl"
        self.head_path = directory / "head"

    def initialize(self) -> None:
        try:
            if self.head_path.exists():
                raise FileExistsError
            with self.log_path.open("xb") as stream:
                if os.name != "nt":
                    os.fchmod(stream.fileno(), 0o600)
                os.fsync(stream.fileno())
            self._write_head(EMPTY_HEAD)
        except OSError:
            raise JournalUnavailable from None

    def _write_head(self, head: str) -> None:
        with NamedTemporaryFile(dir=self.directory, delete=False) as temporary:
            name = temporary.name
            try:
                temporary.write((head + "\n").encode("ascii"))
                temporary.flush()
                os.fsync(temporary.fileno())
                temporary.close()
                os.replace(name, self.head_path)
                sync_directory(self.directory)
            finally:
                Path(name).unlink(missing_ok=True)

    @contextmanager
    def locked(self) -> Iterator["JournalLog"]:
        try:
            flags = (
                os.O_RDWR
                | os.O_APPEND
                | getattr(os, "O_NOFOLLOW", 0)
                | getattr(os, "O_BINARY", 0)
            )
            with os.fdopen(os.open(self.log_path, flags), "a+b") as stream:
                lock_file(stream)
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise JournalUnavailable
                yield JournalLog(self, stream)
        except OSError:
            raise JournalUnavailable from None


class JournalLog:
    def __init__(self, journal: Journal, stream: BinaryIO) -> None:
        self.journal = journal
        self.stream = stream
        self.head = EMPTY_HEAD
        self.pending: dict[UUID, UUID] = {}
        self.seen: set[UUID] = set()
        self.deleted: set[UUID] = set()
        stream.seek(0)
        try:
            for line in stream:
                if not line.endswith(b"\n") or len(line) > 1024:
                    raise ValueError
                record = json.loads(line)
                if set(record) != {"phase", "quote_id", "event_id", "at", "previous"}:
                    raise ValueError
                timestamp = datetime.fromisoformat(record["at"])
                if timestamp.utcoffset() is None or record["previous"] != self.head:
                    raise ValueError
                self._apply(
                    record["phase"], UUID(record["event_id"]), UUID(record["quote_id"])
                )
                self.head = sha256(line).hexdigest()
            if (
                journal.head_path.is_symlink()
                or journal.head_path.read_bytes() != (self.head + "\n").encode()
            ):
                raise ValueError
        except (OSError, ValueError, TypeError, AttributeError, KeyError):
            raise JournalUnavailable from None

    def _apply(self, phase: str, event_id: UUID, quote_id: UUID) -> None:
        if (
            phase == "INTENT"
            and event_id not in self.seen
            and quote_id not in self.deleted
        ):
            self.seen.add(event_id)
            self.pending[event_id] = quote_id
        elif (
            phase in {"ABORTED", "COMMITTED"} and self.pending.get(event_id) == quote_id
        ):
            del self.pending[event_id]
            if phase == "COMMITTED":
                self.deleted.add(quote_id)
        else:
            raise ValueError

    def require_clean(self) -> None:
        if self.pending:
            raise JournalUnavailable

    def begin(self, quote_id: UUID) -> UUID:
        event_id = uuid4()
        self.append("INTENT", event_id, quote_id)
        return event_id

    def append(self, phase: str, event_id: UUID, quote_id: UUID) -> None:
        line = (
            json.dumps(
                {
                    "phase": phase,
                    "quote_id": str(quote_id),
                    "event_id": str(event_id),
                    "at": datetime.now(UTC).isoformat(),
                    "previous": self.head,
                },
                separators=(",", ":"),
            )
            + "\n"
        ).encode()
        try:
            self._check_file()
            self._apply(phase, event_id, quote_id)
            self.stream.write(line)
            self.stream.flush()
            os.fsync(self.stream.fileno())
            head = sha256(line).hexdigest()
            self.journal._write_head(head)
            self._check_file()
            self.head = head
        except (OSError, ValueError):
            raise JournalUnavailable from None

    def _check_file(self) -> None:
        if not os.path.samestat(
            os.fstat(self.stream.fileno()),
            self.journal.log_path.stat(follow_symlinks=False),
        ):
            raise JournalUnavailable
