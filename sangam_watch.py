#!/usr/bin/env python3
"""
Watch Sangam Cinemas (Kilpauk, Chennai) on District for a showtime to open.

Checks every second and alerts when a matching show has seats on sale:
  * on a computer: beep + desktop notification + opens the booking page
  * anywhere (e.g. GitHub Actions): push notification to your phone via ntfy,
    if the NTFY_TOPIC environment variable is set

Usage examples:
    python sangam_watch.py                                   # 17 Dec, 9:25 AM, big Sangam screen
    python sangam_watch.py --screen ""                       # any screen
    python sangam_watch.py --date 2026-12-18 --lang tamil
    python sangam_watch.py --interval 2 --max-minutes 340

Only needs Python 3 (no extra packages).
"""

import argparse
import json
import os
import platform
import random
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
MOVIE_ID = 176735  # Avengers: Doomsday on District
CINEMA_PAGE = (
    "https://www.district.in/movies/"
    "sangam-cinemas-4k-rgb-laser-dolby-atmos-64ch-couple-sofa-kilpauk-chennai-CD1037033"
)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-IN,en;q=0.9",
    "Cache-Control": "no-cache",
}
NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.DOTALL)
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
IN_CLOUD = bool(os.environ.get("GITHUB_ACTIONS"))


def now_ist():
    return datetime.now(IST)


def fetch_sessions(date):
    """Return (sessions, mid_to_content_id) for Sangam on the given date."""
    url = f"{CINEMA_PAGE}?fromdate={date}&_={int(time.time() * 1000)}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=10) as resp:
        html = resp.read().decode("utf-8", errors="replace")

    m = NEXT_DATA_RE.search(html)
    if not m:
        raise ValueError("page layout changed or blocked (no __NEXT_DATA__ found)")
    data = json.loads(m.group(1))
    server_state = data["props"]["pageProps"]["data"].get("serverState") or {}
    if not server_state:
        return [], {}
    cinema = next(iter(server_state.values()))
    mid_to_content = {
        mv.get("id"): mv.get("contentId")
        for mv in (cinema.get("meta") or {}).get("movies") or []
    }
    sessions = (cinema.get("pageData") or {}).get("sessions") or []
    return sessions, mid_to_content


def matching(sessions, mid_to_content, args):
    out = []
    for s in sessions:
        if mid_to_content.get(s.get("mid")) != MOVIE_ID:
            continue
        if not str(s.get("showTimeLocal", "")).startswith(f"{args.date}T{args.time}"):
            continue
        if args.lang and args.lang.lower() not in str(s.get("lang", "")).lower():
            continue
        if args.screen and args.screen.lower() not in str(s.get("audi", "")).lower():
            continue
        out.append(s)
    return out


def describe(s):
    return (
        f"{s.get('showTimeText')} {s.get('lang')} {s.get('scrnFmt')} "
        f"@ {s.get('audi')} - seats {s.get('avail')}/{s.get('total')}"
    )


def push(title, message, url=None, priority="urgent", tags="rotating_light"):
    """Send a phone notification through ntfy.sh (if NTFY_TOPIC is set)."""
    if not NTFY_TOPIC:
        return
    headers = {"Title": title, "Priority": priority, "Tags": tags}
    if url:
        headers["Click"] = url
        headers["Actions"] = f"view, Book now, {url}"
    try:
        req = urllib.request.Request(
            f"https://ntfy.sh/{NTFY_TOPIC}", data=message.encode("utf-8"),
            headers=headers, method="POST")
        urllib.request.urlopen(req, timeout=10).read()
    except Exception as e:
        print(f"(ntfy push failed: {e})")


PUSHOVER_USER = os.environ.get("PUSHOVER_USER", "").strip()
PUSHOVER_TOKEN = os.environ.get("PUSHOVER_TOKEN", "").strip()
CALLMEBOT_USER = os.environ.get("CALLMEBOT_USER", "").strip()  # Telegram @username


def pushover_emergency(title, message, url):
    """Pushover emergency alert: rings every 30 s until you tap Acknowledge."""
    if not (PUSHOVER_USER and PUSHOVER_TOKEN):
        return
    body = urllib.parse.urlencode({
        "token": PUSHOVER_TOKEN, "user": PUSHOVER_USER,
        "title": title, "message": message,
        "priority": 2, "retry": 30, "expire": 1800,
        "url": url, "url_title": "Book now", "sound": "persistent",
    }).encode()
    try:
        urllib.request.urlopen(
            urllib.request.Request("https://api.pushover.net/1/messages.json", data=body),
            timeout=10).read()
    except Exception as e:
        print(f"(pushover failed: {e})")


def telegram_call(text):
    """Free Telegram voice call via CallMeBot that reads the message aloud."""
    if not CALLMEBOT_USER:
        return
    q = urllib.parse.urlencode({"user": CALLMEBOT_USER, "text": text,
                                "lang": "en-GB-Standard-B", "rpt": 3})
    try:
        urllib.request.urlopen(f"https://api.callmebot.com/start.php?{q}", timeout=30).read()
    except Exception as e:
        print(f"(telegram call failed: {e})")


