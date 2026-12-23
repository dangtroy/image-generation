"""Lifestyle photos: the shot list, the photo direction, and the REMIGE Grade 01 finish.

The wording here follows the REMIGE brand book and moodboard. Change a shot or a rule here and every new
photo follows it.
"""
from __future__ import annotations

import colorsys
import logging

import numpy as np
from PIL import Image, ImageFilter

from . import config
from .gemini import wording

MAX_PRODUCT_PHOTOS = 6
MAX_TAKES = 4

# Ordered so that working down the list rotates the feed: people, product, crew, culture.
SCENES = [
    ("courtside", "Courtside, from behind", "People",
     "One player wearing the product, seen from behind at the edge of a badminton court between games. Cropped from "
     "the back of the head to the waist, a little off center. Shoulders loose, a racket hanging from one hand."),
    ("swing", "Mid-swing crop", "People",
     "A tight side-on crop of one player wearing the product, one arm up in an overhead swing. Half the face and the "
     "shoulder in frame. Only the racket head is blurred by the movement, everything else is sharp."),
    ("grip", "Taping a grip", "People",
     "Close on two hands winding fresh overgrip tape onto a racket handle, elbows on knees. The person wears the "
     "product, which fills the frame behind the hands. The face is out of frame."),
    ("white", "Flat on white", "Product",
     "The product alone, laid flat and centered on a plain soft white surface, shot from straight above. Real folds, "
     "seams and fabric weight, one soft natural shadow. No props."),
    ("bleacher", "Left on the bleachers", "Product",
     "The product thrown over a worn wooden gym bleacher the way someone leaves it between games, with the edge of a "
     "racket bag beside it. Nobody in frame. Empty rows behind."),
    ("floor", "Gear on the floor", "Product",
     "Looking down at a gym floor: the product half folded on an open bag, a racket with a dirty taped grip, a "
     "shuttle tube and one worn-out shuttle. Loosely dropped there, not arranged."),
    ("bench", "Between games", "Crew",
     "Two or three friends sharing a bench beside the court, mid-conversation, one wearing the product. Cropped so "
     "faces are partly cut off or turned away. Water bottles and bags at their feet."),
    ("parking", "Gym parking lot", "Crew",
     "A few friends hanging around a parked everyday car outside a plain suburban gym after playing, one wearing the "
     "product. Racket bags on the asphalt, trunk open. Lots of empty sky above them."),
    ("food", "Late food run", "Culture",
     "Two players still in their court clothes eating at a small no-frills restaurant after a session, one wearing the "
     "product. Half-finished food on the table, a racket bag on the spare chair. Seen from the next table."),
    ("drive", "The drive home", "Culture",
     "Inside an ordinary car, seen from the passenger seat: the driver in side profile wearing the product, one hand "
     "low on the wheel. The street outside is out of focus."),
    ("seat", "Passenger seat", "Culture",
     "The product folded on the passenger seat of a lived-in car beside a racket bag, seen "
     "through the open door. Nobody in frame."),
    ("last", "Last one out", "Culture",
     "A community gym after everyone has left, half the overhead lights off, one net still up. The product hangs over "
     "the net post in the near third of the frame. The rest is empty floor and ceiling."),
]
SCENES_BY_ID = {s[0]: s for s in SCENES}

LIGHTS = [
    ("flash", "Flash at night", "Night. Direct on-camera flash, the kind a small film compact has: hard, slightly uneven, falling off fast into the dark."),
    ("overcast", "Overcast", "Flat overcast daylight. Indoors, it comes through high windows. Soft shadows, no visible sun."),
    ("golden", "Golden hour", "Late, low sun from one side, with long soft shadows. Keep the color natural, never orange."),
]
LIGHTS_BY_ID = {light[0]: light for light in LIGHTS}

NO_PRODUCT = "The product is a plain washed-black heavyweight cotton T-shirt with no graphic and no logo."
PRODUCT = (
    "The product is the garment in %s. It must be that exact garment: same graphic, same artwork placement and "
    "size, same lettering, same fabric color, fit and wash. Do not redraw, simplify, restyle, mirror or add to the "
    "artwork. It bends and creases with the cloth like real screen print. Only show sides of the garment that the "
    "product photos show, and turn that side toward the camera. If the photo shows a mockup, take only the garment from it. If an image is only "
    "flat artwork with no garment, it is screen printed large on the back of a washed-black heavyweight cotton T-shirt."
)
DIRECTION = (
    "An unposed documentary photograph, made on 35mm by a friend who plays. It should look like an ordinary real moment.\n"
    "The people are invented adults, of varied and ordinary looks, never a recognizable person. Real skin with pores, sweat and "
    "flyaway hair. Nobody smiles at or looks into the camera. Correct hands.\n"
    "The setting is a lived-in neighborhood place in San Diego, a bit scuffed. Badminton is a detail you notice second, not the "
    "subject. Rackets are modern, thin-shafted carbon frames with a small oval head. A shuttle is real goose feathers "
    "overlapping in a cork base.\n"
    "Leave quiet empty space in the frame. The garment is the only loud thing.\n"
    "Neutral, true-to-life color straight from the camera, no filter or color grade.\n"
    "Avoid: rim light, glow, haze, light beams, lens flare, plastic or retouched skin, sepia or teal-and-orange color, "
    "perfect symmetry, stadium or studio backdrops, model poses, wooden rackets, floating feathers, dust or sparkles."
)
ANOTHER_FRAME = (
    "%s is a photo from this shoot. Take a different frame from the same shoot: same garment, place and light, "
    "but a clearly different angle, crop or moment. Do not copy it."
)
FLAT_LAY = (
    "A plain, honest product photo in soft even daylight. Same straight-down angle and centering every time. "
    "Neutral, true-to-life color, no filter. Real cotton with weight and small wrinkles, not a digital mockup.\n"
    "Avoid: glow, gradients, hard shadows, a ghost mannequin, hangers, folded corners hiding the artwork."
)
CHANGE = (
    "Edit %s. Make the change below and keep everything else the same: the people, the garment and its artwork, the place, "
    "framing and light.\n\nChange: %s"
)


