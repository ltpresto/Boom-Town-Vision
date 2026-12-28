"""Settings for the scanner and reference data."""

import os
import sys
from pathlib import Path

from app_version import VERSION

CAMERA_INDEX = 0
CAMERA_WIDTH = 1920
CAMERA_HEIGHT = 1080
PROCESS_FPS = 12.0
if getattr(sys, "frozen", False):
    APP_DATA_DIR = Path(os.environ["LOCALAPPDATA"]) / "BOOM TOWN CARDS"
else:
    APP_DATA_DIR = Path(__file__).resolve().parent
CAPTURE_DIR = APP_DATA_DIR / "captures"

CARD_WIDTH = 630
CARD_HEIGHT = 880
CARD_ASPECT_RATIO = 63 / 88
ASPECT_TOLERANCE = 0.16
MIN_CARD_AREA_FRACTION = 0.02
CONTOUR_EPSILON_FRACTION = 0.02
CANNY_LOW = 50
CANNY_HIGH = 150
DETECTION_FALLBACK_WIDTH = 800
BINDER_CANNY_LOW = 30
BINDER_CANNY_HIGH = 90
# The outline networks (outline.py): how sure they must be that there is a card at all, and how many
# times the corners are placed again from up close. Below OUTLINE_MIN_RIGHT the older edge search is
# asked as well.
MODEL_DIR = Path(__file__).resolve().parent / "models"
OUTLINE_MIN_PRESENT = 0.5
OUTLINE_MIN_CARD = 0.6
OUTLINE_LOOKS = 2
OUTLINE_MIN_RIGHT = 0.3

STEADY_SECONDS = 0.7
# The outline may drop out this long (a glint, a finger) without the hold starting over.
MISSING_GRACE_SECONDS = 0.3
MAX_MOVEMENT_FRACTION = 0.025
REMOVAL_SECONDS = 0.6
BINDER_CHANGE_HASH_DISTANCE = 22
BINDER_STEADY_HASH_DISTANCE = 10
BINDER_PAGE_MOVE_FRACTION = 0.85
BINDER_CROP_MARGIN = 0.04
BINDER_TITLE_SCORE_FACTOR = 0.85
BINDER_WEAK_TITLE_THRESHOLD = 0.80
BINDER_DIM_TITLE_REGIONS = ((0.0, 0.0, 0.572, 0.1025), (0.0, 0.0, 0.572, 0.105))
BASIC_LAND_TYPE_REGION = (0.18, 0.835, 0.66, 0.91)
BASIC_LAND_RETRY_THRESHOLD = 0.80

DATA_DIR = APP_DATA_DIR / "data"
RIFTBOUND_DATA_PATH = Path(__file__).resolve().parent / "riftbound.json"
RIOT_USER_AGENT = "CardScanner/1.0"
DATABASE_PATH = DATA_DIR / "collection.sqlite3"
SCRYFALL_CACHE_PATH = DATA_DIR / "scryfall-default-cards.jsonl.gz"
SCRYFALL_MAX_AGE_DAYS = 30
SCRYFALL_BULK_DATA_URL = "https://api.scryfall.com/bulk-data"
SCRYFALL_REQUEST_DELAY_SECONDS = 0.1
SCRYFALL_USER_AGENT = f"BoomTownVision/{VERSION} (https://github.com/ltpresto/Boom-Town-Vision)"
IMPORT_BATCH_SIZE = 1000

