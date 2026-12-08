"""Draw TrueType text onto OpenCV images."""

from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

import config


@lru_cache(maxsize=8)
def load_font(size):
    try:
        return ImageFont.truetype(str(config.UI_FONT_PATH), size)
    except OSError as error:
        raise OSError(f"Could not load Times New Roman font: {config.UI_FONT_PATH}") from error


def fit_text(text, size, max_width):
    font = load_font(size)
    if font.getlength(text) <= max_width:
        return text
    while text and font.getlength(text + "...") > max_width:
        text = text[:-1]
    return text + "..."


def draw_text(image, labels):
    canvas = Image.fromarray(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
    drawer = ImageDraw.Draw(canvas)
    for text, position, size, color, stroke in labels:
        drawer.text(
            position, text, font=load_font(size), fill=color,
            stroke_width=stroke, stroke_fill=(0, 0, 0),
        )
    return cv2.cvtColor(np.asarray(canvas), cv2.COLOR_RGB2BGR)
