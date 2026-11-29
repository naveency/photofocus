"""Keeping a secret (an access key, a sign-in token) on this computer.

On Windows the text is encrypted with the Data Protection API, tied to the
signed-in Windows user: the stored form is useless on another computer or to
another user of this one. Elsewhere there is no equivalent without extra
software, so the text is only encoded and the file holding it is made readable
by its owner alone (see destinations.py)."""

from __future__ import annotations

import base64
import sys


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    buf = ctypes.create_string_buffer(data, len(data))
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    out = Blob()
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(out)):
        raise OSError("Windows could not " + ("protect" if protect else "read back") + " the secret")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(out.pbData, ctypes.c_void_p))


def protect(text: str) -> str:
    raw = text.encode("utf-8")
    if sys.platform == "win32":
        return "dpapi:" + base64.b64encode(_dpapi(raw, True)).decode("ascii")
    return "plain:" + base64.b64encode(raw).decode("ascii")


def reveal(stored: str) -> str:
    kind, _, body = (stored or "").partition(":")
    if not body:
        return ""
    raw = base64.b64decode(body)
    if kind == "dpapi":
        raw = _dpapi(raw, False)
    return raw.decode("utf-8")
