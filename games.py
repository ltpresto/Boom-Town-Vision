"""The card games the scanner knows, and which one is being scanned."""

GAMES = (("magic", "Magic"), ("riftbound", "Riftbound"))
_CODES = tuple(code for code, _ in GAMES)


def label(game):
    return dict(GAMES)[game]


def next_game(game):
    return _CODES[(_CODES.index(game) + 1) % len(_CODES)]


def saved_game(connection):
    """The game chosen last time; Magic until another is chosen."""
    row = connection.execute("SELECT value FROM app_settings WHERE key = 'game'").fetchone()
    return row[0] if row and row[0] in _CODES else "magic"


def save_game(connection, game):
    if game not in _CODES:
        raise ValueError(f"Unknown game: {game}")
    with connection:
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES ('game', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (game,),
        )
