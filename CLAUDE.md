# discord-ogs-bot: notes for Claude

User-facing docs are in README.md. This file holds project state, decisions
and the API research, so work can resume without redoing it.

## Status (as of 2026-12-16)

- First version written. Run the unit tests with `.venv/bin/python -m unittest`.
- **Running at nigiri.cc and in the user's Go community server since
  2026-12-15** (see Hosting). `/ogs status`, `/ogs link` with its confirmation
  page, and `/ogs challenge` work for real; three people have linked. A
  challenge with a custom time was accepted and played to the end on
  2026-12-16. Cancel / decline from Discord hasn't been tried yet.
- **OGS side tested for real on 2026-12-12** with `scripts/try_challenge.py`:
  sign-in, player lookup, direct challenge and cancel all work, with no code
  changes needed. Accepting on the OGS game page was seen on 2026-12-16.
- On GitHub (public, so keep private details out of this file):
  `git@github.com:Remillard/ogs-discord-bot.git`, branch `main` (SHA-1 object
  format). MIT license.
- The venv is Python 3.14.11 (Homebrew `python@3.14`). Code also works on 3.9+.

## Next steps

1. Check the log after someone linked for over a day sends or closes a
   challenge: that will be the first sign-in renewal against the real OGS.
2. Try Cancel / decline from Discord, from both sides.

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
- **nginx:** `sites-available/nigiri.cc` serves the help page at `/` from
  `/opt/ogsbot/web`, so a pull updates it, and forwards `/oauth/callback` and
  `/status` to `127.0.0.1:8080`. Access logging is off for `/oauth/callback`,
  because the URL carries the OAuth code. Everything else is 404. `sites-available/catchall` refuses the bare IP
  and unknown hostnames. Both are linked from `sites-enabled`.

Tested from outside: `/` shows the help page, `/status` answers, and
`/oauth/callback` gives 502 while the bot is stopped.

- `scripts/ogsctl` (added 2026-12-24) wraps these: status, logs [N], follow,
  up, down, restart, update. On the server it's linked from
  `/usr/local/bin/ogsctl`.
- Logs: `sudo journalctl -u ogsbot -n 50 --no-pager`
- Update: `sudo git -C /opt/ogsbot pull`, then
  `sudo /opt/ogsbot/.venv/bin/pip install -r /opt/ogsbot/requirements.txt` if
  requirements changed, then `sudo systemctl restart ogsbot`. `ogsctl update`
  does all three, and skips the restart when nothing is new.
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
  Uses one nginx rule in the `nigiri.cc` site (added 2026-12-16):
  `location = /status { proxy_pass http://127.0.0.1:8080; }`
- Availability (`/ogs available`, `/ogs unavailable`), decided by the user
  2026-12-16: one OGS link per person, but opt-in per server. The first link opts
  in on the server where `/ogs link` was run; elsewhere the player runs
  `/ogs available`, without linking again. A row in `availability` means opted in.
  Signing in again never changes it, and `everywhere` only changes servers already
  opted in to. Not opted in gives the same reply as not linked. Named to avoid
  "open" (open challenges idea) and "close" (cancel / decline).
