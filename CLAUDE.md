# discord-ogs-bot: notes for Claude

User-facing docs are in README.md. This file holds project state, decisions
and the API research, so work can resume without redoing it.

## Status (as of 2026-12-15)

- First version written. 23 unit tests pass (`.venv/bin/python -m unittest`),
  on the Mac and on the host.
- **Hosted at nigiri.cc, currently stopped** (see Hosting). Everything on the
  host is set up; the service is not enabled at boot yet.
- **Waiting on the Discord invite.** On the first start the Discord token was
  accepted, but registering the commands failed with `403 Missing Access`
  (50001): the bot isn't in the server that `DISCORD_GUILD_ID` names, lacks the
  `applications.commands` scope there, or the ID is wrong. No slash command has
  been tried in Discord yet.
- **OGS side tested for real on 2026-12-12** with `scripts/try_challenge.py`:
  sign-in, player lookup, direct challenge and cancel all work, with no code
  changes needed. The opponent's side has not been seen yet (see next steps).
- On GitHub (public, so keep private details out of this file):
  `git@github.com:Remillard/ogs-discord-bot.git`, branch `main` (SHA-1 object
  format). MIT license.
- The venv is Python 3.14.11 (Homebrew `python@3.14`). Code also works on 3.9+.

## Next steps

1. The user is asking the admin of their Go community server for permission to
   add the bot. They chose this over a private test server first, to get user
   feedback quickly. Adding needs Manage Server, so the admin may need the
   invite link (Public Bot must be on):
   `https://discord.com/oauth2/authorize?client_id=APPLICATION_ID&scope=bot+applications.commands&permissions=2048`
2. Claude recommended doing "TODO before opening the bot to a wider server"
   (link confirmation page, challenge cooldown) before the bot joins. The user
   hasn't decided; raise it when work resumes.
3. Once the bot is in the server: check `DISCORD_GUILD_ID` in the host's
   `.env`, start the service, and try `/ogs link`, `status` and `prefs`. Check
   that `https://nigiri.cc/oauth/callback` is registered as a redirect URI on
   the OGS application (not confirmed). Then `sudo systemctl enable ogsbot`.
4. Two-account OGS test (second computer or a private browser window), using
   `scripts/try_challenge.py challenge NAME` without `--cancel`. Check: is the
   opponent notified, and only after a reload? Can they accept, and does the
   game start as 9x9 with the right rules and time control? What does the
   game link show before they accept? On the first try the opponent didn't
   see the challenge, possibly because they weren't signed in.

Per-server opt-in (below) can wait while the bot is on only one server.

## Hosting (set up 2026-12-15)

A small Google Cloud VM running Ubuntu 24.04, Python 3.12 and nginx 1.24. The
user prefers to take server changes one step at a time, with each explained.

- **Code:** `/opt/ogsbot`, a clone of `main` over HTTPS, with `.venv` inside.
  Owned by root, so the bot can't change its own code.
- **User:** `ogsbot`, a system account with no login shell. Its home,
  `/var/lib/ogsbot` (mode 700), holds `ogsbot.sqlite3`.
- **Settings:** `/opt/ogsbot/.env`, `root:ogsbot` mode 640. Differs from the
  Mac's: `OGS_REDIRECT_URI=https://nigiri.cc/oauth/callback`,
  `DATABASE_PATH=/var/lib/ogsbot/ogsbot.sqlite3`, `TOKEN_ENCRYPTION_KEY` set.
- **Service:** `/etc/systemd/system/ogsbot.service`. Runs
  `.venv/bin/python -B -m ogsbot`, restarts 30 s after a failure, stops with
  SIGINT, and can write only to `/var/lib/ogsbot` and a private temp folder.
- **DNS:** Cloudflare, proxied `A` record for `nigiri.cc`; no `www`. SSL mode
  should be Full (strict); not confirmed.
- **Certificate:** Cloudflare origin certificate in `/etc/ssl/nigiri.cc/`
  (root only). Only Cloudflare trusts it, so the proxy must stay on.
- **nginx:** `sites-available/nigiri.cc` forwards only `/oauth/callback` to
  `127.0.0.1:8080`, with access logging off because the URL carries the OAuth
  code; everything else is 404. `sites-available/catchall` refuses the bare IP
  and unknown hostnames. Both are linked from `sites-enabled`.

Tested from outside: `/` gives 404, and `/oauth/callback` gives 502 while the
bot is stopped.

- Logs: `sudo journalctl -u ogsbot -n 50 --no-pager`
- Update: `sudo git -C /opt/ogsbot pull`, then
  `sudo /opt/ogsbot/.venv/bin/pip install -r /opt/ogsbot/requirements.txt` if
  requirements changed, then `sudo systemctl restart ogsbot`.
- Don't run the bot on the Mac with the same Discord token while this one runs.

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
- Token encryption (`ogsbot/token_cipher.py`, Fernet) is on when
  `TOKEN_ENCRYPTION_KEY` is set, and encrypts existing tokens at the next start.
  The host has a key; it was left off locally while debugging, as the user
  asked.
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

## TODO for hosting

- Keep `TOKEN_ENCRYPTION_KEY` out of database backups (none are set up yet).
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
