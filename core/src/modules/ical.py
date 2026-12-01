"""iCalendar (RFC 5545) export — vlastný kalendár, nezávislý od Google.

Generuje .ics, ktorý sa dá importovať do hociktorého kalendára (telefón, Outlook…).
"""
from datetime import datetime


def _dt(iso):
    """ISO '2026-06-18T06:30:00' → '20260618T063000'. Bez tz = floating local time."""
    try:
        d = datetime.fromisoformat(iso.replace("Z", ""))
        return d.strftime("%Y%m%dT%H%M%S")
    except Exception:
        return datetime.now().strftime("%Y%m%dT%H%M%S")


def _esc(s):
    return (str(s or "").replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n"))   # A11 (1. 12. 2026): osamotený CR by v čítačke začal nový riadok (vlastnosť navyše)


def build_ics(events, calname="Email-Tasks V5"):
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0",
        "PRODID:-//Email-Tasks V5//SK", "CALSCALE:GREGORIAN",
        f"X-WR-CALNAME:{_esc(calname)}",
    ]
    stamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    for e in events:
        lines += [
            "BEGIN:VEVENT",
            f"UID:{e.get('ical_uid') or ('evt-' + str(e.get('id')))}@emailtasks-v5",
            f"DTSTAMP:{stamp}",
            f"DTSTART:{_dt(e.get('start'))}",
            f"DTEND:{_dt(e.get('end') or e.get('start'))}",
            f"SUMMARY:{_esc(e.get('summary'))}",
        ]
        if e.get("location"):
            lines.append(f"LOCATION:{_esc(e['location'])}")
        if e.get("notes"):
            lines.append(f"DESCRIPTION:{_esc(e['notes'])}")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
