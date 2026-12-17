#!/usr/bin/env python3
"""
Watch District (Chennai) for Avengers: Doomsday shows that open up.

Default: PVR Sathyam, PVR Palazzo and PVR VR Mall, MS Infinity Vision 3D,
English, morning shows (before 12:00) on 17 Dec 2026. It alerts when a
matching show gets seats on sale that it didn't have before: a new show
added, or seats released on a full one.

Examples:
    python tickets.py                                    # the default above
    python tickets.py --date 2026-12-17,2026-12-19,2026-12-20
    python tickets.py --cinema pvr --format "" --lang "" # every PVR, any format/language
    python tickets.py --test-alarm                       # fire the loud alert once to test

Alerts go to Telegram from your own bot (set up once with --telegram-setup),
plus a beep and a desktop notification on this computer. Optional: a Telegram
voice call via CallMeBot if CALLMEBOT_USER is set to your @username.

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
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone


IST = timezone(timedelta(hours=5, minutes=30))
MOVIE_ID = 176735
MOVIE_PAGE = "https://www.district.in/movies/avengers-doomsday-movie-tickets-in-chennai-MV176735"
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
IN_CLOUD = bool(os.environ.get("GITHUB_ACTIONS"))


def now_ist():
    return datetime.now(IST)


# ---------------------------------------------------------------- fetching ----

def fetch_page(date, fmt=None):
    params = {"fromdate": date}
    if fmt:
        params["frmtid"] = fmt
    url = f"{MOVIE_PAGE}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as resp:
        html = resp.read().decode("utf-8", errors="replace")
    m = NEXT_DATA_RE.search(html)
    if not m:
        raise ValueError("page layout changed (no __NEXT_DATA__ found)")
    return json.loads(m.group(1))["props"]["pageProps"]["data"].get("serverState") or {}


def language_formats(state):
    """[(language, format_id)] for this movie, e.g. [('Tamil','chjP5dFQh1'), ...]."""
    groups = ((state.get("movieContents") or {}).get(str(MOVIE_ID)) or {}).get("languageFormatGroups") or []
    return [(g.get("lang") or g.get("language"), g.get("fmtGrpId") or g.get("format")) for g in groups]


def sessions_from(state):
    """Yield (cinema_name, session) for every session on the page."""
    for block in (state.get("movieSessions") or {}).values():
        page = block.get("pageData") or {}
        for c in (page.get("nearbyCinemas") or []) + (page.get("farCinemas") or []):
            name = (c.get("cinemaInfo") or {}).get("name") or str(c.get("id"))
            for s in c.get("sessions") or []:
                yield name, s


# ---------------------------------------------------------------- filtering ----

def wanted(cinema, s, args):
    if args.cinemas and not any(k in cinema.lower() for k in args.cinemas):
        return False
    local = str(s.get("showTimeLocal", ""))
    if local[:10] not in args.dates:
        return False
    hhmm = local[11:16]
    if any(k in cinema.lower() for k in getattr(args, "midnight_only", [])) and hhmm >= "03:00":
        return False                      # e.g. Sangam: only the 12 AM shows
    if args.time:
        if hhmm != args.time:
            return False
    elif args.before and hhmm >= args.before:
        return False
    if args.lang and args.lang.lower() not in str(s.get("lang", "")).lower():
        return False
    if args.screen and args.screen.lower() not in str(s.get("audi", "")).lower():
        return False
    any_fmt = any(k in cinema.lower() for k in getattr(args, "any_format", []))
    if args.format and not any_fmt and args.format.lower() not in str(s.get("scrnFmt", "")).lower():
        return False
    return True


def short_cinema(name):
    return re.sub(r",\s*Chennai.*$", "", name).replace("HDFC Millennia ", "")


def describe(cinema, s):
    day = str(s.get("showDate", ""))[-2:]
    return (f"{short_cinema(cinema)} {day} Dec {s.get('showTimeText')} {s.get('lang')} "
            f"{s.get('scrnFmt')} @ {s.get('audi')} - {s.get('avail')}/{s.get('total')} seats")


# ---------------------------------------------------------------- alerts ----
# Telegram: your own bot sends you the alerts. Set it up once with
#   python3 tickets.py --telegram-setup
# which saves the bot token and your chat id in telegram.json next to this script.
# (Environment variables TELEGRAM_TOKEN / TELEGRAM_CHAT_ID override the file.)

TELEGRAM_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "telegram.json")


def telegram_config():
    cfg = {}
    try:
        with open(TELEGRAM_FILE) as f:
            cfg = json.load(f)
    except Exception:
        pass
    token = os.environ.get("TELEGRAM_TOKEN", "").strip() or str(cfg.get("token", "")).strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip() or str(cfg.get("chat_id", "")).strip()
    return token, chat


def tg_api(token, method, payload=None, timeout=15):
    data = json.dumps(payload or {}).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=data,
                                 headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def tg_send(text, url=None, silent=False, buttons=None):
    """Send a Telegram message from your bot (with a 'Book now' button if url is given).
    buttons: rows of {"text":..., "callback_data":...} or {"text":..., "url":...}."""
    token, chat = telegram_config()
    if not (token and chat):
        print("(Telegram not set up: run `python3 tickets.py --telegram-setup`)")
        return False
    payload = {"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True,
               "disable_notification": bool(silent)}
    if buttons:
        payload["reply_markup"] = {"inline_keyboard": buttons}
    elif url:
        payload["reply_markup"] = {"inline_keyboard": [[{"text": "Book now", "url": url}]]}
    try:
        return bool(tg_api(token, "sendMessage", payload).get("ok"))
    except Exception as e:
        print(f"(telegram message failed: {e})")
        return False


class TelegramButtons:
    """Listens (in the background) for presses of the buttons under the bot's messages,
    and for the text commands /skip /hold /stop. Commands land in self.q."""
    def __init__(self):
        import queue
        self.q = queue.Queue()
        self.token, self.chat = telegram_config()
        self.offset = None
        if self.token and self.chat:
            try:   # forget presses from before this run
                r = tg_api(self.token, "getUpdates", {"offset": -1, "timeout": 0})
                if r.get("result"):
                    self.offset = r["result"][-1]["update_id"] + 1
            except Exception:
                pass
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            try:
                r = tg_api(self.token, "getUpdates",
                           {"offset": self.offset, "timeout": 20,
                            "allowed_updates": ["callback_query", "message"]}, timeout=30)
                for u in r.get("result", []):
                    self.offset = u["update_id"] + 1
                    cq = u.get("callback_query")
                    if cq and str(cq.get("message", {}).get("chat", {}).get("id")) == str(self.chat):
                        data = cq.get("data", "")
                        reply = {"skip": "Skipping these seats", "hold": "OK, I'll keep holding them",
                                 "stop": "Stopping the watcher"}.get(data.split(":")[0], "OK")
                        try:
                            tg_api(self.token, "answerCallbackQuery",
                                   {"callback_query_id": cq["id"], "text": reply})
                        except Exception:
                            pass
                        self.q.put(data)
                    m = u.get("message")
                    if m and str(m.get("chat", {}).get("id")) == str(self.chat):
                        cmd = (m.get("text") or "").strip().lower().lstrip("/")
                        if cmd in ("skip", "hold", "stop"):
                            self.q.put(cmd)
            except Exception:
                time.sleep(5)

    def get(self):
        out = []
        while not self.q.empty():
            out.append(self.q.get())
        return out


def telegram_setup():
    import getpass
    print("Telegram setup\n"
          "1. In Telegram, open @BotFather, send /newbot and follow the steps.\n"
          "2. BotFather gives you a token like 123456789:ABC... Paste it below (it won't show as you type).\n")
    token = getpass.getpass("Bot token: ").strip()
    try:
        me = tg_api(token, "getMe")
    except Exception as e:
        print(f"That token didn't work ({e}). Check it and try again.")
        return 1
    if not me.get("ok"):
        print("That token didn't work. Check it and try again.")
        return 1
    username = me["result"].get("username", "")
    print(f"\nBot found: @{username}\n3. Now open https://t.me/{username} in Telegram, press Start (or send 'hi').\n"
          "Waiting up to 3 minutes for your message...")
    chat = None
    offset = None
    end = time.time() + 180
    while time.time() < end and not chat:
        try:
            upd = tg_api(token, "getUpdates", {"timeout": 20, **({"offset": offset} if offset else {})}, timeout=30)
        except Exception:
            time.sleep(2)
            continue
        for u in upd.get("result", []):
            offset = u["update_id"] + 1
            msg = u.get("message") or u.get("edited_message") or {}
            if msg.get("chat", {}).get("id"):
                chat = msg["chat"]["id"]
    if not chat:
        print("No message arrived. Run --telegram-setup again and message the bot.")
        return 1
    with open(TELEGRAM_FILE, "w") as f:
        json.dump({"token": token, "chat_id": chat}, f)
    try:
        os.chmod(TELEGRAM_FILE, 0o600)
    except OSError:
        pass
    ok = tg_send("✅ Ticket watcher is connected. Alerts will come here.")
    print("Saved to telegram.json. " + ("Check Telegram: you should have a test message." if ok
                                         else "But the test message failed - try again."))
    return 0 if ok else 1


def telegram_call(text):
    """Optional: a Telegram voice call through CallMeBot (set CALLMEBOT_USER to your @username)."""
    user = os.environ.get("CALLMEBOT_USER", "").strip()
    if not user:
        return
    q = urllib.parse.urlencode({"user": user, "text": text, "lang": "en-GB-Standard-B", "rpt": 3})
    try:
        urllib.request.urlopen(f"https://api.callmebot.com/start.php?{q}", timeout=30).read()
    except Exception as e:
        print(f"(telegram call failed: {e})")


def local_alert(title, message, url, open_browser=True):
    if IN_CLOUD:
        return
    print("\a", end="", flush=True)
    try:
        system = platform.system()
        if system == "Windows":
            import winsound
            for _ in range(5):
                winsound.Beep(1500, 300)
                time.sleep(0.1)
        elif system == "Darwin":
            safe = message.replace('"', "'")[:200]
            subprocess.Popen(["osascript", "-e",
                              f'display notification "{safe}" with title "{title}" sound name "Glass"'])
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"])
        else:
            subprocess.Popen(["notify-send", title, message[:200]])
    except Exception:
        pass
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass


def big_alert(title, message, url, spoken, open_browser=True):
    """The 'seats are open' alarm: several Telegram messages, optional call, Mac beep."""
    telegram_call(spoken)
    for i in range(3):
        tg_send(f"🚨 {title}\n\n{message}", url)
        if i < 2:
            time.sleep(2)
    local_alert(title, message, url, open_browser)


# ---------------------------------------------------------------- seat picking ----
# Uses its own Firefox window (separate profile, signed in once with
# `python3 tickets.py --login`). When a show opens it opens that show in a new
# tab, picks seats with the rule below and STOPS before Proceed/Pay.

PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "district_firefox_profile")
# The seat watcher runs its own Firefox (name must not start with the one above).
SEATWATCH_PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "seatwatch_firefox_profile")
CINEMA_SLUGS = {
    1022244: "pvr-sathyam-royapettah-chennai",
    1022274: "pvr-palazzo-the-nexus-vijaya-mall-chennai",
    1022304: "pvr-vr-mall-anna-nagar-chennai",
    5059: "kamala-cinemas-4k-rgb-laser-dolby-vadapalani-chennai",
    1037033: "sangam-cinemas-4k-rgb-laser-dolby-atmos-64ch-couple-sofa-kilpauk-chennai",
}
SEAT_PICKER_JS = r"""// Picks N side-by-side seats on a District seat map.
// Screen is at the bottom, so the back rows are at the top.
//   1. Any row except the `frontSkip` rows nearest the screen (default 5).
//      Rows nearer the back come first.
//   2. In each row, the "middle block": the block of seats crossing the row's
//      centre line, or the blocks on either side of a centre aisle. Blocks off
//      to one side (e.g. Kamala's Lounge rows) are never "middle". Every row is
//      limited to the same reach from the centre as the hall's middle blocks.
//   3. The row furthest back with a free middle pair wins; within that row the
//      pair closest to the centre, moving outward one seat at a time.
//   4. Couple seats sold together: one click selects the pair; never split pairs.
//   5. If no middle pair is free: pick nothing (unless allowSide is true).
// Returns {picked:{row, cls, seats, couple, middle, seatsFromCentre}, rows:[...]}.
window.__pickSeats = function (nSeats, nRows, clickIt, allowSide, frontSkip) {
  frontSkip = (frontSkip === undefined || frontSkip === null) ? 5 : frontSkip;
  const spans = [...document.querySelectorAll(
    'span.available, span[class*="__disable"], span[class*="__blank"]')];
  const cells = spans.map(s => {
    const r = s.getBoundingClientRect();
    return {
      el: s, x: r.left + r.width / 2, y: Math.round(r.top + r.height / 2), w: r.width,
      kind: /__active/.test(s.className) || /^selected/i.test(s.getAttribute('aria-label') || '') ? 'S'
          : s.classList.contains('available') ? 'O' : (/__blank/.test(s.className) ? '_' : 'x'),
      label: s.getAttribute('aria-label') || '',
      grp: /__leftGroupSeat/.test(s.className) ? 'L' : (/__rightGroupSeat/.test(s.className) ? 'R' : '')
    };
  }).filter(c => c.w > 0);
  if (!cells.length) return { error: 'no seat map on this page' };

  const rowsMap = new Map();
  for (const c of cells) {
    let key = [...rowsMap.keys()].find(k => Math.abs(k - c.y) < 6);
    if (key === undefined) { key = c.y; rowsMap.set(key, []); }
    rowsMap.get(key).push(c);
  }
  const rows = [...rowsMap.entries()].sort((a, b) => a[0] - b[0]).map(([y, cs]) => {
    cs.sort((a, b) => a.x - b.x);
    const lab = (cs.find(c => c.label) || {}).label || '';
    const m = /row ([^,]+),/.exec(lab), cm = /class ([^,]+),/.exec(lab);
    return { y, cells: cs, row: m ? m[1].trim() : '?', cls: cm ? cm[1].trim() : '' };
  }).filter(r => r.cells.some(c => c.kind !== '_'));
  if (!rows.length) return { error: 'no seat rows found' };

  const seats = cells.filter(c => c.kind !== '_');
  const minX = Math.min(...seats.map(c => c.x)), maxX = Math.max(...seats.map(c => c.x));
  const hallW = (maxX - minX) || 1, hallC = (minX + maxX) / 2;
  const median = a => { const s = [...a].sort((p, q) => p - q); return s[Math.floor(s.length / 2)]; };

  // One seat spacing for the whole hall (rows with only a few scattered seats would mislead).
  const allD = [];
  for (const r of rows) {
    const xs = r.cells.filter(c => c.kind !== '_').map(c => c.x);
    for (let k = 1; k < xs.length; k++) allD.push(xs[k] - xs[k - 1]);
  }
  const pitch = median(allD.length ? allD : [30]) || 30;

  // Per row: blocks (split at aisles), centre line and middle blocks.
  for (const r of rows) {
    const real = r.cells.filter(c => c.kind !== '_');
    const xs = real.map(c => c.x);
    r.p = pitch;
    const blocks = []; let cur = [], prevX = null;
    for (const c of r.cells) {
      if (c.kind === '_') { if (cur.length) blocks.push(cur); cur = []; prevX = null; continue; }
      if (prevX !== null && c.x - prevX > r.p * 1.5) { blocks.push(cur); cur = []; }
      cur.push(c); prevX = c.x;
    }
    if (cur.length) blocks.push(cur);
    r.blocks = blocks;
    const lo = xs[0], hi = xs[xs.length - 1];
    r.c = (hi - lo) >= 0.7 * hallW ? (lo + hi) / 2 : hallC;   // short side rows use the hall's centre
    const containing = blocks.find(b => b[0].x <= r.c && r.c <= b[b.length - 1].x);
    if (containing) r.mid = [containing];
    else {                                                  // centre aisle: the blocks either side
      const left = blocks.filter(b => b[b.length - 1].x < r.c).pop();
      const right = blocks.find(b => b[0].x > r.c);
      r.mid = [left, right].filter(b => b && Math.min(Math.abs(b[0].x - r.c),
                                                       Math.abs(b[b.length - 1].x - r.c)) <= 5 * r.p);
    }
  }
  // How far the middle block reaches from the centre, taken from rows whose middle
  // block crosses the centre line and that have aisles. Every row (incl. long rows
  // with no aisles, or rows with a centre aisle) is limited to that reach.
  const reachRows = rows.filter(r => r.blocks.length >= 2 && r.mid.length === 1 &&
                                     r.mid[0][0].x <= r.c && r.c <= r.mid[0][r.mid[0].length - 1].x);
  const reach = reachRows.length
    ? median(reachRows.map(r => Math.max(r.c - r.mid[0][0].x, r.mid[0][r.mid[0].length - 1].x - r.c)))
    : hallW / 4;

  // Never the `frontSkip` rows nearest the screen.
  const lastAllowed = rows.length - 1 - frontSkip;

  let best = null;
  const report = [];
  rows.forEach((r, ri) => {
    if (ri > lastAllowed) return;                        // too close to the screen
    const midSet = new Set(r.mid.flat());
    const inZone = c => Math.abs(c.x - r.c) <= reach + r.p * 0.6;
    const midCols = [...midSet].filter(inZone).map(c => (/column (\d+)/.exec(c.label) || [])[1]).filter(Boolean);
    report.push(`${r.cls} ${r.row}: middle cols ${midCols.length ? midCols[0] + '-' + midCols[midCols.length - 1] : 'none'}`);
    const cs = r.cells;
    for (let k = 0; k + nSeats <= cs.length; k++) {
      const grp = cs.slice(k, k + nSeats);
      if (!grp.every(c => c.kind === 'O')) continue;
      let together = true;
      for (let j = 1; j < grp.length; j++) if (grp[j].x - grp[j - 1].x > r.p * 1.5) together = false;
      if (!together) continue;
      const tags = grp.map(c => c.grp).join('');
      let clickEls;
      if (!/[LR]/.test(tags)) clickEls = grp.map(c => c.el);
      else if (/^(LR)+$/.test(tags)) clickEls = grp.filter(c => c.grp === 'L').map(c => c.el);  // one click per pair
      else continue;
      const inMiddle = grp.every(c => midSet.has(c) && inZone(c));
      if (!inMiddle && !allowSide) continue;
      const gx = grp.reduce((s, c) => s + c.x, 0) / grp.length;
      const fromCentre = Math.round(Math.abs(gx - r.c) / r.p);   // in seats
      const score = (inMiddle ? 0 : 1e6) + ri * 1000 + fromCentre;  // back rows first, then centre
      if (!best || score < best.score) best = {
        score, row: r.row, cls: r.cls, fromCentre, middle: inMiddle,
        seats: grp.map(c => c.label.replace(/\s+/g, ' ').trim()), els: clickEls, couple: /[LR]/.test(tags),
        printed: grp.map(c => (c.el.innerText || '').trim())
      };
    }
  });

  if (!best) return { picked: null, rows: report };
  if (clickIt) best.els.forEach(e => { e.scrollIntoView({ block: 'center' }); e.click(); });
  return {
    picked: { row: best.row, cls: best.cls, seats: best.seats, couple: best.couple,
              middle: best.middle, seatsFromCentre: best.fromCentre, printed: best.printed },
    rows: report
  };
};
"""

NEXT_STEP_JS = r"""
// One step through District's flow after Proceed. Never presses anything with "pay" in it.
const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
const txt = e => (e.innerText || e.textContent || '').trim();
if (/order-review/.test(location.href)) return 'review';
const body = document.body.innerText.toLowerCase();
if (body.includes('log in or sign up')) return 'login';
if (body.includes('booking is now closed') || body.includes('facing issues')) return 'closed';
const buttons = [...document.querySelectorAll('button, [role=button], a')].filter(vis);
const notPay = b => !/pay/i.test(txt(b));
// food & drinks sheet
const cont = buttons.find(b => /^continue booking$/i.test(txt(b)));
if (cont) { cont.click(); return 'continued'; }
const skip = buttons.find(b => /^skip$/i.test(txt(b)));
if (skip) { skip.click(); return 'skipped-food'; }
// terms & conditions box: tick any unticked box inside it, then accept
const dlg = [...document.querySelectorAll('[role=dialog], [class*="odal"], [class*="heet"], [class*="opup"]')]
  .filter(vis).find(d => /terms|conditions|t&c/i.test(d.innerText));
