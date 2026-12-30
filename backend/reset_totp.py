"""Local recovery: `python -m backend.reset_totp <username>` removes that user's two-factor sign-in and ends their sessions.
Run it inside the container (reads ELESTASH_DATA_DIR); possession of the server is the proof of identity."""
import sys

from .config import Settings
from .db import Repo


def main(argv=None, settings: Settings | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m backend.reset_totp <username>", file=sys.stderr)
        return 2
    cfg = settings or Settings()
    if not cfg.db_path.exists():
        print(f"no database at {cfg.db_path}", file=sys.stderr)
        return 1
    repo = Repo(cfg.db_path)
    try:
        u = repo.get_user_by_name(args[0].strip())
        if not u:
            print(f"no such user: {args[0]}", file=sys.stderr)
            return 1
        repo.totp_reset(u["id"], end_sessions=True)
    finally:
        repo.close()
    print(f"Two-factor sign-in reset for {u['username']}; their sessions were ended.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
