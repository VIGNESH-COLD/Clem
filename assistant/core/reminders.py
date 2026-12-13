"""Persistent local reminders. Delivery is claimed once by the running GUI."""

import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path


class Reminders:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS reminders ("
                       "id INTEGER PRIMARY KEY, message TEXT NOT NULL, due TEXT NOT NULL, "
                       "delivered INTEGER NOT NULL DEFAULT 0)")

    def add(self, message: str, due: datetime) -> int:
        message = message.strip()
        if not message or len(message) > 500:
            raise ValueError("Reminder text must be 1 to 500 characters.")
        if due <= datetime.now().astimezone():
            raise ValueError("Reminder time must be in the future.")
        with closing(sqlite3.connect(self.path)) as db, db:
            if db.execute("SELECT COUNT(*) FROM reminders WHERE delivered = 0").fetchone()[0] >= 100:
                raise ValueError("Too many pending reminders (maximum 100).")
            return db.execute("INSERT INTO reminders (message, due) VALUES (?, ?)",
                              (message, due.isoformat())).lastrowid

    def pending(self) -> list[tuple[int, str, datetime]]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT id, message, due FROM reminders WHERE delivered = 0 ORDER BY due").fetchall()
        return [(identifier, message, datetime.fromisoformat(due)) for identifier, message, due in rows]

    def claim_due(self, now: datetime | None = None) -> list[tuple[int, str]]:
        now = now or datetime.now().astimezone()
        with closing(sqlite3.connect(self.path)) as db, db:
            rows = db.execute("SELECT id, message FROM reminders WHERE delivered = 0 AND due <= ? ORDER BY due",
                              (now.isoformat(),)).fetchall()
            db.executemany("UPDATE reminders SET delivered = 1 WHERE id = ?", ((row[0],) for row in rows))
        return rows

    def cancel(self, identifier: int) -> bool:
        with closing(sqlite3.connect(self.path)) as db, db:
            return bool(db.execute("DELETE FROM reminders WHERE id = ? AND delivered = 0", (identifier,)).rowcount)


def handle_reminder(command: str, reminders: Reminders, now: datetime | None = None) -> str | None:
    """Handle explicit reminder commands without granting the LLM scheduling authority."""
    now = now or datetime.now().astimezone()
    text = command.strip().rstrip(".")
    if re.fullmatch(r"(?:list|show) (?:my )?reminders", text, re.I):
        rows = reminders.pending()
        return "\n".join(f"#{i}: {msg} — {due:%Y-%m-%d %H:%M}" for i, msg, due in rows) or "No pending reminders."
    cancel = re.fullmatch(r"(?:cancel|delete) reminder #?(\d+)", text, re.I)
    if cancel:
        return "Reminder cancelled." if reminders.cancel(int(cancel[1])) else "No pending reminder with that number."
    relative = re.fullmatch(r"remind me to (.+?) in (\d+) (minutes?|hours?|days?)", text, re.I | re.S)
    absolute = re.fullmatch(r"remind me to (.+?) at (\d{1,2}):(\d{2})", text, re.I | re.S)
    if not relative and not absolute:
        return None
    try:
        if relative:
            count = int(relative[2])
            if not 1 <= count <= 365:
                raise ValueError("Use a number between 1 and 365.")
            unit = relative[3].lower().rstrip("s")
            due = now + timedelta(**{unit + "s": count})
            message = relative[1]
        else:
            hour, minute = int(absolute[2]), int(absolute[3])
            if hour > 23 or minute > 59:
                raise ValueError("Use a valid 24-hour time (HH:MM).")
            due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if due <= now:
                due += timedelta(days=1)
            message = absolute[1]
        identifier = reminders.add(message, due)
        return f"Reminder #{identifier} set for {due:%Y-%m-%d %H:%M}: {message.strip()}"
    except ValueError as error:
        return f"Error: {error}"
