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
from camera import (
    SCAN_MODES, choose_camera, open_camera, save_scan_mode, saved_camera_index,
    saved_camera_mirrored, saved_scan_mode,
)
from collection_menu import CollectionMenu, show_menu
from confirmation import draw_candidates, load_previews
from database import open_database
from finishes import label as finish_label, special_counts
from foil_menu import choose_foil_mode
import feedback
import games
import inventory_sync
import riftbound_identifier
import sounds
from feedback import ask_consent
from inventory_settings import open_settings
from inventory_sync import Sender
from detection import detect_card, expanded_card_corners, flatten_card
from magic_identifier import get_identifier, identify
from printing_identifier import reference_details
from scan_workflow import ScanWorkflow
from tracker import BinderTracker, SteadyTracker
from ui_text import draw_text, fit_text, load_font
from updater import check_for_updates


def save_capture(image):
    config.CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"card_{datetime.now():%Y%m%d_%H%M%S}_{uuid4().hex[:8]}.png"
    path = config.CAPTURE_DIR / filename
    if not cv2.imwrite(str(path), image):
        raise OSError(f"Could not save capture to {path}")
    return path


WINDOW = "BOOM TOWN VISION - Card Scanner"


def make_tracker(scan_mode, armed=True):
    if scan_mode == "normal":
        return SteadyTracker()
    return BinderTracker(automatic=scan_mode == "binder_auto", armed=armed)


def draw_game_switch(display, game):
    """Draw the Magic / Riftbound switch top right, the chosen game filled in; returns its labels."""
    right, top, bottom = display.shape[1] - 12, 54, 80
    labels = []
    for code, name in reversed(games.GAMES):
        size = round(load_font(18).getlength(name))
        left = right - size - 20
        chosen = code == game
        cv2.rectangle(display, (left, top), (right, bottom), (240, 240, 240) if chosen else (45, 40, 35), -1)
        cv2.rectangle(display, (left, top), (right, bottom), (240, 240, 240), 1)
        labels.append((name, (left + 10, top + 2), 18, (20, 20, 20) if chosen else (200, 200, 200), 0))
        right = left
    labels.append(("R:", (right - 26, top + 2), 18, (255, 255, 255), 2))
    return labels


