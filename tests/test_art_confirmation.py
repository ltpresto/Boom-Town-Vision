import unittest
from unittest.mock import patch

import numpy as np

import config
from magic_identifier import MagicIdentifier
from printing_identifier import confirm_by_artwork


def card(layout="normal", promo=False):
    return {"layout": layout, "image_pairs": [("art", "normal")], "promo": promo}


class ArtConfirmationTests(unittest.TestCase):
    def run_confirm(self, distances, details=None):
        """distances: card_id -> hash distance, or (distance, colour agreement).
        A bare distance gets the colour of matching art if close, else unrelated art."""
        details = details or {card_id: card() for card_id in distances}
        evidence = {card_id: value if isinstance(value, tuple)
                    else (value, 0.95 if value <= 12 else 0.1)
                    for card_id, value in distances.items()}
        matches = [(card_id, 0.9) for card_id in details]
        scores = {card_id: 0.6 for card_id in details}
        chosen = confirm_by_artwork(matches, details, evidence, scores)
        return chosen, scores

    def test_close_unique_art_is_confirmed_above_the_auto_log_threshold(self):
        chosen, scores = self.run_confirm({"right": 4, "reprint": 28, "other": 30})
        self.assertEqual(chosen, "right")
        self.assertGreater(scores["right"], config.AUTO_LOG_CONFIDENCE)
        self.assertEqual(scores["reprint"], 0.6)

    def test_single_printing_with_close_art_is_confirmed(self):
        chosen, scores = self.run_confirm({"only": 10})
        self.assertEqual(chosen, "only")
        self.assertGreater(scores["only"], config.AUTO_LOG_CONFIDENCE)

    def test_distant_art_is_not_confirmed(self):
        self.assertIsNone(self.run_confirm({"only": config.ART_CONFIRM_MAX_DISTANCE + 1})[0])

    def test_other_art_too_close_is_not_confirmed(self):
        self.assertIsNone(self.run_confirm({"a": 4, "b": 4 + config.ART_CONFIRM_MIN_GAP - 1})[0])

    def test_uncompared_candidate_blocks_confirmation(self):
        details = {"a": card(), "b": card()}
        self.assertIsNone(self.run_confirm({"a": 2}, details)[0])

    def test_candidate_without_supported_art_is_ignored(self):
        details = {"a": card(), "art_card": card(layout="art_series")}
        self.assertEqual(self.run_confirm({"a": 2}, details)[0], "a")

    def test_same_art_promo_copies_prefer_the_one_regular_printing(self):
        details = {"set": card(), "prerelease": card(promo=True), "promo_pack": card(promo=True)}
        chosen, scores = self.run_confirm({"set": 6, "prerelease": 5, "promo_pack": 6}, details)
        self.assertEqual(chosen, "set")
        self.assertGreater(scores["set"], config.AUTO_LOG_CONFIDENCE)
        self.assertEqual(scores["prerelease"], 0.6)

    def test_same_art_regular_reprints_stay_for_the_user(self):
        self.assertIsNone(self.run_confirm({"first": 4, "reprint": 5})[0])

    def test_close_split_card_blocks_confirmation(self):
        details = {"a": card(), "room": card(layout="split")}
        self.assertIsNone(self.run_confirm({"a": 4, "room": 8}, details)[0])
        self.assertEqual(self.run_confirm({"a": 4, "room": 30}, details)[0], "a")

    def test_matching_shape_with_wrong_colours_is_not_confirmed(self):
        self.assertIsNone(self.run_confirm({"only": (4, 0.3)})[0])

    def test_other_art_with_similar_colours_blocks_confirmation(self):
        self.assertIsNone(self.run_confirm({"a": (4, 0.95), "b": (30, 0.85)})[0])

    def test_room_is_confirmed_by_colour_when_shape_cannot_tell(self):
        rooms = {name: card(layout="split") for name in ("right", "look_alike", "other")}
        chosen, scores = self.run_confirm(
            {"right": (18, 0.88), "look_alike": (18, 0.33), "other": (26, 0.49)}, rooms)
        self.assertEqual(chosen, "right")
        self.assertGreater(scores["right"], config.AUTO_LOG_CONFIDENCE)

    def test_room_with_a_rival_in_colour_or_weak_colour_is_not_confirmed(self):
        rooms = {name: card(layout="split") for name in ("right", "rival")}
        self.assertIsNone(self.run_confirm({"right": (18, 0.75), "rival": (26, 0.65)}, rooms)[0])
        self.assertIsNone(self.run_confirm({"right": (16, 0.55)}, {"right": card(layout="split")})[0])
        with patch.object(config, "ART_CONFIRM_ROOMS", False):
            self.assertIsNone(self.run_confirm({"right": (16, 0.9)}, {"right": card(layout="split")})[0])

    def test_room_promo_copies_prefer_the_regular_printing(self):
        rooms = {"set": card(layout="split"), "stamped": card(layout="split", promo=True),
                 "showcase": card(layout="split")}
        chosen, scores = self.run_confirm(
            {"stamped": (16, 0.71), "set": (18, 0.70), "showcase": (26, 0.40)}, rooms)
        self.assertEqual(chosen, "set")
        self.assertGreater(scores["set"], config.AUTO_LOG_CONFIDENCE)


class ConfirmationOnlyForReadTitlesTests(unittest.TestCase):
    def identify(self, names, rules=()):
        identifier = MagicIdentifier.__new__(MagicIdentifier)
        identifier.database_path = "unused"
        with patch.object(identifier, "identify_names", return_value=list(names)), \
             patch.object(identifier, "identify_basic_land_type", return_value=[]), \
             patch.object(identifier, "identify_from_rules", return_value=list(rules)), \
             patch("magic_identifier.rank_printings", return_value=[]) as rank:
            identifier.identify(np.zeros((88, 63, 3), dtype=np.uint8))
        return rank.call_args.kwargs["art_confirmation"]

    def test_title_read_allows_art_confirmation(self):
        self.assertTrue(self.identify([("one", 0.95)]))

    def test_rules_text_guess_never_auto_confirms(self):
        self.assertFalse(self.identify([], rules=[("one", 0.70)]))


if __name__ == "__main__":
    unittest.main()