# Normalized (left, top, right, bottom) coordinates in the flattened card.
NAME_OCR_REGION = (0.06, 0.035, 0.78, 0.105)
SLEEVE_NAME_OCR_REGION = (0.025, 0.055, 0.70, 0.14)
SPLIT_NAME_OCR_REGIONS = ((0.04, 0.02, 0.44, 0.14), (0.52, 0.02, 0.92, 0.14))
NAME_OCR_SCALE = 2
# Cards are read from a picture this wide, so small print keeps every pixel the camera saw.
READING_WIDTH = 1008
# An upside-down card: its title is tried from the other end when the first try reads little.
UPSIDE_DOWN_RETRY_THRESHOLD = 0.75
UPSIDE_DOWN_MIN_SCORE = 0.80
NAME_MATCH_MIN_LENGTH = 3
NAME_MATCH_SCORE_CUTOFF = 65
NAME_MATCH_MAX_NAMES = 5
NAME_MATCH_MIN_COMBINED_SCORE = 0.70
SPLIT_SINGLE_TITLE_MIN_SCORE = 0.85
SPLIT_SINGLE_TITLE_SCORE_FACTOR = 0.85
SLEEVE_TITLE_SCORE_FACTOR = 0.85
RULES_OCR_REGION = (0.055, 0.60, 0.94, 0.93)
TESSERACT_CMD = None

COLLECTOR_OCR_REGION = (0.025, 0.92, 0.58, 0.995)
COLLECTOR_OCR_SCALE = 4
ART_OCR_REGION = (0.065, 0.108, 0.94, 0.555)
SLEEVE_ART_REGION = (0.025, 0.12, 0.91, 0.56)
SPLIT_ART_REGION = (0.04, 0.14, 0.96, 0.58)
ART_HASH_MAX_DISTANCE = 16
ART_RGB_WEIGHT = 0.25
ART_MAX_DOWNLOADS_PER_SCAN = 24
ART_CACHE_DIR = DATA_DIR / "art_cache"
# Artwork confirmation (only when the title was read). The closest printing's art
# must match in shape (hash distance, bits of 64) and in colour (agreement 0-1,
# after removing the camera's colour cast), and no printing with other art may come
# within the gaps on either. Measured on webcam captures: right art 2-12 bits and
# colour 0.90+, wrong art 20+ bits and colour 0.66 or less.
ART_CONFIRM_MAX_DISTANCE = 12
ART_CONFIRM_MIN_COLOR = 0.75
ART_CONFIRM_MIN_GAP = 10
ART_CONFIRM_COLOR_GAP = 0.15
# Rooms and other split cards: shape doesn't separate them (right 14-18 bits, wrong
# from 18; a misread normal card can look like a Room at 20), colour does (right
# 0.70+, wrong 0.51 or less; 0.74 only at 20 bits), measured on 7 captures of
# 3 Rooms. Set ART_CONFIRM_ROOMS = False to always confirm them by hand.
ART_CONFIRM_ROOMS = True
ROOM_CONFIRM_MAX_DISTANCE = 18
ROOM_CONFIRM_MIN_COLOR = 0.65
ROOM_CONFIRM_COLOR_GAP = 0.15
# Printings this close in both shape and colour share the artwork.
ART_SAME_ART_TOLERANCE = 4
ART_SAME_COLOR_TOLERANCE = 0.15
ART_CONFIRMED_SCORE = 0.97

# A card that can't be read is looked at again by itself, this often and this far apart.
MAX_LOOKS = 6
LOOKS_BEFORE_NO_MATCH = 2
LOOK_AGAIN_SECONDS = 1.5
AUTO_LOG_CONFIDENCE = 0.90
AUTO_LOG_MIN_MARGIN = 0.10
# The title, the set code and the collector number all read, and only one printing has them: three
# separate prints agree, so a title with a letter or two wrong no longer needs confirming.
PRINT_CONFIRM_MIN_NAME = 0.85
PRINT_CONFIRMED_SCORE = 0.95
CONFIRMATION_FLASH_SECONDS = 2.0
# Card Inventory sync (only when connected): wait this long after a scan, or after
# its foil toggle, before sending it, so F and U still apply locally first.
INVENTORY_SEND_DELAY_SECONDS = 30
# Improvement data (only with the user's consent, see feedback.py): where reports go, and how long
# a report waits so the user's choice, finish change or undo is included.
FEEDBACK_URL = "https://inventory.boomtowncards.com/scanner/feedback"
FEEDBACK_SEND_DELAY_SECONDS = 60
UI_FONT_PATH = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "times.ttf"
