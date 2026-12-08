"""Entry point for the installed Windows application."""

import argparse
import sqlite3
import sys
from contextlib import closing

import cv2

import collection
import config
import main as scanner
import scryfall_import
from database import open_database


def ensure_reference_data():
    with closing(open_database()) as connection:
        has_cards = connection.execute(
            "SELECT 1 FROM reference_cards WHERE game = 'magic' AND lang = 'en' LIMIT 1"
        ).fetchone()
    if not has_cards:
        print("First-time setup: downloading the card database.", flush=True)
        if scryfall_import.main([]) != 0:
            raise RuntimeError("Card database setup failed. Check your internet connection and try again.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="BOOM TOWN VISION scanner")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--initialize", action="store_true", help="Download and import the card database")
    group.add_argument("--refresh", action="store_true", help="Refresh the card database")
    group.add_argument("--export", metavar="PATH", help="Export the collection to CSV")
    args = parser.parse_args(argv)
    if args.refresh:
        return scryfall_import.main(["--refresh"])
    if args.export:
        return collection.main(["--export", args.export])
    ensure_reference_data()
    if not args.initialize:
        scanner.run()
    return 0


if __name__ == "__main__":
    try:
        result = main()
    except (RuntimeError, OSError, ValueError, sqlite3.Error, cv2.error) as error:
        print(f"Error: {error}", file=sys.stderr, flush=True)
        result = 1
    if result and sys.stdin.isatty():
        input("Press Enter to close.")
    sys.exit(result)
