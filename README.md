# 🏆 Bracketeer

A tournament manager for **Scrabble**, **Chess** and **Football**. It started as the
[ATU Scrabble Club](#credits) tournament engine. Each sport has its own section with its own
rules, pairings and tables, and the sports never mix.

Tournament Directors (TDs) run everything from a password-protected web dashboard that works on a phone.
Players and fans follow the live public pages, which refresh themselves during a tournament.

## Features

| | Scrabble | Chess | Football |
|---|---|---|---|
| Formats | Swiss, Modified (lagged) Swiss, Random, Round Robin, Double RR, King of the Hill | Swiss, Round Robin, Double RR | League, home & away league, knockout cup, league → knockout play-offs |
| Ranking | Wins → Spread → SOS → Rating | Points → Buchholz → Sonneborn-Berger → Wins → Rating | Points (3/1/0) → Goal difference → Goals scored |
| Extras | Scores *or* winner + spread, bye spread, two-club team battle, club standings | 1–0 / ½–½ / 0–1 entry, colour balancing, bye points setting | Penalty shoot-out winners, seeded bracket with byes |
| Ratings | Elo carried across tournaments (K configurable) | Elo carried across tournaments (K configurable) | — (ranked by points across tournaments) |

For every sport:
- **Live public site**: standings, pairings/fixtures, crosstable or bracket, and player/team profiles. Live tournaments auto-refresh, and there is a search box.
- **Career ratings & rankings**: each player has one career profile per sport. Their rating carries from one
  tournament into the next and moves with every round they play. Each sport's page shows the top players, and
  `/<sport>/rankings` has the full leaderboard (rating, last change, record, win %, titles, best finish). Each
  player's page has a rating-over-time chart and their tournament history.
- **Clubs**: rankings have a tab per club (`/scrabble/rankings?club=ATU`) with that club's leaderboard and top 3
  in each category (rating, biggest climber, wins, win rate, top score, average score, average spread). The
  all-clubs view adds a club table with average rating and results against other clubs. A player keeps one
  rating counting every game, including inter-club ones, and is listed under the club of their latest entry.
- **Verified on Stellar**: a finished tournament can publish a fingerprint (SHA-256) of its results,
  standings and ratings to a Soroban contract on Stellar (`contracts/`). TDs click **Publish to Stellar** on the
  tournament's Overview tab; the public page then shows **✓ Verified on Stellar** (or a warning if the results
  changed afterwards), and `/t/<slug>/verify` checks the live chain and offers `results.json` so anyone can
  recompute the hash themselves. Corrections are published as new versions; old ones stay. Configure with
  `STELLAR_CONTRACT_ID` and `STELLAR_SECRET_KEY`; the same works from the CLI with `flask onchain-publish <slug>`
  (or `--all-finished`) and `flask onchain-verify <slug>`. Run `flask onchain-extend` every few months to keep
  the records live.
- **Admin roles**: the login from `ADMIN_USERNAME` / `ADMIN_PASSWORD` is a **super admin**. On
  **Dashboard → Admins** a super admin adds other admins and ticks the games each one manages (Scrabble,
  Chess, Football, and any game added later). A game admin only sees and changes their own games'
  tournaments, players and imports. Every admin can change their own password under **Account**.
- **TD dashboard**:
  - Create, rename, archive and delete tournaments.
  - Add players one by one, by pasting a list, or from a CSV.
  - Withdraw a player without losing their results.
  - Pair the next round in one click.
  - Enter or edit results inline.
  - Fix a game: swap sides, change the pairing, clear or delete it. You can also add a forgotten game or undo a whole round.
- **Exports**: standings and results as CSV, full JSON backups with restore, and printable pairings and scorecards.
- **Swiss pairing never repeats a match-up when it can avoid it.** It backtracks instead of falling back to a rematch.
- **Mix pairing systems round by round** (Scrabble). For example: 3 random rounds, then 3 rounds of Modified Swiss, then
  King of the Hill. Modified Swiss pairs round N on the standings after round N-2, so it can be paired while round N-1 is
  still being played.
- **No more "ghost points".** Every stat is computed from the games themselves, so nothing is stored twice.

## Free hosting (Vercel + Neon)

