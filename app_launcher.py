"""Entry point for the installed Windows application."""

import argparse
import getpass
import os
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

import cv2

import collection
import config
import inventory_sync
import main as scanner
import scryfall_import
from database import open_database
from updater import remove_used_installers, update_screen

ASK_AGAIN_DAYS = 7  # after No to a newer card list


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


def offer_newer_cards():
    """Cards released after the list was downloaded can't be recognised, so ask to renew an old one."""
    age = scryfall_import.reference_age_days()
    if age is not None and age < config.SCRYFALL_MAX_AGE_DAYS:
        return
    with closing(open_database()) as connection:
        row = connection.execute("SELECT value FROM app_settings WHERE key='card_list_ask_after'").fetchone()
        if row and time.time() < float(row[0]):
            return

        def show(lines, wait=False):
            return update_screen(scanner.WINDOW, lines, wait, title="Newer card list")

        key = show(["Your Magic card list is " + (f"{age:.0f} days old." if age is not None else "of unknown age."),
                    "Cards released since then can't be recognised.",
                    "Y: download the newest list (a few minutes)",
                    f"N/Esc: not now, ask again in {ASK_AGAIN_DAYS} days",
                    "Your collection is not changed."], wait=True)
        with connection:
            connection.execute(
                "INSERT INTO app_settings (key, value) VALUES ('card_list_ask_after', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(time.time() + ASK_AGAIN_DAYS * 86400),))
    if key in (ord("y"), ord("Y")):
        show(["Connecting to Scryfall..."])
        if scryfall_import.main(["--refresh"], progress=lambda text: show([text, "Please keep this window open."])):
            show(["The newest list could not be downloaded.", "Your present list still works.",
                  "Press Esc to continue."], wait=True)
    cv2.destroyAllWindows()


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
        remove_used_installers(config.DATA_DIR / "updates")
        offer_newer_cards()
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
