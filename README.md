<h1 align="center">Multi-Agent Food Redistribution System</h1>

<p align="center"><b>Surplus restaurant food, matched to NGOs before it expires, by software agents that negotiate who collects it.</b></p>

<p align="center">
![Python](https://img.shields.io/badge/Python-0D1117?style=flat-square&logo=python&logoColor=22D3EE) ![FastAPI](https://img.shields.io/badge/FastAPI-0D1117?style=flat-square&logo=fastapi&logoColor=22D3EE) ![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-0D1117?style=flat-square&logo=sqlalchemy&logoColor=22D3EE) ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-0D1117?style=flat-square&logo=postgresql&logoColor=22D3EE) ![LangGraph](https://img.shields.io/badge/LangGraph-0D1117?style=flat-square&logo=langchain&logoColor=22D3EE) ![JavaScript](https://img.shields.io/badge/JavaScript-0D1117?style=flat-square&logo=javascript&logoColor=22D3EE)
<br>
<a href="https://github.com/kkcherryk/multi-agent-redistribution-system/actions/workflows/tests.yml"><img src="https://github.com/kkcherryk/multi-agent-redistribution-system/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
</p>

<p align="center">
<a href="https://multiagent-food-redistribution.web.app">Live app</a> ·
<a href="FRS_demo.mp4">Demo video</a> ·
<a href="PHASES.md">Design decisions</a> ·
<a href="SECURITY.md">Security review</a> ·
<a href="TRUST.md">Trust model</a>
</p>

## The problem

Restaurants throw away cooked food that is still safe to eat, while NGOs nearby need meals. Matching them by phone is slow, and food expires before anyone collects it. This system connects restaurants with surplus food to NGOs that collect and distribute it, supervised by a host who verifies every participant.

## Highlights

- **Five services, strict boundaries.** Three role-based portals (restaurant, NGO, host), each its own FastAPI app with its own session secret, plus a core data service that is the only owner of shared records.
- **Multi-agent coordination.** A logistics agent ranks collectors and plans routes; a backup agent rescues food at risk. New food triggers a **Contract-Net** round where NGO agents bid on travel time and trust. People still press Accept.
- **Trust and risk models.** 0–100 trust scores with plain-language reasons, and a missed-pickup risk model that warns the host early.
- **Simulator and reinforcement learning.** A discrete-event simulator compares dispatch strategies, and a policy-gradient (REINFORCE) dispatcher learns how much travel, trust, fairness and urgency should count.
- **Proof of delivery.** Live map tracking, a food check at pickup, and a rotating 6-digit code or QR from the receiver.
- **Production concerns.** Privacy retention rules, rate limits, CSRF protection, Web Push alerts, 23 languages, and pytest suites on SQLite and PostgreSQL in GitHub Actions.

## Results (simulation)

In the default simulated "busy city" (40 restaurants, 15 NGOs, 80 food posts a day, 3 cities × 5 days):

| Strategy | Food saved |
|---|---|
| Random collector | ~76% |
| Nearest agent | ~76% |
| **Our agents** (with escalation) | **~94%** |
| **Learned dispatch** (RL, unseen test cities) | **94.3%**, with the give-back rate down from 15.2% to 14.2% |

These are results from the project's own simulator, not measurements from real donations, and the gain over the baselines comes mainly from escalation (wider alerts and backup collectors), at the cost of more travel. Method and caveats are in [PHASES.md](PHASES.md) (phases 8 and 9).

## My role

Team project with four contributors. I own the repository and am its lead developer: I built phases 1 to 10, including the service architecture, the three portals and core data service, onboarding and listings, the live map, the logistics and backup agents, Contract-Net negotiation, the trust model, the simulator, the reinforcement-learning dispatcher and the hardening work. Teammates contributed trust-scoring refinements and validation rules, the landing page, the AI assistant and chatbot features, and UI improvements.

## Tech stack

**Backend:** Python, FastAPI, SQLAlchemy, Pydantic, PostgreSQL / SQLite, PyJWT, bcrypt
**AI:** LangGraph coordinator, RAG chatbot (Groq), Contract-Net agents, REINFORCE policy gradient, risk model
**Frontend:** HTML, CSS, JavaScript, OpenStreetMap, PWA with Web Push
**Ops:** GitHub Actions, Render, Firebase Hosting

---

## Architecture

The phased roadmap is in [PHASES.md](PHASES.md).

```
                    Landing page :8004  (choose Restaurant / NGO / Host)
                       │            │             │
      Restaurant portal :8002   NGO portal :8003   Admin/Host portal :8001
      (own frontend+backend)    (own frontend+backend)   (own frontend+backend)
                       │  X-Service-Key  │               │
                       └────────► Core data service :8000 ◄┘
                                 (authoritative records: accounts, events)
```

* **Three separate portals** (spec Module 13): each is its own FastAPI app with its own frontend, session
  cookie and signing secret. A session issued by one portal is rejected by the others.
* **Core data service**: the only owner of shared records. Portals call it with a per-portal service key, and the
  core enforces data ownership. A portal only signs in accounts of its own role. Restaurant and NGO portals can only
  read accounts of their own role. Only the admin portal can list all accounts and the event log.
* **Host accounts** are created by the project team (`scripts/create_host.py`); the admin portal has no sign-up.
* **Event log**: every registration, login and failed login is recorded. Later phases feed the map and agents from it.

## Phase 2: onboarding and verification

* Restaurant and NGO applicants complete a profile (including latitude/longitude) and upload evidence, then submit.
  Status flow: `applicant → under_review → verified | on_hold (resubmit) | declined`.
* Uploads are limited to 5 MB. The real file type is detected from its content (JPEG/PNG/WEBP/PDF), and files are
  served only to their owner and the host, with `nosniff` and a sandboxing CSP.
* The host portal has a review queue with an evidence viewer, verify/hold/decline (a note is required to hold or
  decline), review history, an NGO agent directory and badges.
* Badges (Module 5): restaurant blue *Verified* / orange *Unverified* or *On hold*; NGO green *Verified NGO*;
  agent green *Available* / red *Unavailable*.

## Phase 3: food listings and nearby alerts

* A verified restaurant posts food: type, quantity (portions/kg), veg/non-veg, condition, preparation and expiry
  time, a photo and pickup notes.
* Verified, available NGO agents within 5 km are alerted. Their "Nearby food" feed (refreshed every 15 s) shows
  distance and time left.
* The first agent to accept gets the pickup; nobody else can take it. The restaurant sees who is collecting, and
  the agent gets the restaurant's contact details.
* The host's "Food listings" tab shows every listing, its status and how many agents were alerted.

## Phase 4: pickup, food check, delivery and storage

* The agent marks "I'm on my way", then records a food check at the restaurant (quantity received and condition),
  and either collects or rejects the food.
* Collected food is delivered to one of the NGO's recipients (orphanage, shelter, old-age home, ...) with the
  receiver's name, or stored at the NGO and given out later in parts. Expired food is recorded as disposed.
* The restaurant and the host see the full history of each listing; the host has an "NGO storage" tab.

## Phase 5: host live map

* The host's "Live map" tab (OpenStreetMap) shows restaurants, open food, pickups in progress with the agent's
  movement trail, and NGO agents (live, last known, or at their NGO base). It refreshes every 10 seconds, and
  clicking an agent opens a details panel.
* NGO agents share their live location with "Start sharing my location" (only while Available or on a pickup).
* The map needs an internet connection to load the map tiles.

## Phase 6: multi-agent layer

* Two backend agents run every 30 seconds and exchange messages (all logged):
  * **Logistics agent:** ranks the best collectors for new food (shown as "Recommended for you" in the NGO
    feed) and plans each pickup route (agent → restaurant → nearest recipient or NGO storage) with a directions link.
  * **Backup agent:** spots food at risk, alerts agents up to 10 km away, then asks opted-in backup NGOs one
    at a time to collect and store it, and flags the host if nobody can.
* NGOs can opt in to backup collections and accept or decline requests. The host has an "Agents" tab, an
  "Escalate" button for open food, and "Run agents now".

## Phase 7: trust scores and agent negotiation

* **Trust (host only, decision support):** every NGO and restaurant gets a 0–100 score with a confidence level,
  plain-language reasons and review flags; the host can add notes. A new account starts at 50.
* **Negotiation (Contract-Net):** when food is posted, the restaurant's agent announces it, the logistics agent
  asks nearby NGO agents for offers, each answers with an offer (travel time, trust) or a refusal, and the best
  offers become "Recommended". People still press Accept. Every round is shown in the host's Agents tab.

## Phase 8: simulator and evaluation

* A pretend city (never your real data) replays thousands of food posts in seconds and compares four ways of
  choosing a collector: Random, Nearest agent, Our agents, and Our agents without trust.
* Host portal → "Simulation" tab: change the settings, run, see charts and a table, download a CSV.
* Command line: `python -m simulation.run` (any setting can be passed, e.g. `--ngos 30 --runs 5`); CSV files
  are saved in `data/sim_reports/`.

## Phase 9: learned dispatch (reinforcement learning)

* A learning dispatcher practises in the simulator (policy gradient) and learns how much travel time, trust,
  fairness and urgency should count when choosing who is offered food first.
* Host portal → Agents tab → "Learned dispatch": train it (about 20 seconds), read its test result on unseen
  cities, and switch it on or off. It is off by default and falls back to the normal rule if not trained.
* Host training saves the policy in the configured database. The core imports an existing
  `data/learned_policy.json` at startup if the database has no saved policy.
* Running `python -m simulation.train` updates the configured database and exports `data/learned_policy.json`.

## Phase 10: hardening and integration

* **Notifications:** a bell in every portal's header shows a red unread count. People are told about:
  * new nearby food (NGO);
  * pickup accepted, on the way, collected or rejected, given back, delivered, stored or expired (restaurant);
  * account approved, held or declined (applicant);
  * new applications and food needing attention (host);
  * backup requests (backup collector).
* **Privacy:** phone numbers are shared only while a pickup is in progress. Old data is deleted automatically:
  * movement trails after 7 days;
  * stale positions after 1 day;
  * notifications after 30 days if read, 90 if unread;
  * agent messages and sign-in records after 90 days.

  Host portal → **Privacy** tab: read the rules, run the clean-up, and export or erase one account's data.
* **Security:**
  * limits on repeated sign-ins and registrations;
  * security headers;
  * cross-site requests refused;
  * no caching of personal data.

  See [SECURITY.md](SECURITY.md) for the full review.
* **Deployment:**
  * `scripts/setup.py` handles one-time setup;
  * `.env.example` lists all settings;
  * `python -m scripts.health` checks all five services.
* **End-to-end demo:** `python -m scripts.demo --host-email <host email>` runs the whole story (13 checked steps)
  against the running app. The same story is the automated test `tests/test_end_to_end.py`.

## Phase 11: proof of delivery, early warning, phone app and languages

* **Proof of delivery:** the host gives each receiving place a private link (Host portal → Receivers). Its page shows a
  6-digit code and QR code that change every minute; the NGO needs it to record a delivery there. Without a link the
  delivery is marked "not confirmed". The receiver can report food that never arrived.
* **Missed-pickup prediction:** a small model (`python -m simulation.risk`) estimates how likely it is that nobody
  collects a food post. At 50% it warns the host and alerts up to three NGOs. It learned from simulated cities, not
  real donations; the host page shows its test results and how it does on real ones.
* **Phone app:** each portal can be installed from the browser and sends phone alerts (Web Push, no paid service).
  On iPhone, add it to the Home Screen first.
* **Languages:** English and the 22 scheduled Indian languages for the main buttons and messages of the restaurant,
  NGO and receiver pages; longer help text and the host portal are in English. The translations were written by an AI
  and need a native speaker's check; nine of them are marked as drafts.
* **Meals needed today:** NGOs say how many meals they need, which helps rank offers and tells restaurants nearby.
* **Donation records:** a record for each donation and a CSV of all of them. They are not FSSAI certificates.

## Run it (VS Code terminal)

Open the project folder in VS Code, then open a terminal with **Terminal → New Terminal** (or press Ctrl + `).
Run these in order.

**1. Go to the project folder** (skip this if VS Code already opened it):

```bash
cd "path/to/multi-agent-redistribution-system"
```

**2. Install the packages** (first time only):

```bash
pip install -r requirements.txt
```

**3. Create the host account** (first time only; you choose the password when asked):

```bash
python -m scripts.setup --host-email you@example.org --host-name "Your Name"
```

**4. Start the app:**

```bash
python -m scripts.run_all
```

Leave this terminal open, then open **http://127.0.0.1:8004** in your browser.

| Portal | Address |
|---|---|
| Choose a portal | http://127.0.0.1:8004 |
| Host | http://127.0.0.1:8001 |
| Restaurant | http://127.0.0.1:8002 |
| NGO | http://127.0.0.1:8003 |

**5. To stop the app:** click in that terminal and press **Ctrl + C**.

### Optional commands

Run these in a **second terminal** (click the **+** in the terminal panel) while the app is running.

Check that everything is up:

```bash
python -m scripts.health
```

Run the full demo story (it asks for the host password):

```bash
python -m scripts.demo --host-email you@example.org
```

Run all the tests. This takes about 5 minutes, and the app doesn't need to be running:

```bash
python -m pytest -q
```

Setup and core startup apply pending schema upgrades automatically. The `schema_migrations` table
tracks completed upgrades. Back up the database before upgrading an existing installation.

GitHub Actions runs the full SQLite suite and a PostgreSQL integration suite on pushes and pull requests.
To run the PostgreSQL checks locally, set `FRS_TEST_POSTGRES_URL` to a test database URL beginning with
`postgresql+psycopg://`. The test user needs permission to create schemas. Each test creates and removes
its own schema.

```bash
python -m pytest -q tests/test_end_to_end.py tests/test_listings.py tests/test_fulfilment.py tests/test_persistence.py
```

Train the learned dispatcher from the command line (you can also do this in Host portal → Agents tab):

```bash
python -m simulation.train
```

Run the simulator report from the command line (you can also do this in Host portal → Simulation tab):

```bash
python -m simulation.run
```

**If you see "port already in use" when starting:** the app is already running in another terminal. Stop that one
with Ctrl + C first, or just open http://127.0.0.1:8004.

### Good to know

* `python -m scripts.seed_dev` creates dev host, restaurant and NGO accounts. Their credentials go in
  `data/dev_credentials.json`.
* Settings can be put in a `.env` file: copy `.env.example`.
* Generated secrets live in `data/.secrets.json` and the database is `data/core.db`. The whole `data/` folder and
  `.env` are git-ignored.

### Signing in

Every portal accepts an **email address or a phone number** with the password. Below the password there is
**Forgot password?**, and the restaurant and NGO portals have **No account? Create one**.
Three extras switch on from settings in `.env` (copy `.env.example`). Restart the app after changing `.env`.

**Continue with Google**

1. In [Google Cloud Console](https://console.cloud.google.com/apis/credentials) create an *OAuth client ID* of type
   **Web application**.
2. Under *Authorised JavaScript origins* add each portal address, for example `http://localhost:8002`,
   `http://localhost:8003` and `http://localhost:8001` (Google accepts `localhost`, so open the portals with
   `localhost` instead of `127.0.0.1` while testing).
3. Put the client ID in `.env`: `FRS_GOOGLE_CLIENT_ID=...apps.googleusercontent.com`.

A first-time Google user on the restaurant or NGO portal gets a new application under their Google email. The host
portal only signs in existing host accounts.

**Sign in with a code by SMS**

* For real texts: a Twilio account, then `FRS_SMS_PROVIDER=twilio`, `FRS_TWILIO_ACCOUNT_SID`,
  `FRS_TWILIO_AUTH_TOKEN` and `FRS_TWILIO_FROM`.
* For testing on your computer: `FRS_SMS_PROVIDER=console` prints the code in the terminal.

Codes have 6 digits, expire after 5 minutes and allow 5 tries.

**Forgot password (email link)**

Set `FRS_SMTP_HOST`, `FRS_SMTP_PORT`, `FRS_SMTP_USER`, `FRS_SMTP_PASSWORD` and `FRS_SMTP_FROM`. For Gmail use
`smtp.gmail.com`, port `587` and a Gmail *App password*. Without `FRS_SMTP_HOST` the email is printed in the
terminal, so the link can still be tested locally. Reset links expire after 30 minutes and work once.

**Only one host email**

Set `FRS_HOST_EMAILS=your-host@gmail.com` in `.env` and the host portal refuses every other address, even with a correct
password (sessions of other addresses stop working too). Create the host account for that address with
`python -m scripts.create_host`, and add it as a *test user* in Google Cloud so it can use Continue with Google.