The whole app runs for free with no expiry date:
- [Vercel](https://vercel.com) runs the Flask app (pages and admin) as one Python function, from `app.py`.
- [Neon](https://neon.com) free Postgres stores the data.

Live at https://bracketeer-ten.vercel.app (Vercel project `bracketeer`, deployed from `main`).

1. **Get the database URLs.** The database is Neon project `red-voice-54849345`
   (org `org-lingering-fire-17770382`), branch `production`. With the [Neon CLI](https://neon.com/docs/cli/install)
   signed in (`neon login`, or `NEON_API_KEY` set), run this in the repo root:
   ```bash
   npm i -g neon@latest
   neon link --org-id org-lingering-fire-17770382 --project-id red-voice-54849345 --branch production -y
   neon deploy        # applies neon.ts and writes DATABASE_URL + DATABASE_URL_UNPOOLED to .env.local
   ```
   `neon.ts` declares the provisioned extras (Neon Auth, Object Storage bucket `assets`, an empty
   `functions` slot). The app itself uses only Postgres. `aiGateway` is commented out because the
   Free plan rejects it; uncomment it after upgrading.
   `.env.local` is git-ignored and loaded automatically by the app. You can also copy both URLs from
   Neon Console → **Connect** (toggle *Connection pooling* on for the pooled one).
2. **Set the Vercel environment variables** (Project → Settings → Environment Variables, Production and Preview):
   - `DATABASE_URL`: the **pooled** Neon URL (host contains `-pooler`).
   - `SECRET_KEY`: a long random string. Every Vercel deployment runs in production mode and refuses
     to start without it.
   - `BRACKETEER_ENV=production`, `STELLAR_NETWORK=testnet`, `STELLAR_CONTRACT_ID`, and optionally
     `STELLAR_SECRET_KEY` (without it, publishing to Stellar is switched off).
3. **Migrate and create the TD login from your machine.** Vercel has no start command, so run these locally
   with `.env.local` pointing at Neon whenever `migrations/` changes or you want to reset the TD password:
   ```bash
   flask db upgrade                       # uses DATABASE_URL_UNPOOLED: migrations need a direct session
   ADMIN_PASSWORD='...' flask ensure-admin   # username is admin unless ADMIN_USERNAME is set
   ```
4. **Deploy.** Pushing to `main` deploys production; pull requests get preview deployments.
5. **Bring over the old tournaments.** In the dashboard, use **Import** and upload each file from
   `legacy_data/`, or run `flask import-legacy legacy_data/*.json` locally with `.env.local` pointing at Neon.
6. **Tidy up career profiles.** Entries join a profile automatically when the name matches an earlier one.
   On **Dashboard → Players & career profiles**, merge spellings of the same person (e.g. "George" into
   "George Kobby Osae"); the merged spelling is remembered for future tournaments. Give each tournament its
   date in **Settings**, so ratings carry over in the right order (otherwise the order they were created is used).

Things to know about Vercel:
- Vercel treats any folder named `public/` as static files and leaves it out of the Python function, which is
  why the public pages live in `bracketeer/viewer/`. Don't add a `public/` folder inside the app.
- Each function instance opens a database connection per request (`NullPool`); Neon's pooler does the pooling.

## Verified on Stellar: how it works

Bracketeer publishes a fingerprint of each finished tournament to a Soroban contract on Stellar, so nobody has to
take the site's word for a result.

```
Organiser clicks Publish ─▶ Bracketeer computes SHA-256 of results.json ─▶ results registry contract (Stellar)
                                                                              ▲
Anyone: download results.json ─▶ sha256sum ─▶ compare with `latest` ──────────┘
```

1. **Publish.** On a finished tournament's Overview tab, a TD clicks **Publish to Stellar**. The app serialises
   every game, the final standings and ratings deterministically (`bracketeer/onchain.py`), hashes it, and
   calls `publish(slug, hash, version)` on the contract, signed by the club's key.
2. **Badge.** The public tournament page shows **✓ Verified on Stellar · vN** while the results still match, and
   **⚠ Changed since published** if they were edited afterwards. A correction is published as the next version;
   every earlier version stays onchain.
3. **Check it yourself.** On `/t/<slug>/verify`, download `results.json`, run `sha256sum` on it, and compare with
   the contract:
   ```bash
   stellar contract invoke --network testnet --id <contract id> --source-account <any> -- latest --slug <slug>
   ```

Live examples: [The Clash of the Word Wizards](https://bracketeer-ten.vercel.app/t/the-clash-of-the-word-wizards/verify)
and [Back to School Tournament](https://bracketeer-ten.vercel.app/t/back-to-school-tournament/verify). The contract,
its interface and deploy steps are in [`contracts/README.md`](contracts/README.md).

**Setup:** set `STELLAR_CONTRACT_ID` and `STELLAR_SECRET_KEY` (the contract admin's secret) on the server. Run
`flask onchain-extend` every few months so published records stay live.

## Run it locally

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # then edit SECRET_KEY and ADMIN_PASSWORD
flask db upgrade                # creates instance/bracketeer.db (SQLite) when DATABASE_URL is empty
flask ensure-admin
flask import-legacy legacy_data/*.json   # optional: load the old tournaments
flask run
```

Then open http://127.0.0.1:5000 (public site) and http://127.0.0.1:5000/admin/ (TD dashboard).

Tests and lint: `pytest` and `ruff check .` (CI runs both on every push).

## Project structure

```
bracketeer/
  __init__.py        app factory
  config.py          settings from environment variables
  models.py          Tournament, Player, Participant, Game, AdminUser
  engine.py          round generation (standings + pairing system → saved games)
  ratings.py         Elo, replayed across a sport's tournaments in date order (career ratings)
  onchain.py         result fingerprints and publishing to the Stellar results registry
  players.py         linking tournament entries to career profiles; merge
  rankings.py        cross-tournament leaderboards and player records
  pairing/           swiss.py, round_robin.py, knockout.py, sides.py (pure, unit-tested)
  sports/            scrabble.py, chess.py, football.py — scoring, tie-breaks, result entry
  admin/routes.py    TD dashboard
  viewer/routes.py   public pages + CSV
  backup.py          JSON backup/restore and legacy import
  templates/ static/
migrations/          database schema (Flask-Migrate / Alembic)
contracts/           Soroban (Stellar) results-registry contract, in Rust
tests/               pytest suite
legacy_data/         tournaments from the old atu-scrabble-engine
app.py, vercel.json  Vercel entrypoint and settings
```

### Adding a migration after changing models
```bash
flask db migrate -m "describe the change" && flask db upgrade
```

## Credits

Built by **George Kobby Osae (Kobby Flex)**, General Secretary (2025/26), ATU Scrabble Club.
