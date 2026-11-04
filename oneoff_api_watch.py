#!/usr/bin/env python3
"""One-off API watch for a late-released day (e.g. around DST), separate from the daemon.

Waits until --start, logs in once, polls fast around --burst, then every api_slow_poll_ms
until --until. Target date = today + days_in_advance (run after midnight).
Usage: python3 oneoff_api_watch.py --start 00:58 --burst 01:00 --until 06:00
"""
import argparse
from datetime import datetime
import reserve_squash as rs

def at(hhmm):
    h, m = map(int, hhmm.split(":"))
    return datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="00:58"); ap.add_argument("--burst", default="01:00"); ap.add_argument("--until", default="06:00")
    a = ap.parse_args()
    u = rs.USERS[0]
    snipe = u["config"]["snipe"]
    g = rs.GymReservation(u["config"], headless=True, user_label=u["name"])
    g.wait_until(at(a.start), "ONE-OFF START")
    with g:
        target = g.get_target_date(for_snipe=True)
        prefs = g.get_preferred_times_for_day(target.strftime("%A"))
        if not (g.login() and g.open_booking_form() and g.fill_booking_form() and g.api_ready()):
            rs.logger.error(f"[{u['name']}] One-off: could not get to the booking form"); raise SystemExit(1)
        existing = g.api_existing_booking(target)
        if existing:
            rs.logger.info(f"[{u['name']}] One-off: already booked {existing['StartDateTime']}"); raise SystemExit(0)
        slot = g.api_snipe(target, prefs, until=at(a.until), burst_at=at(a.burst), idle_poll_ms=snipe.get("api_slow_poll_ms", 15000))
        rs.logger.info(f"[{u['name']}] One-off API watch finished: {slot or 'nothing booked'}")
