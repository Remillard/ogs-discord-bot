# discord-ogs-bot

A Discord bot that sends Go challenges on [online-go.com](https://online-go.com)
(OGS) between players in a Discord server. Games are played on OGS itself; the
bot only sets them up.

## How it works

1. Each player runs `/ogs link` once, signs in to OGS and confirms the link.
   That gives the bot permission to send challenges from their account, and
   tells it their OGS username, so nobody has to type it (or claim someone
   else's).
2. Players can set their usual game with `/ogs prefs`: board size, rules
   (which also decide scoring), time control, ranked, color and handicap.
3. `/ogs challenge @someone` sends a challenge on OGS from you to them, using
   your preferences plus anything you override in the command. The bot posts
   the challenge in the channel with a link and a Cancel / decline button.
4. The other player accepts on OGS.

## Commands

| Command | What it does |
|---|---|
| `/ogs help` | Show how to get started, and every command |
| `/ogs link` | Sign in to OGS and link your account (private reply) |
| `/ogs unlink` | Unlink, and delete everything saved about you |
| `/ogs status` | Show your linked account, default game and availability |
| `/ogs available [everywhere]` | Let people on this server challenge you |
| `/ogs unavailable [everywhere]` | Stop people on this server challenging you |
| `/ogs prefs [options]` | Show or change your default game |
| `/ogs challenge @player [options]` | Challenge a linked player |
| `/ogs open [options]` | Offer a game anyone on this server can accept |
| `/ogs accept N [handicap]` | Accept open challenge number N, picking the handicap if it's variable |
| `/ogs withdraw N` | Withdraw your open challenge number N |
| `/ogs games` | List open challenges, games underway and challenges waiting for an answer, on this server |

Server admins (Manage Server) also get:

| Command | What it does |
|---|---|
| `/ogs-admin help` | Show setup steps, current settings and missing permissions |
| `/ogs-admin board [#channel]` | Post the game board in a channel or thread and keep it up to date |
| `/ogs-admin results [#channel]` | Post game results in a channel or thread, such as a forum post |
| `/ogs-admin off board\|results` | Turn either off |
| `/ogs-admin settings` | Show the channels in use and any missing permissions |

Without a channel, `board` and `results` use the channel or thread they're run
in. For a thread or forum post, run them there, since Discord's channel list may
not offer it.

`handicap` is an even game, automatic by rank, or 1 to 9 stones, which go to
Black. Stones can't be combined with a random color. `/ogs open` also has
Variable, which leaves the handicap to whoever accepts.

Time control presets live in `ogsbot/settings.py` (`TIME_CONTROLS`):
blitz, rapid, live and correspondence. Times are in seconds.

For anything else, type it in `custom_time`, with a unit (d, h, m or s) on
every time:

| Type | For |
|---|---|
| `30m+10s` | Fischer: 30 minutes, plus 10 seconds per move |
| `30m+10s max 45m` | The same, with the clock capped at 45 minutes |
| `20m+5x30s` | Byo-yomi: 20 minutes, then 5 periods of 30 seconds |
| `20m+10m/25` | Canadian: 20 minutes, then 25 stones per 10 minutes |

Without a `max`, Fischer time is capped at double the main time, since OGS needs
a cap. A custom time set in `/ogs prefs` is saved and becomes your default. It
stays saved if you switch to a preset, and choosing **Custom** brings it back.
One typed in `/ogs challenge` is for that game only.

Help for players is in `web/index.html`, a single static page. It shows whether
the bot is online by asking `/status`, which the web server in front must forward
to the bot. "Online" means connected to Discord; it doesn't check OGS. The tests check
that it lists every command, option and preset.

## Setup

### 1. Discord application

1. In the [Discord Developer Portal](https://discord.com/developers/applications),
   create an application and add a bot. Copy its token.
2. Invite it to your server with the `bot` and `applications.commands` scopes.
   It needs Send Messages and Use Application Commands; no privileged intents.

### 2. OGS application

1. Go to <https://online-go.com/oauth2/applications/> and register an app:
   client type **confidential**, grant type **authorization code**.
2. Add your redirect URI (see below). Copy the client ID and secret; the
   secret is only shown once.

**About the redirect URI:** after signing in, each player's own browser is sent
there, so it has to be reachable by them. `http://localhost:8080/oauth/callback`
only works when the person signing in is on the machine running the bot,
which is fine for your own testing. For other players, the bot needs a public
https address: a host, or a tunnel to your machine (for example Cloudflare
Tunnel or ngrok) pointing at `WEB_PORT`.

### 3. Run it

Requires Python 3.9 or newer (developed on 3.14).

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env    # then fill it in
.venv/bin/python -m ogsbot
```

Set `DISCORD_GUILD_ID` to your server's ID while testing so the commands show
up right away; global commands can take a while to appear.

The commands are registered as Discord slash commands, so Discord itself
prompts for each option as you type: a member picker for the opponent, menus
for size, rules, time control, color and handicap, and a short description of
each option.

## Behavior notes

**Checks before a challenge.** `/ogs challenge` stops with a private reply,
and contacts OGS only if all of these pass:

- you picked yourself or a bot: "Pick another player to challenge."
- you haven't linked: "Link your OGS account first with `/ogs link`."
- the opponent hasn't linked, or hasn't opted in on this server: "NAME can't be
  challenged on this server yet. They need to run `/ogs link`, or `/ogs
  available` here if they've already linked." It's the same reply for both, so it
  doesn't reveal a link made on another server. The opponent is not notified.
- the opponent is unavailable: "NAME isn't taking challenges on this server
  right now."
- your OGS sign-in expired and couldn't be renewed: asks you to run
  `/ogs link` again.

- you sent a challenge less than 30 seconds ago: says how long to wait. Change
  it with `CHALLENGE_COOLDOWN` in `ogsbot/settings.py`. A challenge that OGS
  rejects doesn't count, and a bot restart clears it.

**Availability.** One link works on every server, but a player can only be
challenged where they've opted in: the server where they first ran `/ogs link`,
and any other where they run `/ogs available`. `/ogs unavailable` turns
challenges off again on a server. With `everywhere`, both commands also change the
other servers where the player has opted in, but never opt them in on new ones.
Being unavailable only blocks new incoming challenges through the bot.

**Unlinking.** `/ogs unlink` deletes everything stored under the person's Discord
ID: their OGS account and tokens, default game, availability, unfinished sign-ins
and all challenges they're part of. It also asks OGS to revoke the bot's access.
Open challenges stay open on OGS, but their Cancel / decline button stops working
for both players. Messages already in Discord stay. To switch OGS accounts and
keep the other settings, run `/ogs link` again instead.

**Database updates.** The bot updates its SQLite tables at startup
(`_MIGRATIONS` in `ogsbot/db.py`). Copy the database file first if you may want to
go back, since older versions can't use an updated one. When updating from a
version without per-server opt-in, keep `DISCORD_GUILD_ID` set for the first
start: players who are already linked are opted in on that server.

**Confirming a link.** After signing in to OGS, a page shows the OGS and Discord
accounts and asks for a click before anything is saved. That way, someone who
opens another person's sign-in link can see whose Discord account it is for, and
cancel. The page works for 10 minutes; a bot restart also ends it.

**Sign-ins.** OGS access and refresh tokens last 30 days. The bot renews a
player's sign-in when they send or close a challenge, at most about once a day,
so anyone who does that at least once a month stays linked. After 30 days
without it, they're asked to link again. Others can still challenge them either
way.

**Token storage.** The bot never sees OGS passwords. It stores each player's
OGS tokens in its SQLite database, as plain text unless `TOKEN_ENCRYPTION_KEY`
is set (see `.env.example`). Turn that on before hosting the bot for others.

**Whose access is used.** Challenges are sent from the challenger's OGS account.
The opponent's link tells the bot their OGS player ID, and their access is used
only if they press Cancel / decline.

**The Cancel / decline button** on a posted challenge works for both players,
each through their own OGS account, and updates the message to say what
happened. It keeps working after the bot restarts. The message doesn't update by
itself when a challenge is accepted or closed on OGS.

## Check the OGS API first

Before going through Discord, confirm that OGS accepts challenges from this
setup with `scripts/try_challenge.py`:

```sh
.venv/bin/python scripts/try_challenge.py login
.venv/bin/python scripts/try_challenge.py challenge FRIENDS_OGS_NAME --dry-run
.venv/bin/python scripts/try_challenge.py challenge FRIENDS_OGS_NAME --cancel
```

The last one sends a real 9×9 unranked correspondence challenge and cancels it
straight away. Drop `--cancel` to leave it for them to accept.

## Tests

```sh
.venv/bin/python -m unittest
```

## Known unknowns

The OGS REST API reference wasn't readable when this was written, so the
challenge request follows what the OGS web client sends (its source on
GitHub). Things to confirm with the test script:

- that the API accepts an OAuth bearer token for creating challenges;
- the exact reply (the code expects `challenge` and `game` fields);
- whether OGS changes the time control "speed" itself;
- whether the game page link works before the challenge is accepted.

## Ideas for later

- Post the result in the channel when a game ends.
- A `/ogs cancel` command, for when the challenge message is hard to find.
- Several named custom time controls per player.
- Challenging OGS players who aren't on the Discord server.
