# sangam-watch

Checks every second whether the **9:25 AM show of Avengers: Doomsday on the big Sangam screen** (Sangam Cinemas, Kilpauk, Chennai, 17 Dec 2026) has seats on sale on District, and pushes an alert to your phone through [ntfy](https://ntfy.sh).

- Runs on GitHub Actions: an hourly schedule, with one run always checking and one queued behind it.
- Phone alerts go to the ntfy topic stored in the `NTFY_TOPIC` repo secret.
- After it sends the alert, it turns its own schedule off. To start it again, go to **Actions → Sangam 9:25 watcher → Enable workflow**.
- It stops on its own once the show time has passed.

Run locally: `python sangam_watch.py --help`
