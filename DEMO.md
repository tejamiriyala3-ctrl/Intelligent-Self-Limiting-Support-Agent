# Demo script (under 3 minutes)

Four things, in this order: a request that loops, the loop being caught, the ticket for a person, and the
measured before-and-after result.

## What is recorded

[`docs/demo/demo.mp4`](docs/demo/demo.mp4) (47 seconds, silent, with caption bars) and the lighter
[`docs/demo/demo.gif`](docs/demo/demo.gif). Screenshots are in [`docs/screenshots/`](docs/screenshots/).

They were recorded on **23 December 2026** from a real Chrome window driven by a script, against the
**Docker container running on a Mac** (`docker compose up`), not against a Render page. The loop in scene 3
is a **live call to the real model** (`liquid/lfm-3-1.7b:free`), not a replay. Scenes 1 and 2 are replays of a
real recorded run, labelled as such on the page. The password was entered by the script and is never shown.

A second, shorter recording was made on the **live Render page** on the same day:
[`docs/demo/demo-render-replay.mp4`](docs/demo/demo-render-replay.mp4) (27 seconds, replay scenes and the
Swagger page, no password needed), with screenshots `06` and `07`. It has **no live-chat scene**, because live
chat on the deployed page needs the password. To record scenes 3 and 4 there, enter the password in a browser
yourself (never on screen) and record again.

## Scenes

| Time | Scene | What to show and say |
|---|---|---|
| 0:00 | A request that loops | Replay tab, task `t44` (*Refund the order for Kenji Tanaca*), controls **OFF**. "The order-search tool is down. The 1.7B model retries the same search six times before it gives up." |
| 0:15 | The loop caught | Same task, controls **ON**. "The 4th identical search is refused before it runs, the run stops at step 4, and a ticket would be opened." Point at the STOPPED banner. |
| 0:30 | Live, real model | Live chat tab, search tool **Down**, the example *Find the orders for Lucas Martin.* "Now the real model, live. Same thing: it loops, it is stopped, and this time a real ticket is opened." |
| 1:00 | What a person sees | Click the ticket in the queue. "The customer's message, why the agent stopped, and everything it did." |
| 1:15 | The result | The "Measured on the 50-task test set" table. "Cost down 16%, stuck tasks left with no ticket down from 26% to 12%. The price: success falls from 80% to 74%, because a stopped task counts as a failure." |

## Say these honestly

* The stuck rate itself stays at 26%. A task a control catches is still stuck. What changes is that fewer are
  left unhandled, and less money is spent on them.
* It is one weak model and one failure (the search tool down), on 50 fixed tasks. The settings were tuned on
  those same tasks.
* The ticket queue is a demo: nobody is behind it.

## Before recording again

* `docker compose up --build`, or open the deployed page a few minutes early so it is awake.
* Check live chat works first (free models have a daily limit). If it does not, the replay scenes still work.
* Never show `.env`, the Render environment page or your OpenRouter key.

## How the recording was made

`playwright` with the installed Chrome, in a throwaway environment outside this repository. It opens the page,
clicks through the scenes, adds a caption bar to each, and saves the video and screenshots. `ffmpeg` converted
the recording to mp4 and gif.