if (dlg) {
  dlg.querySelectorAll('input[type=checkbox]').forEach(c => { if (!c.checked) c.click(); });
  const acc = [...dlg.querySelectorAll('button, [role=button]')].filter(vis).filter(notPay)
    .find(b => /^(i\s*)?(accept|agree)|^(continue|proceed|ok|okay)$/i.test(txt(b)));
  if (acc) { acc.click(); return 'accepted-terms'; }
  return 'terms-no-button';
}
return 'waiting';
"""

POPUP_JS = r"""
// Close District info popups (e.g. 'Introducing Best Seats') by pressing their continue/close button.
// Never touches 'booking closed', terms, or anything with 'pay'.
const vis = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
const txt = e => (e.innerText || e.textContent || '').trim();
const btn = [...document.querySelectorAll('button, [role=button]')].filter(vis)
  .find(b => /^(continue booking|got it|not now|maybe later)$/i.test(txt(b)));
if (btn) { btn.click(); return txt(btn); }
return null;
"""

SELECTED_JS = r"""
const a = document.querySelectorAll('span[class*="__active"], span[aria-label^="selected" i]').length;
const m = /Selected\s*(\d+)\s*Seats?/i.exec(document.body.innerText);
return Math.max(a, m ? +m[1] : 0);
"""

PREFERENCE = ["sathyam", "palazzo", "vr mall"]   # tie-break when two shows start at the same time


START_TIMEOUT = 100   # seconds to wait for Firefox before giving up (alerts keep working)


def cleanup_stale_firefox():
    """Close a Firefox/geckodriver left over from an earlier run and remove its profile lock."""
    if platform.system() in ("Darwin", "Linux"):
        subprocess.run(["pkill", "-f", PROFILE_DIR], capture_output=True)
        time.sleep(1)
    for name in ("lock", ".parentlock", "parent.lock"):
        path = os.path.join(PROFILE_DIR, name)
        try:
            if os.path.islink(path) or os.path.exists(path):
                os.remove(path)
        except OSError:
            pass


def find_local_firefox_parts():
    """Paths to an already-downloaded geckodriver and the Firefox app, so Selenium
    doesn't need its online 'driver manager' step (which can hang)."""
    import glob
    import shutil
    driver = shutil.which("geckodriver")
    if not driver:
        found = glob.glob(os.path.expanduser("~/.cache/selenium/geckodriver/*/*/geckodriver"))
        if found:
            driver = max(found, key=os.path.getmtime)
    binary = None
    for cand in ("/Applications/Firefox.app/Contents/MacOS/firefox",
                 os.path.expanduser("~/Applications/Firefox.app/Contents/MacOS/firefox"),
                 shutil.which("firefox") or ""):
        if cand and os.path.exists(cand):
            binary = cand
            break
    return driver, binary


