import json
import tempfile
import unittest
from pathlib import Path

import requests

import inventory_sync
from database import open_database
from scan_workflow import ScanWorkflow


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, json=None, **kwargs):
        self.calls.append((url, json, kwargs))
        reply = self.responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


ACCEPTED = FakeResponse(201, {"review_status": "auto_accepted", "inventory_item_id": "x", "duplicate": False})


class InventorySyncTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.connection = open_database(Path(self.directory.name) / "collection.db")
        self.addCleanup(self.connection.close)
        with self.connection:
            for card_id, name in (("one", "First Card"), ("two", "Second Card")):
                self.connection.execute(
                    "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, "
                    "collector_number, lang, finishes, frame_effects, promo, layout, "
                    "image_uris, card_faces) VALUES (?, ?, 'tst', 'Test Set', '10', "
                    "'en', '[\"nonfoil\", \"foil\"]', '[]', 0, 'normal', '{}', '[]')",
                    (card_id, name),
                )
        self.details = {
            "one": {"name": "First Card", "set_code": "tst", "collector_number": "10"},
            "two": {"name": "Second Card", "set_code": "tst", "collector_number": "10"},
        }
        self.logs = []

    def connect(self):
        inventory_sync.connect(self.connection, "https://inv.example/", "tok",
                               session=FakeSession(FakeResponse(422)))

    def outbox(self):
        return self.connection.execute(
            "SELECT history_id, candidates, finish, state FROM inventory_outbox ORDER BY history_id"
        ).fetchall()

    def send(self, *responses, now=1e12):
        session = FakeSession(*responses)
        conf = inventory_sync.settings(self.connection)
        sent = inventory_sync.send_due(self.connection, conf, now=now, session=session,
                                       log=lambda *a, **k: self.logs.append(a[0]))
        return sent, session

    def test_nothing_is_queued_until_connected(self):
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.6), ("two", 0.5)], self.details)
        workflow.select(0, hold_present=False)
        inventory_sync.ensure_schema(self.connection)
        self.assertEqual(self.outbox(), [])

    def test_connect_checks_token(self):
        with self.assertRaisesRegex(RuntimeError, "refused the token"):
            inventory_sync.connect(self.connection, "https://inv.example", "bad",
                                   session=FakeSession(FakeResponse(401)))
        with self.assertRaisesRegex(RuntimeError, "https"):
            inventory_sync.connect(self.connection, "http://inv.example", "tok", session=FakeSession())
        self.assertIsNone(inventory_sync.settings(self.connection))
        self.connect()
        self.assertEqual(inventory_sync.settings(self.connection)["url"], "https://inv.example")

    def test_picked_card_is_sent_alone_and_auto_log_sends_scores(self):
        self.connect()
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.6), ("two", 0.5)], self.details)
        workflow.select(1, hold_present=False)
        workflow.process([("one", 0.97), ("two", 0.3)], self.details)
        rows = self.outbox()
        self.assertEqual([json.loads(r[1]) for r in rows], [[["two", 1.0]], [["one", 0.97], ["two", 0.3]]])
        self.assertEqual(self.send(now=0)[0], 0)  # not due yet
        sent, session = self.send(ACCEPTED, ACCEPTED)
        self.assertEqual(sent, 2)
        url, body, kwargs = session.calls[0]
        self.assertEqual(url, "https://inv.example/scanner/scans")
        self.assertEqual(body["candidates"], [{"scryfall_id": "two", "score": 1.0}])
        self.assertEqual(body["game_slug"], "magic")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer tok")
        self.assertTrue(body["idempotency_key"].startswith("btv-"))
        self.assertEqual({r[3] for r in self.outbox()}, {"sent"})

    def test_foil_toggle_and_undo_apply_before_sending(self):
        self.connect()
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.97), ("two", 0.3)], self.details)
        workflow.toggle_finish(hold_present=True)
        self.assertEqual(self.outbox()[0][2], "foil")
        workflow.undo()
        self.assertEqual(self.outbox(), [])
        self.assertNotIn("already sent", workflow.status)

    def test_undo_after_sending_warns(self):
        self.connect()
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.97), ("two", 0.3)], self.details)
        self.send(ACCEPTED)
        workflow.toggle_finish(hold_present=True)
        self.assertIn("already sent to inventory", workflow.status)
        workflow.undo()
        self.assertIn("already sent to inventory", workflow.status)

    def test_network_error_retries_with_same_key(self):
        self.connect()
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.97), ("two", 0.3)], self.details)
        sent, first = self.send(requests.ConnectionError("down"))
        self.assertEqual(sent, 0)
        self.assertEqual(self.outbox()[0][3], "pending")
        self.assertEqual(self.send()[0], 0)  # backing off: nothing due at the same moment
        sent, second = self.send(ACCEPTED, now=1e12 + 60)
        self.assertEqual(sent, 1)
        self.assertEqual(first.calls[0][1]["idempotency_key"], second.calls[0][1]["idempotency_key"])

    def test_rejected_scan_fails_and_can_be_retried(self):
        self.connect()
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.97), ("two", 0.3)], self.details)
        self.send(FakeResponse(422, {"detail": "Unknown scryfall_id"}))
        self.assertEqual(self.outbox()[0][3], "failed")
        self.assertTrue(any("failed scan" in line for line in inventory_sync.status_lines(self.connection)))
        self.assertEqual(inventory_sync.retry_failed(self.connection), 1)
        self.assertEqual(self.send(ACCEPTED)[0], 1)

    def test_auto_add_toggle_controls_new_scans(self):
        self.assertIsNone(inventory_sync.short_status(self.connection))
        self.connect()
        self.assertEqual(inventory_sync.short_status(self.connection), "Inventory: auto-add ON")
        inventory_sync.set_auto_add(self.connection, False)
        self.assertEqual(inventory_sync.short_status(self.connection), "Inventory: auto-add OFF")
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.97), ("two", 0.3)], self.details)
        self.assertEqual(self.outbox(), [])
        inventory_sync.set_auto_add(self.connection, True)
        workflow.process([("two", 0.97), ("one", 0.3)], self.details)
        self.assertEqual(len(self.outbox()), 1)

    def test_reconnect_with_blank_token_keeps_saved_token(self):
        self.connect()
        inventory_sync.connect(self.connection, "https://other.example", "",
                               session=FakeSession(FakeResponse(422)))
        conf = inventory_sync.settings(self.connection)
        self.assertEqual((conf["url"], conf["token"]), ("https://other.example", "tok"))
        inventory_sync.disconnect(self.connection)
        with self.assertRaisesRegex(RuntimeError, "token"):
            inventory_sync.connect(self.connection, "https://other.example", "", session=FakeSession())

    def test_settings_window_toggles_and_disconnects(self):
        import tkinter
        import inventory_settings
        try:
            root = tkinter.Tk()
        except tkinter.TclError as error:
            self.skipTest(f"no display: {error}")
        root.withdraw()
        try:
            window = inventory_settings.InventorySettings(self.connection, root)
            self.assertIn("not connected", window.status.get())
            self.assertIn("disabled", window.auto_check.state())
            self.connect()
            window.refresh()
            self.assertNotIn("disabled", window.auto_check.state())
            window.auto_add.set(False)
            window.toggle_auto_add()
            self.assertFalse(inventory_sync.auto_add_enabled(self.connection))
            self.assertIn("auto-add OFF", inventory_sync.short_status(self.connection))
        finally:
            root.destroy()

    def test_refused_token_stops_and_keeps_scan_queued(self):
        self.connect()
        workflow = ScanWorkflow(self.connection)
        workflow.process([("one", 0.97), ("two", 0.3)], self.details)
        with self.assertRaises(inventory_sync.AuthError):
            self.send(FakeResponse(401))
        self.assertEqual(self.outbox()[0][3], "pending")


if __name__ == "__main__":
    unittest.main()
