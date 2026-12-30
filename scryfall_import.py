"""Download and stream Scryfall's Default Cards into the local database."""

import argparse
import gzip
import json
import os
import sqlite3
import sys
import tempfile
import time
import zlib
from pathlib import Path

import ijson
import requests

import config
from database import open_database


COLUMNS = (
    "scryfall_id", "game", "oracle_id", "name", "set_code", "set_name",
    "collector_number", "lang", "finishes", "frame_effects", "promo",
    "layout", "art_image_url", "normal_image_url", "image_uris", "card_faces",
    "promo_types",
)
# Bump when the import starts keeping new fields, so older databases re-import once.
REFERENCE_DATA_VERSION = "2"


def printing_row(card):
    """Keep the original face and image data as JSON for future identification."""
    images = card.get("image_uris") or {}
    return (
        card["id"], "magic", card.get("oracle_id"), card["name"], card["set"],
        card["set_name"], card["collector_number"], card["lang"],
        json.dumps(card.get("finishes", []), ensure_ascii=False),
        json.dumps(card.get("frame_effects", []), ensure_ascii=False),
        int(card.get("promo", False)), card["layout"], images.get("art_crop"),
        images.get("normal"), json.dumps(images, ensure_ascii=False),
        json.dumps(card.get("card_faces", []), ensure_ascii=False),
        json.dumps(card.get("promo_types", []), ensure_ascii=False),
    )


def import_file(connection, path, progress=lambda text: None):
    """Atomically refresh English printings; retain owned obsolete printings."""
    columns = ", ".join(COLUMNS)
    placeholders = ", ".join("?" for _ in COLUMNS)
    updates = ", ".join(f"{col}=excluded.{col}" for col in COLUMNS[1:])
    count = 0
    with connection:
        connection.execute("DROP TABLE IF EXISTS temp.import_cards")
        connection.execute(
            "CREATE TEMP TABLE import_cards AS SELECT * FROM reference_cards WHERE 0"
        )
        connection.execute(
            "CREATE UNIQUE INDEX temp.import_cards_id ON import_cards (scryfall_id)"
        )
        batch = []
        with gzip.open(path, "rb") as source:
            for card in ijson.items(source, "", multiple_values=True, use_float=True):
                if card["lang"] != "en":
                    continue
                batch.append(printing_row(card))
                count += 1
                if len(batch) >= config.IMPORT_BATCH_SIZE:
                    connection.executemany(
                        f"INSERT INTO import_cards ({columns}) VALUES ({placeholders})",
                        batch,
                    )
                    batch.clear()
                    progress(f"Reading the new list: {count:,} cards")
                    if count % 10000 == 0:
                        print(f"Read {count:,} English printings...", flush=True)
        if batch:
            connection.executemany(
                f"INSERT INTO import_cards ({columns}) VALUES ({placeholders})",
                batch,
            )
        if not count:
            raise ValueError("The bulk file contains no English card printings.")
        connection.execute(
            f"INSERT INTO reference_cards ({columns}) SELECT {columns} "
            f"FROM import_cards WHERE 1 ON CONFLICT(scryfall_id) DO UPDATE SET {updates}"
        )
        connection.execute(
            """
            DELETE FROM reference_cards
            WHERE game = 'magic'
              AND NOT EXISTS (
                  SELECT 1 FROM import_cards
                  WHERE import_cards.scryfall_id = reference_cards.scryfall_id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM collection
                  WHERE collection.game = reference_cards.game
                    AND collection.scryfall_id = reference_cards.scryfall_id
              )
              AND NOT EXISTS (
                  SELECT 1 FROM scan_history
                  WHERE scan_history.game = reference_cards.game
                    AND scan_history.scryfall_id = reference_cards.scryfall_id
              )
            """
        )
        connection.execute("DROP TABLE import_cards")
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES ('reference_data_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (REFERENCE_DATA_VERSION,),
        )
    return count


def reference_data_is_current(connection):
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key='reference_data_version'").fetchone()
    return row is not None and row[0] == REFERENCE_DATA_VERSION


def cache_is_fresh(path):
    path = Path(path)
    if not path.is_file():
        return False
    return time.time() - path.stat().st_mtime < config.SCRYFALL_MAX_AGE_DAYS * 86400


def download_to_temporary_file(cache_path, progress=lambda text: None):
    """Return a temporary file path, leaving any existing cache untouched."""
    cache_path = Path(cache_path)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with requests.Session() as session:
        session.headers.update(
            {"User-Agent": config.SCRYFALL_USER_AGENT, "Accept": "application/json"}
        )
        with session.get(config.SCRYFALL_BULK_DATA_URL, timeout=(10, 60)) as response:
            response.raise_for_status()
            entries = response.json()["data"]
        default = next((entry for entry in entries if entry["type"] == "default_cards"), None)
        if default is None:
            raise ValueError("Scryfall did not list a Default Cards bulk file.")
        url = default["jsonl_download_uri"]
        if not url.startswith("https://"):
            raise ValueError("Scryfall returned a non-HTTPS bulk download URL.")
        time.sleep(config.SCRYFALL_REQUEST_DELAY_SECONDS)
        print("Downloading Scryfall Default Cards (this may take a while)...", flush=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix="scryfall-", suffix=".tmp",
                dir=cache_path.parent, delete=False,
            ) as output:
                temporary = Path(output.name)
                with session.get(url, stream=True, timeout=(10, 60)) as response:
                    response.raise_for_status()
                    received = 0
                    for chunk in response.iter_content(chunk_size=1024 * 1024):
                        if chunk:
                            output.write(chunk)
                            received += len(chunk)
                            progress(f"Downloading: {received / 1024 / 1024:.0f} MB")
            return temporary
        except (OSError, requests.RequestException):
            if temporary is not None:
                temporary.unlink(missing_ok=True)
            raise


def reference_age_days():
    """How old the downloaded card list is, or None when that isn't known."""
    try:
        return (time.time() - config.SCRYFALL_CACHE_PATH.stat().st_mtime) / 86400
    except OSError:
        return None


def main(argv=None, progress=lambda text: None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh", action="store_true", help="Download a fresh bulk file")
    args = parser.parse_args(argv)
    cache = config.SCRYFALL_CACHE_PATH
    temporary = None
    try:
        if args.refresh or not cache_is_fresh(cache):
            temporary = download_to_temporary_file(cache, progress)
            source = temporary
        else:
            print(f"Using cached file: {cache}", flush=True)
            source = cache
        print("Importing English printings...", flush=True)
        connection = open_database()
        try:
            count = import_file(connection, source, progress)
        finally:
            connection.close()
        if temporary is not None:
            os.replace(temporary, cache)
            temporary = None
        print(f"Imported {count:,} printings into {config.DATABASE_PATH}")
    except (OSError, requests.RequestException, sqlite3.Error, ValueError,
            KeyError, TypeError, EOFError, zlib.error, ijson.JSONError) as error:
        print(f"Import failed: {error}", file=sys.stderr)
        return 1
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
