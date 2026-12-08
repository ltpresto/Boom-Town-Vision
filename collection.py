"""View the local collection or export it to CSV."""

import argparse
import csv
import sqlite3
import sys
from contextlib import closing

import config
from database import open_database


FIELDS = (
    "game", "scryfall_id", "name", "set_code", "set_name", "collector_number",
    "finish", "quantity", "date_first_added", "date_last_scanned",
)


def collection_rows(connection, limit=None, offset=0):
    query = """
        SELECT c.game, c.scryfall_id, r.name, r.set_code, r.set_name,
               r.collector_number, c.finish, c.quantity,
               c.date_first_added, c.date_last_scanned
        FROM collection AS c
        JOIN reference_cards AS r ON r.game=c.game AND r.scryfall_id=c.scryfall_id
        ORDER BY r.name COLLATE NOCASE, r.set_code, r.collector_number, c.finish
    """
    if limit is None:
        return connection.execute(query).fetchall()
    return connection.execute(query + " LIMIT ? OFFSET ?", (limit, offset)).fetchall()


def scan_history_rows(connection, limit, offset=0):
    return connection.execute(
        """
        SELECT h.game, h.scryfall_id, r.name, r.set_code, r.set_name,
               r.collector_number, h.finish, h.scanned_at, h.undone_at
        FROM scan_history AS h
        JOIN reference_cards AS r ON r.game=h.game AND r.scryfall_id=h.scryfall_id
        ORDER BY h.id DESC LIMIT ? OFFSET ?
        """,
        (limit, offset),
    ).fetchall()


def export_csv(rows, path):
    with open(path, "x", encoding="utf-8-sig", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(FIELDS)
        writer.writerows(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", metavar="PATH", help="Export the collection to a CSV file")
    args = parser.parse_args(argv)
    try:
        if not config.DATABASE_PATH.is_file():
            raise RuntimeError("Database not found. Run scryfall_import.py first.")
        with closing(open_database()) as connection:
            rows = collection_rows(connection)
        if args.export:
            export_csv(rows, args.export)
            print(f"Exported {len(rows)} collection entries to {args.export}")
        elif not rows:
            print("Your collection is empty.")
        else:
            for game, _, name, code, set_name, number, finish, quantity, _, _ in rows:
                print(f"{quantity}x {name} - {set_name} ({code.upper()} #{number}) [{finish}, {game}]")
            print(f"{len(rows)} collection entries.")
    except (OSError, sqlite3.Error, RuntimeError) as error:
        print(f"Collection error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
