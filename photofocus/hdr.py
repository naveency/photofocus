"""HDR kept on a corrected copy.

An iPhone stores, beside the picture every screen can show, a second small
picture (the "gain map") that says how much brighter than ordinary white each
part may be shown on an HDR screen: a lamp, a sunset, the sky behind a
window. A copy with nothing to correct is the file itself and keeps it. A
corrected copy is written as a JPEG, and a plain JPEG has no place for it: the
picture then looks the same on an ordinary screen and flat on the phone.

So the gain map is read from the photo here, turned, leveled and cropped the
way the picture was, and written into the JPEG in the form that Google Photos,
Android, Chrome and Apple's own programs read ("Ultra HDR": a second JPEG
after the first, described twice, by Adobe's XMP fields and by ISO 21496-1).
A program that knows neither shows the ordinary picture, as before.

The picture's own corrections (white balance, exposure, shadows ...) are made
on the ordinary picture only; the gain map still says "this much brighter than
that", about the corrected picture now.

Apple's map and the figures it goes by are described in "Applying Apple HDR
effect to your photos" (developer.apple.com); the JPEG's layout follows
Google's libultrahdr (jpegr.cpp, gainmapmetadata.cpp, multipictureformat.cpp).
"""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import numpy as np

from photofocus import adjust, runtime

APPLE_MAP = "urn:com:apple:photo:2020:aux:hdrgainmap"
HEIF_EXT = ("heic", "heif")
_LEAST = 1.05         # brightest part under this many times white: nothing worth keeping
_MAP_QUALITY = 85     # of the gain map's own JPEG (smooth, half the picture's size each way)
_XMP = b"http://ns.adobe.com/xap/1.0/\0"
_ISO = b"urn:iso:std:iso:ts:21496:-1\0"


def _headroom(src: Path) -> float | None:
    """How many times brighter than white the photo's brightest part is meant
    to be shown, from what the phone wrote: the figure itself on newer phones,
    two maker's notes it is worked out from on older ones."""
    out = runtime.exiftool_kept(["-j", "-n", "-HDRGainMapHeadroom", "-HDRGainMapVersion",
                                 "-Apple:HDRHeadroom", "-Apple:HDRGain", str(src)])
    try:
        rec = json.loads(out.decode("utf-8", "replace"))[0]
    except (ValueError, IndexError):
        return None
    try:
        if rec.get("HDRGainMapHeadroom") is not None:
            return float(rec["HDRGainMapHeadroom"])
        if rec.get("HDRGainMapVersion") is None or rec.get("HDRHeadroom") is None or rec.get("HDRGain") is None:
            return None
        m33, m48 = float(rec["HDRHeadroom"]), float(rec["HDRGain"])
    except (TypeError, ValueError):
        return None
    if m33 < 1.0:
        stops = -20.0 * m48 + 1.8 if m48 <= 0.01 else -0.101 * m48 + 1.601
    else:
        stops = -70.0 * m48 + 3.0 if m48 <= 0.01 else -0.303 * m48 + 2.303
    return 2.0 ** max(stops, 0.0)


def _found(src: Path):
    """(the opened photo, its gain map's number, the headroom) of an iPhone
    photo with HDR worth keeping, else None. The map is not read yet."""
    if src.suffix.lower().lstrip(".") not in HEIF_EXT:
        return None
    try:
        import pillow_heif

        heif = pillow_heif.open_heif(str(src))
        ids = (heif.info.get("aux") or {}).get(APPLE_MAP)
        head = _headroom(src) if ids else None
    except Exception:  # noqa: BLE001 - a JPEG named .heic, a damaged file: a photo without HDR
        return None
    if head is None or not math.isfinite(head) or head < _LEAST:
        return None
    return heif, ids[0], min(head, 64.0)


def carried(src: Path) -> bool:
    """True when the photo was taken in HDR that its copy takes with it."""
    return _found(src) is not None


def read(src: Path, size: tuple[int, int] | None = None) -> tuple[np.ndarray, float] | None:
    """(gain map, headroom) of an iPhone photo: the map as the phone stored
    it, 8 bits, the same way up as the picture. None when the photo has none,
    or none worth keeping. `size` is the upright picture's (width, height): a
    map of another shape is not this picture's and is left."""
    found = _found(src)
    if found is None:
        return None
    heif, number, head = found
    try:
        aux = heif.get_aux_image(number)
        if aux.mode != "L":
            return None
        gm = np.asarray(aux)
        if gm.ndim != 2 or min(gm.shape) < 8:
            return None
        if size is not None and abs(gm.shape[1] / gm.shape[0] - size[0] / size[1]) > 0.02:
            return None
    except Exception:  # noqa: BLE001 - a map that cannot be read is a photo without one
        return None
    return np.ascontiguousarray(gm), head


def framed(gm: np.ndarray, adj: dict | None) -> np.ndarray:
    """The gain map turned, mirrored, leveled and cropped as the adjustment
    does the picture (and nothing else of the adjustment)."""
    if not adj:
        return gm
    only = adjust.DEFAULT | {k: adj.get(k, 0.0) for k in ("angle", *adjust.FRAME)}
    return np.ascontiguousarray(adjust.apply_tone_a(gm, only))


