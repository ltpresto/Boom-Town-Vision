import csv
import json

import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import requests

import conditions
import inventory_sync
import main
from collection import collection_rows, export_csv
from collection_menu import CollectionMenu
from database import open_database
from scan_workflow import ScanWorkflow
from tests_support import add_card, scan_loop, setUpModule  # noqa: F401


CARD = {"name": "Card", "set_code": "tst", "set_name": "Test", "collector_number": "10", "normal_urls": []}


class ConditionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "collection.db"
        self.connection = open_database(self.path)
        self.addCleanup(self.connection.close)
        for card_id in ("one", "two"):
            add_card(self.connection, card_id, '["nonfoil", "foil"]')
        with self.connection:
            for key, value in (("inventory_url", "https://cards.example.com"), ("inventory_token", "t")):
                self.connection.execute("INSERT INTO app_settings VALUES (?, ?)", (key, value))

    def workflow(self, setting=None):
        workflow = ScanWorkflow(self.connection)
        if setting:
            workflow.set_condition(setting)
        return workflow

    def scan(self, workflow, card_id="one"):
        workflow.process([(card_id, 0.99)], {card_id: CARD})

    def saved(self):
        return [row[0] for row in self.connection.execute(
            "SELECT condition FROM scan_history WHERE undone_at IS NULL ORDER BY id")]

    def sent(self, now=None, status=201):
        """What the inventory receives when everything due is sent."""
        session = MagicMock()
        session.post.return_value = MagicMock(status_code=status)
        session.post.return_value.json.return_value = {"review_status": "auto_accepted"}
        inventory_sync.send_due(self.connection, inventory_sync.settings(self.connection),
                                now=now or time.time() + 3600, session=session, log=lambda *_, **__: None)
        return [call.kwargs["json"] for call in session.post.call_args_list]

    def test_every_card_is_near_mint_until_something_else_is_chosen(self):
        workflow = self.workflow()
        self.scan(workflow)
        self.assertFalse(workflow.asking)
        self.assertEqual(self.saved(), ["near_mint"])
        self.assertEqual([body["condition_code"] for body in self.sent()], ["near_mint"])

    def test_a_fixed_condition_goes_on_every_scan_and_is_remembered(self):
        self.workflow("moderately_played")
        workflow = self.workflow()
        self.scan(workflow)
        self.scan(workflow, "two")
        self.assertIn("MP", workflow.status)
        self.assertEqual([body["condition_code"] for body in self.sent()], ["moderately_played"] * 2)

    def test_a_scan_waits_for_its_answer_before_it_is_sent(self):
        workflow = self.workflow(conditions.ASK)
        self.scan(workflow)
        self.assertTrue(workflow.asking)
        self.assertEqual(self.sent(), [])
        workflow.toggle_finish(hold_present=True)  # must not let it go either
        self.assertEqual(self.sent(), [])
        workflow.answer_condition("heavily_played")
        self.assertFalse(workflow.asking)
        body, = self.sent()
        self.assertEqual((body["condition_code"], body["finish_code"]), ("heavily_played", "foil"))

    def test_nothing_else_is_scanned_while_it_asks(self):
        workflow = self.workflow(conditions.ASK)
        self.scan(workflow)
        with self.assertRaises(RuntimeError):
            self.scan(workflow, "two")
        self.assertFalse(workflow.add_copy())
        self.assertEqual(len(self.saved()), 1)

    def test_undo_in_the_question_takes_the_card_back(self):
        workflow = self.workflow(conditions.ASK)
        self.scan(workflow)
        workflow.undo()
        self.assertFalse(workflow.asking)
        self.assertEqual((self.saved(), self.sent()), ([], []))

    def test_an_unsure_card_asks_the_printing_first(self):
        workflow = self.workflow(conditions.ASK)
        workflow.process([("one", 0.7), ("two", 0.6)], {"one": CARD, "two": CARD})
        self.assertFalse(workflow.asking)
        workflow.select(1, hold_present=True)
        self.assertTrue(workflow.asking)
        workflow.answer_condition("damaged")
        self.assertEqual(self.sent()[0]["candidates"][0]["scryfall_id"], "two")

    def test_one_more_copy(self):
        workflow = self.workflow("lightly_played")
        self.scan(workflow)
        workflow.set_condition("near_mint")
        workflow.add_copy()
        self.assertEqual(self.saved(), ["lightly_played"] * 2)
        workflow.set_condition(conditions.ASK)
        workflow.add_copy()
        self.assertTrue(workflow.asking)

    def test_an_open_question_comes_back_at_the_next_start(self):
        self.scan(self.workflow(conditions.ASK))
        workflow = self.workflow()
        workflow.resume_question()
        self.assertTrue(workflow.asking)
        workflow.answer_condition("damaged")
        self.assertEqual([body["condition_code"] for body in self.sent()], ["damaged"])
        again = self.workflow()
        again.resume_question()
        self.assertFalse(again.asking)

    def test_a_question_that_came_back_can_be_undone(self):
        self.scan(self.workflow(conditions.ASK))
        workflow = self.workflow()
        workflow.resume_question()
        workflow.undo()
        self.assertEqual(self.connection.execute("SELECT count(*) FROM collection").fetchone(), (0,))
        self.assertEqual(self.sent(), [])

    def test_the_last_card_can_be_changed_until_it_is_sent(self):
        workflow = self.workflow()
        self.scan(workflow)
        workflow.ask_last_again()
        self.assertEqual(self.sent(), [])
        workflow.answer_condition("damaged")
        self.assertEqual([body["condition_code"] for body in self.sent()], ["damaged"])
        workflow.ask_last_again()
        self.assertFalse(workflow.asking)
        self.assertIn("already sent", workflow.status)
        self.assertEqual(self.saved(), ["damaged"])

    def test_a_scan_that_may_have_arrived_is_not_changed_here(self):
        workflow = self.workflow()
        self.scan(workflow)
        session = MagicMock()
        session.post.side_effect = requests.exceptions.ReadTimeout("no answer")
        conf = inventory_sync.settings(self.connection)
        inventory_sync.send_due(self.connection, conf, now=time.time() + 60, session=session, log=lambda *_, **__: None)
        workflow.undo()
        self.assertIn("already sent", workflow.status)
        self.assertEqual(len(self.sent()), 1)  # asked again with the same key, for a clear answer

    def test_a_scan_that_never_left_can_still_be_undone(self):
        workflow = self.workflow()
        self.scan(workflow)
        session = MagicMock()
        session.post.side_effect = requests.exceptions.ConnectTimeout("offline")
        conf = inventory_sync.settings(self.connection)
        inventory_sync.send_due(self.connection, conf, now=time.time() + 60, session=session, log=lambda *_, **__: None)
        workflow.undo()
        self.assertNotIn("already sent", workflow.status)
        self.assertEqual(self.sent(), [])

    def test_history_collection_and_export_show_it(self):
        workflow = self.workflow("near_mint")
        self.scan(workflow)
        self.scan(workflow)
        workflow.set_condition("lightly_played")
        self.scan(workflow)
        rows = collection_rows(self.connection)
        self.assertEqual(rows[0][10], "2 NM, 1 LP")
        export_csv(rows, self.path.parent / "out.csv")
        with open(self.path.parent / "out.csv", encoding="utf-8-sig", newline="") as source:
            self.assertEqual(next(csv.DictReader(source))["conditions"], "2 NM, 1 LP")
        menu = CollectionMenu(self.connection)
        for view, text in (("collection", "Quantity: 3 (2 NM, 1 LP)"), ("history", "|  LP  |  added")):
            menu.switch(view)
            with patch("collection_menu.draw_text", side_effect=lambda canvas, labels: labels):
                self.assertTrue(any(text in label[0] for label in menu.draw()))

    def test_an_older_database_and_queue_keep_working(self):
        old = self.path.parent / "old.db"
        with closing(open_database(old)) as connection:
            inventory_sync.ensure_schema(connection)
            add_card(connection, "one", '["nonfoil"]')
            with connection:
                connection.execute("ALTER TABLE scan_history DROP COLUMN condition")
                for column in ("condition", "uncertain"):
                    connection.execute(f"ALTER TABLE inventory_outbox DROP COLUMN {column}")
                connection.execute("INSERT INTO scan_history (id, scryfall_id, finish, scanned_at) "
                                   "VALUES (1, 'one', 'nonfoil', '2026-12-15T00:00:00+00:00')")
                connection.execute("INSERT INTO inventory_outbox (history_id, idempotency_key, candidates, finish, "
                                   "send_after) VALUES (1, 'k', '[[\"one\", 1.0]]', 'nonfoil', 0)")
        with closing(open_database(old)) as connection:
            session = MagicMock()
            session.post.return_value = MagicMock(status_code=201)
            session.post.return_value.json.return_value = {}
            self.assertEqual(inventory_sync.send_due(connection, {"url": "https://x", "token": "t"},
                                                     session=session, log=lambda *_, **__: None), 1)
            self.assertNotIn("condition_code", session.post.call_args.kwargs["json"])

    def test_the_whole_scanner_with_keys(self):
        quit_twice = [ord("q")] * 2
        conditions.save(self.connection, conditions.ASK)
        # R (another game) is refused while it asks; 3 answers.
        scan_loop(self.path, [[("one", 0.99)]], [255, 255, 255, ord("r"), ord("3")] + quit_twice, CARD)
        self.assertEqual(self.saved(), ["moderately_played"])
        # C, then 2: every card lightly played from now on.
        with patch.object(main.conditions, "choose", return_value="lightly_played"):
            scan_loop(self.path, [[("two", 0.99)]], [ord("c"), 255, 255, 255, 255] + quit_twice, CARD)
        self.assertEqual(self.saved(), ["moderately_played", "lightly_played"])

    def test_the_choice_screen(self):
        for keys, answer in (([ord("0")], conditions.ASK), ([255, ord("4")], "heavily_played"), ([27], None),
                             ([ord("9"), ord("l")], "last")):
            with patch.object(conditions.cv2, "waitKey", side_effect=keys), \
                 patch.object(conditions.cv2, "imshow"), \
                 patch.object(conditions.cv2, "getWindowProperty", return_value=1):
                self.assertEqual(conditions.choose("w", "near_mint", "Card (NM)"), answer)


if __name__ == "__main__":
    unittest.main()
