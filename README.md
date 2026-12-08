# sangam-watch

`tickets.py` watches District (Chennai) for Avengers: Doomsday shows that open up and alerts you: a beep on your computer, ntfy and Pushover alerts on your phone, and an optional Telegram call.

By default it watches morning shows (before 12:00) at every PVR on 17 Dec 2026. Run `python tickets.py --help` for the options, for example `--cinema pvr,inox`, `--cinema sangam --time 09:25 --screen sangam` or `--lang tamil`.

Alert settings come from environment variables: `NTFY_TOPIC`, `PUSHOVER_USER`, `PUSHOVER_TOKEN` and `CALLMEBOT_USER`.

District blocks GitHub-hosted runners (HTTP 403), so run it on your own computer.
