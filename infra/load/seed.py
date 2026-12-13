"""Run inside a fresh synthetic stack. Credentials are supplied on stdin."""

import contextlib
import io
import json
import sys
from unittest.mock import patch

from backend.app.auth import cli
from backend.app.auth.infrastructure import get_auth_service


def main():
    operator, secret, people = json.load(sys.stdin)
    auth = get_auth_service()
    with contextlib.redirect_stdout(io.StringIO()):
        with patch.object(cli, "read_password", side_effect=[secret, secret]):
            if cli.main(["bootstrap-admin", operator]):
                raise RuntimeError("A fresh synthetic project is required")
        for username, password in people:
            account = auth.register(username, password, password)
            if account.status != "PENDING":
                raise RuntimeError("Unexpected registration status")
            with patch.object(cli, "read_password", return_value=secret):
                if cli.main(["approve", "--admin", operator, str(account.id)]):
                    raise RuntimeError("Approval failed")
    print(len(people))


if __name__ == "__main__":
    main()
