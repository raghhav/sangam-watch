# sangam-watch

`tickets.py` watches District (Chennai) for Avengers: Doomsday shows that open up, alerts you on Telegram (your own bot, set up with `--telegram-setup`), and picks seats in its own Firefox window.

By default it watches English, MS Infinity Vision 3D morning shows (before 12:00) at PVR Sathyam, Palazzo and VR Mall on 17 Dec 2026. Run `python tickets.py --help` for the options, for example `--date 2026-12-17,2026-12-19`, `--cinema pvr --format "" --lang ""` or `--before 10:30`.

Alert settings come from environment variables: `NTFY_TOPIC`, `PUSHOVER_USER`, `PUSHOVER_TOKEN` and `CALLMEBOT_USER`.

District blocks GitHub-hosted runners (HTTP 403), so run it on your own computer.

## Seat watch (one show, seats together in chosen rows)

    python3 tickets.py --seat-watch --login          # once: sign in to District in the seat-watch Firefox
    python3 tickets.py --seat-watch --interval 5     # defaults: Sathyam, 17 Dec, 01:10 PM, English, Infinity Vision 3D,
                                                     #           2 seats together in Elite A-I or Premium A-J

When 2 seats side by side free up in those rows it selects them, presses Proceed and stops at
"Review your booking" (it never presses Pay now), then sends a Telegram alert. Change the show with
--sw-cinema / --sw-date / --sw-time / --sw-format and the rows with --sw-rows "ELITE:A-I,PREMIUM:A-J".

Telegram buttons under every "SEATS HELD" message:
- **Skip these seats**: drop them and look for other seats (the old hold just runs out).
- **Keep holding**: when the ~7-minute timer ends, select the same seats again straight away.
- **Book now (District)**: opens the cinema page on your phone; the held seats show as selected for your account.
- **Paid - stop watching**: stops the script. You can also send /skip, /hold or /stop to the bot.
