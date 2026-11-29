"""Render the manifest into report.html + manifest.json under <root>/.photofocus/.

The report is the human review surface before `apply`: a camera-settings summary,
then every duplicate group as a row of thumbnails with the chosen keeper marked,
then the colour corrections written by `fix`."""

from __future__ import annotations

import html
import json
from pathlib import Path
from urllib.parse import quote

from photofocus import imaging
from photofocus.db import DB_DIRNAME


VIEW_EDGE = 2048  # long edge of the large JPEG the report viewer shows


def _human_bytes(n: int) -> str:
    f = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if f < 1024 or unit == "TB":
            return f"{f:.1f} {unit}" if unit != "B" else f"{int(f)} B"
        f /= 1024
    return f"{f:.1f} TB"


def collect(conn) -> dict:
    """Build the structured manifest dict from the DB."""
    from photofocus import settings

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
            "SELECT f.id, f.rel_path, f.size, f.ext, f.kind, gm.role, gm.score, "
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
                # the shot suggested as the best of a same-scene group (scenes.py)
                "best": g["kind"] == "scene" and m["score"] == 1.0,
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
*{box-sizing:border-box}
body{font:14px/1.5 system-ui,sans-serif;margin:0;color:#222;background:#f4f4f5}
main{padding:1rem 2rem 4rem;max-width:1500px;margin:0 auto}
h1{margin:0;font-size:20px} h2{margin-top:2rem} .sub{color:#666;margin:.1rem 0 0}
table{border-collapse:collapse;margin:.5rem 0 1rem;background:#fff}
td,th{padding:.3rem .8rem;border-bottom:1px solid #eee;text-align:left;font-size:13px;vertical-align:top}
details{margin:1rem 0;background:#fff;border:1px solid #e2e2e5;border-radius:.5rem;padding:.5rem 1rem}
summary{cursor:pointer;font-weight:600}
.bar{position:sticky;top:0;z-index:5;background:#fff;border-bottom:1px solid #ddd;padding:.6rem 2rem;
  display:flex;flex-wrap:wrap;gap:.5rem 1rem;align-items:center}
.bar .grow{flex:1}
button{font:inherit;padding:.3rem .7rem;border:1px solid #bbb;border-radius:.4rem;background:#fff;cursor:pointer}
button:hover{background:#f0f0f0} button.on{background:#222;color:#fff;border-color:#222}
.hint{color:#666;font-size:12px}
.grp{margin:1rem 0;background:#fff;border:1px solid #e2e2e5;border-radius:.5rem;padding:.7rem 1rem;scroll-margin-top:5rem}
.grp.current{border-color:#1565c0;box-shadow:0 0 0 2px #1565c033}
.grp h3{margin:0;font-size:14px} .reason{color:#555;font-size:13px}
.cards{display:flex;flex-wrap:wrap;gap:.7rem;margin-top:.6rem}
.card{width:240px;border:3px solid #ddd;border-radius:.4rem;padding:.3rem;font-size:12px;
  overflow-wrap:anywhere;background:#fafafa;cursor:zoom-in;text-align:left;color:inherit}
.card:hover{background:#f0f0f0}
.card img{width:100%;height:180px;object-fit:contain;background:#111;border-radius:.2rem;display:block}
.card .noimg{height:180px;display:flex;align-items:center;justify-content:center;background:#eee;color:#888}
.keeper{border-color:#2e7d32} .move{border-color:#c62828} .keep_both{border-color:#1565c0}
.undecided{border-color:#f9a825} .wb{border-color:#7b1fa2}
.tag.wb{background:#7b1fa2;color:#fff} #lbstrip img.wb{border-color:#ab47bc}
.tag{display:inline-block;padding:.05rem .4rem;border-radius:.3rem;font-size:11px;background:#eee;margin-right:.3rem}
.tag.keeper{background:#2e7d32;color:#fff} .tag.move{background:#c62828;color:#fff}
.tag.keep_both{background:#1565c0;color:#fff} .tag.undecided{background:#f9a825;color:#222}
.bad{color:#c62828;font-weight:600} .good{color:#2e7d32} .muted{color:#777}
#lb{position:fixed;inset:0;z-index:20;background:#111;color:#eee;display:none;flex-direction:column}
#lb.open{display:flex}
#lbtop{display:flex;gap:1rem;align-items:center;padding:.5rem 1rem;background:#000}
#lbtop .grow{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
#lbtop a{color:#9cf} #lbtop button{background:#333;color:#eee;border-color:#555}
#lbstage{flex:1;min-height:0;overflow:auto;display:flex;align-items:center;justify-content:center;cursor:zoom-in}
#lbstage img,#lbstage video{max-width:100%;max-height:100%;object-fit:contain}
#lbstage.zoom{display:block;cursor:zoom-out} #lbstage.zoom img{max-width:none;max-height:none}
#lbstrip{display:flex;gap:.4rem;padding:.5rem 1rem;background:#000;overflow-x:auto}
#lbstrip img{height:72px;border:3px solid #444;border-radius:.2rem;cursor:pointer;opacity:.6}
#lbstrip img.sel{opacity:1;outline:2px solid #fff}
#lbstrip img.keeper{border-color:#2e7d32} #lbstrip img.move{border-color:#c62828}
#lbstrip img.keep_both{border-color:#1565c0} #lbstrip img.undecided{border-color:#f9a825}
#lb .bad{color:#ff8a80} #lb .good{color:#a5d6a7}
"""

# Viewer: click a card to open it large. Arrow keys step through the photos of a
# group (left/right) and between groups (up/down); the strip at the bottom shows
# the whole group so burst frames can be compared. Click the image to zoom.
_JS = """
(function(){
  var groups=[].slice.call(document.querySelectorAll('.grp'));
  var lb=document.getElementById('lb'),img=document.getElementById('lbimg'),
      stage=document.getElementById('lbstage'),cap=document.getElementById('lbcap'),
      strip=document.getElementById('lbstrip'),orig=document.getElementById('lborig'),
      vid=document.getElementById('lbvid');
  var gi=0,ci=0;
  function esc(t){var d=document.createElement('div');d.textContent=t;return d.innerHTML;}
  function shown(){return groups.filter(function(g){return !g.hidden;});}
  function cards(g){return [].slice.call(g.querySelectorAll('.card'));}
  function mark(g){groups.forEach(function(x){x.classList.toggle('current',x===g);});}
  function render(){
    var vis=shown(); if(!vis.length){close();return;}
    gi=(gi+vis.length)%vis.length; var g=vis[gi],cs=cards(g);
    ci=Math.max(0,Math.min(ci,cs.length-1)); var c=cs[ci],d=c.dataset;
    stage.classList.remove('zoom'); vid.pause();
    if(d.video){img.hidden=true; vid.hidden=false; vid.poster=d.thumb||''; vid.src=d.orig;}
    else{vid.hidden=true; vid.removeAttribute('src'); img.hidden=false; img.src=d.view||''; img.alt=d.name;}
    cap.innerHTML='<b>'+g.dataset.title+'</b> &middot; '+(ci+1)+' of '+cs.length+' &middot; '+
      '<span class="tag '+d.role+'">'+d.rolelabel+'</span> '+esc(d.name)+' &middot; '+d.info;
    orig.href=d.orig; orig.textContent=d.origlabel||(d.video?'Open video file':'Open original file');
    strip.innerHTML='';
    cs.forEach(function(x,i){
      var t=document.createElement('img'); t.src=x.dataset.thumb||''; t.title=x.dataset.name;
      t.className=x.dataset.role+(i===ci?' sel':''); t.onclick=function(){ci=i;render();};
      strip.appendChild(t); if(i===ci) t.scrollIntoView({block:'nearest',inline:'center'});
    });
    mark(g);
  }
  function open(g,c){var vis=shown(); gi=vis.indexOf(g); ci=cards(g).indexOf(c);
    lb.classList.add('open'); document.body.style.overflow='hidden'; render();}
  function close(){lb.classList.remove('open'); document.body.style.overflow=''; vid.pause();
    var g=shown()[gi]; if(g) g.scrollIntoView({block:'center'});}
  function step(n){var cs=cards(shown()[gi]); ci+=n;
    if(ci>=cs.length){gi++;ci=0;} else if(ci<0){gi--; var v=shown();
      ci=cards(v[(gi+v.length)%v.length]).length-1;} render();}
  function jump(n){gi+=n; ci=0;
    if(lb.classList.contains('open')) render();
    else{var v=shown(); if(!v.length) return; gi=(gi+v.length)%v.length; mark(v[gi]);
      v[gi].scrollIntoView({block:'start',behavior:'smooth'});}}
  groups.forEach(function(g){cards(g).forEach(function(c){
    c.addEventListener('click',function(){open(g,c);});});});
  stage.addEventListener('click',function(e){if(e.target!==vid) stage.classList.toggle('zoom');});
  document.getElementById('lbclose').onclick=close;
  document.getElementById('lbprev').onclick=function(){step(-1);};
  document.getElementById('lbnext').onclick=function(){step(1);};
  document.getElementById('lbgprev').onclick=function(){jump(-1);};
  document.getElementById('lbgnext').onclick=function(){jump(1);};
  [].slice.call(lb.querySelectorAll('button')).forEach(function(b){
    b.addEventListener('click',function(){b.blur();});});
  document.getElementById('gprev').onclick=function(){jump(-1);};
  document.getElementById('gnext').onclick=function(){jump(1);};
  window.addEventListener('keydown',function(e){
    if(e.ctrlKey||e.altKey||e.metaKey) return;
    var isOpen=lb.classList.contains('open');
    if(e.key==='Escape'&&isOpen){close();}
    else if(e.key==='ArrowRight'&&isOpen){step(1);}
    else if(e.key==='ArrowLeft'&&isOpen){step(-1);}
    else if((e.key==='ArrowDown'||e.key==='PageDown')&&isOpen){jump(1);}
    else if((e.key==='ArrowUp'||e.key==='PageUp')&&isOpen){jump(-1);}
    else if(e.key==='j'||e.key==='n'){jump(1);}
    else if(e.key==='k'||e.key==='p'){jump(-1);}
    else return;
    e.preventDefault();
  },true);
  [].slice.call(document.querySelectorAll('[data-filter]')).forEach(function(b){
    b.onclick=function(){
      var f=b.dataset.filter;
      groups.forEach(function(g){g.hidden=!(f==='all'||g.dataset.kind===f);});
      [].slice.call(document.querySelectorAll('[data-filter]')).forEach(function(x){
        x.classList.toggle('on',x===b);});
      gi=0; ci=0;
    };
  });
})();
"""

_ROLE_LABEL = {"keeper": "keep", "move": "move to _dupes", "keep_both": "keep both",
               "undecided": "undecided"}
_KIND_LABEL = {"near": "Similar shots", "exact": "Exact copies", "raw_jpeg": "RAW + JPEG",
               "video": "Similar videos", "cross": "Copies kept in another folder",
               "cull": "Worth a second look", "scene": "Same scene",
               "manual": "Set aside by you"}


def _eyes_text(m: dict) -> str:
    if m["faces"] is None:
        return ""
    if m["faces"] == 0:
        return "<span class='muted'>no faces</span>"
    bits = []
    open_n = m["faces"] - (m["eyes_closed"] or 0) - (m["eyes_unknown"] or 0)
    if m["eyes_closed"]:
        bits.append(f"<span class='bad'>{m['eyes_closed']} with eyes closed</span>")
    if open_n:
        bits.append(f"<span class='good'>{open_n} with eyes open</span>")
    if m["eyes_unknown"]:
        bits.append(f"<span class='muted'>{m['eyes_unknown']} unreadable</span>")
    return f"{m['faces']} face{'s' if m['faces'] != 1 else ''}: " + ", ".join(bits)


def _group_kind(g: dict) -> str:
    """Filter category: video groups are split out from the photo kinds."""
    if g["kind"] in ("cull", "cross", "manual", "scene"):
        return g["kind"]
    if g["members"] and all(m["file_kind"] == "video" for m in g["members"]):
        return "video"
    return g["kind"]


def _card(m: dict) -> str:
    esc = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    thumb = m.get("thumb") or ""
    pic = (f"<img loading='lazy' src='{esc(thumb)}' alt=''>" if thumb
           else "<div class='noimg'>no preview</div>")
    dims = f"{m['width']}&times;{m['height']} &middot; " if m["width"] and m["height"] else ""
    eyes = _eyes_text(m)
    info = f"{dims}{_human_bytes(m['size'] or 0)}" + (f" &middot; {eyes}" if eyes else "")
    role = m["role"]
    video = m["file_kind"] == "video"
    return (
        f"<button type='button' class='card {role}' data-role='{role}' "
        f"data-rolelabel='{esc(_ROLE_LABEL.get(role, role))}' data-name='{esc(m['rel_path'])}' "
        f"data-thumb='{esc(thumb)}' data-view='{esc(m.get('view') or thumb)}' "
        f"data-orig='../{esc(quote(m['rel_path']))}' data-info='{esc(info)}' "
        f"data-video='{'1' if video else ''}'>{pic}"
        f"<div><span class='tag {role}'>{_ROLE_LABEL.get(role, role)}</span>"
        f"{'<span class=tag>video</span>' if video else ''}</div>"
        f"<div>{html.escape(m['rel_path'])}</div>"
        f"<div class='muted'>{dims}{_human_bytes(m['size'] or 0)}</div>"
        f"<div>{eyes}</div>{_wb_line(m)}</button>"
    )


def _wb_gains(wb: dict) -> str:
    if not wb.get("gain_r") or not wb.get("gain_b"):
        return ""
    return f"red &times;{wb['gain_r']:.2f}, blue &times;{wb['gain_b']:.2f}"


def _wb_line(m: dict) -> str:
    """On a kept photo's own card: why it has no corrected version beside it."""
    wb = m.get("wb")
    if not wb or wb["changed"]:
        return ""
    return f"<div class='muted'>white balance: {html.escape(wb['note'] or 'unchanged')}</div>"


def _wb_card(m: dict) -> str:
    """The white-balance-corrected version of a kept photo, as its own card so it
    sits next to the original in the group and in the viewer's filmstrip."""
    esc = lambda v: html.escape(str(v), quote=True)  # noqa: E731
    wb = m["wb"]
    done = bool(wb["fixed"])
    gains = _wb_gains(wb)
    detail = " &middot; ".join(x for x in (gains, html.escape(wb["note"])) if x)
    status = (f"written by fix: {html.escape(wb['fixed'])}" if done
              else "preview only, run fix to write it")
    link = f"../{quote(wb['fixed'])}" if done else wb["view"]
    return (
        f"<button type='button' class='card wb' data-role='wb' "
        f"data-rolelabel='keep, white balance fixed' data-name='{esc(m['rel_path'])}' "
        f"data-thumb='{esc(wb['thumb'])}' data-view='{esc(wb['view'])}' "
        f"data-orig='{esc(link)}' data-origlabel='{'Open corrected file' if done else 'Open preview'}' "
        f"data-info='{esc(detail + ' &middot; ' + status)}' data-video=''>"
        f"<img loading='lazy' src='{esc(wb['thumb'])}' alt=''>"
        f"<div><span class='tag wb'>keep, white balance fixed</span></div>"
        f"<div>{html.escape(m['rel_path'])}</div>"
        f"<div class='muted'>{detail}</div><div class='muted'>{status}</div></button>"
    )


def _render_html(data: dict) -> str:
    s = data["summary"]
    kinds = [_group_kind(g) for g in data["groups"]]
    parts = [
        "<!doctype html><html><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        "<title>photofocus report</title>",
        f"<style>{_CSS}</style></head><body>",
        "<div class='bar'><div><h1>photofocus report</h1>",
        f"<p class='sub'>{s['total_files']} files &middot; {_human_bytes(s['total_bytes'])} &middot; "
        f"{s['groups']} groups &middot; "
        f"<b>{_human_bytes(s['reclaimable_bytes'])} would move to _dupes</b>"
        + (f" &middot; {s['undecided_groups']} groups undecided (run <code>pick</code>)"
           if s["undecided_groups"] else "") + "</p></div><div class='grow'></div>",
        f"<div><button class='on' data-filter='all'>All ({len(kinds)})</button> ",
    ]
    for kind, label in _KIND_LABEL.items():
        n = kinds.count(kind)
        if n:
            parts.append(f"<button data-filter='{kind}'>{label} ({n})</button> ")
    parts.append("</div><div><button id='gprev'>&uarr; Previous group</button> "
                 "<button id='gnext'>&darr; Next group</button></div></div><main>")
    parts.append("<p class='hint'>Click a photo to view it large and compare it with the rest of "
                 "its group. In the viewer: &larr; &rarr; step through photos, &uarr; &darr; "
                 "change group, click the photo to zoom, Esc to close. Green border = kept, "
                 "red = will move to _dupes.</p>")
    if data.get("wb_strength") is not None:
        parts.append("<p class='hint'>Purple border = the kept photo with its white balance "
                     "corrected. It sits right after the original, so &larr; &rarr; in the viewer "
                     "flips between the two. Previews show what <code>fix</code> would write "
                     f"at strength {data['wb_strength']:g}; originals are never changed.</p>")

    st = data.get("settings")
    if st:
        flagged = f"{len(st['flags'])} unusual" if st["flags"] else "nothing unusual"
        parts.append(f"<details{' open' if st['flags'] else ''}><summary>Camera settings "
                     f"({st['photos']} photos, {flagged})</summary>")
        if st["flags"]:
            parts.append("<table><tr><th>photos</th><th>unusual setting</th><th>first .. last file</th></tr>")
            for f in st["flags"]:
                span = f["first"] if f["count"] == 1 else f"{f['first']} .. {f['last']}"
                parts.append(f"<tr><td>{f['count']}</td><td>{html.escape(f['issue'])}</td>"
                             f"<td class='muted'>{html.escape(span)}</td></tr>")
            parts.append("</table>")
        parts.append("<table><tr><th>setting</th><th>values (photos)</th></tr>")
        for c in st["counts"]:
            vals = ", ".join(f"{html.escape(v['value'])} ({v['count']})" for v in c["values"][:10])
            parts.append(f"<tr><td>{html.escape(c['setting'])}</td><td>{vals}</td></tr>")
        parts.append("</table></details>")

    if not data["groups"]:
        parts.append("<p>No duplicate groups found.</p>")
    total = len(data["groups"])
    order = {"keeper": 0, "keep_both": 0, "undecided": 1, "move": 2}
    for n, (g, kind) in enumerate(zip(data["groups"], kinds), 1):
        g["members"].sort(key=lambda m: (m["file_kind"] == "video", order.get(m["role"], 3)))
        title = f"Group {n} of {total}"
        moves = sum(1 for m in g["members"] if m["role"] == "move")
        parts.append(
            f"<section class='grp' data-kind='{kind}' data-title='{title}'>"
            f"<h3>{title} &middot; {_KIND_LABEL.get(kind, kind)} &middot; "
            f"{len(g['members'])} files, {moves} to move</h3>"
            f"<div class='reason'>{html.escape(g['reason'] or '')}</div><div class='cards'>")
        for m in g["members"]:
            parts.append(_card(m))
            if m.get("wb") and m["wb"]["changed"]:
                parts.append(_wb_card(m))
        parts.append("</div></section>")

    if data.get("fixes"):
        parts.append(f"<details><summary>Colour-corrected copies ({len(data['fixes'])})</summary>")
        parts.append("<table><tr><th>original</th><th>corrected copy</th>"
                     "<th>red gain</th><th>blue gain</th><th>note</th></tr>")
        for x in data["fixes"]:
            gr = f"{x['gain_r']:.2f}" if x["gain_r"] else ""
            gb = f"{x['gain_b']:.2f}" if x["gain_b"] else ""
            parts.append(
                f"<tr><td>{html.escape(x['rel_path'])}</td>"
                f"<td><a href='../{html.escape(quote(x['out_path']))}'>{html.escape(x['out_path'])}</a></td>"
                f"<td>{gr}</td><td>{gb}</td><td>{html.escape(x['note'] or '')}</td></tr>")
        parts.append("</table></details>")

    parts.append(
        "</main><div id='lb'><div id='lbtop'><div id='lbcap' class='grow'></div>"
        "<a id='lborig' target='_blank' rel='noopener'></a>"
        "<button id='lbgprev' title='Previous group (up arrow)'>&uarr; Prev group</button>"
        "<button id='lbprev' title='Previous photo (left arrow)'>&larr; Photo</button>"
        "<button id='lbnext' title='Next photo (right arrow)'>Photo &rarr;</button>"
        "<button id='lbgnext' title='Next group (down arrow)'>Next group &darr;</button>"
        "<button id='lbclose'>Close (Esc)</button></div>"
        "<div id='lbstage'><img id='lbimg' alt=''><video id='lbvid' controls hidden></video></div><div id='lbstrip'></div></div>"
        f"<script>{_JS}</script></body></html>")
    return "".join(parts)


def write(conn, root: Path, wb_strength: float | None = 0.6, progress=None) -> dict:
    """Write report.html + manifest.json. Returns the manifest dict.

    Unless `wb_strength` is None, every kept photo in a group also gets a
    white-balance-corrected preview next to it."""
    data = collect(conn)
    out_dir = root / DB_DIRNAME
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(json.dumps(data, indent=2), encoding="utf-8")
    # Images are a rendering detail: made here, kept out of manifest.json. Each
    # member gets a card thumbnail and a large JPEG for the viewer, because
    # browsers can't display HEIC or RAW originals.
    for g in data["groups"]:
        for m in g["members"]:
            args = (root, m["file_id"], m["rel_path"], m["file_kind"], m["orientation"])
            m["thumb"] = imaging.thumb_rel(*args)
            m["view"] = (m["thumb"] if m["file_kind"] == "video"
                         else imaging.thumb_rel(*args, edge=VIEW_EDGE, folder="view"))
    data["wb_strength"] = wb_strength
    if wb_strength is not None:
        from photofocus import fix

        kept = {m["file_id"] for g in data["groups"] for m in g["members"]
                if m["role"] in ("keeper", "keep_both") and m["file_kind"] != "video"}
        previews = fix.preview(conn, root, kept, wb_strength, progress) if kept else {}
        for g in data["groups"]:
            for m in g["members"]:
                if m["role"] in ("keeper", "keep_both"):
                    m["wb"] = previews.get(m["file_id"])
    (out_dir / "report.html").write_text(_render_html(data), encoding="utf-8")
    return data
