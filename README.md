# FalaqSync

Falaq Nashr’s catalog and marketplace operations dashboard for Uzum, Ozon, Wildberries and Linko.

## Run locally

Use Python 3.11+ on Linux or macOS. The prebuilt UI is included in `public/`.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env.local
.venv/bin/python reset_password.py
.venv/bin/python production.py
```

Create the first administrator when prompted. Open [the login page](http://127.0.0.1:8765/login). Check [service health](http://127.0.0.1:8765/healthz).

For a populated catalog, supply the Uzum key and optional comma-separated shop IDs in `.env.local` before starting the app. Without credentials the login page works, but marketplace requests cannot load data. The server reads Uzum on startup and approximately every five minutes. The catalog page checks for updated results every minute.

The default local workspace is `data/`. Keep it private. Use a separate workspace for each installation and run only one process per workspace. Never use a production workspace for tests. Runtime settings such as `PORT`, `NASHR_DATA_DIR` and `NASHR_ENV_FILE` are process environment variables. See [deployment](deploy/PRODUCTION.md), [Ozon accounts](deploy/MULTI-STORE.md), [Linko inventory and costs](deploy/LINKO.md) and [sales reporting](deploy/SALES-DASHBOARDS.md).

## Development

Run the regression suite in a clean checkout without marketplace credentials.

```sh
.venv/bin/python -B -m unittest discover
node --test test_*.cjs
```

See [frontend build instructions](frontend/README.md) for React source changes. The server also serves JavaScript controllers directly from `public/`. Keep those files when rebuilding.

[Third-party notices](THIRD_PARTY_NOTICES.md)
