"""A small S3 client: just what uploading needs, with nothing but the standard
library. Works with Amazon S3 and with services that speak the same protocol
(Backblaze B2, Cloudflare R2, Wasabi, MinIO) when given their endpoint.

Requests are signed with AWS Signature Version 4. The body is sent as
UNSIGNED-PAYLOAD, which S3 accepts: the file is streamed from disk and never
read into memory to be hashed first; over HTTPS the transport protects it."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import http.client
import re
import ssl
from pathlib import Path
from urllib.parse import quote, urlsplit

SINGLE_MAX = 64 * 1024 * 1024     # larger files go up in parts
PART = 32 * 1024 * 1024
_EMPTY = hashlib.sha256(b"").hexdigest()


class S3Error(Exception):
    pass


def _q(text: str, safe: str = "") -> str:
    return quote(text, safe="-_.~" + safe)


def signature(secret_key: str, region: str, method: str, path: str, query: dict, headers: dict,
              payload_hash: str, amz_date: str) -> tuple[str, str]:
    """(signature, signed header names) for one request. `headers` must hold
    every header to be signed, including host and x-amz-date."""
    date = amz_date[:8]
    signed = sorted(k.lower() for k in headers)
    canonical_headers = "".join(f"{k}:{' '.join(str(headers[h]).split())}\n"
                                for k in signed for h in headers if h.lower() == k)
    canonical_query = "&".join(f"{_q(k)}={_q(str(v))}" for k, v in sorted(query.items()))
    canonical = "\n".join([method, _q(path, "/"), canonical_query, canonical_headers,
                           ";".join(signed), payload_hash])
    scope = f"{date}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope,
                         hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + secret_key).encode()
    for part in (date, region, "s3", "aws4_request"):
        key = hmac.new(key, part.encode(), hashlib.sha256).digest()
    return hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest(), ";".join(signed)


class S3:
    def __init__(self, bucket: str, region: str, access_key: str, secret_key: str,
                 endpoint: str = "", prefix: str = ""):
        self.bucket, self.region = bucket, region or "us-east-1"
        self.access_key, self.secret_key = access_key, secret_key
        self.prefix = prefix.strip("/")
        if endpoint:
            u = urlsplit(endpoint if "://" in endpoint else "https://" + endpoint)
            self.secure, self.host, self.base = u.scheme != "http", u.netloc, f"/{bucket}"
        elif "." in bucket:   # a dotted name breaks the certificate of the bucket's own host
            self.secure, self.host, self.base = True, f"s3.{self.region}.amazonaws.com", f"/{bucket}"
        else:
            self.secure, self.host, self.base = True, f"{bucket}.s3.{self.region}.amazonaws.com", ""

    def key(self, rel: str) -> str:
        return f"{self.prefix}/{rel}" if self.prefix else rel

    def _request(self, method: str, key: str = "", query: dict | None = None, body=None,
                 length: int = 0, headers: dict | None = None, timeout: float = 300):
        path = self.base + ("/" + key if key else "") or "/"
        query = query or {}
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        payload = _EMPTY if body is None else "UNSIGNED-PAYLOAD"
        sign = {"host": self.host, "x-amz-date": now, "x-amz-content-sha256": payload}
        sig, names = signature(self.secret_key, self.region, method, path, query, sign, payload, now)
        send = dict(headers or {})
        send.update(sign)
        send["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={self.access_key}/{now[:8]}/{self.region}"
                                 f"/s3/aws4_request, SignedHeaders={names}, Signature={sig}")
        send["Content-Length"] = str(length)
        url = _q(path, "/") + ("?" + "&".join(f"{_q(k)}={_q(str(v))}" for k, v in sorted(query.items()))
                               if query else "")
        conn = (http.client.HTTPSConnection(self.host, timeout=timeout, context=ssl.create_default_context())
                if self.secure else http.client.HTTPConnection(self.host, timeout=timeout))
        try:
            conn.request(method, url, body=body, headers=send)
            res = conn.getresponse()
            data = res.read()
            return res.status, {k.lower(): v for k, v in res.getheaders()}, data
        except (OSError, http.client.HTTPException) as e:
            raise S3Error(f"could not reach {self.host}: {e}") from e
        finally:
            conn.close()

    @staticmethod
    def _fail(status: int, data: bytes, doing: str) -> S3Error:
        text = data.decode("utf-8", "replace")
        code = re.search(r"<Code>([^<]+)</Code>", text)
        message = re.search(r"<Message>([^<]+)</Message>", text)
        plain = {
            "InvalidAccessKeyId": "the access key ID is not known to the service",
            "SignatureDoesNotMatch": "the secret access key does not match the access key ID",
            "AccessDenied": "this key is not allowed to do that on this bucket",
            "NoSuchBucket": "there is no bucket with that name",
            "PermanentRedirect": "the bucket is in a different region",
            "AuthorizationHeaderMalformed": "the region does not match the bucket's region",
        }.get(code.group(1) if code else "")
        detail = plain or (message.group(1) if message else f"HTTP {status}")
        return S3Error(f"{doing} failed: {detail}")

    def check(self) -> None:
        """Raise unless the bucket can be reached and listed with these keys."""
        status, _h, data = self._request("GET", query={"list-type": "2", "max-keys": "1"}, timeout=30)
        if status != 200:
            raise self._fail(status, data, "Reaching the bucket")

    def size(self, key: str) -> int | None:
        """Size of the object, or None if there is none with that key."""
        status, headers, data = self._request("HEAD", key, timeout=60)
        if status == 404:
            return None
        if status != 200:
            raise self._fail(status, data, "Looking up a file")
        return int(headers.get("content-length", -1))

    def put(self, key: str, path: Path, content_type: str = "application/octet-stream", tick=None) -> None:
        """Upload one file. `tick(bytes_sent)` is called as it goes."""
        total = path.stat().st_size
        if total <= SINGLE_MAX:
            with open(path, "rb") as f:
                status, _h, data = self._request("PUT", key, body=f, length=total,
                                                 headers={"Content-Type": content_type})
            if status != 200:
                raise self._fail(status, data, "Uploading")
            if tick:
                tick(total)
            return
        status, _h, data = self._request("POST", key, query={"uploads": ""},
                                         headers={"Content-Type": content_type})
        found = re.search(rb"<UploadId>([^<]+)</UploadId>", data)
        if status != 200 or not found:
            raise self._fail(status, data, "Starting a large upload")
        upload_id, parts, sent = found.group(1).decode(), [], 0
        try:
            with open(path, "rb") as f:
                number = 1
                while sent < total:
                    chunk = f.read(PART)
                    status, headers, data = self._request(
                        "PUT", key, query={"partNumber": str(number), "uploadId": upload_id},
                        body=chunk, length=len(chunk))
                    if status != 200:
                        raise self._fail(status, data, "Uploading part of a large file")
                    parts.append((number, headers.get("etag", "")))
                    sent += len(chunk)
                    number += 1
                    if tick:
                        tick(sent)
            xml = ("<CompleteMultipartUpload>" + "".join(
                f"<Part><PartNumber>{n}</PartNumber><ETag>{etag}</ETag></Part>" for n, etag in parts)
                + "</CompleteMultipartUpload>").encode()
            status, _h, data = self._request("POST", key, query={"uploadId": upload_id},
                                             body=xml, length=len(xml))
            if status != 200 or b"<Error>" in data:
                raise self._fail(status, data, "Finishing a large upload")
        except BaseException:
            # Leave no half-uploaded parts behind (they are charged for).
            try:
                self._request("DELETE", key, query={"uploadId": upload_id}, timeout=60)
            except S3Error:
                pass
            raise
