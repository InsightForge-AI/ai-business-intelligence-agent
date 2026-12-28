"""Run the app: python -m insightforge [--host HOST] [--port PORT]

Set a new password for someone who forgot theirs: python -m insightforge reset-password EMAIL
"""

import argparse
import os
import secrets

import uvicorn

from .accounts import Accounts
from .config import Settings
from .database import Database


def reset_password(email: str) -> None:
    accounts = Accounts(Database(Settings().data_dir / "insightforge.db"))
    user_id = accounts.find(email)
    if not user_id:
        raise SystemExit(f"No account uses {email}.")
    password = secrets.token_urlsafe(12)
    accounts.set_password(user_id, password)
    print(f"New password for {email}: {password}\nAsk them to change it after signing in.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="insightforge")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("reset-password").add_argument("email")
    args = parser.parse_args()
    if args.command == "reset-password":
        reset_password(args.email)
        return
    uvicorn.run("insightforge.api:create_app", factory=True, host=args.host, port=args.port, server_header=False)


if __name__ == "__main__":
    main()