PAIR_JS = r"""
// Find N free seats side by side in the given classes/rows; optionally click them.
const spec = arguments[0], clickIt = arguments[1], n = arguments[2] || 2, skipSeats = arguments[3] || [];
const norm = v => String(v || '').replace(/[^A-Za-z0-9]/g, '').toUpperCase();
const all = [...document.querySelectorAll('span.available, span[class*="__disable"]')].map(s => {
  const r = s.getBoundingClientRect(), lab = s.getAttribute('aria-label') || '';
  return {
    el: s, x: r.left + r.width / 2, y: Math.round(r.top + r.height / 2),
    cls: ((/class ([^,]+),/.exec(lab) || [])[1] || '').trim().toUpperCase(),
    row: norm((/row ([^,]+),/.exec(lab) || [])[1]),
    col: +((/column (\d+)/.exec(lab) || [])[1] || 0),
    free: s.classList.contains('available') && !/__active/.test(s.className) && !/^selected/i.test(lab),
    grp: /__leftGroupSeat/.test(s.className) ? 'L' : (/__rightGroupSeat/.test(s.className) ? 'R' : ''),
    txt: (s.innerText || '').trim()
  };
}).filter(c => c.cls && c.row && c.col);
const byRow = {};
for (const c of all) (byRow[c.cls + '|' + c.row] = byRow[c.cls + '|' + c.row] || []).push(c);
const gaps = [];
for (const k in byRow) { const a = byRow[k].sort((p, q) => p.col - q.col);
  for (let i = 1; i < a.length; i++) if (a[i].col === a[i - 1].col + 1) gaps.push(a[i].x - a[i - 1].x); }
gaps.sort((a, b) => a - b);
const pitch = gaps.length ? gaps[Math.floor(gaps.length / 2)] : 30;
const xs = all.map(c => c.x), centre = (Math.min(...xs) + Math.max(...xs)) / 2;
const ys = [...new Set(all.map(c => c.y))].sort((a, b) => a - b);
const freeCount = {}, pairs = [];
for (const k in byRow) {
  const [cls, row] = k.split('|');
  if (!spec[cls] || !spec[cls].includes(row)) continue;
  const a = byRow[k].sort((p, q) => p.col - q.col);
  freeCount[cls] = (freeCount[cls] || 0) + a.filter(c => c.free).length;
  for (let i = 0; i + n <= a.length; i++) {
    const g = a.slice(i, i + n);
    if (!g.every(c => c.free)) continue;
    if (g.some(c => skipSeats.includes(c.cls + '|' + c.row + '|' + c.col))) continue;
    let ok = true;
    for (let j = 1; j < g.length; j++) if (g[j].col !== g[j - 1].col + 1 || g[j].x - g[j - 1].x > pitch * 1.5) ok = false;
    if (!ok) continue;
    const tags = g.map(c => c.grp).join('');
    let clicks;
    if (!/[LR]/.test(tags)) clicks = g; else if (/^(LR)+$/.test(tags)) clicks = g.filter(c => c.grp === 'L'); else continue;
    const gx = g.reduce((s, c) => s + c.x, 0) / g.length;
    pairs.push({ cls, row, cols: g.map(c => c.col), printed: g.map(c => c.txt),
                 rank: ys.indexOf(g[0].y) * 1000 + Math.abs(gx - centre) / pitch, clicks });
  }
}
pairs.sort((a, b) => a.rank - b.rank);   // rows nearer the back first, then nearest the centre
const best = pairs[0];
if (best && clickIt) best.clicks.forEach(c => { c.el.scrollIntoView({ block: 'center' }); c.el.click(); });
return { count: pairs.length, freeCount,
         best: best ? { cls: best.cls, row: best.row, cols: best.cols, printed: best.printed } : null,
         list: pairs.slice(0, 6).map(p => p.cls + ' ' + p.row + ' ' + (p.printed.join('-') || p.cols.join('-'))) };
"""


