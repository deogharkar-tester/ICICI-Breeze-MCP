# ICICI Direct Breeze for Codex

Local stdio MCP server. All nine tools make GET requests only. Trading is absent.
Tested offline with Python 3.15 and MCP 2.4.1. Requires Python 3.11+ and Codex CLI.

## Connect on macOS

1. Create a Breeze app and obtain a fresh login session token from the [ICICI portal](https://api.icicidirect.com/apiuser/home).
2. From this directory run `./setup.command` in Terminal. This creates a virtual environment, installs MCP, runs offline tests, prompts privately for the app key, secret and login session token, and registers icici-breeze with Codex. Check for an existing server with that name before running.
3. Restart Codex and ask “Use icici-breeze to fetch the latest NSE quote for ICIBAN.” Check the quote timestamp against your broker before relying on it.

Credentials are stored as plaintext in ~/.config/icici-breeze/credentials.json with mode 600. Keep them out of chat. To renew the token run `.venv/bin/python credentials.py` and restart the server. To rotate app keys remove the credentials file first. Alternatively set BREEZE_API_KEY, BREEZE_API_SECRET and BREEZE_SESSION_TOKEN in the server environment and run server.py directly. The app credentials may have broader rights than this server. Account results are returned to the calling client.

## Scope

- quote and history accept a Breeze stock code. Cash uses NSE. Futures and options use NFO and require expiry YYYY-MM-DD. Options also require side (call or put) and strike.
- option_chain takes a symbol, expiry and side, with optional strike. Request each side separately. Open interest is returned when supplied by Breeze.
- history and orders require start and end timestamps with offsets such as 2026-01-05T09:15:00+05:30. Request at most 1000 candles at a time. No automatic pagination or streaming.
- holdings, portfolio, positions, funds and margins return broker data. orders reads the order book only.
- Run `python test_server.py` with MCP installed for offline tests. Live account behavior remains unverified. See the [Breeze REST reference](https://api.icicidirect.com/breezeapi/documents/index.html).

Keep the sibling ../BreezeX folder alongside this project. From this directory, run `.venv/bin/python -m pip install -r requirements.txt` to install MCP and the editable local library without changing credentials.