- `/ogs unlink` deletes everything stored under the Discord ID (user's decision),
  including challenges, so the button on open ones stops working for both players.
  A test checks every table. Don't log Discord IDs or OGS names, since unlinking
  can't remove them. Entries from before 2026-12-16 have them and are left to
  age out (user's decision). To switch OGS accounts and keep prefs, run `/ogs link` again.
- Table changes go in `_MIGRATIONS` (`ogsbot/db.py`), tracked by
  `PRAGMA user_version`. `SCHEMA` is version 0 and stays as it is.
- Default game: 19x19, Japanese, live, unranked, color automatic, even game.
- Handicap (2026-12-28): even, auto or 1-9 stones, komi always automatic. The
  cap of 9 is OGS's ranked limit (its web client offers up to 36 unranked).
  Stones or Variable with a random color are refused, since Black gets the
  stones. `variable` is only offered in `/ogs open`; the acceptor must give
  `handicap` in `/ogs accept N`, and can't on other offers. No confirmation by
  the offerer (user agreed). Prefs are JSON, so no migration.
  With automatic color, OGS gives Black to the weaker player and applies the
  handicap (user has seen this in past games). **Not checked yet:** the komi
  OGS sets for a stone count sent through the bot.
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
- Cancel: `DELETE /api/v1/me/challenges/{id}` (works; the challenge and its
  game then 404).
- Decline: the same DELETE with the opponent's token. Accept:
  `POST /api/v1/me/challenges/{id}/accept` with body `{}`. Both from the web
  client source (`Notifications.tsx`, `ChallengesList.tsx`). Accept works (seen
  2026-12-29); decline not tried here.
- Pending challenges: `GET /api/v1/me/challenges` and `/me/challenges/{id}`
  (bearer token). `GET /api/v1/games/{id}` works before acceptance, without
  sign-in, with null players and `started`.
- Game states from `GET /api/v1/games/{id}` (seen 2026-12-16; the ID stays the
  same throughout):
  - Waiting: `started` and `ended` null, `black` / `white` null.
  - Underway: `started` set, `ended` null, `black` / `white` are player IDs.
  - Finished: `ended` set, `outcome` is text (seen: "Resignation"), and
    `gamedata.winner` is the winner's player ID.
  - `black_lost` and `white_lost` are both true until the game ends, so check
    `ended` first. A counted game was posted correctly as "won by 30.5 points"
    (reported 2026-12-31). Draws and annulled games not seen yet.
- The web client keeps challenges alive over its websocket
  (`challenge/keepalive`); a forum report says API-created challenges can
  linger until cancelled.
- The `/game/{id}` link works for the signed-in opponent: it offers accept and
  decline (seen 2026-12-15; accepting there works, 2026-12-16).
  Earlier, it showed an empty 19x19 board for a 9x9 challenge (the stored game was 9x9).

## TODO for hosting

- Keep `TOKEN_ENCRYPTION_KEY` out of database backups (none are set up yet).

## TODO before running on more than one Discord server

- **Optional:** a different OGS account on one server, as an override that
  falls back to the main link (suggested by Claude, not decided).
- Leave `DISCORD_GUILD_ID` blank so commands register globally, and clear the
  test server's copies or its commands may show up twice.

- **Self-service install (user's idea, 2026-12-15).** A way on the web page for
  another Discord admin to add the bot without the user doing anything.
  Suggested by Claude, not decided: an "Add to Discord" link to Discord's own
  install page. Needs the app set to public in the Discord developer portal and
  global commands (above). Discord installs bots per server, not per channel,
  and the person needs Manage Server there. The per-server opt-in is done.

## Game board (decided with the user 2026-12-24)

**Built 2026-12-24 and deployed.** The handicap options went live 2026-12-28.

- `/ogs games`: an ephemeral embed of this server's open challenges, games
  Underway (with OGS link) and challenges Waiting for an answer. Reads the
  database only. Rendering in
  `ogsbot/games.py` (pure), shared with the board (`games_embed`).
- Migration 2 adds `summary`, `state` (pending / underway), `checked_at` and
  `speed` to `challenges`. Migration 3 adds `guild_settings` (board channel and
  message, results channel); cleared on `on_guild_remove`, and a deleted channel
  is forgotten.
- `/ogs help` and `/ogs-admin help` (2027-01-02, `ogsbot/help_text.py`): private
  replies, with command lists built from the commands. The admin one and
  `/ogs-admin settings` also report permissions missing where the bot posts.
- `/ogs-admin help|board|results|off|settings` (`ogsbot/admin.py`), a separate
  top-level group: Discord hides commands by permission only at the top level.
  `guild_only` and `default_permissions(manage_guild=True)` on the `GroupCog`.
- `Boards` (`ogsbot/board.py`) edits the board from the database only: after a
  challenge is sent, closed or unlinked, and when the poller sees a change.
  Skips unchanged boards, reposts a deleted one, one lock per server.
  Both can be a text channel or a thread, including a forum post (2027-01-02,
  not tried on Discord yet). `Boards._channel` fetches and reopens archived
  threads, which discord.py doesn't cache and whose messages can't be edited.
  `channel` is optional and defaults to where the command is run, because
  Discord's picker didn't offer a forum thread (seen 2027-01-02). Also
  posts results, with no pings. `/ogs challenge` is refused in the board
  channel; setting the board warns if @everyone can post there.
- `GamePoller` (`ogsbot/poller.py`): one asyncio task, every `TICK` (5 s),
  checks the most overdue games within `CHECKS_PER_MINUTE` (60, all servers
  together), `CHECKS_AT_ONCE` (4). Intervals in `games.check_interval`: live
  1 min, correspondence game 30 min, correspondence challenge 10 min, any
  challenge older than a day hourly. A 429 pauses it, 60 s doubling to 15 min.
  Logs a backlog at most every 10 min. Waits for Discord's ready first.
- A check: pending is `GET /me/challenges/{id}` with the challenger's token
  (which also renews sign-ins). On 404, `GET /games/{id}`: started means
  underway, otherwise declined or cancelled and the row is deleted. Underway is
  `GET /games/{id}` only. Finished: result posted, row deleted. Failures keep
  the state and wait the usual interval.
- Game lists say e.g. "19×19 live (20m+5x30s), Japanese, unranked, automatic
  colors". A fixed color names the sender ("@alice plays White"; "you play" in
  private replies): `challenger_color` is always the sender's, and for an open
  challenge that's whoever offered it (user's wording choice, 2026-12-24).
- Seen on OGS 2026-12-24 (try_challenge.py `--cancel`): `/me/challenges/{id}`
  is found while open and 404 after cancelling; `GET /games/{id}` is then 404
  too (the waiting game is deleted). A decline by the opponent not tried yet.
  Winner: `gamedata.winner` (seen), with top-level `winner` as a fallback.

- Open challenges (`ogsbot/open_challenges.py`, migration 4 `open_challenges`):
  `/ogs open [options]` posts a one-line offer with a number; `/ogs withdraw N` takes it back.
  No buttons (user's choice, 2026-12-24: the board has the details). The first
  offers had Accept / Withdraw buttons; `OpenButton` stays registered for them,
  and closing an offer removes its buttons. `/ogs accept N` or the button: `take_open` closes it
  before any await (one taker), then the bot sends a direct challenge from the
  offerer's account and accepts it with the acceptor's token. If sending fails
  the offer is put back; if accepting fails it stays a normal pending challenge
  with the Cancel / decline button. Max 3 per person per server; the poller
  withdraws them after a day (a week for correspondence). Not allowed in the
  board channel. Unlink deletes them.
- Open challenge numbers (migration 5, 2026-12-31): `number` is per server and
  the smallest free one; `open_id` stays internal (database key, old buttons,
  logs). A closed offer (taken, withdrawn, expired) keeps its row, with
  `closed_at` set, and holds its number for an hour (`OPEN_NUMBER_HOLD`, picked
  by Claude), so a stale message can't accept a different game. The poller then
  deletes it. Unlink deletes closed rows too, which frees their numbers at once.
- Tried for real 2026-12-29 with two accounts: a Variable offer accepted as an
  even game started on OGS (handicap 0, AGA rules, automatic komi 7.5).
  Variable with stones not tried yet. The same game was listed as Underway with
  its link, and its result (a resignation) was posted automatically.

**Decided:**
- Admin setup by slash commands with `default_permissions(manage_guild=True)`,
  not the web page. The web page stays for OAuth only.
- A board channel per server, holding one message that the bot edits in place.
  Admins should make it a channel only the bot can post in; the bot warns otherwise.
- Results go to a separate channel per server (e.g. a share-your-games channel),
  as their own messages.
- Discord has no tables: lists in an embed, players as mentions (no pings).
- Open challenges stay inside the bot: a member publishes one, it gets a number,
  and `/ogs accept N` (no button) makes the bot send the direct
  challenge from the publisher and accept it with the acceptor's token
  (`POST /me/challenges/{id}/accept`).
- One asyncio poller task, not threads. Interval per game by state and speed:
  see `games.check_interval`. A global request budget and
  back-off on 429. The OGS realtime socket is a later option. OGS rate limits
  still not looked up.

**Next step:** try a Variable open challenge with stones (note the komi OGS
sets).

## Ideas not yet built

`/ogs cancel` command; named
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
  a shared service; explicit komi in `build_challenge` (today only
  OGS automatic); organizer permissions.
- Pairing engine as pure Python with no Discord or OGS calls, so it can be
  tested with simulated events (weighted matching, e.g. `networkx`).
- Pairings start as an organizer-only draft, get edited, then are published.
- Results: poll `GET /api/v1/games/{id}`, with organizer override. Depends on
  the game states in OGS API research.
- Check first whether OGS's own tournaments already cover enough of this.
- Auto-sending a game needs at least one linked player. Joining must say that
  the bot will send games from the player's account and show their OGS name.
- OGS sign-ins last 30 days, so long correspondence events need scheduled
  token refresh.

Open questions: live rounds or correspondence; handicap or even games; whether
every player must link OGS; who can organize (a role, or Manage Server).
