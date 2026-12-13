"""Export the existing clean journal under the same lock used by QUOTES."""

import sys
import tarfile

from backend.app.quotes.domain import JournalUnavailable
from backend.app.quotes.lifecycle import deletion_journal


def main() -> int:
    if sys.argv[1:] != ["--stream"]:
        print("Run the journal export through the backup coordinator.", file=sys.stderr)
        return 1
    journal = deletion_journal()
    try:
        with journal.locked() as log:
            log.require_clean()
            with tarfile.open(fileobj=sys.stdout.buffer, mode="w|gz") as archive:
                for path in (journal.log_path, journal.head_path):
                    archive.add(path, arcname=path.name, recursive=False)
    except (JournalUnavailable, OSError):
        print("Backup blocked: deletion journal is missing, damaged or pending.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