SAME_SEATS_JS = r"""
// Look at specific seats ['CLS|ROW|COL', ...]: are they free, still ours (selected), or taken?
const want = arguments[0], clickIt = arguments[1];
const norm = v => String(v || '').replace(/[^A-Za-z0-9]/g, '').toUpperCase();
const found = {};
for (const s of document.querySelectorAll('span.available, span[class*="__disable"]')) {
  const lab = s.getAttribute('aria-label') || '';
  const key = ((/class ([^,]+),/.exec(lab) || [])[1] || '').trim().toUpperCase() + '|' +
              norm((/row ([^,]+),/.exec(lab) || [])[1]) + '|' + ((/column (\d+)/.exec(lab) || [])[1] || '');
  if (want.includes(key)) found[key] = s;
}
const st = want.map(k => { const s = found[k]; if (!s) return 'missing';
  if (!s.classList.contains('available')) return 'taken';
  return (/__active/.test(s.className) || /^selected/i.test(s.getAttribute('aria-label') || '')) ? 'mine' : 'free'; });
let clicked = 0;
if (clickIt && st.every(x => x === 'free')) {
  for (const k of want) { const s = found[k];
    if (/__rightGroupSeat/.test(s.className)) continue;     // couple seat: the left half selects both
    s.scrollIntoView({ block: 'center' }); s.click(); clicked++; }
}
return { st, clicked };
"""

HOLD_TIMER_JS = r"""
const m = /complete your booking in\s*(\d+):(\d+)/i.exec(document.body.innerText || '');
return m ? (+m[1]) * 60 + (+m[2]) : null;
"""


def parse_row_spec(text):
    """'ELITE:A-I,PREMIUM:A-J' -> {'ELITE': ['A',...,'I'], 'PREMIUM': ['A',...,'J']}"""
    spec = {}
    for part in text.split(","):
        if ":" not in part:
            continue
        cls, rows = part.split(":", 1)
        out = []
        for chunk in rows.split("+"):
            chunk = chunk.strip().upper()
            if "-" in chunk:
                a, b = chunk.split("-", 1)
                out += [chr(c) for c in range(ord(a), ord(b) + 1)]
            elif chunk:
                out.append(chunk)
        spec[cls.strip().upper()] = out
    return spec


def cinema_url(cid, date):
    slug = CINEMA_SLUGS.get(int(cid), "cinema")
    return f"https://www.district.in/movies/{slug}-CD{cid}?fromdate={date}"


