"""Shared by the tests that run the whole scanner loop with a pretend camera."""

import unittest
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import numpy as np

import main
from database import open_database


def setUpModule():
    for patcher in (patch.object(main.sounds, "play"),
                    patch.object(main, "while_running", side_effect=lambda job, keep_alive: job()),
                    patch.object(main, "ask_consent", return_value=False)):
        patcher.start()
        unittest.addModuleCleanup(patcher.stop)


def add_card(connection, card_id, finishes, promo_types="[]"):
    with connection:
        connection.execute(
            "INSERT INTO reference_cards (scryfall_id, name, set_code, set_name, collector_number, lang, finishes, "
            "frame_effects, promo, layout, image_uris, card_faces, promo_types) "
            "VALUES (?, ?, 'tst', 'Test', '10', 'en', ?, '[]', 0, 'normal', '{}', '[]', ?)",
            (card_id, card_id, finishes, promo_types))


CORNERS = np.array([[10, 10], [80, 10], [80, 90], [10, 90]], dtype=np.float32)


def scan_loop(path, readings, keys, card, corners=CORNERS, second_look=False):
    """Run the scanner until it closes. readings: what each look at the card gives."""
    frame = np.zeros((100, 100, 3), dtype=np.uint8)
    device = MagicMock()
    device.read.return_value = (True, frame)
    clock = count(step=2)
    waiting = iter(keys)
    left = [len(keys)]
    details = MagicMock()
    details.__getitem__.side_effect = lambda _: card

    def key(_):
        left[0] -= 1
        return next(waiting)

    patches = [
        patch.object(main, "get_identifier"),
        patch.object(main, "open_database", side_effect=lambda: open_database(path)),
        patch.object(main, "open_camera", return_value=device),
        patch.object(main, "detect_card", return_value=corners),
        patch.object(main, "flatten_card", return_value=frame),
        patch.object(main, "read_card", side_effect=[
            item if isinstance(item, Exception) else (item, {}, frame) for item in readings]),
        patch.object(main, "reference_details", side_effect=lambda _, ids: {i: card for i in ids}),
        patch.object(main, "load_previews", return_value=[[]]),
        patch.object(main.time, "monotonic", side_effect=lambda: next(clock)),
        patch.object(main.cv2, "imshow"),
        patch.object(main, "draw_frame", return_value=frame),
        patch.object(main.cv2, "waitKey", side_effect=key),
        patch.object(main.cv2, "getWindowProperty", return_value=1),
        patch.object(main.cv2, "destroyAllWindows"),
        patch.object(main.config, "CAPTURE_DIR", Path(path).parent / "captures"),
    ]
    if second_look:
        patches.append(patch.object(main.HoldFrames, "sharpest", return_value=(frame, corners)))
    for patcher in patches:
        patcher.start()
    try:
        main.run()
    finally:
        for patcher in patches:
            patcher.stop()
    return SimpleNamespace(keys_left=left[0])
