"""The RawTherapee route end to end on a few photos: automatic and per-photo
choice of the source, 16-bit writing, TIFF export."""
import json, shutil, sys, time
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from photofocus import runtime
runtime.setup()
from photofocus import adjust, db, fix, jobs

S = Path(sys.argv[1])
root = S / "t4"
shutil.rmtree(root, ignore_errors=True)
root.mkdir()
for n in ("179A1238", "179A1261", "7C2A1282", "7C2A1305"):
    shutil.copy2(S / "raw16" / f"{n}.CR3", root)
out = S / "t4-tiff"
shutil.rmtree(out, ignore_errors=True)
out.mkdir()


def job(action, opts=None):
    j = jobs.start(root, action, opts or {})
    while j.state == "running":
        time.sleep(0.05)
    print(f"  [{action}] {j.state} in {j.view()['seconds']} s: {j.error or ' | '.join(j.log[-3:])}")
    return j


def rows(conn):
    return {r["rel_path"]: (r["note"], (r["adj"] or "").partition("|")[2], r["out_path"]) for r in conn.execute(
        "SELECT f.rel_path, x.note, x.adj, x.out_path FROM fixes x JOIN files f ON f.id=x.file_id")}


def show(conn, title):
    print(title, "| pending:", fix.pending(conn, root))
    for rel, (note, how, path) in sorted(rows(conn).items()):
        print(f"    {rel:14} {how:8} {path:32} {note}")


job("scan")
conn = db.connect(root)
ids = {r["rel_path"][:-4]: r["id"] for r in conn.execute("SELECT id, rel_path FROM files")}

print("1. folder on the camera's picture")
job("fix")
show(conn, "   after writing")

print("2. folder on 'auto'; one photo +0.8 stop, one +0.2, one set to the engine by hand")
db.set_option(conn, "raw_source", "auto")
adjust.save(conn, [ids["179A1238"]], adjust.DEFAULT | {"exposure": 0.8, "contrast": 0.3})
adjust.save(conn, [ids["179A1261"]], adjust.DEFAULT | {"exposure": 0.2})
fix.set_source(conn, [ids["7C2A1282"]], "engine")
fix.forget(root)
print("   pending before writing:", fix.pending(conn, root), "(expect 3: two adjusted, one given the engine)")
for n in ids:
    print("   ", n, fix.raw_now(conn, root, ids[n]))
job("fix")
show(conn, "   after writing")

print("3. write again: nothing to do")
j = job("fix")

print("4. the +0.8 photo back to +0.3: the camera's picture again")
adjust.save(conn, [ids["179A1238"]], adjust.DEFAULT | {"exposure": 0.3, "contrast": 0.3})
print("   pending:", fix.pending(conn, root))
job("fix")
show(conn, "   after writing")

print("5. the hand-set photo back to the folder's choice")
fix.set_source(conn, [ids["7C2A1282"]], None)
fix.forget(root)
print("   pending:", fix.pending(conn, root))
job("fix")
show(conn, "   after writing")

print("6. TIFF export of two photos (one turned and leveled), and a refusal inside the folder")
adjust.save(conn, [ids["7C2A1305"]], adjust.DEFAULT | {"contrast": 0.5, "saturation": 0.2, "angle": 2.0, "turn": 1.0})
job("tiff", {"file_ids": [ids["7C2A1305"], ids["179A1238"]], "dest": str(out)})
job("tiff", {"file_ids": [ids["7C2A1305"]], "dest": str(root)})
fix.set_source(conn, [ids["7C2A1305"]], "engine")
fix.forget(root)
job("fix")
show(conn, "   after writing")
for p in sorted(out.iterdir()):
    a = cv2.imdecode(np.fromfile(p, dtype=np.uint8), cv2.IMREAD_UNCHANGED)
    with Image.open(p) as im:
        icc = len(im.info.get("icc_profile") or b"")
    tags = json.loads(runtime.exiftool(["-j", "-Model", "-ISO", "-DateTimeOriginal", "-LensModel", "-Orientation#",
                                        "-BitsPerSample", "-Compression", "-ProfileDescription", str(p)], text=True).stdout)[0]
    print(f"    {p.name}: {p.stat().st_size / 1e6:.0f} MB, {a.dtype} {a.shape}, {len(np.unique(a[::7, ::7, 1]))} green levels sampled, icc {icc} bytes")
    print("     ", {k: v for k, v in tags.items() if k != "SourceFile"})
# the JPEG copy of the same photo must be the TIFF cut to 8 bits
jp = root / rows(conn)["7C2A1305.CR3"][2]
a = cv2.imdecode(np.fromfile(out / "7C2A1305.tif", dtype=np.uint8), cv2.IMREAD_UNCHANGED)[:, :, ::-1]
j = np.asarray(Image.open(jp).convert("RGB")).astype(np.int16)
d = np.abs(adjust.to8(a).astype(np.int16) - j)
print(f"    JPEG copy against the TIFF cut to 8 bits: same size {a.shape == j.shape}, mean difference {d.mean():.2f} levels, 99.9% within {np.percentile(d, 99.9):.0f}")
print("    leftovers in the TIFF folder:", [p.name for p in out.iterdir() if p.suffix != ".tif"])
conn.close()
