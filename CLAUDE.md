# discord-ogs-bot: notes for Claude

User-facing docs are in README.md. This file holds project state, decisions
and the API research, so work can resume without redoing it.

## Status (as of 2026-12-12)

- First version written. 18 unit tests pass (`.venv/bin/python -m unittest`);
  all five slash commands register with discord.py 2.7.1.
- **Never run against real OGS or Discord yet.** No `.env` exists.
- On GitHub: `git@github.com:Remillard/ogs-discord-bot.git`, branch `main`
  (SHA-1 object format). MIT license.
- The venv is Python 3.14.11 (Homebrew `python@3.14`). Code also works on 3.9+.

## Next steps (the user does 1-3; they need accounts and secrets)

1. Register an OGS OAuth2 app at https://online-go.com/oauth2/applications/
   (confidential, authorization-code grant), fill in `.env` from `.env.example`.
2. Run `scripts/try_challenge.py login`, then
   `challenge <friend's OGS name> --cancel`. This is the real test of the OGS
   API. If it fails, adjust `build_challenge()` / `OGSClient` from the error.
3. Create the Discord bot token, invite it, set `DISCORD_GUILD_ID`, run
   `.venv/bin/python -m ogsbot`.
4. Hosting the OAuth callback for other players: needs a public https URL
   (host or tunnel such as Cloudflare Tunnel / ngrok). localhost only works
   for the person running the bot.

## Design decisions

- **One step instead of "register username, then OAuth":** OGS sign-in returns
  the username (`GET /api/v1/me/`), so it's never typed and can't be spoofed.
- Challenges are sent from the challenger's account. The opponent must also
  link, but only so the bot knows their OGS player ID.
- Per-user default game in `/ogs prefs`; any option can be overridden in
  `/ogs challenge`. "Scoring system" is the rule set (Japanese, Chinese, ...).
- Time controls are named presets in `ogsbot/settings.py` `TIME_CONTROLS`
  (blitz, rapid, live, correspondence; seconds). Values were picked by Claude.
- Default game: 19x19, Japanese, live, unranked, color automatic, even game.
- Single process: discord.py bot plus an aiohttp web server for
  `/oauth/callback`; SQLite storage (`ogsbot/db.py`).
- Opponent is not notified when a challenge fails because they haven't
  linked (an offered option: post a public nudge instead).

## OGS API research

The REST reference (https://online-go.com/api-docs/) is client-rendered and
couldn't be read. Payloads come from the OGS web client source on GitHub
(online-go/online-go.com, main branch): `src/components/ChallengeModal/`,
`src/components/TimeControl/TimeControl.ts`, `src/lib/player_cache.ts`.

- OAuth2 (documented, https://docs.online-go.com/oauth2.html):
  `/oauth2/authorize/`, `/oauth2/token/`, `/oauth2/revoke_token/`; scopes
  `read write`; client auth via HTTP Basic; access and refresh tokens 30 days.
- Player lookup: `GET /api/v1/players?username=NAME` -> `results[0].id`.
- Direct challenge: `POST /api/v1/players/{id}/challenge` (no trailing slash).
  Open challenge: `POST /api/v1/challenges`.
- Body: `challenger_color`, `min_ranking`/`max_ranking` (-1000/1000 =
  unrestricted), `game` {name, rules, ranked, width, height, handicap (-1 =
  auto), komi_auto "automatic" (omit komi), disable_analysis, private, rengo,
  pause_on_weekends, time_control (= system), time_control_parameters}.
  `time_control_parameters` must repeat the system as `time_control`
  ("legacy reasons" per OGS source).
- Time control fields: fischer initial_time/time_increment/max_time; byoyomi
  main_time/period_time/periods; canadian main_time/period_time/
  stones_per_period; simple per_move; absolute total_time; each also has
  system, speed (blitz/rapid/live/correspondence), pause_on_weekends.
- Response: `challenge` (id), `uuid`, `game` (object with id, or a bare id).
- Cancel: `DELETE /api/v1/me/challenges/{id}`.
- Not found: accept/list endpoints, game outcome fields. The web client keeps
  challenges alive over its websocket (`challenge/keepalive`); a forum report
  says API-created challenges can linger until cancelled.
- Unverified: bearer tokens accepted for challenge POST, whether OGS
  recomputes `speed`, whether `/game/{id}` works before acceptance.

## TODO before opening the bot to a wider server

- **Link confirmation page.** Someone can send their own `/ogs link` URL to
  another person; if that person approves it, their OGS account is linked to
  the sender's Discord account. Have the callback show the Discord account
  name and require a confirming click before saving the link.
- **Challenge cooldown.** `/ogs challenge` has no rate limit, so a linked user
  can spam opponents.

## TODO before running on more than one Discord server

Links and prefs are keyed by Discord user ID only, so today a link works on
every server the bot is in.

- **Per-server opt-in (decided by the user, for privacy).** Keep one OGS
  sign-in per person, but on each server a player can't be challenged and
  their OGS username isn't shown until they opt in there. Needs a table keyed
  by (discord_id, guild_id).
  Suggested details, not decided: running `/ogs link` on a server counts as
  opting in there; challenging someone who hasn't opted in gives the same
  reply as for someone who hasn't linked, so it doesn't reveal a link.
- **Optional:** a different OGS account on one server, as an override that
  falls back to the main link (suggested by Claude, not decided).
- Leave `DISCORD_GUILD_ID` blank so commands register globally, and clear the
  test server's copies or its commands may show up twice.

## Ideas not yet built

Post game results to the channel; `/ogs cancel` command; custom time
controls; challenging OGS players who aren't on the Discord server;
autocomplete for OGS usernames.
