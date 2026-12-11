# kakao-dot

Silently watch your **local** KakaoTalk database on macOS, pick out the messages
worth your attention, and queue them for an LLM (or any reader) to summarize —
like a smart inbox for KakaoTalk.

It reads the encrypted local DB **read-only**: no windows pop up, and messages are
**never marked as read** (unlike UI-automation approaches). It only reads *your own*
Mac's KakaoTalk data, for your own use.

```
kakaocli sync --follow        (silent DB tail, NDJSON)
   -> collector.py            filter (ignore / rooms / senders / keywords / mention
                               / catch-all) -> inbox.jsonl + macOS notification
   -> report.py               a reader (an LLM, a script) reads the inbox,
                               judges & summarizes, marks them reported
```

## How it works

KakaoTalk for Mac stores messages in a local **SQLCipher-encrypted SQLite** DB.
[`kakaocli`](https://github.com/silver-flight-group/kakaocli) decrypts and reads it
given the right key. kakao-dot is a thin pipeline **on top of** kakaocli — it does not
contain or modify kakaocli; it just calls the `kakaocli` binary.

- **`collector.py`** tails `kakaocli sync --follow`, applies cheap filter rules, and
  appends selected messages to `inbox.jsonl`. Strong signals (a configured room/sender,
  a keyword, an @mention) also fire a macOS notification.
- **`report.py`** prints the unreported inbox entries as JSON and can mark them reported.
  Point any reader at it — an LLM for smart triage, or your own script.

## Requirements

- macOS, with **KakaoTalk for Mac installed and logged in** (the app must be running so
  new messages land in the local DB; its window does not need to be open).
- [`kakaocli`](https://github.com/silver-flight-group/kakaocli) installed, and its
  **SQLCipher key** for your account. See kakaocli's docs for obtaining the key
  (it is derived from your numeric Kakao user id + this device's UUID).
- **Full Disk Access** for the process that reads the DB (see below).
- Python 3.11+.

> This tool reads your own local KakaoTalk data. Use it only on an account and device
> you own. Respect the privacy of everyone in your chats — the inbox contains their
> messages. `config.json`, logs, and the inbox are gitignored for that reason.

## Setup

```bash
# 1. install kakaocli and get your key (see kakaocli docs), then store it:
mkdir -p ~/.kakao-dot && chmod 700 ~/.kakao-dot
printf '%s' '<YOUR_SQLCIPHER_KEY_HEX>' > ~/.kakao-dot/key.txt && chmod 600 ~/.kakao-dot/key.txt

# 2. create your config from the example:
cp config.example.json config.json
#    edit config.json -> rules (see below)

# 3. test in the foreground (Ctrl-C to stop):
python3 collector.py
```

## Filter rules (`config.json` -> `rules`)

Checked in this order; **ignore always wins**:

| rule | effect |
|---|---|
| `ignore_room_ids` | ignore these exact numeric `chat_id`s. Use for openchats / untitled groups whose name isn't in the DB. |
| `ignore_rooms` | ignore rooms whose name contains this text (substring). |
| `important_rooms` | always keep rooms whose name contains this text. |
| `important_senders` | always keep messages from these senders. |
| `keywords` | keep messages whose text contains any of these words. |
| `direct_is_important` | `true` -> keep all 1:1 messages. |
| `group_mention_is_important` | `true` -> keep messages containing `@` (a mention). |
| `catch_all_except_ignore` | `true` -> keep **everything not ignored** as a `candidate`, so a downstream LLM can judge importance itself. Candidates are collected silently (no notification); only strong signals above notify. |

> **Room names:** KakaoTalk's DB does **not** store names for openchats or untitled
> group rooms — they read as `(unknown)`, so `ignore_rooms`/`important_rooms` (name-based)
> can't target them. Use `ignore_room_ids` with the numeric `chat_id` instead. Only 1:1
> chats and rooms given an explicit title have readable names.

Two ways to use it:

- **Rule-based:** set `catch_all_except_ignore: false` and curate
  rooms/senders/keywords — only strong matches reach the inbox.
- **LLM-judged (recommended):** set `catch_all_except_ignore: true` — everything except
  ignored rooms flows to the inbox, and your reader (an LLM) decides what actually
  matters. Still ignore the noisy rooms (ads, bots, high-traffic openchats) up front.

After editing, restart the collector (see below).

## Always-on (launchd)

```bash
# edit the plist first: set ProgramArguments to your python path + this repo path
cp com.kakao-dot.collector.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.kakao-dot.collector.plist
launchctl enable  gui/$(id -u)/com.kakao-dot.collector

# status / restart / stop
launchctl print    gui/$(id -u)/com.kakao-dot.collector | grep -E 'state|pid'
launchctl kickstart -k gui/$(id -u)/com.kakao-dot.collector
launchctl bootout  gui/$(id -u)/com.kakao-dot.collector
```

### Full Disk Access (required for launchd)

A launchd-spawned process does **not** inherit your Terminal's Full Disk Access. Grant
FDA to the **exact python binary** named in the plist's `ProgramArguments[0]`, or you'll
get `Operation not permitted` (can't read the script) or `file is not a database`
(can't decrypt).

System Settings -> Privacy & Security -> **Full Disk Access** -> add that binary and
toggle it on. Find the real path with `readlink -f /opt/homebrew/bin/python3`.

> **Homebrew python upgrades** change that versioned path and break both the FDA grant
> and the plist. After an upgrade, update `ProgramArguments[0]`, re-add the new binary to
> FDA, and reinstall the agent.

## Reading the inbox

```bash
python3 report.py            # unreported entries as JSON
python3 report.py --count    # how many are unread
python3 report.py --mark <id> <id> ...   # mark reported
python3 report.py --mark-all
```

A typical LLM loop: read `report.py` output every few hours, summarize what matters,
then `report.py --mark` the ones you reported so they don't repeat.

## Not affiliated with Kakao

kakao-dot is an unofficial personal tool and is not affiliated with or endorsed by Kakao.
"KakaoTalk" is a trademark of its respective owner.
