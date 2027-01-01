"""Send logged scans to a Card Inventory server (optional).

Off until connected with ``--connect-inventory``. Each logged scan is queued in
the local database and sent after a short delay, so the foil toggle and undo
still apply before it leaves. Sending reuses one idempotency key per scan, so a
retry after a network error never adds a card twice.
"""

import json
import sqlite3
import threading
import time
import uuid
from contextlib import closing

import requests
from urllib3.exceptions import NewConnectionError

import config
from database import open_database


SCANS_PATH = "/scanner/scans"
SETTING_KEYS = ("inventory_url", "inventory_token", "inventory_ca_file")
POLL_SECONDS = 2.0
MAX_BACKOFF_SECONDS = 300.0
HELD = 1e12  # send_after of a scan whose condition is still being asked


def ensure_schema(connection):
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS inventory_outbox (
            history_id INTEGER PRIMARY KEY NOT NULL REFERENCES scan_history (id),
            idempotency_key TEXT NOT NULL UNIQUE,
            candidates TEXT NOT NULL,
            finish TEXT NOT NULL,
            state TEXT NOT NULL DEFAULT 'pending'
                CHECK (state IN ('pending', 'sending', 'sent', 'failed')),
            send_after REAL NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            last_error TEXT,
            result TEXT,
            condition TEXT,
            uncertain INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    columns = {row[1] for row in connection.execute("PRAGMA table_info(inventory_outbox)")}
    # Scans queued by an older version: all Magic, and without a condition, which the inventory counts as near mint.
    for name, kind in (("game", "TEXT NOT NULL DEFAULT 'magic'"), ("condition", "TEXT"),
                       ("uncertain", "INTEGER NOT NULL DEFAULT 0")):
        if name not in columns:
            try:
                with connection:
                    connection.execute(f"ALTER TABLE inventory_outbox ADD COLUMN {name} {kind}")
            except sqlite3.OperationalError as error:
                if "duplicate column" not in str(error):  # the sending thread may have just added it
                    raise


# How the inventory calls each game's card id.
CARD_ID_KEYS = {"magic": "scryfall_id", "riftbound": "riftbound_id"}


def _get(connection, key):
    row = connection.execute("SELECT value FROM app_settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def _set(connection, key, value):
    if value is None:
        connection.execute("DELETE FROM app_settings WHERE key=?", (key,))
    else:
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def settings(connection):
    """Return {url, token, ca_file} when connected, else None."""
    values = {key: _get(connection, key) for key in SETTING_KEYS}
    if not values["inventory_url"] or not values["inventory_token"]:
        return None
    return {"url": values["inventory_url"], "token": values["inventory_token"],
            "ca_file": values["inventory_ca_file"]}


def auto_add_enabled(connection):
    """Whether newly logged scans are sent. On by default once connected."""
    return _get(connection, "inventory_auto_add") != "0"


def set_auto_add(connection, enabled):
    with connection:
        _set(connection, "inventory_auto_add", "1" if enabled else "0")


def short_status(connection, refused=False):
    """One line for the scanner window, or None when not connected. refused: the token no longer works."""
    if settings(connection) is None:
        return None
    label = "Inventory: auto-add ON" if auto_add_enabled(connection) else "Inventory: auto-add OFF"
    if refused:
        return f"{label} - TOKEN REFUSED, nothing is sent: press I to reconnect"
    ensure_schema(connection)
    counts = dict(connection.execute(
        "SELECT state, count(*) FROM inventory_outbox WHERE state<>'sent' GROUP BY state").fetchall())
    waiting = counts.get("pending", 0) + counts.get("sending", 0)
    trouble = connection.execute(
        "SELECT 1 FROM inventory_outbox WHERE state='pending' AND attempts>0 LIMIT 1").fetchone()
    if waiting:
        label += f", {waiting} waiting" + (" - can't reach it, trying again" if trouble else "")
    if counts.get("failed"):
        label += f", {counts['failed']} NOT ACCEPTED"
    return label


def install_id(connection):
    value = _get(connection, "inventory_install_id")
    if value is None:
        value = uuid.uuid4().hex[:12]
        with connection:
            _set(connection, "inventory_install_id", value)
    return value


# ------------------------------------------------------------------ queue (main thread)

def enqueue(connection, scan, candidates, delay=None, condition=None, held=False):
    """Queue a logged scan. candidates: [(card id, score), ...], best first. held: wait for set_condition."""
    if settings(connection) is None or scan.history_id is None or not auto_add_enabled(connection):
        return False
    ensure_schema(connection)
    delay = config.INVENTORY_SEND_DELAY_SECONDS if delay is None else delay
    key = f"btv-{install_id(connection)}-{scan.history_id}"
    payload = json.dumps([[card_id, round(float(score), 4)] for card_id, score in candidates])
    with connection:
        connection.execute(
            "INSERT INTO inventory_outbox (history_id, idempotency_key, candidates, finish, send_after, game, condition) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (scan.history_id, key, payload, scan.finish, HELD if held else time.time() + delay, scan.game,
             condition),
        )
    return True


def _state(connection, history_id):
    """A waiting scan that got no clear answer counts as sent: the inventory may have it, and keeps its first version."""
    ensure_schema(connection)
    row = connection.execute(
        "SELECT state, uncertain FROM inventory_outbox WHERE history_id=?", (history_id,)
    ).fetchone()
    if row is None:
        return None
    return "sending" if row[1] and row[0] == "pending" else row[0]


def hold(connection, history_id):
    """Keep a queued scan back while its condition is asked again. Returns the row's state like change_finish."""
    ensure_schema(connection)
    with connection:
        connection.execute("UPDATE inventory_outbox SET send_after=? "
                           "WHERE history_id=? AND state='pending' AND NOT uncertain", (HELD, history_id))
    return _state(connection, history_id)


def change_finish(connection, history_id, finish, delay=None):
    """Update a queued scan's finish. Returns the row's state, or None if never queued.
    'pending' means the change will be sent; any other state means it already left."""
    delay = config.INVENTORY_SEND_DELAY_SECONDS if delay is None else delay
    ensure_schema(connection)
    with connection:
        connection.execute(
            "UPDATE inventory_outbox SET finish=?, send_after=CASE WHEN send_after>=? THEN send_after ELSE ? END "
            "WHERE history_id=? AND state='pending' AND NOT uncertain",
            (finish, HELD, time.time() + delay, history_id),
        )
    return _state(connection, history_id)


def set_condition(connection, history_id, condition, delay=None):
    """Set a queued scan's condition and let it go. Returns the row's state like change_finish."""
    delay = config.INVENTORY_SEND_DELAY_SECONDS if delay is None else delay
    ensure_schema(connection)
    with connection:
        connection.execute(
            "UPDATE inventory_outbox SET condition=?, send_after=? "
            "WHERE history_id=? AND state='pending' AND NOT uncertain",
            (condition, time.time() + delay, history_id))
    return _state(connection, history_id)


def cancel(connection, history_id):
    """Drop a queued scan before it is sent. Returns the prior state, or None if never queued."""
    state = _state(connection, history_id)
    if state == "pending":
        with connection:
            cursor = connection.execute(
                "DELETE FROM inventory_outbox WHERE history_id=? AND state='pending' AND NOT uncertain", (history_id,)
            )
        if cursor.rowcount == 1:
            return "pending"
        state = _state(connection, history_id)
    return state


# ------------------------------------------------------------------ sending

class PermanentError(Exception):
    """The server rejected this scan; retrying unchanged will not help."""


class NoAnswer(ConnectionError):
    """The scan may have arrived: the connection broke, or something in between gave up, after it was sent."""


def _never_left(error):
    """Whether a failed request certainly didn't reach the server."""
    reason = getattr(error.args[0], "reason", None) if error.args else None
    return (isinstance(error, (requests.exceptions.ConnectTimeout, requests.exceptions.SSLError,
                               requests.exceptions.ProxyError))
            or isinstance(reason, NewConnectionError))


class AuthError(Exception):
    """The token was refused; stop sending until reconnected."""


def post_scan(conf, key, candidates, finish, session=requests, game="magic", condition=None):
    body = {
        "idempotency_key": key,
        "game_slug": game,
        "finish_code": finish,
        "candidates": [{CARD_ID_KEYS[game]: card_id, "score": score} for card_id, score in candidates],
    }
    if condition:
        body["condition_code"] = condition
    try:
        response = session.post(
            conf["url"].rstrip("/") + SCANS_PATH, json=body, timeout=(10, 30),
            headers={"Authorization": f"Bearer {conf['token']}", "User-Agent": config.SCRYFALL_USER_AGENT},
            verify=conf.get("ca_file") or True,
        )
    except requests.RequestException as error:
        raise (ConnectionError if _never_left(error) else NoAnswer)(str(error)) from error
    if response.status_code in (200, 201):
        return response.json()
    if response.status_code in (401, 403):
        raise AuthError(f"Inventory refused the scanner token (HTTP {response.status_code}).")
    # Too early, too slow or too many at once: the scan itself is fine, so it waits and is sent again.
    if 400 <= response.status_code < 500 and response.status_code not in (408, 425, 429):
        raise PermanentError(f"HTTP {response.status_code}: {response.text[:300]}")
    raise (NoAnswer if response.status_code in (500, 502, 504) else ConnectionError)(f"HTTP {response.status_code}")


def send_due(connection, conf, now=None, session=requests, log=print):
    """Send every due pending scan once. Returns the number sent."""
    ensure_schema(connection)
    now = time.time() if now is None else now
    sent = 0
    rows = connection.execute(
        "SELECT history_id, idempotency_key, candidates, finish, attempts, game, condition FROM inventory_outbox "
        "WHERE state='pending' AND send_after<=? ORDER BY history_id",
        (now,),
    ).fetchall()
    for history_id, key, candidates, finish, attempts, game, condition in rows:
        with connection:
            claimed = connection.execute(
                "UPDATE inventory_outbox SET state='sending' "
                "WHERE history_id=? AND state='pending' AND finish=? AND condition IS ? AND send_after<=?",
                (history_id, finish, condition, now),
            ).rowcount
        if not claimed:
            continue  # cancelled or changed since read; pick it up next round
        try:
            result = post_scan(conf, key, json.loads(candidates), finish, session, game, condition)
        except AuthError:
            with connection:
                connection.execute(
                    "UPDATE inventory_outbox SET state='pending' WHERE history_id=?", (history_id,)
                )
            raise
        except PermanentError as error:
            with connection:
                connection.execute(
                    "UPDATE inventory_outbox SET state='failed', uncertain=0, attempts=attempts+1, last_error=? "
                    "WHERE history_id=?",
                    (str(error), history_id),
                )
            log(f"Inventory: scan {history_id} was not accepted: {error}", flush=True)
            continue
        except (ConnectionError, ValueError) as error:
            backoff = min(MAX_BACKOFF_SECONDS, 5.0 * 2 ** attempts)
            with connection:
                connection.execute(
                    "UPDATE inventory_outbox SET state='pending', attempts=attempts+1, last_error=?, "
                    "send_after=?, uncertain=max(uncertain, ?) WHERE history_id=?",
                    (str(error), now + backoff, isinstance(error, (NoAnswer, ValueError)), history_id),
                )
            log(f"Inventory: could not reach the server ({error}); will retry.", flush=True)
            break  # the server is unreachable; don't hammer it with the rest
        with connection:
            connection.execute(
                "UPDATE inventory_outbox SET state='sent', attempts=attempts+1, last_error=NULL, result=? "
                "WHERE history_id=?",
                (json.dumps(result), history_id),
            )
        sent += 1
        status = result.get("review_status")
        where = "added to stock" if status == "auto_accepted" else "sent to the review queue"
        log(f"Inventory: scan {history_id} {where}.", flush=True)
    return sent


def database_file(connection):
    """The file behind a connection, so the sender thread opens the same database."""
    return connection.execute("PRAGMA database_list").fetchone()[2]


class Sender:
    """Background thread that drains the outbox while the scanner runs."""

    def __init__(self, path=None, log=print):
        self.path = path or config.DATABASE_PATH
        self.log = log
        self.stop_event = threading.Event()
        self.thread = None
        self.refused = False  # the inventory refused the token

    def start(self):
        """Start sending if connected. Safe to call again, e.g. after connecting in settings."""
        if self.thread is not None and self.thread.is_alive():
            return True
        self.stop_event.clear()
        self.refused = False
        with closing(open_database(self.path)) as connection:
            if settings(connection) is None:
                return False
            ensure_schema(connection)
            with connection:  # a crash mid-send leaves 'sending'; the same key makes a resend safe
                connection.execute("UPDATE inventory_outbox SET state='pending', uncertain=1 WHERE state='sending'")
        self.thread = threading.Thread(target=self._run, name="inventory-sync", daemon=True)
        self.thread.start()
        return True

    def stop(self, timeout=5.0):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout)

    def _run(self):
        try:
            with closing(open_database(self.path)) as connection:
                while not self.stop_event.is_set():
                    conf = settings(connection)
                    if conf is None:
                        return
                    try:
                        send_due(connection, conf, log=self.log)
                    except AuthError as error:
                        self.refused = True
                        self.log(f"Inventory: {error} Sending paused; press I in the scanner to reconnect.",
                                 flush=True)
                        return
                    self.stop_event.wait(POLL_SECONDS)
        except sqlite3.Error as error:
            self.log(f"Inventory: sync stopped: {error}", flush=True)


