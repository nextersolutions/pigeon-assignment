# Test task: Tech Lead (AI-driven development)

Pigeon racing club · up to 4 hours · AI agents

> English restatement of the Ukrainian original, not a word-for-word copy. Source: https://tl-brief-a01fqoiw2rhoy8.pages.dev/

## Scenario

- A village club races homing pigeons. All birds are released together at one point and each flies to its own loft.
- The distance from the release point to every loft is known.
- Flight time runs from the release to the bird's first entry into its loft after that release.
- Speed is distance divided by flight time. The highest speed wins.
- Members argue about which pigeon is fastest, which loft cheats on time, which bird is most reliable or keeps getting lost, and whether weather matters.
- Each loft has an electronic timer that records every entry and sends events. The club has no data, and there are no real timers to connect to.

## Goal

Build an app the club can use for the whole season. It must calculate race results using the protocol below. You decide which other disputes to settle, how the timer simulator behaves, what form the app takes and what to leave out.

## Mandatory requirements

1. `docker compose up` starts everything: the app, a database as a separate service, and a timer simulator that sends events to the running app.
2. The app accepts events and returns race results per the protocol. The simulator uses the same protocol.
3. Data is stored in the database and survives `docker compose down` followed by `up`.
4. Everything runs on both amd64 and arm64 (Apple Silicon).
5. Everything works locally on free images, with no cloud accounts, API keys or paid services.

## Protocol

The reviewers will send their own scenario to your app and compare the results with known answers.

### Events

`POST /events`, one JSON event per request. A 2xx response means the event was accepted.

| `type` | Sender | Fields |
|---|---|---|
| `race` | Club, before the start | `race_id`, `release_at`, `entries` (list of `{ring, loft_id}`), `distances_m` (object: `loft_id` → metres) |
| `arrival` | Timer | `timer_id`, `seq`, `race_id`, `ring`, `clock` |
| `power_on` | Timer, after a power cut | `timer_id`, `seq`, `clock` |
| `clock_check` | Timer, when a judge checks its clock | `timer_id`, `seq`, `clock`, `true_time` |
| `ring_replaced` | Bird's owner | `old_ring`, `new_ring` |

### Facts about the data

**Time and clocks**

- Times are ISO 8601 UTC, for example `2026-06-01T07:12:30Z`.
- `clock` is the time according to the timer's own clock.
- A timer clock runs at the correct rate and shows the correct time until its first power cut.
- A power cut resets the clock, and the timer then sends `power_on`. Later a judge checks it, and the timer sends `clock_check` with both its own time and the true time.

**Delivery**

- Senders retry after an error or timeout, so the same event may arrive several times.
- Events arrive in any order. A timer may stay silent for hours and then send everything at once.
- `seq` increases within one timer. The pair `timer_id` + `seq` is unique for each timer event.

**Birds and rings**

- Timers record every entry into a loft: before the release, after it, repeat entries, and birds not entered in the race.
- A bird that loses its ring gets a new one, and the owner sends `ring_replaced`. The owner may send it late or forget to.
- Rings are not changed during a race.
- `entries` holds the ring number under which the bird was registered for the race.

### Results

`GET /races/{race_id}/results` returns the birds from `entries` that made it home, fastest first:

```json
[{"ring": "UA-26-0001", "speed_m_per_min": 1234.56}]
```

- `ring` is the number listed in `entries`.
- `speed_m_per_min` is in metres per minute, rounded to two decimals.

## Conditions

- Spend up to 4 hours. One dispute solved well beats several half done. When time runs out, stop and write down what is missing.
- Work with AI agents.
- Choose any language, framework, database and interface. Use what you would use at work and explain why.
- Questions will not be answered. Make your own decisions and record the assumptions in the repository.
- Your work stays yours and will not be used in their projects.

## Evaluation

**Assessed:** your decisions and reasoning, correct results on their failure scenario, how you work with AI agents, and how easy the result is to run and understand.

**Not assessed:** interface design and number of features.

## What to submit

- A link to a Git repository (GitHub, GitLab, or an archive including the `.git` folder), together with your CV.
- Keep the commit history as it is, without squashing.
- Before sending, clone into a clean folder and check that it runs.
- The repository must explain itself. A reviewer has 30 minutes and a clean machine with Docker to understand the app, run it and its tests, and see why you made your decisions and how you used AI agents.
- Leave in the agent instructions, tests and check scripts you used.

## Next steps

They reply to every candidate within 3 business days. If they move forward, there is a next stage where the result may be discussed.
