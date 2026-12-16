# discord-ogs-bot: notes for Claude

User-facing docs are in README.md. This file holds project state, decisions
and the API research, so work can resume without redoing it.

## Status (as of 2026-12-15)

- First version written. 79 unit tests pass (`.venv/bin/python -m unittest`).
- **Running at nigiri.cc and in the user's Go community server since
  2026-12-15** (see Hosting). `/ogs status`, `/ogs link` with its confirmation
  page, and `/ogs challenge` work for real; three people have linked. No
  challenge has been accepted, or declined from Discord, yet.
- **OGS side tested for real on 2026-12-12** with `scripts/try_challenge.py`:
  sign-in, player lookup, direct challenge and cancel all work, with no code
  changes needed. The opponent's side has not been seen yet (see next steps).
- On GitHub (public, so keep private details out of this file):
  `git@github.com:Remillard/ogs-discord-bot.git`, branch `main` (SHA-1 object
  format). MIT license.
- The venv is Python 3.14.11 (Homebrew `python@3.14`). Code also works on 3.9+.

## Next steps

1. Review and deploy the `docs-page` branch (`web/index.html`). It needs one new
   nginx rule in the `nigiri.cc` site, above `location / { return 404; }`:
   `location = / { root /opt/ogsbot/web; try_files /index.html =404; }`
   Custom times are deployed and saved by `/ogs prefs`, but none has been sent to
   OGS yet, so check that it accepts one.
2. Check the log after someone linked for over a day sends or closes a
   challenge: that will be the first sign-in renewal against the real OGS.
3. Accept a challenge sent from Discord. Does the game start with the right
   size, rules and time control? Is the opponent notified on OGS without a
   reload? Then try Cancel / decline from both sides.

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
  link, so the bot knows their OGS player ID and can decline for them.
- Either player can close a challenge from the Discord message (asked for by the
  user), always through their own OGS account. The button carries the challenge
  ID (`CloseButton`, a discord.py `DynamicItem`) and looks up the rest in the
  database, so it survives restarts.
- Per-user default game in `/ogs prefs`; any option can be overridden in
  `/ogs challenge`. "Scoring system" is the rule set (Japanese, Chinese, ...).
- Time controls are named presets in `ogsbot/settings.py` `TIME_CONTROLS`
  (blitz, rapid, live, correspondence; seconds). Values were picked by Claude.
- Custom times (`ogsbot/time_control.py`): the user wanted the preset menu kept,
  with a typed custom option that persists. One saved per person, stored in
  normalized form. Typing one selects Custom. Expect changes from user feedback.
- The default Fischer cap (double the main time) was picked by Claude. The speed
  label follows OGS's `classifyGameSpeed`, which never gives "rapid".
- The player help page is static and served by nginx, so it stays up while the
  bot restarts. `tests/test_docs_page.py` fails if it misses a command, option or
  preset. It's titled OGS Discord Bot, because the bot's name can differ per
  Discord server.
- Online status: the help page fetches `/status` from the bot (`{"online": ...}`,
  connected to Discord or not). A 502 from nginx means the bot isn't running.
  Needs one nginx rule in the `nigiri.cc` site, not added yet:
  `location = /status { proxy_pass http://127.0.0.1:8080; }`
- Availability (`/ogs available`, `/ogs unavailable`): default available. Lookup
  is server setting, then everywhere (`guild_id` 0), then `DEFAULT_AVAILABLE`.
  Setting `everywhere` clears the per-server rows, so the last command wins.
  Named to avoid "open" (open challenges idea) and "close" (cancel / decline).
- Default game: 19x19, Japanese, live, unranked, color automatic, even game.
- Single process: discord.py bot plus an aiohttp web server for
  `/oauth/callback`; SQLite storage (`ogsbot/db.py`).
- Token encryption (`ogsbot/token_cipher.py`, Fernet) is on when
  `TOKEN_ENCRYPTION_KEY` is set, and encrypts existing tokens at the next start.
  The host has a key; it was left off locally while debugging, as the user
  asked.
- Signing in to OGS doesn't link by itself: the callback page names both
  accounts and needs a confirming click, so a forwarded `/ogs link` URL can't
  quietly link someone else's OGS account. Unconfirmed tokens stay in memory.
- Sign-ins are renewed on use once they're a day old (`REFRESH_MARGIN`), since
  OGS access and refresh tokens expire together after 30 days. If renewal fails
  but the access token is still valid, it's used anyway.
- The bot's web server keeps no request log, since the callback URL carries the
  OAuth code.
