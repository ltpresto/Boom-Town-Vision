import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

import config
import confirmation
import games
import inventory_sync
import main
import riftbound_identifier as rift
from database import open_database
from finishes import ordered_finishes
from printing_identifier import ArtCache, reference_details_from_connection
from scan_workflow import ScanWorkflow

cards = rift.get_cards()


def codes(*readings):
    return sorted(cards.cards[position]["id"] for position in cards.codes(readings))


def looks(card_id, wrong=6):
    """What a good photo of this card gives, with some hash bits wrong."""
    position = cards.position[card_id]
    bits = cards.bits[position].copy()
    bits[:wrong] = ~bits[:wrong]
    return cards.look([(bits, cards.colors[position]), (~cards.bits[position], cards.colors[position])])


def decide(card_id, readings, names=()):
    certain, matches = cards.decide(looks(card_id), cards.codes(readings), cards.rank_names(names))
    return certain, [match for match, _ in matches]


class RiftboundRulesTests(unittest.TestCase):
    def test_card_list_is_whole(self):
        self.assertGreaterEqual(len(cards.cards), 1408)
        self.assertEqual(len(cards.position), len(cards.cards))
        self.assertEqual((cards.bits.shape[1], cards.colors.shape[1]), (128, 192))

    def test_small_print_names_every_version_of_a_number(self):
        self.assertEqual(codes("UNL • 131/219 • EN"), ["UNL-131/219"])
        self.assertEqual(codes("0GN - 0O7/298"), ["OGN-007/298", "OGN-007a/298"])
        self.assertEqual(codes("RAD • R01"), ["RAD-R01", "RAD-R01a"])
        self.assertEqual(codes("UNL • T01"), ["UNL-T01"])

    def test_half_a_number_or_wrong_total_names_nothing(self):
        for readings in (["UNL • 131"], ["UNL • 131/298"], ["131/219", "UNL"], ["0274/281 L DMU EN"]):
            self.assertEqual(codes(*readings), [])

    def test_picture_and_number_together_are_certain(self):
        certain, matches = decide("UNL-163/219", ["UNL • 163/219"])
        self.assertTrue(certain)
        self.assertEqual(matches[0], "UNL-163/219")

    def test_misread_digit_asks_and_offers_both(self):
        certain, matches = decide("UNL-163/219", ["UNL • 168/219"], ["Mageseeker Investigator"])
        self.assertFalse(certain)
        self.assertEqual(matches[0], "UNL-163/219")
        self.assertIn("UNL-168/219", matches)

    def test_number_alone_or_picture_alone_is_never_certain(self):
        self.assertFalse(decide("UNL-163/219", [])[0])
        strange = cards.look([(np.arange(128) % 3 == 0, np.zeros(192))])
        certain, matches = cards.decide(strange, cards.codes(["UNL • 163/219"]), set())
        self.assertFalse(certain)
        self.assertEqual(matches[0][0], "UNL-163/219")

    def test_picture_and_name_are_certain_without_a_number(self):
        self.assertTrue(decide("OGN-251/298", [], ["Loose Cannon"])[0])
        self.assertFalse(decide("OGN-251/298", [], ["Pouty Poro"])[0])

    def test_signed_and_unsigned_always_ask(self):
        for card_id in ("OGN-308/298", "OGN-308*/298"):
            for reading in ("OGN • 308/298", "OGN • 308*/298"):
                certain, matches = decide(card_id, [reading], ["Herald of the Arcane"])
                self.assertFalse(certain)
                self.assertEqual(sorted(matches[:2]), ["OGN-308*/298", "OGN-308/298"])

    def test_alternate_art_is_told_apart_by_its_picture(self):
        for card_id in ("OGN-007/298", "OGN-007a/298"):
            self.assertEqual(decide(card_id, ["OGN • 007/298"])[1][0], card_id)

    def test_rune_printed_in_several_sets_needs_its_number(self):
        self.assertFalse(decide("RAD-R01", [], ["Fury Rune"])[0])
        self.assertEqual(decide("RAD-R01", ["VEN • R01"])[1][0], "VEN-R01")
        self.assertFalse(decide("RAD-R01", ["VEN • R01", "RAD • R01"])[0])

    def test_only_a_certain_card_scores_high_enough_to_be_added(self):
        self.assertGreater(rift.CERTAIN, config.AUTO_LOG_CONFIDENCE)
        self.assertLess(rift.ASK, config.AUTO_LOG_CONFIDENCE)


class RiftboundScanTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "collection.db"
        self.connection = open_database(self.path)
        self.addCleanup(self.connection.close)
        rift.prepare(self.connection)
        self.workflow = ScanWorkflow(self.connection)
        self.workflow.set_game("riftbound")

    def scan(self, *matches):
        self.workflow.process(list(matches), reference_details_from_connection(
            self.connection, [card_id for card_id, _ in matches]))

    def only(self, finish):
        return next(card["id"] for card in cards.cards if card["finishes"] == [finish])

    def test_cards_are_copied_once_and_leave_magic_alone(self):
        count = "SELECT count(*) FROM reference_cards WHERE game='riftbound'"
        self.assertEqual(self.connection.execute(count).fetchone()[0], len(cards.cards))
        with self.connection:
            self.connection.execute("UPDATE app_settings SET value='old' WHERE key='riftbound_data_version'")
        rift.prepare(self.connection)
        self.assertEqual(self.connection.execute(count).fetchone()[0], len(cards.cards))
        self.assertEqual(self.connection.execute(
            "SELECT count(*) FROM reference_cards WHERE game<>'riftbound'").fetchone()[0], 0)

    def test_scan_is_logged_and_sent_as_riftbound(self):
        session = MagicMock()
        session.post.return_value = MagicMock(status_code=422)
        inventory_sync.connect(self.connection, "https://inv.example", "tok", session=session)
        self.scan(("UNL-163/219", 0.97), ("UNL-168/219", 0.7))
        self.assertEqual(self.connection.execute("SELECT game, scryfall_id, quantity FROM collection").fetchall(),
                         [("riftbound", "UNL-163/219", 1)])
        session.post.return_value = MagicMock(status_code=201, json=lambda: {"review_status": "auto_accepted"})
        self.assertEqual(inventory_sync.send_due(self.connection, inventory_sync.settings(self.connection), now=1e12,
                                                 session=session, log=lambda *a, **k: None), 1)
        body = session.post.call_args.kwargs["json"]
        self.assertEqual(body["game_slug"], "riftbound")
        self.assertEqual(body["candidates"], [{"riftbound_id": "UNL-163/219", "score": 0.97},
                                              {"riftbound_id": "UNL-168/219", "score": 0.7}])

    def test_card_with_one_finish_is_recorded_as_it(self):
        self.scan((self.only("foil"), 0.97))
        self.assertEqual(self.workflow.history[-1][0].finish, "foil")
        self.workflow.toggle_finish(hold_present=True)
        self.assertEqual(self.workflow.history[-1][0].finish, "foil")
        self.workflow.release_hold()
        self.assertEqual(self.workflow.finish, "nonfoil")
        self.workflow.set_foil_mode("foil")
        self.scan((self.only("nonfoil"), 0.97))
        self.assertEqual(self.workflow.history[-1][0].finish, "nonfoil")

    def test_only_two_finishes_and_no_magic_foil_carries_over(self):
        self.assertEqual([code for code, _ in ordered_finishes({}, "riftbound")], ["nonfoil", "foil"])
        self.workflow.set_game("magic")
        self.workflow.set_foil_mode("surgefoil")
        self.workflow.set_game("riftbound")
        self.assertEqual((self.workflow.foil_mode, self.workflow.finish), ("nonfoil", "nonfoil"))

    def test_asking_offers_the_other_printings_of_the_name(self):
        name = "Fury Rune"
        ids = [card["id"] for card in cards.cards if card["name"] == name]
        self.scan((ids[0], 0.85), (ids[1], 0.849))
        self.assertEqual(sorted(card_id for card_id, _ in self.workflow.printings), sorted(ids))
        self.workflow.select(1, hold_present=False)
        self.assertEqual(self.workflow.history[-1][0].scryfall_id, ids[1])

    def test_game_is_remembered_and_starts_as_magic(self):
        self.assertEqual(games.saved_game(self.connection), "magic")
        games.save_game(self.connection, "riftbound")
        self.assertEqual(games.saved_game(self.connection), "riftbound")
        with self.assertRaises(ValueError):
            games.save_game(self.connection, "chess")

    def test_r_switches_the_game_in_the_scanner(self):
        frame = np.zeros((100, 100, 3), dtype=np.uint8)
        device = MagicMock()
        device.read.return_value = (True, frame)
        with patch.object(main, "get_identifier"), \
             patch.object(main, "open_database", side_effect=lambda: open_database(self.path)), \
             patch.object(main, "open_camera", return_value=device), \
             patch.object(main, "ask_consent", return_value=False), \
             patch.object(main, "detect_card", return_value=None), \
             patch.object(main.cv2, "imshow"), \
             patch.object(main.cv2, "waitKey", side_effect=[ord("r"), ord("q")]), \
             patch.object(main.cv2, "getWindowProperty", return_value=1), \
             patch.object(main.cv2, "destroyAllWindows"):
            main.run()
        self.assertEqual(games.saved_game(self.connection), "riftbound")

    def test_pictures_come_only_from_riot(self):
        details = reference_details_from_connection(self.connection, ["UNL-163/219"])
        url = details["UNL-163/219"]["normal_urls"][0]
        self.assertTrue(url.startswith("https://cmsassets.rgpub.io/"))
        with tempfile.TemporaryDirectory() as directory, closing(ArtCache(directory)) as cache:
            for wrong, host in ((url, "cards.scryfall.io"), ("https://example.com/a.png", confirmation.RIOT_IMAGE_HOST),
                                (url.replace("https", "http", 1), confirmation.RIOT_IMAGE_HOST)):
                with self.assertRaises(ValueError):
                    cache.get_image(wrong, host)