# ------------------------------------------------------------------ setup commands

def check_connection(conf, session=requests):
    """A scanner token passes auth and then fails body validation (422); a bad one gets 401/403."""
    try:
        response = session.post(
            conf["url"].rstrip("/") + SCANS_PATH, json={}, timeout=(10, 30),
            headers={"Authorization": f"Bearer {conf['token']}", "User-Agent": config.SCRYFALL_USER_AGENT},
            verify=conf.get("ca_file") or True,
        )
    except requests.exceptions.SSLError as error:
        raise RuntimeError(
            "The server's certificate is not trusted. For https://localhost, pass the Caddy root "
            f"certificate with --inventory-ca-file. ({error})"
        ) from error
    except requests.RequestException as error:
        raise RuntimeError(f"Could not reach {conf['url']}: {error}") from error
    if response.status_code in (401, 403):
        raise RuntimeError("The server refused the token. Create a device token with role 'scanner'.")
    if response.status_code != 422:
        raise RuntimeError(f"Unexpected reply from {conf['url']} (HTTP {response.status_code}); "
                           "is this the Card Inventory address?")


def connect(connection, url, token, ca_file=None, session=requests):
    """Check and save the connection. A blank token keeps the saved one (to change only the address)."""
    url = url.strip().rstrip("/")
    if not token or not token.strip():
        token = _get(connection, "inventory_token") or ""
    if not token.strip():
        raise RuntimeError("Paste the scanner device token.")
    if not url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise RuntimeError("Use an https:// address (plain http is only allowed for localhost).")
    conf = {"url": url, "token": token.strip(), "ca_file": ca_file}
    check_connection(conf, session)
    with connection:
        _set(connection, "inventory_url", conf["url"])
        _set(connection, "inventory_token", conf["token"])
        _set(connection, "inventory_ca_file", ca_file)
    ensure_schema(connection)


