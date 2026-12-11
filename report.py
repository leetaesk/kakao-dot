#!/usr/bin/env python3
"""kakao-dot reporter helper.

- `python3 report.py`            → print unreported inbox entries as a JSON array.
- `python3 report.py --count`    → number of unreported entries.
- `python3 report.py --mark ID…` → mark those ids reported.
- `python3 report.py --mark-all` → mark every entry reported.

Typical flow: a reader (an LLM, a script) reads the JSON from `report.py`,
judges/summarizes the important ones, then calls `report.py --mark <ids>` so
they aren't reported twice.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent


def expand(p: str) -> str:
    return os.path.expanduser(p)


def inbox_path() -> str:
    with open(HERE / "config.json") as f:
        cfg = json.load(f)
    return expand(cfg["inbox"])


def read_all(path: str) -> list[dict]:
    rows = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    except FileNotFoundError:
        pass
    return rows


def write_all(path: str, rows: list[dict]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--count", action="store_true")
    ap.add_argument("--mark", nargs="*", type=int)
    ap.add_argument("--mark-all", action="store_true")
    args = ap.parse_args()

    path = inbox_path()
    rows = read_all(path)

    if args.mark or args.mark_all:
        ids = set(args.mark or [])
        n = 0
        for r in rows:
            if args.mark_all or r.get("id") in ids:
                if not r.get("reported"):
                    r["reported"] = True
                    n += 1
        write_all(path, rows)
        print(f"marked {n} reported")
        return

    pending = [r for r in rows if not r.get("reported")]
    if args.count:
        print(len(pending))
        return
    print(json.dumps(pending, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
