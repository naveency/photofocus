"""Render the manifest into report.html + manifest.json under <root>/.photo-dedup/.

The report is the human review surface before `apply`: a camera-settings summary,
then every duplicate group as a row of thumbnails with the chosen keeper marked,
then the colour corrections written by `fix`."""

from __future__ import annotations

import html
import json
from pathlib import Path
from urllib.parse import quote

from photodedup import imaging
from photodedup.db import DB_DIRNAME


def _human_bytes(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            return f"{f:.1f} {unit}" if unit != "B" else f"{int(f)} B"
        f /= 1024
    return f"{f:.1f} TB"


def collect(conn) -> dict:
    """Build the structured manifest dict from the DB."""
    from photodedup import settings

    summary_rows = conn.execute(
        "SELECT kind, COUNT(*) c, COALESCE(SUM(size),0) s FROM files GROUP BY kind"
    ).fetchall()
    by_kind = {r["kind"]: {"count": r["c"], "bytes": r["s"]} for r in summary_rows}
    total_files = sum(v["count"] for v in by_kind.values())
    total_bytes = sum(v["bytes"] for v in by_kind.values())

    groups = []
    reclaimable = 0
    undecided = 0
    grows = conn.execute("SELECT id, kind, reason FROM groups ORDER BY kind, id").fetchall()
    for g in grows:
        members = conn.execute(
            "SELECT f.id, f.rel_path, f.size, f.ext, f.kind, gm.role, "
            "       m.camera, m.capture_time, m.width, m.height, s.orientation, "
            "       q.faces, q.eyes_closed, q.eyes_unknown "
            "FROM group_members gm JOIN files f ON f.id = gm.file_id "
            "LEFT JOIN meta m ON m.file_id = f.id "
            "LEFT JOIN settings s ON s.file_id = f.id "
            "LEFT JOIN quality q ON q.file_id = f.id "
            "WHERE gm.group_id=? ORDER BY m.capture_time, f.rel_path",
            (g["id"],),
        ).fetchall()
        mlist = []
        for m in members:
            mlist.append({
                "file_id": m["id"], "rel_path": m["rel_path"], "size": m["size"],
                "ext": m["ext"], "file_kind": m["kind"],
                "role": m["role"], "camera": m["camera"],
                "capture_time": m["capture_time"],
                "width": m["width"], "height": m["height"],
                "orientation": m["orientation"],
                "faces": m["faces"], "eyes_closed": m["eyes_closed"],
                "eyes_unknown": m["eyes_unknown"],
            })
            if m["role"] == "move":
                reclaimable += m["size"] or 0
        if any(m["role"] == "undecided" for m in mlist):
            undecided += 1
        groups.append({"id": g["id"], "kind": g["kind"], "reason": g["reason"], "members": mlist})

    fixes = [dict(r) for r in conn.execute(
        "SELECT f.rel_path, x.out_path, x.gain_r, x.gain_b, x.note "
        "FROM fixes x JOIN files f ON f.id = x.file_id ORDER BY f.rel_path")]
    has_settings = conn.execute("SELECT COUNT(*) FROM settings").fetchone()[0] > 0

    return {
        "summary": {
            "total_files": total_files,
            "total_bytes": total_bytes,
            "by_kind": by_kind,
            "groups": len(groups),
            "undecided_groups": undecided,
            "reclaimable_bytes": reclaimable,
        },
        "settings": settings.summarize(conn) if has_settings else None,
        "groups": groups,
        "fixes": fixes,
    }


_CSS = """
body{font:14px/1.5 system-ui,sans-serif;margin:2rem;color:#222;background:#fff}
h1{margin-bottom:.2rem} h2{margin-top:2rem} .sub{color:#666;margin-top:0}
table{border-collapse:collapse;margin:.5rem 0 1.5rem}
td,th{padding:.3rem .8rem;border-bottom:1px solid #eee;text-align:left;font-size:13px;vertical-align:top}
.grp{margin-bottom:1.2rem;border:1px solid #e5e5e5;border-radius:.4rem;padding:.6rem 1rem}
.reason{color:#555;font-size:13px}
.cards{display:flex;flex-wrap:wrap;gap:.6rem;margin-top:.6rem}
.card{width:200px;border:3px solid #ddd;border-radius:.4rem;padding:.3rem;font-size:12px;
  overflow-wrap:anywhere;background:#fafafa}
.card img{width:100%;height:150px;object-fit:contain;background:#111;border-radius:.2rem;display:block}
.card .noimg{height:150px;display:flex;align-items:center;justify-content:center;background:#eee;color:#888}
.card.keeper{border-color:#2e7d32} .card.move{border-color:#c62828;opacity:.75}
.card.keep_both{border-color:#1565c0} .card.undecided{border-color:#f9a825}
.tag{display:inline-block;padding:.05rem .4rem;border-radius:.3rem;font-size:11px;background:#eee;margin-right:.3rem}
.keeper .tag.role{background:#2e7d32;color:#fff} .move .tag.role{background:#c62828;color:#fff}
.keep_both .tag.role{background:#1565c0;color:#fff} .undecided .tag.role{background:#f9a825;color:#222}
.bad{color:#c62828;font-weight:600} .good{color:#2e7d32}
.muted{color:#777}
"""

_ROLE_LABEL = {"keeper": "keep", "move": "move to _dupes", "keep_both": "keep both",
               "undecided": "undecided"}


def _eyes_text(m: dict) -> str:
    if m["faces"] is None:
        return ""
    if m["faces"] == 0:
        return "<span class='muted'>no faces</span>"
    bits = []
    open_n = m["faces"] - (m["eyes_closed"] or 0) - (m["eyes_unknown"] or 0)
    if m["eyes_closed"]:
        bits.append(f"<span class='bad'>{m['eyes_closed']} eyes closed</span>")
    if open_n:
        bits.append(f"<span class='good'>{open_n} eyes open</span>")
    if m["eyes_unknown"]:
        bits.append(f"<span class='muted'>{m['eyes_unknown']} unreadable</span>")
    return f"{m['faces']} face{'s' if m['faces'] != 1 else ''}: " + ", ".join(bits)


def _card(m: dict) -> str:
    href = "../" + quote(m["rel_path"])
    if m.get("thumb"):
        pic = f"<img loading='lazy' src='{html.escape(m['thumb'])}' alt=''>"
    else:
        pic = "<div class='noimg'>no preview</div>"
    dims = f"{m['width']}&times;{m['height']} &middot; " if m["width"] and m["height"] else ""
    return (
        f"<div class='card {m['role']}'><a href='{html.escape(href)}'>{pic}</a>"
        f"<div><span class='tag role'>{_ROLE_LABEL.get(m['role'], m['role'])}</span></div>"
        f"<div>{html.escape(m['rel_path'])}</div>"
        f"<div class='muted'>{dims}{_human_bytes(m['size'] or 0)}</div>"
        f"<div>{_eyes_text(m)}</div></div>"
    )


def _render_html(data: dict) -> str:
    s = data["summary"]
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>photo-dedup report</title>",
        f"<style>{_CSS}</style></head><body>",
        "<h1>photo-dedup report</h1>",
        f"<p class='sub'>{s['total_files']} files &middot; {_human_bytes(s['total_bytes'])} &middot; "
        f"{s['groups']} groups &middot; "
        f"<b>{_human_bytes(s['reclaimable_bytes'])} would move to _dupes</b>"
        + (f" &middot; {s['undecided_groups']} groups undecided (run <code>pick</code>)"
           if s["undecided_groups"] else "") + "</p>",
    ]

    parts.append("<table><tr><th>kind</th><th>files</th><th>size</th></tr>")
    for kind, v in sorted(s["by_kind"].items()):
        parts.append(f"<tr><td>{html.escape(kind)}</td><td>{v['count']}</td>"
                     f"<td>{_human_bytes(v['bytes'])}</td></tr>")
    parts.append("</table>")

    st = data.get("settings")
    if st:
        parts.append("<h2>Camera settings</h2>")
        if st["flags"]:
            parts.append("<table><tr><th>photos</th><th>unusual setting</th><th>first .. last file</th></tr>")
            for f in st["flags"]:
                span = f["first"] if f["count"] == 1 else f"{f['first']} .. {f['last']}"
                parts.append(f"<tr><td>{f['count']}</td><td>{html.escape(f['issue'])}</td>"
                             f"<td class='muted'>{html.escape(span)}</td></tr>")
            parts.append("</table>")
        else:
            parts.append("<p>Nothing unusual found.</p>")
        parts.append("<table><tr><th>setting</th><th>values (photos)</th></tr>")
        for c in st["counts"]:
            vals = ", ".join(f"{html.escape(v['value'])} ({v['count']})" for v in c["values"][:10])
            parts.append(f"<tr><td>{html.escape(c['setting'])}</td><td>{vals}</td></tr>")
        parts.append("</table>")

    parts.append("<h2>Duplicate groups</h2>")
    if not data["groups"]:
        parts.append("<p>No duplicate groups found.</p>")
    for g in data["groups"]:
        parts.append(f"<div class='grp'><div><span class='tag'>{html.escape(g['kind'])}</span> "
                     f"<span class='reason'>{html.escape(g['reason'] or '')}</span></div>"
                     "<div class='cards'>")
        parts.extend(_card(m) for m in g["members"])
        parts.append("</div></div>")

    if data.get("fixes"):
        parts.append(f"<h2>Colour-corrected copies ({len(data['fixes'])})</h2>")
        parts.append("<table><tr><th>original</th><th>corrected copy</th>"
                     "<th>red gain</th><th>blue gain</th><th>note</th></tr>")
        for x in data["fixes"]:
            gr = f"{x['gain_r']:.2f}" if x["gain_r"] else ""
            gb = f"{x['gain_b']:.2f}" if x["gain_b"] else ""
            parts.append(
                f"<tr><td><a href='../{html.escape(quote(x['rel_path']))}'>{html.escape(x['rel_path'])}</a></td>"
                f"<td><a href='../{html.escape(quote(x['out_path']))}'>{html.escape(x['out_path'])}</a></td>"
                f"<td>{gr}</td><td>{gb}</td><td>{html.escape(x['note'] or '')}</td></tr>")
        parts.append("</table>")

    parts.append("</body></html>")
    return "".join(parts)


def write(conn, root: Path) -> dict:
    """Write report.html + manifest.json. Returns the manifest dict."""
    data = collect(conn)
    out_dir = root / DB_DIRNAME
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    # Thumbnails are a rendering detail: made here, kept out of manifest.json.
    for g in data["groups"]:
        for m in g["members"]:
            m["thumb"] = imaging.thumb_rel(root, m["file_id"], m["rel_path"],
                                           m["file_kind"], m["orientation"])
    (out_dir / "report.html").write_text(_render_html(data), encoding="utf-8")
    return data
