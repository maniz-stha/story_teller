import json
import os
from pathlib import Path
from urllib.parse import urlencode, urlparse

import httpx

from .config import local_secret

SCOPE = "https://www.googleapis.com/auth/youtube.upload"
REDIRECT = "http://127.0.0.1:8765/api/v1/youtube/callback"


def credentials() -> tuple[str, str]:
    client_id = local_secret("YOUTUBE_CLIENT_ID")
    client_secret = local_secret("YOUTUBE_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise ValueError("Set YOUTUBE_CLIENT_ID and YOUTUBE_CLIENT_SECRET in .env or the server environment")
    return client_id, client_secret


def authorization_url(state: str) -> str:
    client_id, _ = credentials()
    return "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
        "client_id": client_id, "redirect_uri": REDIRECT, "response_type": "code",
        "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state,
    })


def token_path(root: Path) -> Path:
    return root / "youtube-token.json"


def save_refresh_token(root: Path, code: str) -> None:
    client_id, client_secret = credentials()
    with httpx.Client(timeout=30) as client:
        response = client.post("https://oauth2.googleapis.com/token", data={
            "client_id": client_id, "client_secret": client_secret, "code": code,
            "grant_type": "authorization_code", "redirect_uri": REDIRECT,
        })
        response.raise_for_status()
        refresh_token = response.json().get("refresh_token")
    if not refresh_token:
        raise ValueError("Google did not issue a refresh token; reconnect and grant access")
    path = token_path(root)
    temporary = path.with_suffix(".tmp")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as stream:
        json.dump({"refresh_token": refresh_token}, stream)
    temporary.chmod(0o600)
    temporary.replace(path)


def access_token(root: Path) -> str:
    client_id, client_secret = credentials()
    refresh_token = json.loads(token_path(root).read_text())["refresh_token"]
    with httpx.Client(timeout=30) as client:
        response = client.post("https://oauth2.googleapis.com/token", data={
            "client_id": client_id, "client_secret": client_secret,
            "refresh_token": refresh_token, "grant_type": "refresh_token",
        })
        response.raise_for_status()
        return response.json()["access_token"]


def _session_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != "www.googleapis.com" or not parsed.path.startswith("/upload/youtube/v3/videos"):
        raise ValueError("Unexpected YouTube upload URL")
    return url


def start_upload(root: Path, path: Path, title: str, description: str, privacy: str) -> str:
    token = access_token(root)
    size = path.stat().st_size
    with httpx.Client(timeout=30) as client:
        response = client.post(
            "https://www.googleapis.com/upload/youtube/v3/videos",
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Type": "video/mp4",
                     "X-Upload-Content-Length": str(size)},
            json={"snippet": {"title": title, "description": description},
                  "status": {"privacyStatus": privacy}},
        )
        response.raise_for_status()
        return _session_url(response.headers["Location"])


def finish_upload(root: Path, path: Path, session: str) -> str | None:
    token = access_token(root)
    size = path.stat().st_size
    session = _session_url(session)
    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(timeout=httpx.Timeout(30, write=600)) as client:
        status = client.put(session, headers={**headers, "Content-Range": f"bytes */{size}", "Content-Length": "0"})
        if status.status_code in (200, 201):
            return status.json()["id"]
        if status.status_code != 308:
            status.raise_for_status()
            raise ValueError("Upload status could not be determined")
        received_range = status.headers.get("Range")
        uploaded = int(received_range.rsplit("-", 1)[-1]) + 1 if received_range else 0
        if uploaded >= size:
            raise ValueError("YouTube has all bytes but has not confirmed the video; retry later")
        with path.open("rb") as stream:
            stream.seek(uploaded)
            response = client.put(session, headers={**headers, "Content-Type": "video/mp4",
                "Content-Length": str(size - uploaded), "Content-Range": f"bytes {uploaded}-{size - 1}/{size}"},
                content=stream)
        if response.status_code in (200, 201):
            return response.json()["id"]
        if response.status_code == 308:
            return None
        response.raise_for_status()
        raise ValueError("YouTube did not confirm the upload")