def disconnect(connection):
    with connection:
        for key in SETTING_KEYS:
            _set(connection, key, None)


def retry_failed(connection):
    ensure_schema(connection)
    with connection:
        return connection.execute(
            "UPDATE inventory_outbox SET state='pending', send_after=0, attempts=0 WHERE state='failed'"
        ).rowcount


def status_lines(connection):
    conf = settings(connection)
    if conf is None:
        return ["Inventory sync: not connected."]
    ensure_schema(connection)
    lines = [f"Inventory sync: connected to {conf['url']}",
             "  automatically add scanned cards: " + ("on" if auto_add_enabled(connection) else "off")]
    counts = dict(connection.execute(
        "SELECT state, count(*) FROM inventory_outbox GROUP BY state"
    ).fetchall())
    lines.append("  sent {sent}, waiting {pending}, failed {failed}".format(
        sent=counts.get("sent", 0), pending=counts.get("pending", 0) + counts.get("sending", 0),
        failed=counts.get("failed", 0)))
    for history_id, error, name, set_code, number in connection.execute(
        "SELECT o.history_id, o.last_error, r.name, r.set_code, r.collector_number FROM inventory_outbox o "
        "LEFT JOIN scan_history h ON h.id=o.history_id LEFT JOIN reference_cards r ON r.scryfall_id=h.scryfall_id "
        "WHERE o.state='failed' ORDER BY o.history_id DESC LIMIT 5"
    ):
        card = f"{name} ({set_code.upper()} #{number})" if name else history_id
        lines.append(f"  failed scan {card}: {error}")
    return lines
