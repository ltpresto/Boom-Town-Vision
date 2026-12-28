"""Load and draw candidate images for manual confirmation."""

import sys

import cv2
import numpy as np
import requests

import config
from printing_identifier import ArtCache
from ui_text import draw_text, fit_text


# Riftbound pictures come straight from Riot; every other card's from Scryfall.
RIOT_IMAGE_HOST = "cmsassets.rgpub.io"


def load_previews(matches, details):
    previews = []
    cache = ArtCache(config.ART_CACHE_DIR)
    failed = False
    try:
        for card_id, _ in matches:
            images = []
            urls = details[card_id]["normal_urls"]
            if not urls:
                print(f"Warning: no reference image for {card_id}.", file=sys.stderr, flush=True)
            for url in urls[:2]:
                if failed:
                    break
                try:
                    image = (cache.get_image(url, RIOT_IMAGE_HOST)
                             if details[card_id].get("game") == "riftbound" else cache.get_image(url))
                    if image is None:
                        print("Warning: reference image download limit reached.", file=sys.stderr, flush=True)
                        failed = True
                        break
                    images.append(cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR))
                except (requests.RequestException, OSError, ValueError) as error:
                    print(f"Warning: reference image unavailable: {error}", file=sys.stderr, flush=True)
                    failed = True
                    break
            previews.append(images)
    finally:
        cache.close()
    return previews


def draw_candidates(matches, details, previews, width):
    panel_height = 235
    panel = np.full((panel_height, width, 3), 35, dtype=np.uint8)
    column_width = width // 3
    labels = []
    for index, (card_id, score) in enumerate(matches):
        x = index * column_width
        card = details[card_id]
        images = previews[index]
        if images:
            sideways = len(images) == 1 and images[0].shape[1] > images[0].shape[0]
            slot_width = min(200 if sideways else 105, (column_width - 20) // len(images))
            for face_index, image in enumerate(images):
                scale = min(slot_width / image.shape[1], 150 / image.shape[0])
                resized = cv2.resize(
                    image, (max(1, int(image.shape[1] * scale)),
                            max(1, int(image.shape[0] * scale))),
                    interpolation=cv2.INTER_AREA,
                )
                left = x + 10 + face_index * slot_width
                panel[5:5 + resized.shape[0], left:left + resized.shape[1]] = resized
        else:
            labels.append(("Image unavailable", (x + 10, 82), 18, (210, 210, 210), 0))
        name = card["name"]
        lines = [
            fit_text(f"{index + 1}: {name}", 18, column_width - 16),
            f"{card['set_code'].upper()} #{card['collector_number']}",
            f"Score: {score:.0%}" if score is not None else "Not compared",
        ]
        for line_index, text in enumerate(lines):
            labels.append((text, (x + 8, 155 + line_index * 23), 18, (255, 255, 255), 0))
    return draw_text(panel, labels)