def _photos(first: int, count: int) -> str:
    return "image %d" % first if count == 1 else "images %d to %d" % (first, first + count - 1)


def compose(direction: str, scene: str, light: str, mode, ref_count: int) -> str:
    """The full instruction for one photo. In a follow-up, the first image is the photo being followed up."""
    source = 1 if mode in ("change", "similar") else 0
    products = ref_count - source
    product = PRODUCT % _photos(source + 1, products) if products else "" if source else NO_PRODUCT
    allowed = wording(direction)
    text = (
        "The only lettering in the photo is what is already printed on the garment%s. No captions, watermarks, "
        "made-up brand names or readable signs." % (", plus exactly: " + allowed if allowed else ""))
    if mode == "change":
        parts = [CHANGE % ("image 1", direction), product, text]
    else:
        flat = scene == "white"
        parts = [
            ANOTHER_FRAME % "Image 1" if source else "", "Shot: " + SCENES_BY_ID[scene][3], product,
            "" if flat else "Light: " + LIGHTS_BY_ID[light][2], FLAT_LAY if flat else DIRECTION, "Also: " + direction if direction else "", text]
    return "\n\n".join(p for p in parts if p)


# ---------- REMIGE Grade 01 ----------

SATURATION = 0.72      # about 28% less color
RED_SATURATION = 0.96  # reds keep almost all of theirs
BLACK, WHITE = 0.055, 0.965
SHADOW_TINT = (-0.010, 0.0, 0.014)
HIGHLIGHT_TINT = (0.010, 0.002, -0.012)
GRAIN = 3.0
CUBE = config.LIBRARY / "REMIGE Grade 01.cube"
log = logging.getLogger("studio")


def _grade(r: float, g: float, b: float) -> tuple:
    hue = colorsys.rgb_to_hsv(r, g, b)[0] * 360
    away = min(hue, 360 - hue)  # degrees from pure red
    red = max(0.0, min(1.0, (32 - away) / 20))
    keep = SATURATION + (RED_SATURATION - SATURATION) * red
    luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
    curved = luma + 0.22 * (luma * luma * (3 - 2 * luma) - luma)  # gentle S-curve
    out = []
    for value, cool, warm in zip((r, g, b), SHADOW_TINT, HIGHLIGHT_TINT):
        value = curved + (value - luma) * keep
        value = BLACK + max(0.0, min(1.0, value)) * (WHITE - BLACK)
        out.append(max(0.0, min(1.0, value + cool * (1 - luma) ** 2 + warm * luma ** 2)))
    return tuple(out)


def _read_cube(path) -> ImageFilter.Color3DLUT:
    size, table = 0, []
    for line in path.read_text("utf-8", "ignore").splitlines():
        words = line.split()
        if not words or words[0].startswith("#"):
            continue
        if words[0] == "LUT_3D_SIZE":
            size = int(words[1])
        elif words[0][0] in "-.0123456789" and len(words) == 3:
            table.append(tuple(float(w) for w in words))
    return ImageFilter.Color3DLUT(size, table)


_built = None


def look() -> ImageFilter.Color3DLUT:
    """The brand's own .cube file when it's in the library folder, otherwise the brand book's settings."""
    global _built
    if CUBE.is_file():
        try:
            return _read_cube(CUBE)
        except (OSError, ValueError, IndexError):
            log.warning("Couldn't read %s, using the built-in grade.", CUBE.name)
    if _built is None:
        _built = ImageFilter.Color3DLUT.generate(33, _grade)
    return _built


def finish(image: Image.Image) -> Image.Image:
    """Apply the grade, then light grain, scaled so it looks the same at every size."""
    graded = image.convert("RGB").filter(look())
    width, height = graded.size
    cell = max(1.0, max(width, height) / 1600)
    noise = np.random.default_rng().normal(0, GRAIN, (round(height / cell), round(width / cell))).astype("float32")
    grain = np.asarray(Image.fromarray(noise).resize((width, height), Image.BICUBIC))
    pixels = np.asarray(graded).astype("int16") + np.rint(grain).astype("int16")[..., None]
    return Image.fromarray(np.clip(pixels, 0, 255).astype("uint8"))