def big_alert(title, message, url):
    """Everything loud at once: Pushover emergency, Telegram call, ntfy pushes."""
    pushover_emergency(title, message, url)
    telegram_call("Sangam nine twenty five show is open. Book now.")
    for _ in range(3):
        push(title, message, url)
        time.sleep(2)


def local_alert(title, message, url):
    if IN_CLOUD:
        return
    print("\a", end="", flush=True)
    system = platform.system()
    try:
        if system == "Windows":
            import winsound
            for _ in range(5):
                winsound.Beep(1500, 300)
                time.sleep(0.1)
        elif system == "Darwin":
            subprocess.Popen(["osascript", "-e",
                              f'display notification "{message}" with title "{title}" sound name "Glass"'])
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"])
        else:
            subprocess.Popen(["notify-send", title, message])
    except Exception:
        pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main():
    p = argparse.ArgumentParser(description="Watch a Sangam Cinemas show on District")
    p.add_argument("--date", default="2026-12-17", help="show date YYYY-MM-DD (default 2026-12-17)")
    p.add_argument("--time", default="09:25", help="show time, 24h HH:MM (default 09:25)")
    p.add_argument("--lang", default="", help="filter: english / tamil / hindi / telugu")
    p.add_argument("--screen", default="sangam",
                   help='screen name filter: sangam / padmam / lounge, or "" for any (default sangam)')
    p.add_argument("--interval", type=float, default=1.0, help="seconds between checks (default 1)")
    p.add_argument("--max-minutes", type=float, default=0, help="stop after this many minutes (0 = never)")
    p.add_argument("--test-push", action="store_true", help="send a quiet test notification at start")
    p.add_argument("--test-alarm", action="store_true",
                   help="fire the full loud alert once at start (Pushover, Telegram call, ntfy)")
    args = p.parse_args()

    booking_url = f"{CINEMA_PAGE}?fromdate={args.date}"
    show_at = datetime.strptime(f"{args.date} {args.time}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    deadline = time.time() + args.max_minutes * 60 if args.max_minutes else None

    label = (f"Avengers: Doomsday at Sangam, {args.date} {args.time}"
             f"{' | lang=' + args.lang if args.lang else ''}"
             f"{' | screen=' + args.screen if args.screen else ''}")
    print(f"Watching {label}")
    print(f"Checking every {args.interval}s. Ctrl+C to stop.\n", flush=True)

    first_ok = True
    alerted = set()
    last_state = None
    backoff = 0
    consecutive_errors = 0
    error_pushed = False

    while True:
        if deadline and time.time() > deadline:
            print("\nReached max runtime; exiting (the next scheduled run takes over).")
            return 0
        if now_ist() > show_at:
            print("\nShow time has passed; nothing left to watch.")
            return 0

        stamp = now_ist().strftime("%H:%M:%S")
        try:
            sessions, mids = fetch_sessions(args.date)
            backoff = 0
            consecutive_errors = 0
            error_pushed = False
            shows = matching(sessions, mids, args)
            open_now = [s for s in shows if (s.get("avail") or 0) > 0]

            if first_ok and args.test_push:
                status = "; ".join(describe(s) for s in shows) or "no matching show listed yet"
                push("Sangam watcher is running",
                     f"Checking every {args.interval:g}s. Right now: {status}",
                     booking_url, priority="default", tags="eyes")
            if first_ok and args.test_alarm:
                big_alert("TEST - Sangam alarm", "This is a test of the loud alert.", booking_url)
            first_ok = False

            state = tuple((s.get("sid"), s.get("avail")) for s in shows)
            if state != last_state:
                if not shows:
                    print(f"[{stamp}] No matching {args.time} show listed yet.")
                for s in shows:
                    tag = "OPEN  " if (s.get("avail") or 0) > 0 else "closed"
                    print(f"[{stamp}] {tag} {describe(s)}")
                last_state = state
                sys.stdout.flush()

            new_open = [s for s in open_now if s.get("sid") not in alerted]
            if new_open:
                msg = "; ".join(describe(s) for s in new_open)
                print(f"\n[{stamp}] *** BOOKING OPEN *** {msg}\n -> {booking_url}\n", flush=True)
                big_alert("SANGAM 9:25 SHOW IS OPEN - BOOK NOW", msg, booking_url)
                local_alert("Sangam show OPEN!", msg[:200], booking_url)
                alerted.update(s.get("sid") for s in new_open)
                if IN_CLOUD:
                    # Tell the workflow to stop the schedule so you don't get re-alerted hourly.
                    with open("ALERTED", "w") as f:
                        f.write(msg)
                    return 0

        except urllib.error.HTTPError as e:
            consecutive_errors += 1
            backoff = min(60, max(5, backoff * 2))
            print(f"\n[{stamp}] HTTP {e.code} from District; waiting {backoff}s", flush=True)
            time.sleep(backoff)
        except Exception as e:
            consecutive_errors += 1
            backoff = min(30, max(2, backoff * 2))
            print(f"\n[{stamp}] error: {e}; retrying in {backoff}s", flush=True)
            time.sleep(backoff)

        if consecutive_errors >= 10 and not error_pushed:
            push("Sangam watcher can't reach District",
                 "10 checks in a row failed. It keeps retrying, but check manually for now.",
                 booking_url, priority="high", tags="warning")
            error_pushed = True

        time.sleep(args.interval + random.uniform(0, 0.3))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
