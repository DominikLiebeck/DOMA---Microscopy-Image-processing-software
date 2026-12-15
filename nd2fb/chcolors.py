"""Channel colours from what the file says about its channels.

Evidence, strongest first:
  0. (name and dye: the dye / fluorophore stored in the file, e.g. ZEN's DyeName / Fluor -
     used when the channel name says nothing, as with 'ChS1-T1')
  1. the channel name – fluorophore or stain (GFP, mCherry, DAPI, Cy5, AF488 …) or a laser /
     filter wavelength in the name (488, 561, 640 …),
  2. the display colour stored in the file (NIS-Elements, ZEN, LAS X LUT, ImageJ LUT, OME),
  3. the emission (else excitation) wavelength stored in the file.
Channels without any evidence get the colours that are still free (red, green, blue …).
Two channels that would get the same colour: the one with the stronger evidence keeps it,
the other gets the nearest free colour (e.g. GFP + YFP -> green + yellow)."""

import colorsys
import re

from .core import COLOR_CYCLE, GRAY_IDX

_IDX = {nm.lower(): i for i, (nm, _c) in enumerate(COLOR_CYCLE)}
RED, GREEN, BLUE = _IDX["red"], _IDX["green"], _IDX["blue"]
MAGENTA, CYAN, YELLOW = _IDX["magenta"], _IDX["cyan"], _IDX["yellow"]

# nearest free colour when the wanted one is taken
_ALTERNATIVES = {RED: [MAGENTA, YELLOW], GREEN: [YELLOW, CYAN], BLUE: [CYAN, MAGENTA],
                 MAGENTA: [RED, CYAN], CYAN: [BLUE, GREEN], YELLOW: [GREEN, RED]}
_ORDER = [RED, GREEN, BLUE, MAGENTA, CYAN, YELLOW]


def _w(word):
    """A word that is not part of a longer word ('red' in 'SD_red', not in 'infrared')."""
    return r"(?<![a-z])" + word + r"(?![a-z])"


# fluorophores / stains in channel names (checked in this order)
_NAME_RULES = [
    (MAGENTA, [r"far[\s_\-]?red", r"cy\s?5", r"cy\s?7", r"(?:af|alexa\s?(?:fluor)?\s?)6[3-9]\d",
               r"(?:af|alexa\s?(?:fluor)?\s?)7\d\d", r"irfp", r"draq\s?5", r"mitotracker\s?deep",
               _w("sir"), r"atto\s?6[3-9]\d", r"dy\s?6[3-9]\d", r"mmaple|mcardinal|smurf"]),
    (CYAN, [r"[ea]?cfp", r"cerulean", r"turquoise", r"mtfp", _w("cyan"), r"teal"]),
    (YELLOW, [r"[ea]?yfp", r"venus", r"citrine", r"ypet", _w("yellow"), r"(?:af|alexa\s?)532"]),
    (GREEN, [r"[ae]?gfp", r"fitc", r"neon\s?green", r"mneon", r"emerald", r"clover",
             r"(?:af|alexa\s?(?:fluor)?\s?)488", r"atto\s?488", r"dy\s?488", _w(r"cy\s?2"),
             r"calcein", r"sytox\s?green", r"bodipy", r"phalloidin\s?488", r"fluo\s?-?[34]",
             r"gcamp", r"cfse", r"lysotracker\s?green", r"mitotracker\s?green", _w("green"),
             r"mwasabi|azami|zsgreen|copgfp|tgfp|sfgfp|mgfp|egfp"]),
    (RED, [r"m?cherry", r"[tm]?rfp", r"tag\s?rfp", r"td\s?tomato", r"tomato", r"ds\s?red",
           r"scarlet", r"mkate", r"mruby", r"mapple", r"tritc", r"texas\s?red", r"rhodamine",
           r"cy\s?3", r"(?:af|alexa\s?(?:fluor)?\s?)(?:5[5-9]\d|6[0-2]\d)", r"atto\s?5[5-9]\d",
           r"propidium", _w("pi"), r"mitotracker\s?(?:red|orange)", r"lysotracker\s?red",
           r"tmrm|tmre", r"nile\s?red", r"sytox\s?orange", _w("orange"), _w("red")]),
    (BLUE, [r"dapi", r"hoechst", r"[ea]?bfp", r"(?:af|alexa\s?(?:fluor)?\s?)40[0-9]",
            r"bv\s?421", r"pacific\s?blue", r"sytox\s?blue", r"cellmask\s?blue", _w("blue"),
            _w("uv"), r"mtagbfp|azurite|sirius"]),
]
_NAME_RULES = [(i, [re.compile(p) for p in pats]) for i, pats in _NAME_RULES]

