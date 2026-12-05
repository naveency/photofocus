"""Check the HDR of the copies in a folder's _fixed against the photos they
were made from (after "Write corrected copies"; see hdr_steps.py).

    hdr_check.py <folder> [-v]

For every kept photo with a copy: a photo copied as it is must be the same
bytes. A corrected copy of a photo taken in HDR must be a JPEG that opens at
full size and holds a second picture (the gain map) where its list says, of
the picture's shape, described by Adobe's fields and by ISO 21496-1 with the
same figures; and that map, read back the way a program showing the photo
reads it, must give the brightness the phone's own map gives once turned,
leveled and cropped as the photo was (the difference is printed in stops). A
photo without HDR must get a plain JPEG. Reads only; prints one line a kind
and, with -v, one a photo."""
import collections
import json
import math
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from photofocus import runtime

runtime.setup()

from photofocus import adjust, hdr, imaging  # noqa: E402,F401
from photofocus.db import connect  # noqa: E402

root = Path(sys.argv[1])
loud = "-v" in sys.argv
conn = connect(root)
adjs = adjust.load(conn)
rows = conn.execute("SELECT f.id, f.rel_path, x.out_path, x.note FROM fixes x JOIN files f ON f.id=x.file_id "
                    "WHERE f.kind='image' ORDER BY f.rel_path").fetchall()
seen = collections.Counter()
diffs, worst = [], []
for r in rows:
    src, out = root / r["rel_path"], root / r["out_path"]
    adj = adjs.get(r["id"], adjust.DEFAULT)
    had = hdr.read(src)
    what, extra = None, ""
    if out.suffix.lower() == src.suffix.lower():
        same = out.read_bytes() == src.read_bytes()
        what = ("copied as it is" + (", HDR in it" if had else "")) if same else "WRONG: a copy that is not the photo"
    else:
        data = out.read_bytes()
        with Image.open(out) as im:
            im.load()
            size = im.size
        tags = json.loads(subprocess.run(
            ["exiftool", "-j", "-n", "-MPImageStart", "-MPImageLength", "-NumberOfImages", "-DirectoryItemLength",
             "-DirectoryItemSemantic", "-hdrgm:Version", str(out)], capture_output=True, text=True).stdout)[0]
        if not had:
            what = "plain JPEG, no HDR in the photo" if "NumberOfImages" not in tags else "WRONG: a map from nowhere"
        elif tags.get("NumberOfImages") != 2 or "HDR kept" not in (r["note"] or ""):
            what = "WRONG: HDR lost"
        else:
            # exiftool lists the second picture's entry last.
            start, length = tags["MPImageStart"], tags["MPImageLength"]
            second = data[start:start + length]
            ok = (start + length == len(data) and second[:2] == b"\xff\xd8" and second[-2:] == b"\xff\xd9"
                  and tags.get("DirectoryItemLength") == length and data[start - 2:start] == b"\xff\xd9")
            (root / ".photofocus" / "hdr_check_map.jpg").write_bytes(second)
            mp = root / ".photofocus" / "hdr_check_map.jpg"
            x = json.loads(subprocess.run(["exiftool", "-j", "-n", "-XMP-hdrgm:all", str(mp)],
                                          capture_output=True, text=True).stdout)[0]
            with Image.open(mp) as m:
                got = np.asarray(m.convert("L")).astype(np.float64)
            mp.unlink()
            at = second.find(b"urn:iso:std:iso:ts:21496:-1\0") + 28
            flags = second[at + 4]
            iso = struct.unpack(">IIII" + "iIiIIIiIiI", second[at + 5:at + 61])
            iso_top = iso[2] / iso[3]
            ok = ok and at > 28 and flags == 0x40 and iso[0] == 0 and abs(iso_top - x["GainMapMax"]) < 1e-5 \
                and iso[4] == 0 and abs(iso[6] / iso[7] - x["GainMapMax"]) < 1e-5 and iso[8] == iso[9] \
                and iso[10] == 0 and iso[12] == 0 and x["GainMapMin"] == 0 and x["Gamma"] == 1 \
                and x["OffsetSDR"] == 0 and x["OffsetHDR"] == 0 and abs(x["HDRCapacityMax"] - x["GainMapMax"]) < 1e-9 \
                and b"urn:iso:std:iso:ts:21496:-1\0" in data[:start]
            shape = abs(got.shape[1] / got.shape[0] - size[0] / size[1]) < 0.02
            # What a program showing the photo works out, in stops above white ...
            shown = got / 255.0 * x["GainMapMax"]
            # ... and what the phone's own map says, framed as the photo was.
            gm, head = had
            want = hdr.framed(gm, adj).astype(np.float64) / 255.0
            want = np.where(want <= 0.08145, want / 4.5, ((want + 0.099) / 1.099) ** (1 / 0.45))
            want = np.log2(1.0 + (head - 1.0) * want)
            if want.shape == shown.shape:
                d = np.abs(shown - want)
                diffs.append(float(d.mean()))
                worst.append(float(np.percentile(d, 99)))
                extra = f"headroom {head:.2f}, map {got.shape[1]}x{got.shape[0]} for {size[0]}x{size[1]}, off by {d.mean():.4f} stops (99%: {np.percentile(d, 99):.3f})"
            else:
                ok = False
                extra = f"map {shown.shape} against {want.shape}"
            framed_how = "" if adjust.is_default(adjust.DEFAULT | {k: adj.get(k, 0.0) for k in ("angle", *adjust.FRAME)}) \
                else ", turned, leveled or cropped"
            what = ("corrected JPEG with HDR" + framed_how) if ok and shape else "WRONG: HDR written badly"
    seen[what] += 1
    if loud or what.startswith("WRONG"):
        print(f"  {r['rel_path']}: {what}. {extra}")
for what, n in sorted(seen.items()):
    print(f"{n:4d}  {what}")
if diffs:
    print(f"brightness read back against the phone's: mean {np.mean(diffs):.4f} stops, worst photo {max(diffs):.4f}; "
          f"99th percentile within a photo, worst {max(worst):.3f}")
runtime.exiftool_release()
