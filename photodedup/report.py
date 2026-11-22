"""Render the manifest into report.html + manifest.json under <root>/.photo-dedup/.

The report is the human review surface before `apply`. In Phase 2 it covers the
scan summary and exact-duplicate groups; near-dup / RAW+JPEG / AI-decided groups
slot into the same structure in later phases."""

from __future__ import annotations

import html
import json
from pathlib import Path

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
    summary_rows = conn.execute(
        "SELECT kind, COUNT(*) c, COALESCE(SUM(size),0) s FROM files GROUP BY kind"
    ).fetchall()
    by_kind = {r["kind"]: {"count": r["c"], "bytes": r["s"]} for r in summary_rows}
    total_files = sum(v["count"] for v in by_kind.values())
    total_bytes = sum(v["bytes"] for v in by_kind.values())

    groups = []
    reclaimable = 0
    grows = conn.execute("SELECT id, kind, reason FROM groups ORDER BY kind, id").fetchall()
    for g in grows:
        members = conn.execute(
            "SELECT f.rel_path, f.size, f.ext, gm.role, "
            "       m.camera, m.capture_time, m.width, m.height "
            "FROM group_members gm JOIN files f ON f.id = gm.file_id "
            "LEFT JOIN meta m ON m.file_id = f.id "
            "WHERE gm.group_id=? ORDER BY gm.role DESC, f.rel_path",
            (g["id"],),
        ).fetchall()
        mlist = []
        for m in members:
            mlist.append({
                "rel_path": m["rel_path"], "size": m["size"], "ext": m["ext"],
                "role": m["role"], "camera": m["camera"],
                "capture_time": m["capture_time"],
                "width": m["width"], "height": m["height"],
            })
            if m["role"] == "move":
                reclaimable += m["size"] or 0
        groups.append({"id": g["id"], "kind": g["kind"], "reason": g["reason"], "members": mlist})

    return {
        "summary": {
            "total_files": total_files,
            "total_bytes": total_bytes,
            "by_kind": by_kind,
            "groups": len(groups),
            "reclaimable_bytes": reclaimable,
        },
        "groups": groups,
    }


def _render_html(data: dict) -> str:
    s = data["summary"]
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<title>photo-dedup report</title>",
        "<style>",
        "body{font:14px/1.5 system-ui,sans-serif;margin:2rem;color:#222}",
        "h1{margin-bottom:.2rem} .sub{color:#666;margin-top:0}",
        "table{border-collapse:collapse;margin:.5rem 0 1.5rem;width:100%}",
        "td,th{padding:.3rem .6rem;border-bottom:1px solid #eee;text-align:left;font-size:13px}",
        ".keeper{background:#eafbe7} .move{background:#fff3f3}",
        ".keep_both{background:#eef5ff} .undecided{background:#fff8e1}",
        ".tag{display:inline-block;padding:.05rem .4rem;border-radius:.3rem;font-size:11px;background:#eee}",
        ".keeper .tag{background:#2e7d32;color:#fff} .move .tag{background:#c62828;color:#fff}",
        ".keep_both .tag{background:#1565c0;color:#fff} .undecided .tag{background:#f9a825;color:#222}",
        ".grp{margin-bottom:1.2rem;border:1px solid #eee;border-radius:.4rem;padding:.6rem 1rem}",
        ".reason{color:#666;font-size:12px}",
        "</style></head><body>",
        "<h1>photo-dedup report</h1>",
        f"<p class='sub'>{s['total_files']} files &middot; {_human_bytes(s['total_bytes'])} &middot; "
        f"{s['groups']} duplicate groups &middot; "
        f"<b>{_human_bytes(s['reclaimable_bytes'])} reclaimable</b></p>",
    ]

    # Per-kind summary.
    parts.append("<table><tr><th>kind</th><th>files</th><th>size</th></tr>")
    for kind, v in sorted(data["summary"]["by_kind"].items()):
        parts.append(f"<tr><td>{html.escape(kind)}</td><td>{v['count']}</td>"
                     f"<td>{_human_bytes(v['bytes'])}</td></tr>")
    parts.append("</table>")

    if not data["groups"]:
        parts.append("<p>No duplicate groups found.</p>")
    for g in data["groups"]:
        parts.append(f"<div class='grp'><div><span class='tag'>{html.escape(g['kind'])}</span> "
                     f"<span class='reason'>{html.escape(g['reason'] or '')}</span></div>")
        parts.append("<table><tr><th>role</th><th>path</th><th>size</th>"
                     "<th>dimensions</th><th>camera</th><th>captured</th></tr>")
        for m in g["members"]:
            dims = f"{m['width']}&times;{m['height']}" if m["width"] and m["height"] else ""
            parts.append(
                f"<tr class='{m['role']}'><td><span class='tag'>{m['role']}</span></td>"
                f"<td>{html.escape(m['rel_path'])}</td>"
                f"<td>{_human_bytes(m['size'] or 0)}</td>"
                f"<td>{dims}</td><td>{html.escape(m['camera'] or '')}</td>"
                f"<td>{html.escape(m['capture_time'] or '')}</td></tr>"
            )
        parts.append("</table></div>")

    parts.append("</body></html>")
    return "".join(parts)


def write(conn, root: Path) -> dict:
    """Write report.html + manifest.json. Returns the manifest dict."""
    data = collect(conn)
    out_dir = root / DB_DIRNAME
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    (out_dir / "report.html").write_text(_render_html(data), encoding="utf-8")
    return data
