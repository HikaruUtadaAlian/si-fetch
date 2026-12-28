#!/usr/bin/env python3
"""Tiny client for the Kimi WebBridge local daemon (127.0.0.1:10086).

Usage:
    python3 kb.py <action> '<json args>' [session]
    python3 kb.py eval '(() => document.title)()'
    python3 kb.py nav https://example.com
"""
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:10086/command"
SESSION = "sifetch-probe"


def call(action: str, args: dict, session: str = SESSION, timeout: int = 120):
    body = json.dumps({"action": action, "args": args, "session": session}).encode()
    req = urllib.request.Request(BASE, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    action = sys.argv[1]
    raw = sys.argv[2] if len(sys.argv) > 2 else "{}"
    if action == "eval":
        args = {"code": raw}
    elif action == "nav":
        args = {"url": raw, "newTab": True, "group_title": "文献 SI 验证"}
    else:
        try:
            args = json.loads(raw)
        except json.JSONDecodeError:
            args = {"text": raw}
    sess = sys.argv[3] if len(sys.argv) > 3 else SESSION
    out = call(action, args, sess)
    print(json.dumps(out, ensure_ascii=False)[:4000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