class Booker:
    def __init__(self, seats=2, rows=5, allow_side=False, front_skip=5):
        self.seats, self.rows, self.driver = seats, rows, None
        self.allow_side, self.front_skip = allow_side, front_skip

    def start(self):
        import selenium
        from selenium import webdriver
        from selenium.webdriver.firefox.options import Options
        from selenium.webdriver.firefox.service import Service
        os.makedirs(PROFILE_DIR, exist_ok=True)
        cleanup_stale_firefox()
        log = os.path.join(os.path.dirname(PROFILE_DIR), "geckodriver.log")
        print(f"[firefox] Selenium {selenium.__version__}. Starting Firefox "
              "(the first time it downloads its driver, this can take a minute)...", flush=True)
        done = threading.Event()

        def watchdog():
            for waited in (30, 60, 90):
                if done.wait(30):
                    return
                print(f"[firefox] still starting after {waited}s... "
                      f"(details are being written to geckodriver.log)", flush=True)
        threading.Thread(target=watchdog, daemon=True).start()
        opts = Options()
        opts.add_argument("-profile")
        opts.add_argument(PROFILE_DIR)
        opts.page_load_strategy = "eager"   # act as soon as the page is usable, not after every image
        driver_path, binary = find_local_firefox_parts()
        if binary:
            opts.binary_location = binary
        if driver_path:
            service = Service(executable_path=driver_path, log_output=log)
            print(f"[firefox] using driver {driver_path}", flush=True)
        else:
            service = Service(log_output=log)
            print("[firefox] no local driver found; letting Selenium download it", flush=True)
        box = {}

        def launch():
            try:
                print("[firefox] launching browser...", flush=True)
                box["driver"] = webdriver.Firefox(options=opts, service=service)
            except Exception as e:
                box["error"] = e
        th = threading.Thread(target=launch, daemon=True)
        th.start()
        th.join(START_TIMEOUT)
        done.set()
        if "driver" not in box:
            cleanup_stale_firefox()      # unstick anything half-started
            raise RuntimeError(box.get("error") or
                               f"Firefox didn't start within {START_TIMEOUT}s (see geckodriver.log)")
        self.driver = box["driver"]
        print("[firefox] Firefox is up.", flush=True)
        self.driver.set_window_size(1100, 1000)
        self.driver.get("https://www.district.in/movies/")
        return self

    def alive(self):
        try:
            return self.driver is not None and bool(self.driver.window_handles)
        except Exception:
            return False

    def ensure(self):
        if not self.alive():
            try:
                if self.driver:
                    self.driver.quit()
            except Exception:
                pass
            self.start()

    def _wait(self, cond, timeout):
        end = time.time() + timeout
        while time.time() < end:
            try:
                v = cond()
                if v:
                    return v
            except Exception:
                pass
            time.sleep(0.05)
        return None

    def open_and_pick(self, cinema, s):
        """Open one show in a new tab and pick seats. Returns a short text result."""
        self.last_ok = False
        self.ensure()
        self.driver.switch_to.new_window("tab")
        err = self.open_show(cinema, s)
        if err:
            return err
        return self._pick_on_map(cinema, s)

    def open_show(self, cinema, s):
        """In the current tab: open the cinema page, click the show, wait for the seat map.
        Returns None when the seat map is on screen, else a short error text."""
        from selenium.webdriver.common.by import By
        d = self.driver
        date = s.get("showDate")
        sid = str(s.get("sid"))
        t = s.get("showTimeText")
        d.get(cinema_url(s.get("cid"), date))

        # The time's own text, even if the box also holds an icon (desktop layout);
        # non-breaking spaces are treated as normal spaces.
        xpath = f"//*[text()[normalize-space(translate(., '\u00a0', ' '))='{t}']]"
        if not self._wait(lambda: d.find_elements(By.XPATH, xpath), 15):
            return f"{short_cinema(cinema)} {t}: couldn't find the showtime on the cinema page"

        # The same time can appear for Tamil and English: try each until the
        # seat page is the exact show we want (its session id is in the URL).
        opened = False
        for idx in range(len(d.find_elements(By.XPATH, xpath))):
            els = d.find_elements(By.XPATH, xpath)
            if idx >= len(els):
                break
            try:
                d.execute_script("arguments[0].scrollIntoView({block:'center'});", els[idx])
                els[idx].click()
            except Exception:
                d.execute_script("arguments[0].click();", els[idx])
            if self._wait(lambda: "seat-layout" in d.current_url, 10):
                if sid in urllib.parse.unquote(d.current_url):
                    opened = True
                    break
                d.back()
                self._wait(lambda: d.find_elements(By.XPATH, xpath), 10)
        if not opened:
            return f"{short_cinema(cinema)} {t}: couldn't open this show's seat map"

        def seat_map_state():
            n = d.execute_script(
                "return document.querySelectorAll('span.available, span[class*=\"__disable\"]').length")
            if n:
                return "map"
            text = (d.execute_script("return document.body.innerText") or "").lower()
            if "booking is now closed" in text or "facing issues" in text:
                return "closed"
            return None
        state = self._wait(seat_map_state, 20)
        if state == "closed":
            return f"{short_cinema(cinema)} {t}: District says booking is closed/unavailable right now"
        if not state:
            return f"{short_cinema(cinema)} {t}: seat map didn't load"
        return None

    def _pick_on_map(self, cinema, s):
        d = self.driver
        t = s.get("showTimeText")
        t_map = time.time()            # seat map is on screen from here
        self.close_popup_now()
        res = d.execute_script(SEAT_PICKER_JS + "\nreturn window.__pickSeats(arguments[0], arguments[1], true, arguments[2], arguments[3]);",
                               self.seats, self.rows, self.allow_side, self.front_skip) or {}
        if res.get("error"):
            return f"{short_cinema(cinema)} {t}: {res['error']}"
        if not res.get("picked"):
            return (f"{short_cinema(cinema)} {t}: no {self.seats} free seats together in the middle seats "
                    f"(away from the front {self.front_skip} rows) - tab left open so you can choose")
        # Wait only until both seats show as selected, closing e.g. 'Introducing Best Seats' if it pops up.
        def selected_enough():
            self.close_popup_now()
            return d.execute_script(SELECTED_JS) >= self.seats and self.seats
        n_sel = self._wait(selected_enough, 4) or d.execute_script(SELECTED_JS)
        self.last_select_ms = int((time.time() - t_map) * 1000)
        pk = res["picked"]
        printed = [p for p in (pk.get("printed") or []) if p]
        cols = ", ".join(printed) if len(printed) == len(pk["seats"]) else \
            ", ".join(re.sub(r".*column (\d+).*", r"\1", x) for x in pk["seats"])
        note = "" if n_sel == self.seats else f" (check: {n_sel} selected on page)"
        self.last_ok = (n_sel == self.seats)
        note += f" (selected {self.last_select_ms} ms after the seat map appeared)"
        kind = (" (couple seat)" if pk.get("couple") else "") + \
               ("" if pk.get("middle", True) else " (side block - middle was full)") + \
               f", {pk.get('seatsFromCentre', 0)} seats from centre"
        return f"{short_cinema(cinema)} {t}: picked {pk['cls']} row {pk['row'].rstrip('.')} seats {cols}{kind}{note}"

    def close_popup_now(self):
        """Close an info popup if one is showing right now (no waiting)."""
        try:
            hit = self.driver.execute_script(POPUP_JS)
        except Exception:
            hit = None
        if hit:
            print(f"  (closed popup: {hit})", flush=True)
        return hit

    def dismiss_popups(self, seconds):
        end = time.time() + seconds
        closed_any = False
        while time.time() < end:
            try:
                hit = self.driver.execute_script(POPUP_JS)
            except Exception:
                hit = None
            if hit:
                print(f"  (closed popup: {hit})", flush=True)
                closed_any = True
                time.sleep(0.8)
                continue
            if closed_any or time.time() > end - seconds + 1.0:
                break
            time.sleep(0.3)

    def proceed_to_review(self):
        """Press Proceed, skip food, accept terms if asked, stop at 'Review your booking'."""
        from selenium.webdriver.common.by import By
        d = self.driver
        self.close_popup_now()      # a late 'Best Seats' popup could sit over Proceed
        btns = [b for b in d.find_elements(By.XPATH, "//button[normalize-space(.)='Proceed']") if b.is_displayed()]
        if not btns:
            return "no Proceed button"
        # Press it directly (an overlay can't block this), and immediately.
        d.execute_script("arguments[0].click();", btns[0])
        end = time.time() + 25
        last = ""
        while time.time() < end:
            try:
                st = d.execute_script(NEXT_STEP_JS)
            except Exception:
                st = "waiting"
            if st == "review":
                return "held - on 'Review your booking' (NOT paid)"
            if st == "login":
                return "District asked you to log in - run --login again"
            if st == "closed":
                return "District says booking closed/unavailable"
            if st in ("skipped-food", "accepted-terms", "continued"):
                last = st
                time.sleep(0.15)
                continue
            time.sleep(0.1)
        return f"didn't reach the review page (last step: {last or 'none'})"

    def _checker_tab(self):
        self.ensure()
        d = self.driver
        if getattr(self, "checker", None) not in d.window_handles:
            d.switch_to.new_window("tab")
            self.checker = d.current_window_handle
        d.switch_to.window(self.checker)
        return d

    def _finish_hold(self, what, keys):
        """Seats are selected in the checker tab: Proceed to 'Review your booking'."""
        d = self.driver
        held = self.proceed_to_review()
        info = {"keys": keys, "what": what, "tab": d.current_window_handle, "secs": 420}
        if "held" in held:
            try:
                secs = self._wait(lambda: d.execute_script(HOLD_TIMER_JS), 3)
                if secs:
                    info["secs"] = int(secs)
            except Exception:
                pass
        self.checker = None            # keep this tab as it is; next check uses a fresh tab
        return ("held" in held), f"{what} -> {held}", info

    def grab_pair(self, cinema, s, spec, skip_seats=()):
        """Seat-watch: in a dedicated tab, open the show, look for N free seats together in
        the chosen rows; if found select them and go to 'Review your booking'.
        Returns (ok, message, info)."""
        d = self._checker_tab()
        err = self.open_show(cinema, s)
        if err:
            return False, err, None
        self.close_popup_now()
        res = d.execute_script(PAIR_JS, spec, True, self.seats, list(skip_seats)) or {}
        if not res.get("best"):
            return False, f"no {self.seats} free seats together in those rows (free: {res.get('freeCount')})", None
        def selected_enough():
            self.close_popup_now()
            return d.execute_script(SELECTED_JS) >= self.seats and self.seats
        n_sel = self._wait(selected_enough, 4) or d.execute_script(SELECTED_JS)
        b = res["best"]
        seats = "-".join(x for x in b["printed"] if x) or "-".join(map(str, b["cols"]))
        what = f"{b['cls'].title()} row {b['row']} seats {seats}"
        if n_sel < self.seats:
            return False, f"found {what} but they didn't stay selected (someone else got them?)", None
        keys = [f"{b['cls']}|{b['row']}|{c}" for c in b["cols"]]
        return self._finish_hold(what, keys)

    def rehold(self, cinema, s, keys, what, give_up_after=300):
        """The hold ran out: open the seat map again and take the same seats the moment
        District frees them. Returns (ok, message, info)."""
        d = self._checker_tab()
        start = time.time()
        end = start + give_up_after
        last = None
        while time.time() < end:
            err = self.open_show(cinema, s)
            if err:
                last = err
                time.sleep(1)
                continue
            self.close_popup_now()
            r = d.execute_script(SAME_SEATS_JS, keys, True) or {}
            st = r.get("st") or []
            last = ", ".join(st)
            if "taken" in st:
                # Right after a hold ends District can keep the seats locked for a while
                # before freeing them, so keep trying until give_up_after.
                time.sleep(2)
                continue
            if st and all(x == "mine" for x in st):
                # District still shows them as ours. Give it a little time to let the old
                # hold go; after that, Proceed - and only count it if the timer is fresh.
                if time.time() - start < 25:
                    time.sleep(2)
                    continue
                ok, msg, info = self._finish_hold(what, keys)
                if ok and info and info["secs"] > 60:
                    return ok, msg, info
                d = self._checker_tab()
                time.sleep(2)
                continue
            if r.get("clicked"):
                ok = self._wait(lambda: d.execute_script(SELECTED_JS) >= len(keys), 4)
                if ok:
                    return self._finish_hold(what, keys)
            time.sleep(1)
        return False, f"{what}: couldn't get them back within {give_up_after // 60} min (someone else took them, or District kept them locked: {last})", None

    def tab_url(self, handle):
        """URL of a tab we opened (None if it's gone)."""
        d = self.driver
        try:
            cur = d.current_window_handle
            d.switch_to.window(handle)
            u = d.current_url
            d.switch_to.window(cur)
            return u
        except Exception:
            return None

    def close_tab(self, handle):
        d = self.driver
        try:
            if handle in d.window_handles and len(d.window_handles) > 1:
                d.switch_to.window(handle)
                d.close()
                d.switch_to.window(d.window_handles[-1])
        except Exception:
            pass

    def bring_to_front(self):
        if platform.system() == "Darwin":
            subprocess.Popen(["osascript", "-e", 'tell application "Firefox" to activate'])


