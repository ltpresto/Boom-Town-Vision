"""Card finishes: the plain Scryfall finishes plus Scryfall's special foil promo types.

Codes are Scryfall's own tokens (``finishes`` for the first three, ``promo_types``
for the rest), so a printing's data says which of them it really comes in. The
same codes are used as finish values in Card Inventory.
"""

import json

FINISHES = (
    ("nonfoil", "Non-foil"),
    ("foil", "Foil"),
    ("etched", "Etched foil"),
    ("surgefoil", "Surge foil"),
    ("galaxyfoil", "Galaxy foil"),
    ("textured", "Textured foil"),
    ("gilded", "Gilded foil"),
    ("halofoil", "Halo foil"),
    ("confettifoil", "Confetti foil"),
    ("stepandcompleat", "Step-and-Compleat foil"),
    ("doublerainbow", "Double rainbow foil"),
    ("oilslick", "Oil slick foil"),
    ("rainbowfoil", "Rainbow foil"),
    ("fracturefoil", "Fracture foil"),
    ("raisedfoil", "Raised foil"),
    ("serialized", "Serialized"),
    ("manafoil", "Mana foil"),
    ("ripplefoil", "Ripple foil"),
    ("dragonscalefoil", "Dragonscale foil"),
    ("neonink", "Neon ink foil"),
    ("silverfoil", "Silver foil"),
    ("cosmicfoil", "Cosmic foil"),
    ("singularityfoil", "Singularity foil"),
    ("firstplacefoil", "First place foil"),
    ("chocobotrackfoil", "Chocobo track foil"),
    ("invisibleink", "Invisible ink foil"),
    ("embossed", "Embossed foil"),
    ("dazzlefoil", "Dazzle foil"),
    ("facetfoil", "Facet foil"),
)

FINISH_CODES = tuple(code for code, _ in FINISHES)
BASIC_FINISHES = FINISH_CODES[:3]
SPECIAL_FINISHES = FINISH_CODES[3:]
_LABELS = dict(FINISHES)


def label(code):
    return _LABELS.get(code, code)


def printing_finishes(finishes_json, promo_types_json):
    """Finishes one printing comes in, in display order, from its Scryfall JSON fields."""
    try:
        finishes = set(json.loads(finishes_json or "[]"))
        promo_types = set(json.loads(promo_types_json or "[]"))
    except (TypeError, ValueError):
        finishes, promo_types = set(), set()
    return ([code for code in BASIC_FINISHES if code in finishes]
            + [code for code in SPECIAL_FINISHES if code in promo_types])


def next_finish(options, current):
    """The finish after ``current`` in ``options``, wrapping around."""
    if current not in options:
        return options[0]
    return options[(options.index(current) + 1) % len(options)]


def special_counts(connection):
    """How many printings in the local card database come in each special foil."""
    rows = connection.execute(
        "SELECT j.value, COUNT(*) FROM reference_cards r, json_each(r.promo_types) j "
        "WHERE r.game = 'magic' AND r.promo_types <> '[]' GROUP BY j.value"
    )
    return {code: count for code, count in rows if code in SPECIAL_FINISHES}


def ordered_finishes(counts, game="magic"):
    """Non-foil, foil and etched first, then special foils from most printings to fewest. Riftbound has only the first two."""
    if game == "riftbound":
        return list(FINISHES[:2])
    specials = sorted(FINISHES[3:], key=lambda item: -counts.get(item[0], 0))
    return list(FINISHES[:3]) + specials
