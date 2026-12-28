"""Improvement data: with the user's consent, send each scan's card image and results to the developer.

Nothing is collected until the user agrees (asked once at start-up, changeable in the I settings window).
Each report holds the flattened card crop (the card only, as a JPEG), what the scanner suggested and why,
and what the user then did (kept, picked another, skipped, undid, changed the finish). A random install ID
groups one computer's reports; no name, account, inventory token or other file is sent.

Reports wait in the local database for FEEDBACK_SEND_DELAY_SECONDS so the user's choice and any undo are
included, then a background thread sends them. Turning sharing off deletes the ones not yet sent.
"""

import base64
import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone

import cv2
import numpy as np
import requests

import config
from app_version import VERSION
from database import open_database
from ui_text import draw_text, fit_text

SCHEMA = 1
MAX_QUEUED = 300  # unsent reports kept locally (about 30 MB); the oldest are dropped beyond this
POLL_SECONDS = 3.0
MAX_BACKOFF_SECONDS = 900.0


def ensure_schema(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS feedback_outbox (
            id TEXT PRIMARY KEY NOT NULL,
            report TEXT NOT NULL,
            image BLOB,
            send_after REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0
        )
        """
    )


def _get(connection, key):
    row = connection.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _set(connection, key, value):
    connection.execute(
        "INSERT INTO app_settings (key, value) VALUES (?, ?) "
        "ON CONFLICT (key) DO UPDATE SET value=excluded.value", (key, value))


def consent(connection):
    """True or False once the user has answered, None before."""
    value = _get(connection, "feedback_consent")
    return None if value is None else value == "yes"


def set_consent(connection, agreed):
    ensure_schema(connection)
    with connection:
        _set(connection, "feedback_consent", "yes" if agreed else "no")
        if not agreed:  # withdrawing also drops what hasn't left yet
            connection.execute("DELETE FROM feedback_outbox")


def install_id(connection):
    value = _get(connection, "feedback_install_id")
    if value is None:
        value = uuid.uuid4().hex
        with connection:
            _set(connection, "feedback_install_id", value)
    return value


# ------------------------------------------------------------------ recording (main thread)

def build_report(scan_mode, frame_shape, matches, details, trace, workflow):
    """The scan's results; the outcome is filled in by later updates."""
    evidence = trace.get("evidence", {})
    candidates = []
    for card_id, score in matches[:5]:
        card = details.get(card_id, {})
        distance, color = evidence.get(card_id, (None, None))
        candidates.append({
            "scryfall_id": card_id, "name": card.get("name"), "set": card.get("set_code"),
            "number": card.get("collector_number"), "score": round(float(score), 4),
            "art_distance": distance, "art_color": None if color is None else round(float(color), 3),
        })
    if not matches:
        outcome = "no_match"
    elif workflow.pending:
        outcome = "needs_choice"
    else:
        outcome = "auto_added"
    return {
        "schema": SCHEMA,
        "scanned_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "scan_mode": scan_mode,
        "game": workflow.game,
        "frame": [int(frame_shape[1]), int(frame_shape[0])],
        "method": trace.get("method"),
        "collector_number_read": trace.get("collector_match", False),
        "confirmed_by_art": trace.get("confirmed"),
        "candidates": candidates,
        "outcome": outcome,
        "finish": workflow.finish if outcome == "auto_added" else None,
    }


def record(connection, crop, report, delay=None):
    """Queue a report with the card image. Returns its id, or None when sharing is off."""
    if not consent(connection):
        return None
    ensure_schema(connection)
    ok, encoded = cv2.imencode(".jpg", crop, [cv2.IMWRITE_JPEG_QUALITY, 85])
    image = encoded.tobytes() if ok else None
    report_id = str(uuid.uuid4())
    delay = config.FEEDBACK_SEND_DELAY_SECONDS if delay is None else delay
    with connection:
        connection.execute(
            "INSERT INTO feedback_outbox (id, report, image, send_after) VALUES (?, ?, ?, ?)",
            (report_id, json.dumps(report), image, time.time() + delay))
        connection.execute(
            "DELETE FROM feedback_outbox WHERE id NOT IN "
            "(SELECT id FROM feedback_outbox ORDER BY send_after DESC LIMIT ?)", (MAX_QUEUED,))
    return report_id


def update(connection, report_id, delay=None, **fields):
    """Add what the user did to a queued report (no-op once sent or when sharing is off)."""
    if report_id is None:
        return
    ensure_schema(connection)
    row = connection.execute("SELECT report FROM feedback_outbox WHERE id=?", (report_id,)).fetchone()
    if row is None:
        return
    report = json.loads(row[0])
    report.update(fields)
    delay = config.FEEDBACK_SEND_DELAY_SECONDS if delay is None else delay
    with connection:
        connection.execute("UPDATE feedback_outbox SET report=?, send_after=? WHERE id=?",
                           (json.dumps(report), time.time() + delay, report_id))


# ------------------------------------------------------------------ sending

def send_due(connection, now=None, session=requests, log=print):
    """Send every due report once. Returns the number sent; stops at the first network failure."""
    ensure_schema(connection)
    now = time.time() if now is None else now
    sent = 0
    rows = connection.execute(
        "SELECT id, report, image, attempts FROM feedback_outbox WHERE send_after<=? ORDER BY send_after",
        (now,)).fetchall()
    for report_id, report, image, attempts in rows:
        if not consent(connection):
            return sent
        body = {"id": report_id, "install_id": install_id(connection), "app_version": VERSION,
                "report": json.loads(report),
                "image_jpeg_b64": base64.b64encode(image).decode() if image else None}
        try:
            response = session.post(config.FEEDBACK_URL, json=body, timeout=(10, 60),
                                    headers={"User-Agent": config.SCRYFALL_USER_AGENT})
            status = response.status_code
        except requests.RequestException as error:
            status, detail = None, str(error)
        else:
            detail = f"HTTP {status}"
        if status in (200, 201) or (status is not None and 400 <= status < 500 and status != 429):
            # Accepted, or refused for good (malformed): either way it shouldn't be sent again.
            with connection:
                connection.execute("DELETE FROM feedback_outbox WHERE id=?", (report_id,))
            if status in (200, 201):
                sent += 1
            else:
                log(f"Improvement data: a report was refused ({detail}).", flush=True)
            continue
        backoff = min(MAX_BACKOFF_SECONDS, 30.0 * 2 ** attempts)
        with connection:
            connection.execute("UPDATE feedback_outbox SET attempts=attempts+1, send_after=? WHERE id=?",
                               (now + backoff, report_id))
        break  # unreachable or busy: try the rest later
    return sent


class Sender:
    """Background thread that sends queued reports while the scanner runs."""

    def __init__(self, path=None, log=print):
        self.path = path or config.DATABASE_PATH
        self.log = log
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        if self.thread is not None and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name="feedback", daemon=True)
        self.thread.start()

    def stop(self, timeout=5.0):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout)

    def _run(self):
        try:
            with closing(open_database(self.path)) as connection:
                while not self.stop_event.is_set():
                    if consent(connection):
                        send_due(connection, log=self.log)
                    self.stop_event.wait(POLL_SECONDS)
        except sqlite3.Error as error:
            self.log(f"Improvement data: sending stopped: {error}", flush=True)


