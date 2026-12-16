# discord-ogs-bot: notes for Claude

User-facing docs are in README.md. This file holds project state, decisions
and the API research, so work can resume without redoing it.

## Status (as of 2026-12-12)

- First version written. 18 unit tests pass (`.venv/bin/python -m unittest`);
  all five slash commands register with discord.py 2.7.1.
- **OGS side tested for real on 2026-12-12** with `scripts/try_challenge.py`:
  sign-in, player lookup, direct challenge and cancel all work, with no code
  changes needed. The opponent's side has not been seen yet (see next steps).
- **Never run against Discord yet.** `.env` has the OGS credentials; the
  Discord token and server ID are still to be added.
- On GitHub: `git@github.com:Remillard/ogs-discord-bot.git`, branch `main`
  (SHA-1 object format). MIT license.
- The venv is Python 3.14.11 (Homebrew `python@3.14`). Code also works on 3.9+.

## Next steps (the user does 1-3; they need accounts and secrets)

1. Create a personal Discord test server and the Discord application. Put
   `DISCORD_TOKEN` and `DISCORD_GUILD_ID` in `.env`, invite the bot (scopes
   `bot` and `applications.commands`, Send Messages permission), run
   `.venv/bin/python -m ogsbot`, and try `/ogs link`, `status` and `prefs`.
2. Two-account OGS test (second computer or a private browser window), using
   `scripts/try_challenge.py challenge NAME` without `--cancel`. Check: is the
   opponent notified, and only after a reload? Can they accept, and does the
   game start as 9x9 with the right rules and time control? What does the
   game link show before they accept? On the first try the opponent didn't
   see the challenge, possibly because they weren't signed in.
3. Hosting: the user has a Google Cloud machine that serves web images. Plan:
   separate non-root user, systemd, `.env` and database readable only by that
   user, `WEB_HOST=127.0.0.1`, existing web server forwards only
   `/oauth/callback` over HTTPS. Need from the user: OS, web server, whether
   it has a domain with HTTPS. Until then (or with a tunnel), only people on
   the bot's own machine can link, so `/ogs challenge` can't be fully tested.
4. Ask the admin of the user's Go community server to add the bot (the user
   isn't an admin there; adding needs Manage Server, so send an invite link;
   Public Bot must be on). Do the TODO lists below first; per-server opt-in
   can wait if the bot leaves the test server or a separate test bot is used.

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
- Token encryption (`ogsbot/token_cipher.py`, Fernet) is built but off while
  debugging, as the user asked. Setting `TOKEN_ENCRYPTION_KEY` turns it on and
  encrypts existing tokens at the next start.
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
- Response to a direct challenge (seen): `status` "ok", `challenge` (id),
  `game` (a bare id). The web client source also allows `uuid` and `game` as
  an object.
- Cancel: `DELETE /api/v1/me/challenges/{id}` (works; the challenge then 404s).
- Pending challenges: `GET /api/v1/me/challenges` and `/me/challenges/{id}`
  (bearer token). `GET /api/v1/games/{id}` works before acceptance, without
  sign-in, with null players and `started`.
- Not found: accept endpoint. `outcome`, `black_lost`, `white_lost` and
  `ended` exist on the game object but haven't been seen for a finished game.
  The web client keeps challenges alive over its websocket
  (`challenge/keepalive`); a forum report says API-created challenges can
  linger until cancelled.
- Before acceptance, the `/game/{id}` page showed an empty 19x19 board for a
  9x9 challenge (the stored game was 9x9). The bot's "Open on OGS" button goes
  there, so consider removing or redirecting it.

## TODO before hosting

- Set `TOKEN_ENCRYPTION_KEY` in the host's `.env`; keep the key out of database
  backups.
- `/ogs unlink` revokes only the access token; revoke the refresh token too.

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

## Future: tournament mode (not now)

The user wants to come back to this once game creation, publishing and linking
all work: run a Go tournament on Discord, with OGS hosting the games. Don't
start on it until they ask.

**Requested:** self and manual registration, McMahon pairing, manual editing
of pairings, standardized time controls and game names, publishing match-ups.

Suggested by Claude on 2026-12-14, not decided:

- A separate `/tournament` command group in this bot. The bot holds the
  tournament state; OGS only hosts the games.
- Reusable: OGS links, `TIME_CONTROLS`, game names, fixed colors, SQLite.
- Needed first: token refresh and challenge sending moved out of `OGSCog` into
  a shared service; explicit handicap and komi in `build_challenge` (today only
  even or OGS automatic); buttons that survive a restart; organizer permissions.
- Pairing engine as pure Python with no Discord or OGS calls, so it can be
  tested with simulated events (weighted matching, e.g. `networkx`).
- Pairings start as an organizer-only draft, get edited, then are published.
- Results: poll `GET /api/v1/games/{id}`, with organizer override. Depends on
  seeing what a finished game returns (see OGS API research).
- Check first whether OGS's own tournaments already cover enough of this.
- Auto-sending a game needs at least one linked player. Joining must say that
  the bot will send games from the player's account and show their OGS name.
- OGS sign-ins last 30 days, so long correspondence events need scheduled
  token refresh.

Open questions: live rounds or correspondence; handicap or even games; whether
every player must link OGS; who can organize (a role, or Manage Server).
