import argparse
import sys
from collections.abc import Sequence
from getpass import GetPassWarning, getpass
from uuid import UUID
from warnings import catch_warnings, simplefilter

from sqlalchemy.exc import SQLAlchemyError

from backend.app.auth.application import AdminService
from backend.app.auth.domain import AuthError
from backend.app.auth.infrastructure import get_auth_service


def read_password(prompt: str) -> str:
    with catch_warnings():
        simplefilter("error", GetPassWarning)
        return getpass(prompt)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dormeow AUTH operator console")
    commands = parser.add_subparsers(dest="command", required=True)

    bootstrap = commands.add_parser(
        "bootstrap-admin", help="Create the first administrator"
    )
    bootstrap.add_argument("login")

    pending = commands.add_parser("list-pending", help="List pending accounts")
    pending.add_argument("--admin", required=True)

    for name in ("approve", "reject", "reset-password"):
        command = commands.add_parser(name)
        command.add_argument("--admin", required=True)
        command.add_argument("user_id", type=UUID)
        if name == "reset-password":
            command.add_argument(
                "--identity-verified", action="store_true", required=True
            )

    args = parser.parse_args(argv)

    try:
        auth = get_auth_service()
        admin = AdminService(auth)
        if args.command == "bootstrap-admin":
            password = read_password("New administrator password: ")
            confirmation = read_password("Confirm password: ")
            admin.bootstrap(args.login, password, confirmation)
            print("Administrator created.")
            return 0

        actor = auth.authenticate(args.admin, read_password("Administrator password: "))
        if args.command == "list-pending":
            for account in admin.list_pending(actor):
                print(f"{account.id}\t{account.login}")
        elif args.command == "reset-password":
            password = read_password("Temporary password: ")
            confirmation = read_password("Confirm temporary password: ")
            admin.reset_password(
                actor,
                args.user_id,
                password,
                confirmation,
                identity_verified=args.identity_verified,
            )
            print("Password reset. All sessions revoked.")
        else:
            admin.moderate(actor, args.user_id, approve=args.command == "approve")
            print(
                "Account approved."
                if args.command == "approve"
                else "Application rejected."
            )
    except AuthError as error:
        print(error.code, file=sys.stderr)
        return 1
    except (EOFError, GetPassWarning, KeyboardInterrupt):
        print(
            "Password entry requires an interactive terminal with hidden input.",
            file=sys.stderr,
        )
        return 1
    except (SQLAlchemyError, KeyError):
        print("AUTH datastore operation failed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
