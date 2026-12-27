"""Run python -m breezex.renew to validate and save a fresh login token."""
import getpass
import sys
import warnings

from . import BreezeX, BreezeXError, config


def main():
    try:
        key, secret, _ = config.read_file()
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            token = getpass.getpass("New Breeze login token (hidden): ").strip()
        client = BreezeX(auto_refresh=False, api_key=key, api_secret=secret, session_token=token)
        client._probe()
        config.save(client._session.values)
    except BreezeXError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, EOFError, getpass.GetPassWarning, KeyboardInterrupt):
        print("Renewal failed. Check terminal and file access.", file=sys.stderr)
        return 1
    print("Session verified and saved. Recreate file-based clients to reload it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