def _encoded(gm: np.ndarray, head: float) -> np.ndarray:
    """Apple's map (Rec.709 curve; brightness = 1 + (headroom - 1) x map) as
    the map the JPEG carries (log2 of the brightness, 0 to log2 of the headroom)."""
    u = np.arange(256, dtype=np.float64) / 255.0
    lin = np.where(u <= 0.08145, u / 4.5, ((u + 0.099) / 1.099) ** (1.0 / 0.45))
    table = np.round(255.0 * np.log2(1.0 + (head - 1.0) * lin) / math.log2(head))
    return np.clip(table, 0, 255).astype(np.uint8)[gm]


def _segment(marker: int, data: bytes) -> bytes:
    return bytes((0xFF, marker)) + (len(data) + 2).to_bytes(2, "big") + data


def _after_start(data: bytes) -> int:
    """Where blocks of our own go in a JPEG: after its start and the JFIF
    heading, when it has one."""
    if data[:2] == b"\xff\xd8" and data[2:4] == b"\xff\xe0":
        return 4 + int.from_bytes(data[4:6], "big")
    return 2


def _map_jpeg(gm: np.ndarray, head: float) -> bytes:
    """The gain map as a JPEG of its own, with what describes it inside."""
    import cv2

    ok, data = cv2.imencode(".jpg", _encoded(gm, head), [cv2.IMWRITE_JPEG_QUALITY, _MAP_QUALITY])
    if not ok:
        raise RuntimeError("the HDR map could not be made")
    data = data.tobytes()
    top = math.log2(head)
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 5.1.2">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" '
        f'hdrgm:Version="1.0" hdrgm:GainMapMin="0" hdrgm:GainMapMax="{top:.6f}" hdrgm:Gamma="1" '
        f'hdrgm:OffsetSDR="0" hdrgm:OffsetHDR="0" hdrgm:HDRCapacityMin="0" hdrgm:HDRCapacityMax="{top:.6f}" '
        'hdrgm:BaseRenditionIsHDR="False"/></rdf:RDF></x:xmpmeta>').encode()
    den = 1_000_000
    num = round(top * den)
    iso = (struct.pack(">HHB", 0, 0, 0x40)             # versions; one channel, in the picture's own colours
           + struct.pack(">IIII", 0, 1, num, den)      # shown as it is on an ordinary screen; fully at the headroom
           + struct.pack(">iIiIIIiIiI", 0, 1, num, den, 1, 1, 0, 1, 0, 1))   # least, most, gamma, the two offsets
    at = _after_start(data)
    return data[:at] + _segment(0xE1, _XMP + xmp) + _segment(0xE2, _ISO + iso) + data[at:]


def _mpf(first: int, second: int, offset: int) -> bytes:
    """The list of the two pictures in the file (CIPA's Multi-Picture Format):
    their lengths, and where the second starts, counted from this list's own
    start."""
    return (b"MPF\0" + b"MM\0\x2a" + struct.pack(">I", 8) + struct.pack(">H", 3)
            + struct.pack(">HHI", 0xB000, 7, 4) + b"0100"
            + struct.pack(">HHII", 0xB001, 4, 1, 2)
            + struct.pack(">HHII", 0xB002, 7, 32, 50)
            + struct.pack(">I", 0)
            + struct.pack(">IIIHH", 0x030000, first, 0, 0, 0)
            + struct.pack(">IIIHH", 0, second, offset, 0, 0))


def with_map(jpeg: bytes, blocks: bytes, gm: np.ndarray, head: float) -> bytes:
    """A whole JPEG file: the picture `jpeg` (as compressed, nothing added),
    the blocks to go at its start (`blocks`: its EXIF and colour profile), and
    the gain map behind it with everything that tells a program it is there."""
    second = _map_jpeg(gm, head)
    xmp = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 5.1.2">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" xmlns:Container="http://ns.google.com/photos/1.0/container/" '
        'xmlns:Item="http://ns.google.com/photos/1.0/container/item/" '
        'xmlns:hdrgm="http://ns.adobe.com/hdr-gain-map/1.0/" hdrgm:Version="1.0">'
        '<Container:Directory><rdf:Seq>'
        '<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>'
        '<rdf:li rdf:parseType="Resource"><Container:Item Item:Semantic="GainMap" Item:Mime="image/jpeg" '
        f'Item:Length="{len(second)}"/></rdf:li>'
        '</rdf:Seq></Container:Directory></rdf:Description></rdf:RDF></x:xmpmeta>').encode()
    at = _after_start(jpeg)
    before = jpeg[:at] + _segment(0xE1, _XMP + xmp) + _segment(0xE2, _ISO + bytes(4))
    mpf_len = 4 + len(_mpf(0, 0, 0))
    first = len(before) + mpf_len + len(blocks) + len(jpeg) - at
    # The second picture's place is counted from the list's own start: past
    # the block's marker, its length and the letters "MPF".
    mpf = _segment(0xE2, _mpf(first, len(second), first - (len(before) + 8)))
    return before + mpf + blocks + jpeg[at:] + second
