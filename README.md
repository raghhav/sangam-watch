# sangam-watch

`tickets.py` watches District (Chennai) for Avengers: Doomsday shows that open up, alerts you on Telegram (your own bot, set up with `--telegram-setup`), and picks seats in its own Firefox window.

By default it watches English, MS Infinity Vision 3D morning shows (before 12:00) at PVR Sathyam, Palazzo and VR Mall on 17 Dec 2026. Run `python tickets.py --help` for the options, for example `--date 2026-12-17,2026-12-19`, `--cinema pvr --format "" --lang ""` or `--before 10:30`.

Alert settings come from environment variables: `NTFY_TOPIC`, `PUSHOVER_USER`, `PUSHOVER_TOKEN` and `CALLMEBOT_USER`.

District blocks GitHub-hosted runners (HTTP 403), so run it on your own computer.