# ------------------------------------------------------------------ asking

CONSENT_LINES = (
    "If you agree, each scan sends the developer (inventory.boomtowncards.com):",
    "  - the picture of the card the scanner cropped (only the card),",
    "  - what it read and suggested, and what you then chose, skipped or undid.",
    "A random install number groups your scans. No name, account, token or other files.",
    "Change this any time with I (settings). Turning it off deletes anything not yet sent.",
)


def ask_consent(window, connection):
    """Ask once; returns the answer, or None if the window was closed (asked again next time)."""
    canvas = np.full((360, 800, 3), (35, 29, 24), dtype=np.uint8)
    labels = [("Help improve BOOM TOWN VISION?", (20, 15), 30, (255, 255, 255), 0)]
    labels += [(fit_text(line, 19, 760), (20, 70 + index * 34), 19, (225, 225, 225), 0)
               for index, line in enumerate(CONSENT_LINES)]
    labels.append(("Y: share scan data | N: don't share", (20, 300), 22, (0, 255, 0), 0))
    cv2.imshow(window, draw_text(canvas, labels))
    while True:
        key = cv2.waitKey(50) & 0xFF
        if key in (ord("y"), ord("Y"), ord("n"), ord("N")):
            agreed = key in (ord("y"), ord("Y"))
            set_consent(connection, agreed)
            print("Sharing improvement data." if agreed else "Not sharing improvement data.", flush=True)
            return agreed
        if cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
            return None
