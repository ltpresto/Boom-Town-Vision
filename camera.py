"""Camera setup and capture."""

import cv2

import config


def open_camera():
    camera = cv2.VideoCapture(config.CAMERA_INDEX)
    if not camera.isOpened():
        camera.release()
        raise RuntimeError(
            f"Could not open camera {config.CAMERA_INDEX}. "
            "Check the camera connection and CAMERA_INDEX in config.py."
        )
    camera.set(cv2.CAP_PROP_FRAME_WIDTH, config.CAMERA_WIDTH)
    camera.set(cv2.CAP_PROP_FRAME_HEIGHT, config.CAMERA_HEIGHT)
    return camera
