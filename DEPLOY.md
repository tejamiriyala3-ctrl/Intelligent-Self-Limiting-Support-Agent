# Deploying to Render (free plan)

One free web service that serves the page and the API together, described in [render.yaml](render.yaml).

**What has and has not been tested.** The Docker image was built and run on a Mac with Docker Compose, and
every endpoint, the password and a real live chat were checked against that container.

The steps below were then followed on Render on **23 December 2026** (service `support-agent`, Docker, Free
plan; Render's deploy took 36.6 seconds). Checked from outside, with no password: `/health` is ok, the page,
`/docs`, `/redoc`, `/v1/results` and `/v1/replay/tasks` answer 200, `/v1/tickets` answers 401, and replaying
`t44` with the controls on stops at step 4. Later the same day, **live chat was tested on Render** with the
password: with the search tool set to Down and the controls on, the 1.7B model repeated
`search_orders("Lucas Martin")`, repeat detection refused the 4th call at step 4, ticket #1 was opened, the
customer was told a person would follow up, and the ticket appeared in the queue. **Not tested on Render:**
several visitors at once, and how long it takes to wake from sleep (Render's own banner says "50 seconds or
more"). Render redeploys when you push to `main`, and also when you change an environment variable.

## Read this first

| Limit | What it means for you |
|---|---|
| The service sleeps after 15 idle minutes | The next visitor waits while Render wakes it (about a minute on the free plan; not measured for this app). Open the page yourself a few minutes before showing it. |
| No persistent disk | The tickets (and the shop data) are wiped on every restart or redeploy. The queue is a demo, not storage. |
| Free models have a daily limit (about 50 requests per key) | Live chat answers `503 model_busy` when it is used up. **Replay a recorded run** still works, because it uses no model. |
| `DAILY_CHAT_LIMIT` (default 40) | A cap on live chats for all visitors together, so a stranger cannot use up your free quota in a minute. Each chat uses several model requests, so 40 is more than the free tier really allows. Lower it if you like. |
| 512 MB of memory | The container used about 62 MB in a local test, so it fits easily. |
| A public page with your key behind it | Live chat and the ticket queue are behind `APP_PASSWORD`, and chat is rate limited. The replay is open to everyone on purpose: it costs nothing. |

The rate limit looks at the visitor's address as Render's proxy reports it (`X-Forwarded-For`). That is good
enough for a demo, not for protection against someone determined.

## Steps

1. Push this repository to GitHub, including `render.yaml`, `Dockerfile`, `.dockerignore`, `static/` and `demo_data/`.
2. Create an account at [render.com](https://render.com) and connect your GitHub.
3. In the dashboard choose **New**, then **Blueprint**, and pick this repository.
4. Render asks for two values. Type them into the dashboard only, never into a file or a chat:
   * `OPENROUTER_API_KEY`: your own free OpenRouter key.
   * `APP_PASSWORD`: a long random password, for example the output of `openssl rand -base64 24`.
5. Apply. The first deploy builds the image (a few minutes). In the service's logs look for
   `Uvicorn running on http://0.0.0.0:...`.
6. Open the `onrender.com` address.

## Check it worked

* `GET /health` returns `"status": "ok"` and `"live_chat_available": true`.
* On the page, choose **Replay a recorded run**, pick `t44`, turn the controls **ON**, press Replay. Expect
  "STOPPED: repeat detection" at step 4.
* Choose **Live chat**, set the search tool to **Down (outage)**, send *Find the orders for Lucas Martin.*
  Enter the password when asked. Expect the loop to be stopped and a ticket to appear in the queue.
* Without the password, `GET /v1/tickets` must answer `401`.

## If something fails

| Symptom | Meaning |
|---|---|
| Live chat says `model_not_configured` | `OPENROUTER_API_KEY` is missing or empty in the dashboard. |
| Live chat says `model_busy`, with "[the model service answered 429]" | OpenRouter refused the call. The server log (Render > Logs, search "model call failed") holds its exact words. `Rate limit exceeded: free-models-per-day` means the key stored in Render has used its 50 free requests today (this happened here when the wrong key was pasted). Put a key with quota in `OPENROUTER_API_KEY`, or wait for the daily reset. |
| Live chat says `daily_limit` | The demo's own cap (`DAILY_CHAT_LIMIT`) is used up for today. It resets at midnight UTC. |
| Everything answers `401` | The password header is missing. The page asks for it once; reload and enter it. |
| The page is slow to appear | The service was asleep. Wait a minute. |

## Run the same image on your own machine

```bash
docker compose up --build          # then open http://127.0.0.1:8000
```

Your keys stay in `.env` and are passed in when the container starts. The image is built from an allowlist
(`.dockerignore`), so `.env`, `results/`, `traces/`, `support.db` and the logs are never copied into it.

## When you are done

Delete the service in the Render dashboard, so a public page with your key behind it does not outlive its
purpose, and revoke the OpenRouter key if you made one just for this.
