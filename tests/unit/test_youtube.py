from pathlib import Path

import httpx

from story_teller import config, youtube


def test_youtube_credentials_read_project_dotenv_and_environment_wins(tmp_path: Path, monkeypatch):
    dotenv = tmp_path / ".env"
    dotenv.write_text("YOUTUBE_CLIENT_ID='from-file'\nYOUTUBE_CLIENT_SECRET=from-file-secret\n")
    monkeypatch.setattr(config, "PROJECT_ENV", dotenv)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("YOUTUBE_CLIENT_ID", raising=False)
    monkeypatch.delenv("YOUTUBE_CLIENT_SECRET", raising=False)
    assert youtube.credentials() == ("from-file", "from-file-secret")
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "from-environment")
    assert youtube.credentials() == ("from-environment", "from-file-secret")


def test_resumes_from_reported_byte_without_reuploading_prefix(tmp_path: Path, monkeypatch):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"abcdefghij")
    monkeypatch.setattr(youtube, "access_token", lambda root: "token")
    requests = []

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            assert request.headers["content-range"] == "bytes */10"
            return httpx.Response(308, headers={"Range": "bytes=0-3"})
        assert request.headers["content-range"] == "bytes 4-9/10"
        assert request.content == b"efghij"
        return httpx.Response(201, json={"id": "youtube-id"})

    client = httpx.Client
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(youtube.httpx, "Client", lambda **kwargs: client(transport=transport))
    session = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test"
    assert youtube.finish_upload(tmp_path, video, session) == "youtube-id"
    assert len(requests) == 2


def test_resumes_from_zero_when_youtube_omits_range(tmp_path: Path, monkeypatch):
    video = tmp_path / "video.mp4"
    video.write_bytes(b"abcdefghij")
    monkeypatch.setattr(youtube, "access_token", lambda root: "token")
    requests = []

    def respond(request):
        requests.append(request)
        if len(requests) == 1:
            return httpx.Response(308)
        assert request.headers["content-range"] == "bytes 0-9/10"
        assert request.content == b"abcdefghij"
        return httpx.Response(201, json={"id": "youtube-id"})

    client = httpx.Client
    transport = httpx.MockTransport(respond)
    monkeypatch.setattr(youtube.httpx, "Client", lambda **kwargs: client(transport=transport))
    session = "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test"
    assert youtube.finish_upload(tmp_path, video, session) == "youtube-id"