class RiftboundPictureTests(unittest.TestCase):
    def test_finds_a_sideways_upside_down_card_in_a_frame(self):
        """Uses no real card picture: a made-up one is put in the list instead."""
        random = np.random.default_rng(4)
        art = cv2.resize(random.integers(0, 255, (11, 8, 3), dtype=np.uint8), (315, 440), interpolation=cv2.INTER_CUBIC)
        cv2.rectangle(art, (0, 0), (314, 439), (15, 15, 15), 16)
        frame = np.full((900, 1200, 3), 128, np.uint8)
        frame[230:670, 400:715] = cv2.rotate(art, cv2.ROTATE_180)
        bits, colors = rift.features(cv2.resize(art, (config.CARD_WIDTH, config.CARD_HEIGHT)))
        with patch.object(cards, "bits", np.vstack((cards.bits[:-1], bits))), \
             patch.object(cards, "colors", np.vstack((cards.colors[:-1], colors))):
            wrong = np.array([[0, 0], [600, 0], [600, 840], [0, 840]], np.float32)
            _, found = rift.best_outline(cards, frame, wrong)
            seen = rift.find_card(frame)
        self.assertLess(np.abs(seen - [[400, 230], [715, 230], [715, 670], [400, 670]]).max(), 6)
        self.assertIsNone(rift.find_card(np.full((900, 1200, 3), 128, np.uint8)))
        self.assertEqual(found[0][:2], (len(cards.cards) - 1, 1))
        self.assertLess(found[0][2], rift.SURE)


class OutboxUpgradeTests(unittest.TestCase):
    def test_older_database_keeps_its_queue_as_magic(self):
        with tempfile.TemporaryDirectory() as directory, \
             closing(open_database(Path(directory) / "old.db")) as connection:
            with connection:
                connection.execute(
                    "CREATE TABLE inventory_outbox (history_id INTEGER PRIMARY KEY NOT NULL REFERENCES scan_history (id), "
                    "idempotency_key TEXT NOT NULL UNIQUE, candidates TEXT NOT NULL, finish TEXT NOT NULL, "
                    "state TEXT NOT NULL DEFAULT 'pending' CHECK (state IN ('pending', 'sending', 'sent', 'failed')), "
                    "send_after REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, result TEXT)")
                connection.execute("PRAGMA defer_foreign_keys = ON")
                connection.execute(
                    "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, collector_number, lang, finishes, "
                    "frame_effects, promo, layout, image_uris, card_faces) "
                    "VALUES ('one', 'One', 'tst', 'Test', '1', 'en', '[]', '[]', 0, 'normal', '{}', '[]')")
                connection.execute("INSERT INTO scan_history (id, scryfall_id, finish, scanned_at) VALUES (1, 'one', 'foil', 'now')")
                connection.execute("INSERT INTO inventory_outbox (history_id, idempotency_key, candidates, finish, send_after) "
                                   "VALUES (1, 'key', ?, 'foil', 0)", (json.dumps([["one", 1.0]]),))
            inventory_sync.ensure_schema(connection)
            inventory_sync.ensure_schema(connection)
            self.assertEqual(connection.execute("SELECT game, finish, state FROM inventory_outbox").fetchall(),
                             [("magic", "foil", "pending")])
            session = MagicMock()
            session.post.return_value = MagicMock(status_code=201, json=lambda: {})
            inventory_sync.send_due(connection, {"url": "https://inv.example", "token": "tok"}, session=session,
                                    log=lambda *a, **k: None)
            body = session.post.call_args.kwargs["json"]
            self.assertEqual((body["game_slug"], body["candidates"]), ("magic", [{"scryfall_id": "one", "score": 1.0}]))


if __name__ == "__main__":
    unittest.main()