def draw_frame(frame, corners, workflow, previews, scan_mode="normal", inventory_label=None,
               sound_on=True):
    width = 800
    height = max(1, round(frame.shape[0] * width / frame.shape[1]))
    display = cv2.resize(frame, (width, height))
    if corners is not None:
        scaled = corners * np.array([width / frame.shape[1], height / frame.shape[0]])
        cv2.polylines(display, [np.rint(scaled).astype(np.int32)], True, (0, 255, 0), 2)
    if scan_mode != "normal":
        cv2.drawMarker(display, (width // 2, height // 2), (255, 255, 255),
                       cv2.MARKER_CROSS, 14, 1)
    mode_label = {"normal": "Normal", "binder_manual": "Binder manual",
                  "binder_auto": "Binder auto"}[scan_mode]
    status = fit_text(f"{mode_label}: {workflow.status}", 22, width - 24)
    color = (0, 255, 0) if time.monotonic() < workflow.flash_until else (255, 255, 255)
    finish = f"Finish: {finish_label(workflow.finish)}"
    if workflow.foil_mode != "nonfoil":
        finish += f"   (G foil mode: {finish_label(workflow.foil_mode)})"
    # Foil finishes in gold so a wrong finish stands out before the scan is logged.
    finish_color = (255, 255, 255) if workflow.finish == "nonfoil" else (80, 215, 255)
    if workflow.pending:
        if workflow.browsing_printings:
            controls = f"1-3: choose | P/N: pages | 4/Esc: back | S: skip | F: foil | G: foil type | U: undo | M: menu | Q: quit"
        elif workflow.printings:
            controls = f"1-3/Enter: choose | 4: all printings | S: skip | F: foil | G: foil type | U: undo | M: menu | Q: quit"
        else:
            controls = f"1-3/Enter: choose | S: skip | F: foil | G: foil type | U: undo | M: menu | Q: quit"
    else:
        sound = "V: mute" if sound_on else "V: unmute"
        controls = f"T: mode | F: foil | G: foil type | U: undo | M: menu | I: settings | K: camera | {sound} | B: update | Q: quit"
        if scan_mode != "normal":
            controls = f"Space: scan | {controls}"
    labels = [
        (status, (12, 5), 22, color, 2),
        (fit_text(controls, 16, width - 24), (12, 32), 16, (255, 255, 255), 2),
        (fit_text(finish, 18, width - 270), (12, 54), 18, finish_color, 2),
        *draw_game_switch(display, workflow.game),
    ]
    if inventory_label:
        on = inventory_label.endswith("ON")
        labels.append((inventory_label, (12, height - 26), 16, (0, 255, 0) if on else (180, 180, 180), 2))
    added = len(workflow.history)
    if added:
        session = f"This session: {added} card{'s' if added != 1 else ''}"
        x = width - 12 - round(load_font(16).getlength(session))
        labels.append((session, (x, height - 26), 16, (255, 255, 255), 2))
    display = draw_text(display, labels)
    if workflow.pending:
        panel = draw_candidates(workflow.displayed_candidates, workflow.details, previews, width)
        display = np.concatenate((display, panel), axis=0)
    return display


def load_candidate_previews(frame, corners, workflow, scan_mode="normal"):
    candidates = workflow.displayed_candidates
    cv2.imshow(WINDOW, draw_frame(frame, corners, workflow, [[] for _ in candidates], scan_mode))
    cv2.waitKey(1)
    return load_previews(candidates, workflow.details)


def run():
    print("Loading Magic reference names...", flush=True)
    get_identifier()
    with closing(open_database()) as connection:
        workflow = ScanWorkflow(connection)
        menu = CollectionMenu(connection)
        workflow.set_game(games.saved_game(connection))
        if workflow.game == "riftbound":
            riftbound_identifier.prepare(connection)
        camera = None
        scan_mode = saved_scan_mode(connection)
        tracker = make_tracker(scan_mode)
        sound_on = sounds.enabled(connection)
        if scan_mode == "binder_manual":
            workflow.status = "Center a card and press Space"
        corners = None
        previews = []
        last_processed = float("-inf")
        foil_counts = None
        sender = Sender(inventory_sync.database_file(connection))
        feedback_sender = feedback.Sender(inventory_sync.database_file(connection))
        try:
            if sender.start():
                print("Inventory sync is on; logged scans are sent after "
                      f"{config.INVENTORY_SEND_DELAY_SECONDS} seconds.", flush=True)
            inventory_label = inventory_sync.short_status(connection)
            camera_index = saved_camera_index(connection)
            try:
                camera = open_camera(camera_index)
            except RuntimeError as error:
                print(str(error), flush=True)
                camera, camera_index = choose_camera(connection, WINDOW, camera_index, error=error)
                if camera is None:
                    return
            camera_mirrored = saved_camera_mirrored(connection)
            if feedback.consent(connection) is None and ask_consent(WINDOW, connection) is None:
                return  # window closed while asking
            feedback_sender.start()
            while True:
                ok, frame = camera.read()
                if not ok or frame is None:
                    raise RuntimeError("Could not read a frame from the camera.")
                if camera_mirrored:
                    frame = cv2.flip(frame, 1)

                now = time.monotonic()
                if now - last_processed >= 1 / config.PROCESS_FPS:
                    last_processed = now
                    corners = (detect_card(frame) if scan_mode == "normal" else
                               detect_card(frame, centered=True))
                    if corners is None and workflow.game == "riftbound":
                        corners = riftbound_identifier.find_card(frame, centered=scan_mode != "normal")
                    was_captured = tracker.captured
                    if scan_mode != "normal":
                        triggered = tracker.update(
                            corners, frame.shape, now, frame, allow_capture=not workflow.pending
                        )
                    elif workflow.pending:
                        triggered = False
                        if corners is None or tracker.captured:
                            tracker.update(corners, frame.shape, now)
                    else:
                        triggered = tracker.update(corners, frame.shape, now)
                    if was_captured and not tracker.captured:
                        workflow.release_hold()
                        if not workflow.pending:
                            workflow.status = "Show a card to the camera"
                    if not workflow.pending:
                        if triggered:
                            workflow.start_hold()
                            crop = flatten_card(frame, corners)
                            path = save_capture(crop)
                            print(f"Saved: {path}", flush=True)
                            workflow.status = "Reading card... please wait"
                            cv2.imshow(WINDOW, draw_frame(frame, corners, workflow, [], scan_mode,
                                                          inventory_label, sound_on))
                            if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q"), 27):
                                break
                            if workflow.game == "riftbound":
                                trace = {}
                                matches = riftbound_identifier.identify(frame, corners, trace)
                            elif scan_mode == "normal":
                                trace = {}
                                matches = identify(crop, trace=trace)
                            else:
                                expanded = expanded_card_corners(
                                    frame, corners, config.BINDER_CROP_MARGIN
                                )
                                alternate = flatten_card(frame, expanded) if expanded is not None else None
                                trace = {}
                                matches = identify(crop, alternate_card_image=alternate, trace=trace)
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
                            report = feedback.build_report(scan_mode, frame.shape, matches, details,
                                                           trace, workflow)
                            workflow.attach_feedback(feedback.record(connection, crop, report),
                                                     report["outcome"] == "auto_added")
                            if sound_on:
                                sounds.play("confirm" if workflow.pending else
                                            "added" if matches else "nomatch")
                            if not matches and scan_mode != "normal":
                                workflow.status = "No match - adjust and press Space to retry"
                            if workflow.pending:
                                previews = load_candidate_previews(frame, corners, workflow, scan_mode)

                cv2.imshow(WINDOW, draw_frame(frame, corners, workflow, previews, scan_mode,
                                              inventory_label, sound_on))
                key = cv2.waitKey(1) & 0xFF
                hold_present = tracker.captured and corners is not None
                if key == 27 and workflow.browsing_printings:
                    workflow.show_top_candidates()
                    previews = load_candidate_previews(frame, corners, workflow, scan_mode)
                    continue
                if key in (ord("q"), ord("Q"), 27):
                    break
                if key in (ord("t"), ord("T")):
                    if workflow.pending:
                        workflow.status = "Choose or skip the current match before changing mode"
                        continue
                    was_captured = tracker.captured
                    scan_mode = SCAN_MODES[(SCAN_MODES.index(scan_mode) + 1) % len(SCAN_MODES)]
                    save_scan_mode(connection, scan_mode)
                    tracker = make_tracker(scan_mode, armed=not was_captured)
                    tracker.captured = was_captured
                    workflow.release_hold()
                    workflow.status = ("Center a card and press Space" if scan_mode == "binder_manual"
                                       or (scan_mode == "binder_auto" and was_captured)
                                       else "Show a card to the camera")
                    corners = None
                    last_processed = float("-inf")
                elif key in (ord("r"), ord("R")):
                    if workflow.pending:
                        workflow.status = "Choose or skip the current match before changing the game"
                        continue
                    game = games.next_game(workflow.game)
                    if game == "riftbound":
                        riftbound_identifier.prepare(connection)
                    games.save_game(connection, game)
                    workflow.set_game(game)
                    workflow.status = f"Scanning {games.label(game)}" + (
                        " - take the card away and show it again" if tracker.captured else "")
                    print(workflow.status, flush=True)
                elif key == 32 and scan_mode != "normal":
                    if workflow.pending:
                        workflow.status = "Choose or skip the current match before scanning"
                        continue
                    if tracker.captured:
                        workflow.release_hold()
                    tracker.arm()
                    workflow.status = "Center the card and hold steady"
                elif key in (ord("b"), ord("B")):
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
                    tracker = make_tracker(scan_mode, armed=not was_captured)
                    tracker.captured = was_captured
                    workflow.release_hold()
                    workflow.status = f"Camera {camera_index} selected - show a card"
                    corners = None
                    last_processed = float("-inf")
                elif key in (ord("i"), ord("I")):
                    if workflow.pending:
                        workflow.status = "Choose or skip the current match before opening inventory settings"
                        continue
                    workflow.status = "Settings open - scanning paused"
                    cv2.imshow(WINDOW, draw_frame(frame, corners, workflow, previews, scan_mode,
                                                  inventory_label, sound_on))
                    cv2.waitKey(1)
                    open_settings(connection)
                    if sender.start():
                        print("Inventory sync is on.", flush=True)
                    inventory_label = inventory_sync.short_status(connection)
                    workflow.status = "Inventory settings closed"
                    if inventory_label:
                        print(inventory_label, flush=True)
                    tracker.reset_steady()
                    last_processed = float("-inf")
                elif key in (ord("m"), ord("M")):
                    if show_menu(menu, WINDOW):
                        break
                    tracker.reset_steady()
                elif key in (ord("f"), ord("F")):
                    workflow.toggle_finish(hold_present)
                elif key in (ord("g"), ord("G")):
                    if foil_counts is None:  # counted once per session (~0.4 s)
                        foil_counts = special_counts(connection)
                    chosen = choose_foil_mode(WINDOW, workflow.foil_mode, foil_counts, workflow.game)
                    if chosen is not None:
                        workflow.set_foil_mode(chosen)
                    tracker.reset_steady()
                elif key in (ord("v"), ord("V")):
                    sound_on = not sound_on
                    sounds.set_enabled(connection, sound_on)
                    workflow.status = "Sound on" if sound_on else "Sound off"
                    if sound_on:
                        sounds.play("added")
                elif key in (ord("u"), ord("U")):
                    workflow.undo()
                elif key in (ord("s"), ord("S")):
                    was_pending = bool(workflow.pending)
                    workflow.skip(hold_present)
                    if not workflow.pending:
                        previews = []
                        if was_pending and scan_mode != "normal":
                            workflow.status = "Skipped - move to next card or press Space to retry"
                elif workflow.pending and key == ord("4"):
                    if workflow.browsing_printings:
                        workflow.show_top_candidates()
                        previews = load_candidate_previews(frame, corners, workflow, scan_mode)
                    elif workflow.show_printings():
                        previews = load_candidate_previews(frame, corners, workflow, scan_mode)
                elif workflow.browsing_printings and key in (ord("p"), ord("P"), ord("n"), ord("N")):
                    delta = -1 if key in (ord("p"), ord("P")) else 1
                    if workflow.move_printings(delta):
                        previews = load_candidate_previews(frame, corners, workflow, scan_mode)
                elif workflow.pending and key in (ord("1"), ord("2"), ord("3"), 13):
                    workflow.select(0 if key == 13 else key - ord("1"), hold_present)
                    if not workflow.pending:
                        previews = []
                if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                    break
        finally:
            sender.stop()
            feedback_sender.stop()
            if camera is not None:
                camera.release()
            cv2.destroyAllWindows()


if __name__ == "__main__":
    try:
        run()
    except (RuntimeError, OSError, ValueError, sqlite3.Error, cv2.error) as error:
        print(f"Error: {error}", file=sys.stderr)
        sys.exit(1)
