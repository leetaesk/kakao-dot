#!/usr/bin/env python3
"""kakao-dot collector.

Tails `kakaocli sync --follow` (silent DB read — no windows, no read-marking),
pre-filters messages by cheap rules, appends the selected ones to an inbox
JSONL file, and optionally fires a macOS notification. A separate reporter
(e.g. an LLM reading report.py output) turns the inbox into a summary.

Run:  python3 collector.py [--config config.json]
Stop: Ctrl-C (or launchd stop).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent


def expand(p: str) -> str:
    return os.path.expanduser(p)


def log(cfg, msg: str) -> None:
    line = f"{datetime.now(timezone.utc).isoformat()} {msg}"
    print(line, flush=True)
    lp = cfg.get("log")
    if lp:
        try:
            with open(expand(lp), "a") as f:
                f.write(line + "\n")
        except OSError:
            pass


def load_config(path: str) -> dict:
    with open(path) as f:
        cfg = json.load(f)
    with open(expand(cfg["key_file"])) as f:
        cfg["_key"] = f.read().strip()
    return cfg


def load_state(cfg) -> dict:
    try:
        with open(expand(cfg["state"])) as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return {"seen_ids": []}


def save_state(cfg, state: dict) -> None:
    # keep seen_ids bounded
    state["seen_ids"] = state.get("seen_ids", [])[-5000:]
    tmp = expand(cfg["state"]) + ".tmp"
    with open(tmp, "w") as f:
        json.dump(state, f)
    os.replace(tmp, expand(cfg["state"]))


def kakaocli_json(cfg, args: list[str]):
    """Run a kakaocli read command with the key and parse JSON."""
    cmd = [cfg["kakaocli_bin"], *args, "--json", "--key", cfg["_key"]]
    out = subprocess.run(cmd, capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"kakaocli {args} failed: {out.stderr.strip()[:200]}")
    return json.loads(out.stdout or "[]")


def build_chat_map(cfg) -> dict:
    """chat_id -> {name, type}."""
    m = {}
    try:
        for c in kakaocli_json(cfg, ["chats", "--limit", "500"]):
            m[c["id"]] = {"name": c.get("display_name") or "(unknown)", "type": c.get("type", "unknown")}
    except Exception as e:  # noqa: BLE001
        log(cfg, f"chat map refresh failed: {e}")
    return m


def notify(title: str, body: str) -> None:
    title = title.replace('"', "'")[:120]
    body = body.replace('"', "'").replace("\n", " ")[:180]
    try:
        subprocess.run(
            ["osascript", "-e", f'display notification "{body}" with title "{title}"'],
            capture_output=True,
        )
    except OSError:
        pass


def classify(msg: dict, chat: dict, rules: dict) -> str | None:
    """Return a label if the message should reach the inbox, else None.

    Ignore rules always win (highest priority). After that, strong signals
    (rooms/senders/keywords/mention) get a specific label. If
    `catch_all_except_ignore` is set, everything else passes as "candidate"
    so a downstream reader (an LLM) can judge importance itself.
    """
    name = chat.get("name", "")
    text = msg.get("text") or ""
    sender = msg.get("sender") or ""
    cid = msg.get("chat_id")
    # ignore by exact chat_id (for openchats/groups whose name isn't in the DB)
    if cid is not None and cid in rules.get("ignore_room_ids", []):
        return None
    for ig in rules.get("ignore_rooms", []):
        if ig and ig in name:
            return None
    for ic in rules.get("important_rooms", []):
        if ic and ic in name:
            return f"room:{ic}"
    for s in rules.get("important_senders", []):
        if s and s in sender:
            return f"sender:{s}"
    for kw in rules.get("keywords", []):
        if kw and kw in text:
            return f"keyword:{kw}"
    if rules.get("direct_is_important") and chat.get("type") == "direct":
        return "direct"
    if rules.get("group_mention_is_important") and ("@" in text):
        return "mention"
    if rules.get("catch_all_except_ignore"):
        return "candidate"
    return None


def is_strong(matched: str | None) -> bool:
    """A strong signal is worth a desktop notification; 'candidate' is not."""
    return bool(matched) and matched != "candidate"


def process_line(cfg, state, chat_map, raw: str) -> dict:
    try:
        msg = json.loads(raw)
    except json.JSONDecodeError:
        return chat_map
    if "chat_id" not in msg or msg.get("is_from_me"):
        return chat_map
    mid = msg.get("id")
    if mid in state.get("seen_ids", []):
        return chat_map

    cid = msg["chat_id"]
    if cid not in chat_map:
        chat_map = build_chat_map(cfg)
    chat = chat_map.get(cid, {"name": "(unknown)", "type": "unknown"})

    matched = classify(msg, chat, cfg["rules"])
    state.setdefault("seen_ids", []).append(mid)
    if not matched:
        return chat_map

    record = {
        "id": mid,
        "chat": chat["name"],
        "chat_id": cid,
        "chat_type": chat["type"],
        "sender": msg.get("sender"),
        "text": msg.get("text"),
        "type": msg.get("type"),
        "timestamp": msg.get("timestamp"),
        "matched_rule": matched,
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "reported": False,
    }
    with open(expand(cfg["inbox"]), "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")
    log(cfg, f"IMPORTANT [{matched}] {chat['name']} / {msg.get('sender')}")
    if cfg.get("notify") and is_strong(matched):
        preview = (msg.get("text") or f"[{msg.get('type')}]")[:120]
        notify(f"📨 {chat['name']} · {msg.get('sender')}", preview)
    return chat_map


def catchup(cfg, state, chat_map) -> None:
    """On start, pull recent messages from important chats to cover downtime."""
    win = cfg.get("catchup_window")
    chats = cfg["rules"].get("important_rooms", [])
    if not win or not chats:
        return
    for ic in chats:
        try:
            msgs = kakaocli_json(cfg, ["messages", "--chat", ic, "--since", win, "--limit", "100"])
        except Exception as e:  # noqa: BLE001
            log(cfg, f"catchup {ic} failed: {e}")
            continue
        for msg in msgs:
            process_line(cfg, state, chat_map, json.dumps(msg))
    save_state(cfg, state)


def run(cfg) -> None:
    state = load_state(cfg)
    chat_map = build_chat_map(cfg)
    log(cfg, f"collector start — {len(chat_map)} chats, rules={cfg['rules']}")
    catchup(cfg, state, chat_map)

    backoff = 2
    while True:
        cmd = [cfg["kakaocli_bin"], "sync", "--follow",
               "--interval", str(cfg.get("poll_interval", 2)),
               "--key", cfg["_key"]]
        log(cfg, "launching kakaocli sync --follow")
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        except OSError as e:
            log(cfg, f"spawn failed: {e}; retry in {backoff}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, 60)
            continue
        backoff = 2
        last_save = time.time()
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                raw = raw.strip()
                if not raw or not raw.startswith("{"):
                    continue
                chat_map = process_line(cfg, state, chat_map, raw)
                if time.time() - last_save > 10:
                    save_state(cfg, state)
                    last_save = time.time()
        except KeyboardInterrupt:
            proc.terminate()
            save_state(cfg, state)
            log(cfg, "collector stopped (SIGINT)")
            return
        finally:
            save_state(cfg, state)
        code = proc.wait()
        log(cfg, f"sync exited (code={code}); relaunch in {backoff}s")
        time.sleep(backoff)
        backoff = min(backoff * 2, 60)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(HERE / "config.json"))
    args = ap.parse_args()
    cfg = load_config(args.config)
    for key in ("inbox", "state", "log"):
        Path(expand(cfg[key])).parent.mkdir(parents=True, exist_ok=True)
    try:
        run(cfg)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
