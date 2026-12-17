import base64
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import requests

import feedback
from database import open_database
from scan_workflow import ScanWorkflow


def response(status):
    reply = MagicMock()
    reply.status_code = status
    return reply


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.connection = open_database(Path(self.directory.name) / "collection.db")
        self.addCleanup(self.connection.close)
        with self.connection:
            for card_id in ("one", "two"):
                self.connection.execute(
                    "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                    "collector_number, lang, finishes, frame_effects, promo, layout, "
                    "image_uris, card_faces) VALUES (?, ?, 'tst', 'Test Set', '10', "
                    "'en', '[\"nonfoil\", \"foil\"]', '[]', 0, 'normal', '{}', '[]')",
                    (card_id, card_id.title()))
        self.details = {card_id: {"name": card_id.title(), "set_code": "tst", "collector_number": "10"}
                        for card_id in ("one", "two")}
        self.crop = np.full((88, 63, 3), 120, dtype=np.uint8)

    def queued(self):
        feedback.ensure_schema(self.connection)
        return [(row[0], json.loads(row[1]), row[2]) for row in
                self.connection.execute("SELECT id, report, image FROM feedback_outbox")]

    def scan(self, matches, trace=None):
        workflow = ScanWorkflow(self.connection)
        workflow.process(matches, self.details)
        report = feedback.build_report("normal", (1080, 1920, 3), matches, self.details,
                                       trace or {}, workflow)
        workflow.attach_feedback(feedback.record(self.connection, self.crop, report, delay=0),
                                 report["outcome"] == "auto_added")
        return workflow

    def test_nothing_is_recorded_until_the_user_agrees(self):
        self.assertIsNone(feedback.consent(self.connection))
        self.scan([("one", 0.97)])
        self.assertEqual(self.queued(), [])
        feedback.set_consent(self.connection, False)
        self.scan([("one", 0.97)])
        self.assertEqual(self.queued(), [])

    def test_auto_added_scan_is_reported_with_image_and_evidence(self):
        feedback.set_consent(self.connection, True)
        self.scan([("one", 0.97), ("two", 0.4)],
                  {"method": "title", "evidence": {"one": (4, 0.95)}, "confirmed": "one"})
        [(_, report, image)] = self.queued()
        self.assertEqual(report["outcome"], "auto_added")
        self.assertEqual(report["method"], "title")
        self.assertEqual(report["confirmed_by_art"], "one")
        self.assertEqual(report["candidates"][0]["art_distance"], 4)
        self.assertEqual(report["frame"], [1920, 1080])
        self.assertEqual(image[:2], b"\xff\xd8")  # a JPEG

    def test_user_actions_are_added_to_the_report(self):
        feedback.set_consent(self.connection, True)
        workflow = self.scan([("one", 0.6), ("two", 0.5)])
        workflow.select(1, hold_present=True)
        workflow.toggle_finish(hold_present=True)
        [(_, report, _)] = self.queued()
        self.assertEqual((report["outcome"], report["picked_scryfall_id"], report["picked_rank"]),
                         ("picked", "two", 2))
        self.assertEqual(report["finish"], "foil")
        workflow.undo()
        self.assertTrue(self.queued()[0][1]["undone"])

    def test_skip_and_no_match_are_reported(self):
        feedback.set_consent(self.connection, True)
        self.scan([("one", 0.6), ("two", 0.5)]).skip()
        self.scan([])
        self.assertEqual(sorted(report["outcome"] for _, report, _ in self.queued()),
                         ["no_match", "skipped"])

    def test_turning_sharing_off_deletes_unsent_reports(self):
        feedback.set_consent(self.connection, True)
        self.scan([("one", 0.97)])
        feedback.set_consent(self.connection, False)
        self.assertEqual(self.queued(), [])

    def test_sending_removes_accepted_and_refused_reports_and_retries_failures(self):
        feedback.set_consent(self.connection, True)
        self.scan([("one", 0.97)])
        self.scan([("two", 0.97)])
        session = MagicMock()
        session.post.side_effect = [response(500)]
        self.assertEqual(feedback.send_due(self.connection, session=session, log=MagicMock()), 0)
        self.assertEqual(len(self.queued()), 2)  # stopped at the first failure, both kept
        body = session.post.call_args.kwargs["json"]
        self.assertEqual(len(body["install_id"]), 32)
        self.assertEqual(base64.b64decode(body["image_jpeg_b64"])[:2], b"\xff\xd8")
        session.post.side_effect = [response(201), response(422)]
        self.assertEqual(feedback.send_due(self.connection, now=10**12, session=session, log=MagicMock()), 1)
        self.assertEqual(self.queued(), [])

    def test_network_error_keeps_the_report(self):
        feedback.set_consent(self.connection, True)
        self.scan([("one", 0.97)])
        session = MagicMock()
        session.post.side_effect = requests.ConnectionError("offline")
        feedback.send_due(self.connection, session=session, log=MagicMock())
        self.assertEqual(len(self.queued()), 1)

    def test_queue_is_capped(self):
        feedback.set_consent(self.connection, True)
        with patch.object(feedback, "MAX_QUEUED", 3):
            for _ in range(5):
                self.scan([("one", 0.97)])
        self.assertEqual(len(self.queued()), 3)

    def test_consent_question_saves_the_answer(self):
        with patch.object(feedback.cv2, "imshow"), \
             patch.object(feedback.cv2, "waitKey", side_effect=[255, ord("y")]), \
             patch.object(feedback.cv2, "getWindowProperty", return_value=1):
            self.assertTrue(feedback.ask_consent("window", self.connection))
        self.assertTrue(feedback.consent(self.connection))
        with patch.object(feedback.cv2, "imshow"), \
             patch.object(feedback.cv2, "waitKey", return_value=255), \
             patch.object(feedback.cv2, "getWindowProperty", return_value=0):
            self.assertIsNone(feedback.ask_consent("window", self.connection))


if __name__ == "__main__":
    unittest.main()
