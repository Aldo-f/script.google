#!/usr/bin/env python3
"""Uptime check: exit 1 + optional Telegram/mail alert when /health fails.

Usage (cron, every 5 min):
  GLEANER_HEALTH_URL=https://gleaner.usful.be/health \
  TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python3 scripts/health_check.py
Alert contains no user data, only status + version.
"""
import os
import sys

import httpx

URL = os.getenv("GLEANER_HEALTH_URL", "http://localhost:8000/health")


def main() -> int:
    try:
        r = httpx.get(URL, timeout=15)
        ok = r.status_code == 200 and r.json().get("status") == "ok"
        detail = f"{r.status_code} {r.json().get('version', '')}"
    except Exception as exc:
        ok, detail = False, type(exc).__name__
    print(f"{'OK' if ok else 'FAIL'} {URL} {detail}")
    if ok:
        return 0
    token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if token and chat:
        try:
            httpx.post(f"https://api.telegram.org/bot{token}/sendMessage",
                       json={"chat_id": chat,
                             "text": f"Gleaner health FAIL ({detail})"},
                       timeout=10)
        except Exception:
            pass
    return 1


if __name__ == "__main__":
    sys.exit(main())
