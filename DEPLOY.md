# Deploying the Jerry prototype (real lease analysis)

The app is a single Python server (`server.py`) that serves `index.html` **and**
the `/api/analyze` endpoint that calls Claude. Deploy it anywhere that runs
Python and lets you set a secret environment variable for the API key.

## Files
- `index.html` — the prototype UI
- `server.py` — static server + `/api/analyze` (reads `ANTHROPIC_API_KEY` from env)
- `requirements.txt` — `anthropic`
- `render.yaml` / `Procfile` — deploy config

## Environment variables
| Var | Purpose | Example |
|-----|---------|---------|
| `ANTHROPIC_API_KEY` | **required** — your Claude key (keep secret) | `sk-ant-...` |
| `JERRY_MODEL` | model to use | `claude-haiku-4-5` (cheapest) |
| `JERRY_DAILY_LIMIT` | max analyses/day, cost guard (0 = unlimited) | `200` |
| `PORT` | set automatically by most hosts | — |

## Deploy on Render (free tier)
1. Push this folder to a GitHub repo.
2. render.com → **New → Web Service** → pick the repo.
3. It reads `render.yaml`. In the dashboard, set **ANTHROPIC_API_KEY** (Environment tab).
4. Deploy → you get `https://<name>.onrender.com`. Share that link.

Notes:
- Free tier sleeps after ~15 min idle → first request after a nap takes ~30–60s.
- `JERRY_DAILY_LIMIT=200` on Haiku caps worst-case spend at roughly a few dollars/day.

## Deploy on Railway / Fly.io / Cloud Run
Same idea: build `pip install -r requirements.txt`, start `python server.py`,
set `ANTHROPIC_API_KEY` as a secret. `server.py` already binds `0.0.0.0:$PORT`.

## Cost
Haiku 4.5: ~$0.02–0.06 per lease. Sonnet 5 (`JERRY_MODEL=claude-sonnet-5`):
~$0.06–0.18. Per-analysis usage + estimated cost is printed in the server logs.

## ⚠️ Security
A public link means anyone can trigger paid Claude calls on your key. Mitigations:
- Keep `JERRY_DAILY_LIMIT` set.
- Use Haiku to minimize per-call cost.
- For a controlled audience, put it behind a host-level password / Render "protected" setting.
