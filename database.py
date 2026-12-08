"""SQLite schema shared by game profiles and the collection."""

import sqlite3
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

import config


def open_database(path=config.DATABASE_PATH):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS reference_cards (
                scryfall_id TEXT PRIMARY KEY NOT NULL,
                game TEXT NOT NULL DEFAULT 'magic',
                oracle_id TEXT,
                name TEXT NOT NULL,
                set_code TEXT NOT NULL,
                set_name TEXT NOT NULL,
                collector_number TEXT NOT NULL,
                lang TEXT NOT NULL,
                finishes TEXT NOT NULL,
                frame_effects TEXT NOT NULL,
                promo INTEGER NOT NULL,
                layout TEXT NOT NULL,
                art_image_url TEXT,
                normal_image_url TEXT,
                image_uris TEXT NOT NULL,
                card_faces TEXT NOT NULL,
                UNIQUE (game, scryfall_id)
            );
            CREATE INDEX IF NOT EXISTS reference_cards_game_name
                ON reference_cards (game, name);
            CREATE TABLE IF NOT EXISTS collection (
                game TEXT NOT NULL DEFAULT 'magic',
                scryfall_id TEXT NOT NULL,
                finish TEXT NOT NULL DEFAULT 'nonfoil'
                    CHECK (finish IN ('nonfoil', 'foil', 'etched')),
                quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity > 0),
                date_first_added TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                date_last_scanned TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (game, scryfall_id, finish),
                FOREIGN KEY (game, scryfall_id)
                    REFERENCES reference_cards (game, scryfall_id)
            );
            CREATE TABLE IF NOT EXISTS scan_history (
                id INTEGER PRIMARY KEY,
                game TEXT NOT NULL DEFAULT 'magic',
                scryfall_id TEXT NOT NULL,
                finish TEXT NOT NULL CHECK (finish IN ('nonfoil', 'foil', 'etched')),
                scanned_at TEXT NOT NULL,
                undone_at TEXT,
                FOREIGN KEY (game, scryfall_id)
                    REFERENCES reference_cards (game, scryfall_id)
            );
            CREATE INDEX IF NOT EXISTS scan_history_reference
                ON scan_history (game, scryfall_id);
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY NOT NULL,
                value TEXT NOT NULL
            );
            """
        )
    except sqlite3.Error:
        connection.close()
        raise
    return connection


@dataclass(frozen=True)
class ScanRecord:
    scryfall_id: str
    finish: str
    scanned_at: str
    previous_last_scanned: str | None
    game: str = "magic"
    history_id: int | None = None


def _add_scan(connection, scryfall_id, finish, game):
    previous = connection.execute(
        "SELECT date_last_scanned FROM collection "
        "WHERE game=? AND scryfall_id=? AND finish=?",
        (game, scryfall_id, finish),
    ).fetchone()
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    connection.execute(
        """
        INSERT INTO collection
            (game, scryfall_id, finish, quantity, date_first_added, date_last_scanned)
        VALUES (?, ?, ?, 1, ?, ?)
        ON CONFLICT (game, scryfall_id, finish) DO UPDATE SET
            quantity=collection.quantity + 1,
            date_last_scanned=excluded.date_last_scanned
        """,
        (game, scryfall_id, finish, now, now),
    )
    return ScanRecord(scryfall_id, finish, now, previous[0] if previous else None, game)


def add_scan(connection, scryfall_id, finish="nonfoil", game="magic"):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        scan = _add_scan(connection, scryfall_id, finish, game)
        cursor = connection.execute(
            "INSERT INTO scan_history (game, scryfall_id, finish, scanned_at) "
            "VALUES (?, ?, ?, ?)",
            (game, scryfall_id, finish, scan.scanned_at),
        )
        return replace(scan, history_id=cursor.lastrowid)


def _undo_scan(connection, scan):
    row = connection.execute(
        "SELECT quantity, date_last_scanned FROM collection "
        "WHERE game=? AND scryfall_id=? AND finish=?",
        (scan.game, scan.scryfall_id, scan.finish),
    ).fetchone()
    if row is None:
        raise RuntimeError("Cannot undo: the collection entry no longer exists.")
    quantity, last_scanned = row
    key = (scan.game, scan.scryfall_id, scan.finish)
    if quantity == 1:
        if last_scanned != scan.scanned_at:
            raise RuntimeError("Cannot undo: this collection entry changed since the scan.")
        connection.execute(
            "DELETE FROM collection WHERE game=? AND scryfall_id=? AND finish=?", key
        )
    else:
        if last_scanned == scan.scanned_at and scan.previous_last_scanned is not None:
            last_scanned = scan.previous_last_scanned
        connection.execute(
            "UPDATE collection SET quantity=quantity-1, date_last_scanned=? "
            "WHERE game=? AND scryfall_id=? AND finish=?",
            (last_scanned, *key),
        )


def undo_scan(connection, scan):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        _undo_scan(connection, scan)
        cursor = connection.execute(
            "UPDATE scan_history SET undone_at=? "
            "WHERE id=? AND game=? AND scryfall_id=? AND finish=? AND undone_at IS NULL",
            (datetime.now(timezone.utc).isoformat(timespec="microseconds"),
             scan.history_id, scan.game, scan.scryfall_id, scan.finish),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Cannot undo: the scan history entry has changed.")


def change_scan_finish(connection, scan, finish):
    with connection:
        connection.execute("BEGIN IMMEDIATE")
        _undo_scan(connection, scan)
        updated = _add_scan(connection, scan.scryfall_id, finish, scan.game)
        cursor = connection.execute(
            "UPDATE scan_history SET finish=? "
            "WHERE id=? AND game=? AND scryfall_id=? AND finish=? AND undone_at IS NULL",
            (finish, scan.history_id, scan.game, scan.scryfall_id, scan.finish),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Cannot change finish: the scan history entry has changed.")
        return replace(updated, history_id=scan.history_id)
