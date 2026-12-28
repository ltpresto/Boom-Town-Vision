import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

import config
from database import open_database
from magic_identifier import MagicIdentifier, read_titles


class MagicIdentifierTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        path = Path(self.directory.name) / "cards.sqlite3"
        connection = open_database(path)
        with connection:
            for card_id, name, faces, layout in [
                ("murder-1", "Murder", [], "normal"),
                ("murder-2", "Murder", [], "normal"),
                ("transform", "Front Name // Back Name", [{"name": "Front Name"}, {"name": "Back Name"}], "transform"),
                ("split", "Fire // Ice", [{"name": "Fire"}, {"name": "Ice"}], "split"),
                ("other", "Other Card", [], "normal"),
                ("island-1", "Island", [], "normal"),
                ("island-2", "Island", [], "normal"),
                ("island-face", "Other Card // Island", [{"name": "Island"}], "transform"),
            ]:
                connection.execute(
                    "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                    "collector_number, lang, finishes, frame_effects, promo, layout, "
                    "image_uris, card_faces) VALUES (?, ?, 'tst', 'Test', '1', 'en', "
                    "'[]', '[]', 0, ?, '{}', ?)",
                    (card_id, name, layout, json.dumps(faces)),
                )
            connection.execute(
                "UPDATE reference_cards SET collector_number = '2' WHERE scryfall_id = 'island-2'"
            )
        connection.close()
        self.identifier = MagicIdentifier(path)
        self.image = np.zeros((880, 630, 3), dtype=np.uint8)

    def match(self, ocr_text):
        with patch("magic_identifier.read_titles", return_value=[ocr_text] * 4):
            return self.identifier.identify_names(self.image)

    def test_fuzzy_match_returns_all_printings_without_picking_one(self):
        matches = self.match("Mur der")
        self.assertEqual({item[0] for item in matches[:2]}, {"murder-1", "murder-2"})
        self.assertEqual(matches[0][1], matches[1][1])
        self.assertLess(matches[0][1], 1)
        self.assertEqual(self.identifier.summarize(matches)[0][0], "Murder")
        self.assertEqual(self.identifier.summarize(matches)[0][2], 2)

    def test_face_and_split_names_match_parent_printing(self):
        self.assertEqual(self.match("Back Name")[0], ("transform", 1.0))
        self.assertEqual(self.match("Fire")[0], ("split", 1.0))
        self.assertEqual(self.match("Fire // Ice")[0], ("split", 1.0))

    def test_unreadable_or_unrelated_names_do_not_match(self):
        self.assertEqual(self.match(""), [])
        self.assertEqual(self.match("ab"), [])
        self.assertEqual(self.match("zzzzzzzzzzzzzz"), [])

    def test_multiple_readings_recover_a_name_missed_by_the_first(self):
        with patch(
            "magic_identifier.read_titles",
            return_value=["zzzzzzzz", "Mur der", "Murder", "Murder"],
        ):
            matches = self.identifier.identify_names(self.image)
        self.assertIn(matches[0][0], {"murder-1", "murder-2"})

    def test_one_misread_does_not_override_consistent_readings(self):
        with patch(
            "magic_identifier.read_titles",
            return_value=["Other Card", "Mur der", "Murder", "Murder"],
        ):
            matches = self.identifier.identify_names(self.image)
        self.assertIn(matches[0][0], {"murder-1", "murder-2"})

    def test_lower_title_fallback_recovers_name_at_reduced_confidence(self):
        with patch("magic_identifier.read_titles", side_effect=[[""] * 4, ["Murder"] * 4]) as titles, \
             patch.object(self.identifier, "identify_split_names", return_value=[]):
            matches = self.identifier.identify_names(self.image)
        self.assertEqual({card_id for card_id, _ in matches}, {"murder-1", "murder-2"})
        self.assertTrue(all(score < 1 for _, score in matches))
        self.assertEqual(titles.call_args.args[1], config.SLEEVE_NAME_OCR_REGION)

    def test_sideways_split_titles_match_the_same_printing(self):
        readings = [
            [""] * 4,
            ["Fire"] * 4,
            ["Ice"] * 4,
            [""] * 4,
            [""] * 4,
        ]
        with patch("magic_identifier.read_titles", side_effect=readings):
            self.assertEqual(self.identifier.identify_names(self.image), [("split", 1.0)])

    def test_split_fallback_can_use_one_clear_title_at_lower_score(self):
        readings = [[""] * 4, ["Fire"] * 4, [""] * 4, [""] * 4, [""] * 4]
        with patch("magic_identifier.read_titles", side_effect=readings):
            matches = self.identifier.identify_names(self.image)
        self.assertEqual(matches[0][0], "split")
        self.assertLess(matches[0][1], 1)

    def test_split_fallback_rejects_a_weak_single_title(self):
        readings = [[""] * 4, ["Fyre"] * 4, [""] * 4, [""] * 4, [""] * 4, [""] * 4]
        with patch("magic_identifier.read_titles", side_effect=readings):
            self.assertEqual(self.identifier.identify_names(self.image), [])

    def test_split_fallback_requires_the_correct_title_on_each_side(self):
        readings = [[""] * 4, ["Fire"] * 4, ["Fire"] * 4, [""] * 4, [""] * 4, [""] * 4]
        with patch("magic_identifier.read_titles", side_effect=readings):
            self.assertEqual(self.identifier.identify_names(self.image), [])

    def test_unreadable_title_uses_agreeing_self_reference_at_lower_confidence(self):
        readings = ["Murder deals 3 damage to target creature.",
                    "Murder deal 3 damage to target creature."]
        with patch.object(self.identifier, "identify_names", return_value=[]), \
             patch.object(self.identifier, "identify_basic_land_type", return_value=[]), \
             patch("magic_identifier.read_rules", return_value=readings), \
             patch("magic_identifier.rank_printings", side_effect=lambda image, matches, path, **_: matches):
            matches = self.identifier.identify(self.image)
        self.assertEqual({card_id for card_id, _ in matches}, {"murder-1", "murder-2"})
        self.assertTrue(all(score == 0.70 for _, score in matches))

    def test_rules_fallback_rejects_disagreement_and_ambiguous_names(self):
        for readings in (
            ["Murder deals damage.", "Other Card deals damage."],
            ["Murder deals damage. Other Card deals damage."] * 2,
            ["Murder is mentioned here.", "No card name here."],
        ):
            with self.subTest(readings=readings), \
                 patch("magic_identifier.read_rules", return_value=readings):
                self.assertEqual(self.identifier.identify_from_rules(self.image), [])

    def test_rules_fallback_does_not_override_identified_title(self):
        with patch.object(self.identifier, "identify_names", return_value=[("other", 1.0)]), \
             patch("magic_identifier.read_rules") as rules, \
             patch("magic_identifier.rank_printings", side_effect=lambda image, matches, path, **_: matches):
            self.assertEqual(self.identifier.identify(self.image), [("other", 1.0)])
        rules.assert_not_called()

    def test_binder_wider_crop_recovers_title_without_auto_logging(self):
        alternate = np.ones_like(self.image)
        with patch.object(self.identifier, "identify_names",
                          side_effect=[[], [("murder-1", 1.0)]]), \
             patch.object(self.identifier, "identify_dim_binder_names", return_value=[]), \
             patch("printing_identifier.read_collector_text", return_value=["TST 1"]):
            matches = self.identifier.identify(self.image, alternate)
        self.assertEqual(matches[0][0], "murder-1")
        self.assertLess(matches[0][1], config.AUTO_LOG_CONFIDENCE)

    def test_binder_wider_crop_does_not_override_original_title(self):
        alternate = np.ones_like(self.image)
        with patch.object(self.identifier, "identify_names",
                          return_value=[("other", 1.0)]) as identify_names, \
             patch("magic_identifier.rank_printings", side_effect=lambda image, matches, path, **_: matches):
            self.assertEqual(self.identifier.identify(self.image, alternate), [("other", 1.0)])
        identify_names.assert_called_once()

    def test_dim_binder_title_can_replace_a_weak_name_but_requires_confirmation(self):
        alternate = np.ones_like(self.image)
        with patch.object(self.identifier, "identify_names", return_value=[("other", 0.6)]), \
             patch("magic_identifier.read_titles", side_effect=[["Murder", "Murder"], ["", ""]]), \
             patch.object(self.identifier, "identify_basic_land_type", return_value=[]), \
             patch("magic_identifier.rank_printings", side_effect=lambda image, matches, path, **_: matches):
            matches = self.identifier.identify(self.image, alternate)
        self.assertIn(matches[0][0], {"murder-1", "murder-2"})
        self.assertLess(matches[0][1], config.AUTO_LOG_CONFIDENCE)

    def test_dim_binder_title_requires_agreement(self):
        with patch("magic_identifier.read_titles",
                   side_effect=[["Murder", "Other Card"], ["", ""]]):
            self.assertEqual(self.identifier.identify_dim_binder_names(self.image), [])

    def test_basic_land_type_recovers_canonical_names_with_agreement(self):
        readings = [["Basic Land - Island", "Dasie Land - Island"],
                    ["Basic Land - bland", ""]]
        with patch("magic_identifier.read_titles", side_effect=readings):
            matches = self.identifier.identify_basic_land_type(self.image)
        self.assertEqual({card_id for card_id, _ in matches}, {"island-1", "island-2"})
        self.assertTrue(all(score < config.AUTO_LOG_CONFIDENCE for _, score in matches))

    def test_basic_land_type_rejects_weak_or_conflicting_readings(self):
        cases = [
            [["Basic Land - Island", ""], ["", ""]],
            [["Basie Land - Island", "Basic Land - inland"], ["", ""]],
            [["Basic Land - Island", "Basic Land - Island"], ["Basic Land - Forest", ""]],
            [["Basic Land - Island", "Basic Land - land"], ["", ""]],
        ]
        for readings in cases:
            with self.subTest(readings=readings), \
                 patch("magic_identifier.read_titles", side_effect=readings):
                self.assertEqual(self.identifier.identify_basic_land_type(self.image), [])

    def test_basic_land_fallback_can_replace_weak_title_but_not_strong_title(self):
        readings = [["Basic Land - Island", "Basie Land - Island"], ["", ""]]
        with patch.object(self.identifier, "identify_names", return_value=[("other", 0.7)]), \
             patch.object(self.identifier, "identify_upside_down", return_value=[]), \
             patch("magic_identifier.read_titles", side_effect=readings), \
             patch("magic_identifier.rank_printings", side_effect=lambda image, matches, path, **_: matches):
            matches = self.identifier.identify(self.image)
        self.assertEqual({card_id for card_id, _ in matches}, {"island-1", "island-2"})
        with patch.object(self.identifier, "identify_names", return_value=[("other", 1.0)]), \
             patch.object(self.identifier, "identify_basic_land_type") as land, \
             patch("magic_identifier.rank_printings", side_effect=lambda image, matches, path, **_: matches):
            self.assertEqual(self.identifier.identify(self.image), [("other", 1.0)])
        land.assert_not_called()

    def test_basic_land_type_requires_confirmation_even_with_collector_match(self):
        readings = [["Basic Land - Island", "Basie Land - Island"], ["", ""]]
        with patch.object(self.identifier, "identify_names", return_value=[]), \
             patch("magic_identifier.read_titles", side_effect=readings), \
             patch.object(self.identifier, "identify_upside_down", return_value=[]), \
             patch("printing_identifier.read_collector_text", return_value=["TST 1"]):
            matches = self.identifier.identify(self.image)
        self.assertEqual(matches[0][0], "island-1")
        self.assertTrue(all(score < config.AUTO_LOG_CONFIDENCE for _, score in matches))

    def test_rules_fallback_does_not_auto_log_even_with_collector_match(self):
        readings = ["Murder deals damage."] * 2
        with patch.object(self.identifier, "identify_names", return_value=[]), \
             patch.object(self.identifier, "identify_basic_land_type", return_value=[]), \
             patch("magic_identifier.read_rules", return_value=readings), \
             patch("printing_identifier.read_collector_text", return_value=["TST 1"]):
            matches = self.identifier.identify(self.image)
        self.assertTrue(matches)
        self.assertTrue(all(score < 0.9 for _, score in matches))

    def test_upside_down_card_is_read_from_the_other_end(self):
        image = np.zeros((880, 630, 3), dtype=np.uint8)
        image[:440] = 200
        seen = []

        def titles(card, *_, **__):
            upright = card[0, 0, 0] == 0
            return ["Murder"] * 4 if upright else [""] * 4

        def ranked(card, matches, path, **options):
            seen.append((card[0, 0, 0], options["art_confirmation"]))
            return matches

        trace = {}
        with patch("magic_identifier.read_titles", side_effect=titles), \
             patch("magic_identifier.rank_printings", side_effect=ranked):
            matches = self.identifier.identify(image, trace=trace)
        self.assertEqual(self.identifier.printing_names[matches[0][0]], "Murder")
        self.assertEqual(seen, [(0, True)])
        self.assertEqual(trace["method"], "upside_down")

    def test_ocr_uses_title_region(self):
        with patch("magic_identifier.tesseract_path", return_value="tesseract"), \
             patch("magic_identifier.pytesseract.image_to_string", return_value=" Murder \n") as ocr:
            self.assertEqual(read_titles(self.image), ["Murder"] * 4)
        image = ocr.call_args.args[0]
        self.assertLess(image.shape[0], self.image.shape[0])
        self.assertEqual(ocr.call_args.kwargs["lang"], "eng")

    def test_missing_database_reports_how_to_initialize(self):
        with self.assertRaisesRegex(RuntimeError, "scryfall_import"):
            MagicIdentifier(Path(self.directory.name) / "missing.db")


if __name__ == "__main__":
    unittest.main()