- Challenge cooldown is per challenger, in memory, 30 s (`CHALLENGE_COOLDOWN`;
  value picked by Claude).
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
- Decline: the same DELETE with the opponent's token. Accept:
  `POST /api/v1/me/challenges/{id}/accept` with body `{}`. Both from the web
  client source (`Notifications.tsx`, `ChallengesList.tsx`); not tried here.
- Pending challenges: `GET /api/v1/me/challenges` and `/me/challenges/{id}`
  (bearer token). `GET /api/v1/games/{id}` works before acceptance, without
  sign-in, with null players and `started`.
- `outcome`, `black_lost`, `white_lost` and `ended` exist on the game object but haven't been seen for a finished game.
  The web client keeps challenges alive over its websocket
  (`challenge/keepalive`); a forum report says API-created challenges can
  linger until cancelled.
- The `/game/{id}` link works for the signed-in opponent: it offers accept and
  decline (seen 2026-12-15). Earlier, it showed an empty 19x19 board for a 9x9
  challenge (the stored game was 9x9).

## To discuss: what `/ogs unlink` removes

Bring this up when work resumes. The user thinks unlinking should remove
everything about the person, not just the bot's access. Today it deletes their
`accounts` and `availability` rows and revokes both tokens. Still left:

- `prefs`: their default game and saved custom time.
- `challenges`: Discord IDs of both players. Deleting a row stops the Cancel /
  decline button on that message, for the other player too, so decide what
  happens to challenges that are still open.
- `oauth_states`: an unfinished sign-in, until someone next runs `/ogs link`
  after it expires.
- The system log, which records Discord IDs and OGS names when linking.
- Challenge messages already posted in Discord.

Also decide whether someone who only wants to switch OGS accounts should lose
their prefs. Update the data section of `web/index.html` to match.

## TODO for hosting

- Keep `TOKEN_ENCRYPTION_KEY` out of database backups (none are set up yet).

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
  The `availability` table is already keyed this way. Plan: when a second server
  is added, change its default from available to "not opted in", with the same
  reply as not linked; `/ogs link` or `/ogs available` there opts in.
- **Optional:** a different OGS account on one server, as an override that
  falls back to the main link (suggested by Claude, not decided).
- Leave `DISCORD_GUILD_ID` blank so commands register globally, and clear the
  test server's copies or its commands may show up twice.

- **Self-service install (user's idea, 2026-12-15).** A way on the web page for
  another Discord admin to add the bot without the user doing anything.
  Suggested by Claude, not decided: an "Add to Discord" link to Discord's own
  install page. Needs the app set to public in the Discord developer portal and
  global commands (above). Discord installs bots per server, not per channel,
  and the person needs Manage Server there. Do the per-server opt-in first.

## Ideas not yet built

**Open challenges (user's idea, 2026-12-15; approach undecided).** List open
games that anyone can pick up. Two options:

- Create them on OGS (`POST /api/v1/challenges`): anyone on OGS can accept, not
  just the Discord server. They may linger or need the websocket keepalive (see
  OGS API research), and the bot must notice when one is taken.
- Keep them in the bot: post a message with an Accept button, and send a normal
  direct challenge once a linked player clicks it. Reuses the existing code and
  leaves nothing on OGS until then. Claude suggests starting here.

**Game list (also asked for by another player, 2026-12-15).** Show open games and
games underway, the latter just as links. Sketch from Claude, not decided:

- A `/ogs games` command with two sections, Open and Underway. Checking on
  demand avoids a background poller; a pinned, self-updating message could
  come later.
- Underway comes from the `challenges` table, which already keeps `game_id`
  after acceptance. Check each with `GET /api/v1/games/{id}` (no sign-in
  needed). First confirm what `started` and `ended` look like on accepted and
  finished games, and what a game declined on OGS returns.
- The table has `channel_id` but no server ID; add one so each server lists only
  its own games. Finished games need removing or marking.
- Only covers games sent through the bot.
- Persistent board (suggested by the same player, via an LLM; sound, not
  decided): one message per server, edited in place, with its channel and
  message IDs stored. Share the rendering with `/ogs games`. Bot actions can
  trigger an edit, but accepts, declines and results on OGS need a poll every
  few minutes. Edits don't notify anyone, Discord limits edits to messages over
  an hour old more tightly, and the board must be reposted if someone deletes it.
- Scaling (user's concern): polling load follows the number of tracked games, not
  servers. 500 games every 5 minutes is about 100 requests a minute. Options:
  `/ogs games` on demand with a short cache; poll by game speed (correspondence
  hourly or slower); stop tracking stale challenges; one global request budget.
  OGS's API rate limits haven't been looked up; do that before any polling.

Other ideas:

Post game results to the channel; `/ogs cancel` command; named
custom times; challenging OGS players who aren't on the Discord server;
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
  even or OGS automatic); organizer permissions.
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
