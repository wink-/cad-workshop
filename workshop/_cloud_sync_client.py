"""Minimal Supabase REST/Auth/Storage HTTPS client with strict redirect guards."""

from __future__ import annotations

import re
from contextlib import ExitStack
from urllib import error as _unused_err  # keep urllib importable via _cs

from . import cloud_sync as _cs

MAX_CONFIG_BYTES = _cs.MAX_CONFIG_BYTES
_sha256_bytes = _cs._sha256_bytes
validate_user_id = _cs.validate_user_id

class _NoCrossOriginRedirect(_cs.urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _cs.urllib.error.HTTPError(
            req.full_url, code, f"Unexpected HTTP redirect ({code})", headers, fp
        )


class _SupabaseClient:
    """Minimal stdlib-only Supabase PostgREST + Storage HTTP client."""

    def __init__(self, url: str, anon_key: str, user_id: str, token: str):
        self.url = _cs.validate_supabase_url(url)
        self.anon_key = _cs.validate_anon_key(anon_key)
        self.user_id = validate_user_id(user_id)
        self.token = _cs.validate_token(token)
        self._opener = _cs.urllib.request.build_opener(_NoCrossOriginRedirect())

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "apikey": self.anon_key,
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/_cs.json",
            "User-Agent": "CAD-Workshop-CloudSync/1.0",
        }
        if extra:
            headers.update(extra)
        return headers

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
        expect_json: bool = True,
    ):
        req = _cs.urllib.request.Request(
            f"{self.url}{path}",
            data=body,
            headers=self._headers(headers),
            method=method,
        )
        try:
            with self._opener.open(req, timeout=_cs.HTTP_TIMEOUT_SECONDS) as resp:
                raw = resp.read(_cs.MAX_PACKET_BYTES + 1)
                if len(raw) > _cs.MAX_PACKET_BYTES:
                    raise _cs.CloudSyncError("Remote response exceeds maximum allowed size.")
                if not expect_json:
                    return raw
                if not raw:
                    return None
                return _cs.json.loads(raw.decode("utf-8"))
        except _cs.urllib.error.HTTPError as exc:
            detail = ""
            try:
                err_bytes = exc.read(4096)
                detail_text = err_bytes.decode("utf-8", errors="replace").strip()
                try:
                    parsed = _cs.json.loads(detail_text)
                    if isinstance(parsed, dict):
                        detail = str(
                            parsed.get("message")
                            or parsed.get("error_description")
                            or parsed.get("error")
                            or parsed.get("hint")
                            or ""
                        )
                except ValueError:
                    detail = detail_text[:200]
            except OSError:
                pass
            if exc.code in (503, 540) or (
                exc.code in (502, 504) and "pause" in detail.lower()
            ):
                raise _cs.CloudSyncPausedError(exc.code, detail) from None
            if exc.code in (401, 403):
                raise _cs.CloudSyncAuthError(
                    f"Supabase authentication failed (HTTP {exc.code}). "
                    "Re-authenticate with 'cad cloud-sync init' or update CAD_SUPABASE_TOKEN.",
                    http_status=exc.code,
                ) from None
            raise _cs.CloudSyncError(
                f"Supabase request failed (HTTP {exc.code}): {detail or exc.reason}"
            ) from None
        except _cs.urllib.error.URLError as exc:
            raise _cs.CloudSyncOfflineError(str(exc.reason)) from None
        except (TimeoutError, ConnectionError, OSError) as exc:
            raise _cs.CloudSyncOfflineError(str(exc) or type(exc).__name__) from None

    def fetch_projects(self, project_name: str | None = None) -> dict[str, dict]:
        query = f"/rest/v1/cad_projects?select=*&user_id=eq.{_cs.urllib.parse.quote(self.user_id, safe='')}"
        if project_name is not None:
            query += f"&project_name=eq.{_cs.urllib.parse.quote(project_name, safe='')}"
        rows = self._request("GET", query) or []
        return {row["project_name"]: row for row in rows}

    def upsert_projects(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = _cs.json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_projects?on_conflict=user_id,project_name",
            body=body,
            headers={
                "Content-Type": "application/_cs.json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )

    def fetch_catalog_events(self) -> list[dict]:
        query = (
            "/rest/v1/cad_catalog_events?select=*"
            f"&user_id=eq.{_cs.urllib.parse.quote(self.user_id, safe='')}"
            "&order=created_at.asc,event_id.asc"
        )
        return self._request("GET", query) or []

    def upsert_catalog_events(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = _cs.json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_catalog_events?on_conflict=user_id,event_id",
            body=body,
            headers={
                "Content-Type": "application/_cs.json",
                "Prefer": "resolution=ignore-duplicates,return=minimal",
            },
        )

    def delete_catalog_events(self, event_ids: list[str]) -> None:
        if not event_ids:
            return
        uid = _cs.urllib.parse.quote(self.user_id, safe="")
        for chunk_start in range(0, len(event_ids), 50):
            chunk = event_ids[chunk_start : chunk_start + 50]
            joined = ",".join(_cs.urllib.parse.quote(eid, safe=":") for eid in chunk)
            self._request(
                "DELETE",
                f"/rest/v1/cad_catalog_events?user_id=eq.{uid}&event_id=in.({joined})",
            )

    def fetch_arsenal_items(self) -> dict[str, dict]:
        query = (
            "/rest/v1/cad_arsenal_items?select=*"
            f"&user_id=eq.{_cs.urllib.parse.quote(self.user_id, safe='')}"
        )
        rows = self._request("GET", query) or []
        return {row["item_id"]: row for row in rows}

    def upsert_arsenal_items(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = _cs.json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_arsenal_items?on_conflict=user_id,item_id",
            body=body,
            headers={
                "Content-Type": "application/_cs.json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )

    def fetch_packets(self, project_name: str | None = None) -> list[dict]:
        query = f"/rest/v1/cad_packets?select=*&user_id=eq.{_cs.urllib.parse.quote(self.user_id, safe='')}"
        if project_name is not None:
            query += f"&project_name=eq.{_cs.urllib.parse.quote(project_name, safe='')}"
        return self._request("GET", query) or []

    def upsert_packets(self, rows: list[dict]) -> None:
        if not rows:
            return
        body = _cs.json.dumps(rows, allow_nan=False).encode("utf-8")
        self._request(
            "POST",
            "/rest/v1/cad_packets?on_conflict=user_id,project_name,packet_key",
            body=body,
            headers={
                "Content-Type": "application/_cs.json",
                "Prefer": "resolution=merge-duplicates,return=minimal",
            },
        )

    def upload_blob(self, sha256: str, data: bytes, content_type: str) -> None:
        uid = _cs.urllib.parse.quote(self.user_id, safe="")
        digest = _cs.urllib.parse.quote(sha256, safe="")
        self._request(
            "POST",
            f"/storage/v1/object/{_cs.BUCKET_NAME}/{uid}/blobs/{digest}",
            body=data,
            headers={
                "Content-Type": content_type,
                "x-upsert": "true",
            },
        )

    def download_blob(self, sha256: str) -> bytes:
        uid = _cs.urllib.parse.quote(self.user_id, safe="")
        digest = _cs.urllib.parse.quote(sha256, safe="")
        data = self._request(
            "GET",
            f"/storage/v1/object/{_cs.BUCKET_NAME}/{uid}/blobs/{digest}",
            headers={"Accept": "application/octet-stream"},
            expect_json=False,
        )
        assert isinstance(data, bytes)
        actual = _sha256_bytes(data)
        if actual != sha256:
            raise _cs.CloudSyncError(
                f"Downloaded packet blob failed SHA-256 verification (expected {sha256[:12]}, got {actual[:12]})."
            )
        return data


def _password_login(url: str, anon_key: str, email: str, password: str) -> tuple[str, str]:
    url = _cs.validate_supabase_url(url)
    anon_key = _cs.validate_anon_key(anon_key)
    body = _cs.json.dumps({"email": email, "password": password}).encode("utf-8")
    req = _cs.urllib.request.Request(
        f"{url}/auth/v1/token?grant_type=password",
        data=body,
        headers={
            "apikey": anon_key,
            "Content-Type": "application/_cs.json",
            "Accept": "application/_cs.json",
            "User-Agent": "CAD-Workshop-CloudSync/1.0",
        },
        method="POST",
    )
    opener = _cs.urllib.request.build_opener(_NoCrossOriginRedirect())
    try:
        with opener.open(req, timeout=_cs.HTTP_TIMEOUT_SECONDS) as resp:
            payload = _cs.json.loads(resp.read(MAX_CONFIG_BYTES).decode("utf-8"))
    except _cs.urllib.error.HTTPError as exc:
        if exc.code in (503, 540):
            raise _cs.CloudSyncPausedError(exc.code) from None
        raise _cs.CloudSyncAuthError(
            f"Supabase login failed (HTTP {exc.code}).", http_status=exc.code
        ) from None
    except _cs.urllib.error.URLError as exc:
        raise _cs.CloudSyncOfflineError(str(exc.reason)) from None
    except (TimeoutError, ConnectionError, OSError) as exc:
        raise _cs.CloudSyncOfflineError(str(exc) or type(exc).__name__) from None
    token = _cs.validate_token(payload.get("access_token", ""))
    user_id = validate_user_id((payload.get("user") or {}).get("id", ""))
    return token, user_id


def _lookup_user_id(url: str, anon_key: str, token: str) -> str:
    url = _cs.validate_supabase_url(url)
    anon_key = _cs.validate_anon_key(anon_key)
    token = _cs.validate_token(token)
    req = _cs.urllib.request.Request(
        f"{url}/auth/v1/user",
        headers={
            "apikey": anon_key,
            "Authorization": f"Bearer {token}",
            "Accept": "application/_cs.json",
            "User-Agent": "CAD-Workshop-CloudSync/1.0",
        },
        method="GET",
    )
    opener = _cs.urllib.request.build_opener(_NoCrossOriginRedirect())
    try:
        with opener.open(req, timeout=_cs.HTTP_TIMEOUT_SECONDS) as resp:
            payload = _cs.json.loads(resp.read(MAX_CONFIG_BYTES).decode("utf-8"))
    except _cs.urllib.error.HTTPError as exc:
        if exc.code in (503, 540):
            raise _cs.CloudSyncPausedError(exc.code) from None
        raise _cs.CloudSyncAuthError(
            f"Could not verify Supabase user (HTTP {exc.code}).", http_status=exc.code
        ) from None
    except _cs.urllib.error.URLError as exc:
        raise _cs.CloudSyncOfflineError(str(exc.reason)) from None
    except (TimeoutError, ConnectionError, OSError) as exc:
        raise _cs.CloudSyncOfflineError(str(exc) or type(exc).__name__) from None
    return validate_user_id(payload.get("id", ""))

