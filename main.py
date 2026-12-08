"""Scan cards and confirm or log them to the collection."""

import sqlite3
import sys
import time
from contextlib import closing
from datetime import datetime
from uuid import uuid4

import cv2
import numpy as np

import config
from camera import choose_camera, open_camera, saved_camera_index, saved_camera_mirrored
from collection_menu import CollectionMenu, show_menu
from confirmation import draw_candidates, load_previews
from database import open_database
from detection import detect_card, flatten_card
from magic_identifier import get_identifier, identify
from printing_identifier import reference_details
from scan_workflow import ScanWorkflow
from tracker import SteadyTracker
from ui_text import draw_text, fit_text
from updater import check_for_updates


def save_capture(image):
    config.CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"card_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}.png"
    path = config.CAPTURE_DIR / filename
    if not cv2.imwrite(str(path), image):
        raise OSError(f"Could not save capture to {path}")
    return path


WINDOW = "BOOM TOWN VISION - Card Scanner"


def draw_frame(frame, corners, workflow, previews):
    width = 800
    height = max(1, round(frame.shape[0] * width / frame.shape[1]))
    display = cv2.resize(frame, (width, height))
    if corners is not None:
        scaled = corners * np.array([width / frame.shape[1], height / frame.shape[0]])
        cv2.polylines(display, [np.rint(scaled).astype(np.int32)], True, (0, 255, 0), 2)
    status = fit_text(workflow.status, 22, width - 24)
    color = (0, 255, 0) if time.monotonic() < workflow.flash_until else (255, 255, 255)
    if workflow.pending:
        if workflow.browsing_printings:
            controls = f"1-3: choose | P/N: pages | 4/Esc: back | S: skip | F: foil | U: undo | M: menu | Q: quit | {workflow.finish}"
        elif workflow.printings:
            controls = f"1-3/Enter: choose | 4: all printings | S: skip | F: foil | U: undo | M: menu | Q: quit | {workflow.finish}"
        else:
            controls = f"1-3/Enter: choose | S: skip | F: foil | U: undo | M: menu | Q: quit | {workflow.finish}"
    else:
        controls = f"F: foil | U: undo | M: menu | K: camera | B: update | Q: quit | {workflow.finish}"
    display = draw_text(display, [
        (status, (12, 5), 22, color, 2),
        (controls, (12, 32), 19, (255, 255, 255), 2),
    ])
    if workflow.pending:
        panel = draw_candidates(workflow.displayed_candidates, workflow.details, previews, width)
        display = np.concatenate((display, panel), axis=0)
    return display


def load_candidate_previews(frame, corners, workflow):
    candidates = workflow.displayed_candidates
    cv2.imshow(WINDOW, draw_frame(frame, corners, workflow, [[] for _ in candidates]))
    cv2.waitKey(1)
    return load_previews(candidates, workflow.details)


