"""Camera setup and capture."""

import sqlite3

import cv2
import numpy as np

import config
from ui_text import draw_text, fit_text


def open_camera(index=None):
    if index is None:
        index = config.CAMERA_INDEX
    camera = cv2.VideoCapture(index)
    if not camera.isOpened():
        camera.release()
        raise RuntimeError(
            f"Could not open camera {index}. Check its connection or try another number."
        )
    camera.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)
    ok, frame = camera.read()
    if not ok or frame is None:
        camera.release()
        raise RuntimeError(f"Camera {index} opened but could not provide a frame.")
    return camera


def saved_camera_index(connection):
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key = 'camera_index'"
    ).fetchone()
    if row is None:
        return config.CAMERA_INDEX
    try:
        index = int(row[0])
    except ValueError as error:
        raise ValueError(f"Invalid saved camera number: {row[0]}") from error
    if not 0 <= index <= 9:
        raise ValueError(f"Invalid saved camera number: {row[0]}")
    return index


def saved_camera_mirrored(connection):
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key = 'camera_mirrored'"
    ).fetchone()
    if row is None:
        return False
    if row[0] not in ("0", "1"):
        raise ValueError(f"Invalid saved camera mirror setting: {row[0]}")
    return row[0] == "1"


SCAN_MODES = ("normal", "binder_manual", "binder_auto")


def saved_scan_mode(connection):
    row = connection.execute(
        "SELECT value FROM app_settings WHERE key = 'scan_mode'"
    ).fetchone()
    if row is None:
        return "normal"
    if row[0] not in SCAN_MODES:
        raise ValueError(f"Invalid saved scan mode: {row[0]}")
    return row[0]


def save_scan_mode(connection, mode):
    if mode not in SCAN_MODES:
        raise ValueError(f"Invalid scan mode: {mode}")
    with connection:
        connection.execute(
            "INSERT INTO app_settings (key, value) VALUES ('scan_mode', ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (mode,),
        )


def choose_camera(connection, window, current_index, current_camera=None, error=None):
    if current_camera is not None:
        current_camera.release()
    mirrored = saved_camera_mirrored(connection)
    message = str(error) if error else "Choose a camera number to see its video."
    while True:
        canvas = np.full((300, 800, 3), (35, 29, 24), dtype=np.uint8)
        canvas = draw_text(canvas, [
            ("Camera settings", (20, 15), 30, (255, 255, 255), 0),
            (f"Current camera: {current_index}", (20, 65), 22, (255, 255, 255), 0),
            (f"X: Flip horizontally ({'ON' if mirrored else 'OFF'})", (20, 100), 22,
             (255, 255, 255), 0),
            ("0-9: choose camera | Esc: return to current | Q: quit", (20, 140), 20,
             (225, 225, 225), 0),
            (fit_text(message, 20, 760), (20, 190), 20, (200, 200, 255), 0),
        ])
        cv2.imshow(window, canvas)
        key = cv2.waitKey(50) & 0xFF
        if key in (ord("q"), ord("Q")) or cv2.getWindowProperty(window, cv2.WND_PROP_VISIBLE) < 1:
            return None, current_index
        if key in (ord("x"), ord("X")):
            mirrored = not mirrored
            with connection:
                connection.execute(
                    "INSERT INTO app_settings (key, value) VALUES ('camera_mirrored', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    ("1" if mirrored else "0",),
                )
            continue
        elif key == 27:
            index = current_index
        elif ord("0") <= key <= ord("9"):
            index = key - ord("0")
        else:
            continue
        try:
            camera = open_camera(index)
        except RuntimeError as open_error:
            message = str(open_error)
            print(message, flush=True)
            continue
        try:
            with connection:
                connection.execute(
                    "INSERT INTO app_settings (key, value) VALUES ('camera_index', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(index),),
                )
        except sqlite3.Error:
            camera.release()
            raise
        print(f"Using camera {index}.", flush=True)
        return camera, index
