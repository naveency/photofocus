"""Upload destinations: the places finished photos can be sent to.

A destination belongs to the app, not to a photo folder: it is set up once and
used for any folder. The list is kept in the app's own data folder
(destinations.json), with every secret stored through vault.py. Nothing about
any photo folder is written here; what has been uploaded from a folder is
recorded in that folder's own index (upload.py).

Kinds:
  folder   another folder: an external drive, a network share, a synced folder
  s3       Amazon S3, or any service that speaks the same protocol
  gphotos  Google Photos, through a Google sign-in the user sets up"""

from __future__ import annotations

import json
import os
import threading
import uuid

from photofocus import runtime, vault

# kind -> (label, settings fields, secret fields). A field is (key, label, required).
KINDS = {
    "folder": ("A folder or drive", [("path", "Folder", True)], []),
    "s3": ("Amazon S3 or compatible",
           [("bucket", "Bucket", True), ("region", "Region", True),
            ("endpoint", "Endpoint (leave empty for Amazon)", False),
            ("prefix", "Folder inside the bucket (optional)", False),
            ("access_key", "Access key ID", True)],
           [("secret_key", "Secret access key", True)]),
    "gphotos": ("Google Photos",
                [("client_id", "OAuth client ID", True)],
                [("client_secret", "OAuth client secret", True)]),
}
_HIDDEN_SECRETS = {"gphotos": ["refresh_token"]}   # set by signing in, never typed
_lock = threading.Lock()


def _file():
    return runtime.home() / "destinations.json"


def _load() -> list[dict]:
    try:
        return json.loads(_file().read_text(encoding="utf-8")).get("destinations", [])
    except (OSError, ValueError):
        return []


def _store(items: list[dict]) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"destinations": items}, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, path)


def _public(d: dict) -> dict:
    """What the app may see: everything but the secrets themselves."""
    secrets = d.get("secrets", {})
    return {"id": d["id"], "kind": d["kind"], "name": d["name"], "settings": d.get("settings", {}),
            "has": sorted(k for k, v in secrets.items() if v),
            "connected": d["kind"] != "gphotos" or bool(secrets.get("refresh_token"))}


def schema() -> dict:
    return {k: {"label": label,
                "settings": [{"key": a, "label": b, "required": c} for a, b, c in settings],
                "secrets": [{"key": a, "label": b, "required": c} for a, b, c in secrets]}
            for k, (label, settings, secrets) in KINDS.items()}


def listing() -> list[dict]:
    with _lock:
        return [_public(d) for d in _load()]


def get(dest_id: str) -> dict | None:
    """One destination with its secrets readable, for the code that uploads."""
    with _lock:
        for d in _load():
            if d["id"] == dest_id:
                out = dict(_public(d))
                out["secrets"] = {k: vault.reveal(v) for k, v in d.get("secrets", {}).items() if v}
                return out
    return None


def save(data: dict) -> dict:
    """Add a destination, or change one. A secret left empty keeps its stored
    value, so the app never has to be shown a secret to keep it."""
    kind = str(data.get("kind") or "")
    if kind not in KINDS:
        raise ValueError("unknown kind of destination")
    _label, fields, secret_fields = KINDS[kind]
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("give the destination a name")
    given = data.get("settings") or {}
    settings = {key: str(given.get(key) or "").strip() for key, _l, _r in fields}
    for key, label, required in fields:
        if required and not settings[key]:
            raise ValueError(f"{label} is needed")
    with _lock:
        items = _load()
        old = next((d for d in items if d["id"] == data.get("id")), None)
        secrets = dict(old.get("secrets", {})) if old else {}
        if old and old["kind"] != kind:
            raise ValueError("the kind of a destination cannot be changed; add a new one")
        for key, label, required in secret_fields:
            value = str((data.get("secrets") or {}).get(key) or "")
            if value:
                secrets[key] = vault.protect(value)
            elif required and not secrets.get(key):
                raise ValueError(f"{label} is needed")
        # A different Google client means the old sign-in no longer applies.
        if old and kind == "gphotos" and old["settings"].get("client_id") != settings["client_id"]:
            secrets.pop("refresh_token", None)
        new = {"id": old["id"] if old else uuid.uuid4().hex[:10], "kind": kind, "name": name,
               "settings": settings, "secrets": secrets}
        items = [new if d["id"] == new["id"] else d for d in items] if old else items + [new]
        _store(items)
        return _public(new)


def set_secret(dest_id: str, key: str, value: str) -> None:
    with _lock:
        items = _load()
        for d in items:
            if d["id"] == dest_id:
                d.setdefault("secrets", {})[key] = vault.protect(value) if value else ""
        _store(items)


def remove(dest_id: str) -> None:
    with _lock:
        _store([d for d in _load() if d["id"] != dest_id])