def run():
    print("Loading Magic reference names...", flush=True)
    get_identifier()
    with closing(open_database()) as connection:
        workflow = ScanWorkflow(connection)
        menu = CollectionMenu(connection)
        camera = None
        tracker = SteadyTracker()
        corners = None
        previews = []
        last_processed = float("-inf")
        try:
            camera_index = saved_camera_index(connection)
            try:
                camera = open_camera(camera_index)
            except RuntimeError as error:
                print(str(error), flush=True)
                camera, camera_index = choose_camera(connection, WINDOW, camera_index, error=error)
                if camera is None:
                    return
            camera_mirrored = saved_camera_mirrored(connection)
            while True:
                ok, frame = camera.read()
                if not ok or frame is None:
                    raise RuntimeError("Could not read a frame from the camera.")
                if camera_mirrored:
                    frame = cv2.flip(frame, 1)

                now = time.monotonic()
                if now - last_processed >= 1 / config.PROCESS_FPS:
                    last_processed = now
                    corners = detect_card(frame)
                    if workflow.pending:
                        was_captured = tracker.captured
                        if corners is None or tracker.captured:
                            tracker.update(corners, frame.shape, now)
                        if was_captured and not tracker.captured:
                            workflow.release_hold()
                    else:
                        was_captured = tracker.captured
                        triggered = tracker.update(corners, frame.shape, now)
                        if triggered:
                            workflow.start_hold()
                            crop = flatten_card(frame, corners)
                            path = save_capture(crop)
                            print(f"Saved: {path}", flush=True)
                            workflow.status = "Reading card... please wait"
                            cv2.imshow(WINDOW, draw_frame(frame, corners, workflow, []))
                            if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q"), 27):
                                break
                            matches = identify(crop)
                            details = reference_details(
                                config.DATABASE_PATH, [card_id for card_id, _ in matches[:3]]
                            )
                            for card_id, score in matches[:3]:
                                card = details[card_id]
                                print(
                                    f"  {card['name']} - {card['set_name']} "
                                    f"({card['set_code'].upper()} #{card['collector_number']}): "
                                    f"{score:.0%} score [{card_id}]",
                                    flush=True,
                                )
                            workflow.process(matches, details)
                            if workflow.pending:
                                previews = load_candidate_previews(frame, corners, workflow)
                        elif not tracker.captured:
                            if was_captured:
                                workflow.release_hold()
                                workflow.status = "Show a card to the camera"

                cv2.imshow(WINDOW, draw_frame(frame, corners, workflow, previews))
                key = cv2.waitKey(1) & 0xFF
                hold_present = tracker.captured and corners is not None
                if key == 27 and workflow.browsing_printings:
                    workflow.show_top_candidates()
                    previews = load_candidate_previews(frame, corners, workflow)
                    continue
                if key in (ord("q"), ord("Q"), 27):
                    break
                if key in (ord("b"), ord("B")):
                    if workflow.pending:
                        workflow.status = "Choose or skip the current match before updating"
                        continue
                    if check_for_updates(WINDOW):
                        break
                elif key in (ord("k"), ord("K")):
                    if workflow.pending:
                        workflow.status = "Choose or skip the current match before changing cameras"
                        continue
                    was_captured = tracker.captured
                    old_camera = camera
                    camera = None
                    camera, camera_index = choose_camera(connection, WINDOW, camera_index, old_camera)
                    if camera is None:
                        break
                    camera_mirrored = saved_camera_mirrored(connection)
                    tracker = SteadyTracker()
                    tracker.captured = was_captured
                    workflow.release_hold()
                    workflow.status = f"Camera {camera_index} selected - show a card"
                    corners = None
                    last_processed = float("-inf")
                elif key in (ord("m"), ord("M")):
                    if show_menu(menu, WINDOW):
                        break
                    if not tracker.captured:
                        tracker.anchor = None
                        tracker.steady_since = None
                        tracker.missing_since = None
                elif key in (ord("f"), ord("F")):
                    workflow.toggle_finish(hold_present)
                elif key in (ord("u"), ord("U")):
                    workflow.undo()
                elif key in (ord("s"), ord("S")):
                    workflow.skip(hold_present)
                    if not workflow.pending:
                        previews = []
                elif workflow.pending and key == ord("4"):
                    if workflow.browsing_printings:
                        workflow.show_top_candidates()
                        previews = load_candidate_previews(frame, corners, workflow)
                    elif workflow.show_printings():
                        previews = load_candidate_previews(frame, corners, workflow)
                elif workflow.browsing_printings and key in (ord("p"), ord("P"), ord("n"), ord("N")):
                    delta = -1 if key in (ord("p"), ord("P")) else 1
                    if workflow.move_printings(delta):
                        previews = load_candidate_previews(frame, corners, workflow)
                elif workflow.pending and key in (ord("1"), ord("2"), ord("3"), 13):
                    workflow.select(0 if key == 13 else key - ord("1"), hold_present)
                    if not workflow.pending:
                        previews = []
                if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                    break
        finally:
            if camera is not None:
                camera.release()
            cv2.destroyAllWindows()


if __name__ == "__main__":
    try:
        run()
    except (RuntimeError, OSError, ValueError, sqlite3.Error, cv2.error) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