def login_flow():
    print("Opening the script's own Firefox window for District sign-in.", flush=True)
    b = Booker().start()
    b.driver.get("https://www.district.in/")
    print("\nA Firefox window opened. Sign in to District there (phone number + OTP).")
    input("When you're signed in, come back here and press Enter... ")
    try:
        b.driver.quit()
    except Exception:
        pass
    print("Saved. The script will reuse this sign-in.")


def try_pick_flow(booker, show):
    """Open one show that's on sale right now and pick seats (no Proceed), to test end to end."""
    cid, date, tm, sid = [x.strip() for x in show.split(",")]
    test = [("Test show", {"cid": int(cid), "showDate": date, "showTimeText": tm, "sid": sid})]
    for cinema, s in test:
        print("Test:", booker.open_and_pick(cinema, s))
    booker.bring_to_front()
    print("\nLook at the Firefox window: 2 seats should be selected. DON'T press Proceed.")
    input("Press Enter here to close the test (unselect the seats in Firefox if you like)... ")


def seat_watch_main(args):
    """Watch one show (default: Sathyam, today 1:10 PM, Infinity Vision 3D) for N seats
    together in the chosen rows; grab them and stop at 'Review your booking'.
    Telegram buttons under the 'held' message: Skip these seats / Keep holding / Book now / Paid - stop."""
    spec = parse_row_spec(args.sw_rows)
    show_at = datetime.strptime(f"{args.sw_date} {args.sw_time}", "%Y-%m-%d %I:%M %p").replace(tzinfo=IST)
    rows_txt = ", ".join(f"{k.title()} {v[0]}-{v[-1]}" for k, v in spec.items())
    label = f"{args.sw_cinema.title()} {args.sw_date} {args.sw_time} {args.sw_lang} {args.sw_format}"
    print(f"Seat watch: {label} | {args.seats} seats together in {rows_txt}")
    print(f"Checking every {args.interval:g}s. Ctrl+C to stop (or tap 'Paid - stop' in Telegram).\n", flush=True)
    if not all(telegram_config()):
        print("NOTE: Telegram isn't set up, so you won't get phone alerts (run --telegram-setup).\n")
    tg = TelegramButtons()

    booker = Booker(args.seats).start()
    print("Firefox is ready (leave that window open).\n", flush=True)

    fmt, last_counts, last_check, errors = None, None, 0, 0
    held = None            # {"keys","what","tab","expires","keep","n","id"}
    skip_seats = set()
    hold_no = 0
    show = None            # (cinema, session) of the watched show

    def hold_buttons(h):
        book_url = cinema_url(show[1].get("cid"), args.sw_date) if show else MOVIE_PAGE
        return [[{"text": "⏭ Skip these seats", "callback_data": f"skip:{h['id']}"},
                 {"text": "🔁 Keep holding", "callback_data": f"hold:{h['id']}"}],
                [{"text": "📱 Book now (District)", "url": book_url}],
                [{"text": "✅ Paid - stop watching", "callback_data": "stop"}]]

    def announce(h, head, times=3):
        left = max(0, int(h["expires"] - time.time()))
        txt = (f"💺 {head}\n{label}\n{h['what']}\nHeld for {left // 60}:{left % 60:02d} "
               f"(until {datetime.fromtimestamp(h['expires'], IST).strftime('%I:%M:%S %p')}).\n\n"
               "Laptop: press Pay now in Firefox.\n"
               "Phone: tap Book now, open the "
               f"{args.sw_time} show - the same seats should already be selected for your account - then Proceed and pay.\n"
               + ("Keep holding is ON: when the timer ends I'll grab the same seats again."
                  if h.get("keep") else "Tap Keep holding if you can't pay before the timer ends."))
        for i in range(times):
            tg_send(txt, buttons=hold_buttons(h))
            if i < times - 1:
                time.sleep(2)

    tg_send(f"👀 Seat watch started: {label}\nLooking for {args.seats} seats together in {rows_txt}.", silent=True)
    while True:
        if now_ist() > show_at:
            print("Show time has passed. Stopping.")
            return 0
        stamp = now_ist().strftime("%H:%M:%S")

        # ---- button presses from Telegram
        for cmd in tg.get():
            kind, _, hid = cmd.partition(":")
            if kind == "stop":
                print(f"\n[{stamp}] 'Paid - stop' pressed in Telegram. Stopping.")
                tg_send("✅ Seat watch stopped. Enjoy the movie!")
                return 0
            if not held or (hid and hid != str(held["id"])):
                tg_send("That button is from an older hold; nothing is held right now." if not held
                        else "That button is from an older hold - use the buttons on the latest message.")
                continue
            if kind == "skip":
                skip_seats.update(held["keys"])
                print(f"\n[{stamp}] Skip pressed: dropping {held['what']}, searching again", flush=True)
                tg_send(f"⏭ Skipped {held['what']}. Looking for other seats.\n"
                        "(The old hold just runs out on its own.)")
                held = None
                last_counts = None          # check the seat map straight away
            elif kind == "hold":
                held["keep"] = True
                at = datetime.fromtimestamp(held["expires"], IST).strftime("%I:%M:%S %p")
                print(f"\n[{stamp}] Keep holding ON for {held['what']} (re-grab at {at})", flush=True)
                tg_send(f"🔁 Keep holding is ON for {held['what']}.\nWhen the timer ends at {at} "
                        "I'll select the same seats again straight away and send you a new message.\n"
                        "Tap '✅ Paid - stop watching' once you've paid.")

        # ---- an active hold: has the user moved on to paying? has the timer ended?
        if held:
            url = booker.tab_url(held["tab"]) or ""
            if url and "district.in" not in url:
                print(f"\n[{stamp}] The held tab left District (payment page?). Pausing.", flush=True)
                tg_send(f"💳 Looks like you're paying for {held['what']} on the laptop. "
                        "I've stopped watching. Start the script again if you need to.")
                return 0
            if time.time() >= held["expires"]:
                if held.get("keep") and show:
                    print(f"\n[{stamp}] Hold timer ended; grabbing {held['what']} again...", flush=True)
                    t0 = time.time()
                    ok, msg, info = booker.rehold(show[0], show[1], held["keys"], held["what"])
                    print(f"[{now_ist().strftime('%H:%M:%S')}] {msg}  [{time.time() - t0:.1f}s]", flush=True)
                    if ok:
                        booker.close_tab(held["tab"])
                        hold_no += 1
                        held = {**held, "tab": info["tab"], "expires": time.time() + info["secs"] + 1,
                                "id": hold_no, "n": held.get("n", 1) + 1}
                        announce(held, f"Seats HELD AGAIN (hold #{held['n']})", times=1)
                    else:
                        tg_send(f"⚠️ {msg}\nLooking for other seats now.\n"
                                "(If you already paid on your phone, tap the button below.)",
                                buttons=[[{"text": "✅ Paid - stop watching", "callback_data": "stop"}]])
                        held = None
                        last_counts = None
                else:
                    print(f"\n[{stamp}] Hold for {held['what']} ran out; looking again", flush=True)
                    tg_send(f"⌛ The hold on {held['what']} ran out. Looking for seats again.")
                    held = None
                    last_counts = None
                if held:
                    continue
            else:
                left = int(held["expires"] - time.time())
                print(f"[{stamp}] holding {held['what']} - {left // 60}:{left % 60:02d} left"
                      + (" (keep holding ON)" if held.get("keep") else ""), end="\r", flush=True)
                time.sleep(1)
                continue

        # ---- normal watching
        try:
            if fmt is None:
                fmt = next((f for lang, f in language_formats(fetch_page(args.sw_date))
                            if args.sw_lang.lower() in (lang or "").lower()), None)
            st = fetch_page(args.sw_date, fmt)
            found = None
            for cinema, s in sessions_from(st):
                if (args.sw_cinema.lower() in cinema.lower() and s.get("showDate") == args.sw_date
                        and s.get("showTimeText") == args.sw_time
                        and args.sw_format.lower() in str(s.get("scrnFmt", "")).lower()):
                    found = (cinema, s)
                    break
            errors = 0
            if not found:
                print(f"[{stamp}] show not listed right now", end="\r", flush=True)
            else:
                show = found
                cinema, s = found
                counts = {str(a.get("label", "")).upper(): a.get("sAvail", 0) for a in s.get("areas") or []}
                mine = {k: counts.get(k, 0) for k in spec}
                if mine != last_counts:
                    print(f"\n[{stamp}] free seats: " + ", ".join(f"{k.title()} {v}" for k, v in mine.items())
                          + f"  (whole show {s.get('avail')}/{s.get('total')})", flush=True)
                else:
                    print(f"[{stamp}] watching... " + ", ".join(f"{k.title()} {v}" for k, v in mine.items()),
                          end="\r", flush=True)
                enough = any(v >= args.seats for v in mine.values())
                due = (mine != last_counts) or (time.time() - last_check > args.sw_recheck)
                if enough and due:
                    last_check = time.time()
                    t0 = time.time()
                    ok, msg, info = booker.grab_pair(cinema, s, spec, skip_seats)
                    print(f"\n[{stamp}] {msg}  [{time.time() - t0:.1f}s]", flush=True)
                    if ok:
                        booker.bring_to_front()
                        local_alert("Seats HELD - pay now", msg, MOVIE_PAGE, open_browser=False)
                        hold_no += 1
                        held = {"keys": info["keys"], "what": info["what"], "tab": info["tab"],
                                "expires": time.time() + info["secs"] + 1, "keep": False,
                                "id": hold_no, "n": 1}
                        announce(held, "SEATS HELD")
                        last_counts = mine
                        continue
                    elif msg.startswith("found"):
                        tg_send(f"⚠️ {label}\n{msg}")
                last_counts = mine
        except urllib.error.HTTPError as e:
            errors += 1
            print(f"\n[{stamp}] District returned HTTP {e.code} (temporary); retrying", flush=True)
            time.sleep(min(30, 5 * errors))
        except Exception as e:
            errors += 1
            print(f"\n[{stamp}] error: {e}; retrying", flush=True)
            time.sleep(min(30, 2 * errors))
        if errors == 10:
            tg_send("⚠️ Seat watch can't reach District (10 checks failed). It keeps retrying.")
        time.sleep(args.interval + random.uniform(0, 0.3))

