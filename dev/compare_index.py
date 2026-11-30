"""Compare what two scans of the same folder recorded."""
import sqlite3
import sys

a, b = (sqlite3.connect(p) for p in sys.argv[1:3])
QUERIES = {
    "files": "SELECT rel_path, size, kind, sha256 FROM files",
    "meta": "SELECT f.rel_path, m.capture_time, m.camera, m.width, m.height, m.duration, m.gps_lat, m.gps_lon "
            "FROM meta m JOIN files f ON f.id=m.file_id",
    "hashes": "SELECT f.rel_path, h.phash, h.dhash, h.sharpness FROM hashes h JOIN files f ON f.id=h.file_id",
    "settings": "SELECT f.rel_path, s.orientation, s.wb_mode, s.color_temp, s.wb_shift, s.picture_style, s.iso, "
                "s.exposure_comp, s.exposure_mode, s.shutter, s.fnumber, s.flash, s.color_space, s.quality "
                "FROM settings s JOIN files f ON f.id=s.file_id",
    "quality": "SELECT f.rel_path, q.faces, q.eyes_closed, q.eyes_unknown, q.face_sharp, q.detail "
               "FROM quality q JOIN files f ON f.id=q.file_id",
    "looks": "SELECT f.rel_path, l.luma_mean, l.dark_frac, l.bright_frac, l.luma_std, l.hist "
             "FROM looks l JOIN files f ON f.id=l.file_id",
    "groups": "SELECT g.kind, g.reason, group_concat(x.line, '|') FROM groups g JOIN "
              "(SELECT gm.group_id, f.rel_path || ':' || gm.role || ':' || ifnull(gm.score, '') AS line "
              " FROM group_members gm JOIN files f ON f.id=gm.file_id ORDER BY f.rel_path) x "
              "ON x.group_id=g.id GROUP BY g.id",
}
same = True
for name, q in QUERIES.items():
    ra, rb = sorted(map(repr, a.execute(q))), sorted(map(repr, b.execute(q)))
    if ra == rb:
        print(f"same      {name}: {len(ra)} rows")
        continue
    same = False
    only_a, only_b = sorted(set(ra) - set(rb)), sorted(set(rb) - set(ra))
    print(f"DIFFERENT {name}: {len(ra)} rows before, {len(rb)} after; {len(only_a)} only before, {len(only_b)} only after")
    for x, y in list(zip(only_a, only_b))[:4]:
        print("   before:", x[:300])
        print("   after: ", y[:300])
sys.exit(0 if same else 1)
