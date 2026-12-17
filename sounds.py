"""Short beeps so a stack can be scanned without watching the screen.

added: one high beep. confirm: two rising beeps (a choice is needed).
nomatch: one low beep. V in the scanner turns them on or off; the choice is saved.
"""

import threading

try:
    import winsound
except ImportError:  # not Windows: stay silent
    winsound = None


TONES = {
    "added": ((1320, 90),),
    "confirm": ((880, 90), (1175, 120)),
    "nomatch": ((330, 220),),
}


def _beep(tones):
    try:
        for frequency, duration in tones:
            winsound.Beep(frequency, duration)
    except RuntimeError:  # no sound device
        pass


def play(event):
    """Beep for a scan result without blocking the camera loop."""
    if winsound is None or event not in TONES:
        return
    threading.Thread(target=_beep, args=(TONES[event],), daemon=True).start()


def enabled(connection):
    row = connection.execute("SELECT value FROM app_settings WHERE key='sound'").fetchone()
    return row is None or row[0] != "0"


def set_enabled(connection, value):
    with connection:
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES ('sound', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            ("1" if value else "0",),
        )
