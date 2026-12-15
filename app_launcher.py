"""Entry point for the installed Windows application."""

import argparse
import getpass
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import cv2

import collection
import config
import inventory_sync
import main as scanner
import scryfall_import
from database import open_database


def ensure_reference_data():
    with closing(open_database()) as connection:
        has_cards = connection.execute(
            "SELECT 1 FROM reference_cards WHERE game = 'magic' AND lang = 'en' LIMIT 1"
        ).fetchone()
        current = scryfall_import.reference_data_is_current(connection)
    if not has_cards:
        print("First-time setup: downloading the card database.", flush=True)
        if scryfall_import.main([]) != 0:
            raise RuntimeError("Card database setup failed. Check your internet connection and try again.")
    elif not current:
        print("Updating the card database (adds special foil types). This happens once.", flush=True)
        if scryfall_import.main([]) != 0:
            print("Card database update failed; special foils may be missing from F. "
                  "It will be retried next launch.", flush=True)


def inventory_command(args):
    with closing(open_database()) as connection:
        if args.connect_inventory:
            token = os.environ.get("BTV_INVENTORY_TOKEN") or getpass.getpass(
                "Paste the scanner device token (input is hidden): ")
            if not token.strip():
                raise RuntimeError("No token given.")
            ca_file = str(Path(args.inventory_ca_file).resolve()) if args.inventory_ca_file else None
            if ca_file and not Path(ca_file).is_file():
                raise RuntimeError(f"Certificate file not found: {ca_file}")
            inventory_sync.connect(connection, args.connect_inventory, token, ca_file)
            print(f"Connected. Scans logged from now on are sent to {args.connect_inventory.rstrip('/')}.")
        elif args.disconnect_inventory:
            inventory_sync.disconnect(connection)
            print("Disconnected. Scans that were waiting stay queued and send if you reconnect.")
        elif args.retry_inventory:
            print(f"{inventory_sync.retry_failed(connection)} rejected scans will be sent again "
                  "next time the scanner runs.")
        for line in inventory_sync.status_lines(connection):
            print(line)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="BOOM TOWN VISION scanner")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--initialize", action="store_true", help="Download and import the card database")
    group.add_argument("--refresh", action="store_true", help="Refresh the card database")
    group.add_argument("--export", metavar="PATH", help="Export the collection to CSV")
    group.add_argument("--connect-inventory", metavar="URL",
                       help="Send new scans to a Card Inventory server (asks for a scanner device token)")
    group.add_argument("--disconnect-inventory", action="store_true", help="Stop sending scans")
    group.add_argument("--inventory-status", action="store_true", help="Show what has been sent")
    group.add_argument("--retry-inventory", action="store_true", help="Resend scans the server rejected")
    parser.add_argument("--inventory-ca-file", metavar="PATH",
                        help="Trust this certificate (e.g. Caddy's root.crt for https://localhost)")
    args = parser.parse_args(argv)
    if args.connect_inventory or args.disconnect_inventory or args.inventory_status or args.retry_inventory:
        return inventory_command(args)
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