# ---------------------------------------------------------------- main ----

def main():
    p = argparse.ArgumentParser(description="Watch District for Avengers: Doomsday shows opening")
    p.add_argument("--date", default="2026-12-17",
                   help="show date(s) YYYY-MM-DD, comma-separated (default 2026-12-17)")
    p.add_argument("--cinema", default="sathyam,palazzo,vr mall",
                   help='comma-separated cinema name words; "" = all (default "sathyam,palazzo,vr mall")')
    p.add_argument("--before", default="12:00", help="only shows starting before HH:MM (default 12:00)")
    p.add_argument("--time", default="", help="exact show time HH:MM (overrides --before)")
    p.add_argument("--lang", default="english", help='english / tamil / "" for all (default english)')
    p.add_argument("--format", default="infinity",
                   help='screen format word, e.g. "infinity", "imax", "3d"; "" = any (default infinity)')
    p.add_argument("--any-format-at", default="",
                   help='cinemas where any screen format is fine, e.g. "kamala" (default: none)')
    p.add_argument("--midnight-only-at", default="",
                   help='cinemas where only after-midnight shows (12:00-2:59 AM) count, e.g. "sangam" (default: none)')
    p.add_argument("--screen", default="", help="screen name word, e.g. sangam / padmam / imax")
    p.add_argument("--interval", type=float, default=2.0,
                   help="seconds between checks (default 2; each check downloads ~1 MB per language)")
    p.add_argument("--alert-existing", action="store_true",
                   help="also alarm for shows that already have seats when the script starts")
    p.add_argument("--test-alarm", action="store_true", help="fire the full loud alert once at start")
    p.add_argument("--max-minutes", type=float, default=0, help="stop after N minutes (0 = never)")
    p.add_argument("--state", default="tickets_state.json",
                   help="file that remembers seat counts across restarts (default tickets_state.json)")
    p.add_argument("--seat-watch", action="store_true",
                   help="watch ONE show for seats together in chosen rows, grab them, stop at the payment page")
    p.add_argument("--sw-cinema", default="sathyam", help="seat-watch cinema (default sathyam)")
    p.add_argument("--sw-date", default="2026-12-17", help="seat-watch date (default 2026-12-17)")
    p.add_argument("--sw-time", default="01:10 PM", help='seat-watch show time as on District (default "01:10 PM")')
    p.add_argument("--sw-lang", default="english", help="seat-watch language (default english)")
    p.add_argument("--sw-format", default="infinity", help="seat-watch screen format word (default infinity)")
    p.add_argument("--sw-rows", default="ELITE:A-I,PREMIUM:A-J",
                   help='classes and rows to accept (default "ELITE:A-I,PREMIUM:A-J")')
    p.add_argument("--sw-recheck", type=float, default=45,
                   help="re-check the seat map at least this often (s) while enough seats are free (default 45)")
    p.add_argument("--telegram-setup", action="store_true",
                   help="connect your Telegram bot for alerts (one time), then exit")
    p.add_argument("--login", action="store_true",
                   help="open the script's Firefox so you can sign in to District once, then exit")
    p.add_argument("--try-pick", action="store_true",
                   help="test seat picking on a show that's on sale now (see --try-show), then exit")
    p.add_argument("--try-show", default="1022244,2026-12-20,11:00 PM,30433",
                   help='show for --try-pick: "cinemaId,date,time,sessionId" (default: Sathyam 20 Dec 11:00 PM)')
    p.add_argument("--no-pick", action="store_true", help="only alert; don't open Firefox or pick seats")
    p.add_argument("--seats", type=int, default=2, help="how many seats together (default 2)")
    p.add_argument("--no-hold", action="store_true",
                   help="only select seats; don't press Proceed (no 7-minute hold)")
    p.add_argument("--rows", type=int, default=5, help=argparse.SUPPRESS)   # no longer used
    p.add_argument("--allow-side", action="store_true",
                   help="if no middle seats are free, pick side seats instead of leaving it to you")
    p.add_argument("--front-skip", type=int, default=5,
                   help="never pick the N rows nearest the screen (default 5)")
    args = p.parse_args()

    if args.telegram_setup:
        return telegram_setup()
    if args.seat_watch:
        global PROFILE_DIR
        PROFILE_DIR = SEATWATCH_PROFILE_DIR
        if args.login:
            login_flow()
            return 0
        if not os.path.isdir(PROFILE_DIR):
            print("Seat watch uses its own Firefox. Sign in once first:\n"
                  "  python3 tickets.py --seat-watch --login")
            return 1
        return seat_watch_main(args)
    if args.login:
        login_flow()
        return 0
    if not all(telegram_config()):
        print("NOTE: Telegram isn't set up yet, so you won't get phone alerts.\n"
              "      Run `python3 tickets.py --telegram-setup` once.\n", flush=True)
    booker_box = {"booker": None, "lock": threading.Lock()}

    def start_booker():
        # Only one Firefox start at a time; a second caller waits for the first.
        with booker_box["lock"]:
            if booker_box["booker"] is not None:
                return
            _start_booker()

    def _start_booker():
        try:
            booker_box["booker"] = Booker(args.seats, args.rows, args.allow_side, args.front_skip).start()
            print("\nFirefox is ready for seat picking (leave that window open).", flush=True)
        except Exception as e:
            print(f"\nSeat picking is off for now: couldn't start Firefox ({e}).\n"
                  "Alerts still work. It will try Firefox again when a show opens.", flush=True)

    can_pick = not args.no_pick and os.path.isdir(PROFILE_DIR)
    if not args.no_pick and not can_pick:
        print("Seat picking is off: run `python3 tickets.py --login` once first.\n")
    if args.try_pick:
        if not can_pick:
            return 1
        start_booker()
        booker = booker_box["booker"]
        if not booker:
            print("Can't test: Firefox didn't start (see above).")
            return 1
        try_pick_flow(booker, args.try_show)
        try:
            booker.driver.quit()
        except Exception:
            pass
        return 0
    if can_pick:
        threading.Thread(target=start_booker, daemon=True).start()
    args.cinemas = [c.strip().lower() for c in args.cinema.split(",") if c.strip()]
    args.any_format = [c.strip().lower() for c in args.any_format_at.split(",") if c.strip()]
    args.midnight_only = [c.strip().lower() for c in args.midnight_only_at.split(",") if c.strip()]
    args.dates = sorted(d.strip() for d in args.date.split(",") if d.strip())

    cutoff = args.time or args.before or "23:59"
    end_at = datetime.strptime(f"{args.dates[-1]} {cutoff}", "%Y-%m-%d %H:%M").replace(tzinfo=IST)
    deadline = time.time() + args.max_minutes * 60 if args.max_minutes else None

    what = (f"{args.cinema or 'all cinemas'} | {', '.join(args.dates)} | "
            f"{'at ' + args.time if args.time else 'before ' + args.before}"
            f"{' | ' + args.lang if args.lang else ''}{' | ' + args.format if args.format else ''}"
            f"{' (any format at ' + ', '.join(args.any_format) + ')' if args.format and args.any_format else ''}"
            f"{' | only 12-3 AM shows at ' + ', '.join(args.midnight_only) if args.midnight_only else ''}"
            f"{' | screen ' + args.screen if args.screen else ''}")
    print(f"Watching Avengers: Doomsday: {what}")
    print(f"Checking every {args.interval:g}s. Ctrl+C to stop.\n", flush=True)

    formats = []           # [(lang, fmt_id)]
    formats_at = 0
    seen = {}              # sid -> avail at last check
    alerted = set()        # sids already alarmed
    first = True

    # Pick up where a previous run left off (e.g. after an automatic restart),
    # so a show that opened while the script was down still sets off the alarm.
    signature = json.dumps([args.cinemas, args.dates, args.time, args.before,
                            args.lang, args.screen, args.format, args.any_format, args.midnight_only])
    try:
        with open(args.state) as f:
            saved = json.load(f)
        if saved.get("signature") == signature and time.time() - saved.get("saved_at", 0) < 6 * 3600:
            seen = {k: v for k, v in saved.get("seen", {}).items()}
            alerted = set(saved.get("alerted", []))
            first = False
            print(f"Resuming from {args.state}: remembering {len(seen)} shows, "
                  f"{len(alerted)} already alarmed.\n", flush=True)
    except FileNotFoundError:
        pass
    except Exception as e:
        print(f"(couldn't read {args.state}: {e}; starting fresh)")
    backoff = 0
    errors = 0
    warned = False
    status_shown = False
    current_hold = None    # (showTimeLocal, when) of the show we're holding
    startup = True         # first successful check of this run

    while True:
        if deadline and time.time() > deadline:
            print("\nReached max runtime; exiting.")
            return 0
        if now_ist() > end_at:
            print("\nThose show times have passed; nothing left to watch.")
            return 0

        stamp = now_ist().strftime("%H:%M:%S")
        try:
            # Refresh the list of languages every 10 minutes.
            pages = []
            first_page = None
            if not formats or time.time() - formats_at > 600:
                st = fetch_page(args.dates[0])
                formats = language_formats(st) or [("", None)]
                formats_at = time.time()
                first_page = st
            for d in args.dates:
                for lang, fmt in formats:
                    if args.lang and lang and args.lang.lower() not in lang.lower():
                        continue
                    keys = list(((first_page or {}).get("movieSessions") or {}).keys())
                    if d == args.dates[0] and fmt and any(k.lower() == f"{fmt}{d}".lower() for k in keys):
                        pages.append(first_page)  # already have this one
                        continue
                    pages.append(fetch_page(d, fmt))

            current = {}
            for st in pages:
                for cinema, s in sessions_from(st):
                    if wanted(cinema, s, args):
                        current[s.get("sid")] = (cinema, s)

            backoff = errors = 0
            warned = False

            newly_open = []
            for sid, (cinema, s) in sorted(current.items(), key=lambda kv: kv[1][1].get("showTimeLocal", "")):
                avail = s.get("avail") or 0
                before = seen.get(sid)
                if before != avail:
                    if status_shown:
                        print()
                        status_shown = False
                    tag = "OPEN " if avail > 0 else "full "
                    note = "" if before is None else f" (was {before})"
                    print(f"[{stamp}] {tag} {describe(cinema, s)}{note}")
                was_closed = (before is None or before == 0)
                existing_ok = args.alert_existing and startup
                if avail > 0 and sid not in alerted and ((was_closed and not first) or existing_ok):
                    newly_open.append((cinema, s))
                seen[sid] = avail

            if first:
                open_now = [(c, s) for c, s in current.values() if (s.get("avail") or 0) > 0]
                print(f"[{stamp}] Baseline: {len(current)} matching shows, {len(open_now)} with seats now.\n",
                      flush=True)
                if open_now:
                    summary = "\n".join(describe(c, s) for c, s in open_now[:15])
                    tg_send(f"👀 Watcher started: {len(open_now)} matching shows already have seats\n\n{summary}",
                            f"{MOVIE_PAGE}?fromdate={args.dates[0]}", silent=True)
                first = False
            if startup:
                if args.test_alarm:
                    big_alert("TEST - ticket alarm", "This is a test of the loud alert.",
                              f"{MOVIE_PAGE}?fromdate={args.dates[0]}", "This is a test of your ticket alarm.")
                startup = False

            try:
                with open(args.state + ".tmp", "w") as f:
                    json.dump({"signature": signature, "saved_at": time.time(), "seen": seen,
                               "alerted": sorted(alerted | {s.get("sid") for _, s in newly_open})}, f)
                os.replace(args.state + ".tmp", args.state)
            except Exception as e:
                print(f"(couldn't save state: {e})")

            if newly_open:
                lines = [describe(c, s) for c, s in newly_open]
                fmt = newly_open[0][1].get("fid") or newly_open[0][1].get("mcd")
                url = f"{MOVIE_PAGE}?{urllib.parse.urlencode({'frmtid': fmt, 'fromdate': newly_open[0][1].get('showDate') or args.dates[0]})}"
                title = f"SEATS OPEN: {short_cinema(newly_open[0][0])} {newly_open[0][1].get('showTimeText')}"
                if len(newly_open) > 1:
                    title += f" +{len(newly_open) - 1} more"
                print(f"\n[{stamp}] *** BOOKING OPEN ***\n  " + "\n  ".join(lines) + f"\n  -> {url}\n", flush=True)
                alarm = threading.Thread(target=big_alert, daemon=True, args=(
                    title, "\n".join(lines), url,
                    f"Tickets open at {short_cinema(newly_open[0][0])}. Book now.", not can_pick))
                alarm.start()
                alerted.update(s.get("sid") for _, s in newly_open)
                booker = booker_box["booker"]
                if booker is None and can_pick:
                    print("  (Firefox wasn't ready; starting it now...)", flush=True)
                    start_booker()
                    booker = booker_box["booker"]
                if booker:
                    def pref(item):
                        # Earliest show first; cinema order (PREFERENCE) only breaks ties.
                        name = item[0].lower()
                        rank = next((i for i, k in enumerate(PREFERENCE) if k in name), len(PREFERENCE))
                        return (str(item[1].get("showTimeLocal", "")), rank)
                    results, held = [], None
                    t_spot = time.time()
                    for cinema, sess in sorted(newly_open, key=pref):
                        try:
                            r = booker.open_and_pick(cinema, sess)
                            r += f"  [{time.time() - t_spot:.1f}s]"
                            # District allows one booking in progress at a time, so only the
                            # earliest show with seats picked goes on to Proceed/hold.
                            # Don't swap an active hold (~8 min) for a later show.
                            hold_active = current_hold and time.time() - current_hold[1] < 8 * 60
                            earlier = not hold_active or sess.get("showTimeLocal", "") < current_hold[0]
                            if booker.last_ok and held is None and earlier and not args.no_hold:
                                h = booker.proceed_to_review()
                                r += f"\n   -> {h}  [{time.time() - t_spot:.1f}s after spotting it]"
                                held = booker.driver.current_window_handle
                                current_hold = (sess.get("showTimeLocal", ""), time.time())
                        except Exception as e:
                            r = f"{short_cinema(cinema)} {sess.get('showTimeText')}: seat picking failed ({e})"
                        print("  " + r, flush=True)
                        results.append(r)
                    if held:
                        booker.driver.switch_to.window(held)
                    booker.bring_to_front()
                    head = ("Seats HELD (~7 min) - pay on your Mac now" if held
                            else "Seats picked - press Proceed on your Mac")
                    msg = "\n".join(results) + ("\n\nOpen Firefox on your Mac and press Pay now before the timer runs out."
                                               if held else "\n\nOpen Firefox on your Mac, check the seats and press Proceed.")
                    tg_send(f"💺 {head}\n\n{msg}")
                alarm.join(timeout=60)
            elif not first:
                print(f"[{stamp}] watching {len(current)} shows, no new openings", end="\r", flush=True)
                status_shown = True

        except urllib.error.HTTPError as e:
            status_shown = False
            errors += 1
            backoff = min(60, max(5, backoff * 2))
            print(f"\n[{stamp}] District returned HTTP {e.code} (temporary); retrying in {backoff}s", flush=True)
            time.sleep(backoff)
        except Exception as e:
            errors += 1
            backoff = min(30, max(2, backoff * 2))
            print(f"\n[{stamp}] error: {e}; retrying in {backoff}s", flush=True)
            time.sleep(backoff)

        if errors >= 10 and not warned:
            tg_send("⚠️ Ticket watcher can't reach District: 10 checks in a row failed. "
                    "It keeps retrying, but check manually for now.", MOVIE_PAGE)
            warned = True

        time.sleep(args.interval + random.uniform(0, 0.3))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
        sys.exit(0)
