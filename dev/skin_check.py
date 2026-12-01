"""Works out every kept photo's automatic white balance in an already scanned
folder twice, without and with the skin check (skin.py), and prints how many
photos skin held back and by how much, and the seconds each took.
Usage: skin_check.py <folder> [-v]"""
import statistics
import sys
import time
from pathlib import Path

from photofocus import db, fix, runtime, skin
runtime.setup()

root = Path(sys.argv[1])
conn = db.connect(root)


def finals(read_skin: bool) -> tuple[dict, float]:
    real = skin.reading
    if not read_skin:
        skin.reading = lambda im: None
    try:
        t0 = time.perf_counter()
        items = fix._mark_sources(root, fix._candidates(conn), fix.chosen_source(conn), fix.own_sources(conn))
        out = {}
        for scene in fix._scenes(items):
            fix._ensure_estimates(root, scene, fix.AWB_STRENGTH)
            for it in scene:
                out[it["id"]] = it
        return out, time.perf_counter() - t0
    finally:
        skin.reading = real


before, t_before = finals(False)
after, t_after = finals(True)
held = [it for it in after.values() if "skin_hold" in it]
own = [it for it in after.values() if "skin_own" in it]
changed = [i for i, it in after.items()
           if (it.get("final") or (0, 0)) != (before[i].get("final") or (0, 0)) and "skin_hold" not in it]
print(f"{root.name}: {len(after)} kept, {len(own)} with typical skin judged, {len(held)} held back"
      + (f" (shares {min(h['skin_hold'] for h in held):.2f} - {max(h['skin_hold'] for h in held):.2f},"
         f" middle {statistics.median(h['skin_hold'] for h in held):.2f}; with no faces of their own:"
         f" {sum(1 for h in held if 'skin_own' not in h)})" if held else "")
      + f"; changed without a hold: {len(changed)}; seconds {t_before:.1f} without skin, {t_after:.1f} with")
if "-v" in sys.argv:
    for it in sorted(held, key=lambda x: x["rel_path"]):
        print(f"  {Path(it['rel_path']).name} {it.get('wb_mode')} share {it['skin_hold']:.3f}"
              f" own {it.get('skin_own')} final {tuple(round(v, 3) for v in it['final'])}")
conn.close()