# a laser / filter wavelength written in the name ("SD_488", "561 nm", "Ex640")
_NUM = re.compile(r"(?<!\d)(3[5-9]\d|4\d\d|5\d\d|6\d\d|7\d\d)(?!\d)")


def _from_laser(nm):
    """Colour of the dyes excited at / emitting around this wavelength (as written in names:
    mostly the laser line)."""
    if nm < 430:
        return BLUE
    if nm < 470:
        return CYAN
    if nm < 530:
        return GREEN
    if nm < 550:
        return YELLOW
    if nm < 630:
        return RED
    return MAGENTA


def color_from_name(name):
    n = str(name or "").lower()
    if not n:
        return None
    for idx, pats in _NAME_RULES:
        if any(p.search(n) for p in pats):
            return idx
    m = _NUM.search(n)
    if m:
        return _from_laser(int(m.group(1)))
    return None


def color_from_rgb(rgb):
    """Nearest DOMA colour of a display colour (None for white / grey / black)."""
    if not rgb:
        return None
    try:
        r, g, b = (float(x) for x in rgb[:3])
    except (TypeError, ValueError):
        return None
    if max(r, g, b) > 1.0:
        r, g, b = r / 255.0, g / 255.0, b / 255.0
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    if s < 0.3 or v < 0.2:
        return None
    deg = h * 360.0
    if deg < 40 or deg >= 330:
        return RED          # red and orange (mCherry, TRITC are often shown orange)
    if deg < 75:
        return YELLOW
    if deg < 160:
        return GREEN
    if deg < 200:
        return CYAN
    if deg < 260:
        return BLUE
    return MAGENTA


def color_from_emission(em):
    try:
        em = float(em)
    except (TypeError, ValueError):
        return None
    if not em or em <= 0:
        return None
    if em < 480:
        return BLUE         # DAPI, Hoechst, BFP
    if em < 500:
        return CYAN         # CFP
    if em < 540:
        return GREEN        # GFP, AF488, FITC
    if em < 560:
        return YELLOW
    if em < 640:
        return RED          # mCherry, AF568/594, TRITC, Cy3
    return MAGENTA          # Cy5, AF647 and further red


def color_from_excitation(ex):
    try:
        ex = float(ex)
    except (TypeError, ValueError):
        return None
    if not ex or ex <= 0:
        return None
    return _from_laser(ex)


SOURCES = {"name": "channel name", "dye": "dye stored in the file",
           "file": "colour stored in the file",
           "em": "emission wavelength", "ex": "excitation wavelength", "order": "order",
           "bf": "brightfield"}


def auto_colors(names, meta=None, bf=None):
    """[(colour index, source)] for every channel. meta: [{"rgb", "em", "ex"}] per channel
    (from the file, may be missing); bf: index of the brightfield channel (grey)."""
    n = len(names)
    meta = list(meta or [])
    want = []
    for c in range(n):
        if c == bf:
            want.append((GRAY_IDX, "bf", -1))
            continue
        m = meta[c] if c < len(meta) and isinstance(meta[c], dict) else {}
        for rank, (src, fn, val) in enumerate((("name", color_from_name, names[c]),
                                               ("dye", color_from_name, m.get("dye")),
                                               ("file", color_from_rgb, m.get("rgb")),
                                               ("em", color_from_emission, m.get("em")),
                                               ("ex", color_from_excitation, m.get("ex")))):
            idx = fn(val)
            if idx is not None:
                want.append((idx, src, rank))
                break
        else:
            want.append((None, "order", 99))
    out = [None] * n
    used = set()
    # strongest evidence first, then channel order
    for c in sorted(range(n), key=lambda c: (want[c][2], c)):
        idx, src, _rank = want[c]
        if idx == GRAY_IDX:
            out[c] = (GRAY_IDX, src)
            continue
        if idx is None:
            continue
        if idx in used:
            free = [a for a in _ALTERNATIVES.get(idx, []) if a not in used]
            idx = free[0] if free else idx
        used.add(idx)
        out[c] = (idx, src)
    for c in range(n):                       # no evidence: the colours still free
        if out[c] is None:
            free = [i for i in _ORDER if i not in used]
            idx = free[0] if free else _ORDER[c % len(_ORDER)]
            used.add(idx)
            out[c] = (idx, "order")
    return out


def legacy_colors(n, bf):
    """The colours DOMA up to 3.12 gave a new channel set (red, green, blue … by position)."""
    out, k = [], 0
    for c in range(n):
        if c == bf:
            out.append(GRAY_IDX)
        else:
            out.append(k % (len(COLOR_CYCLE) - 1))
            k += 1
    return out
