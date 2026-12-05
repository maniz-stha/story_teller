import json
from pathlib import Path

from fastapi.testclient import TestClient

from story_teller.app import create_app
from story_teller.service import connect, create_run


def test_youtube_publish_requires_approval_and_does_not_duplicate(tmp_path: Path, monkeypatch):
    with connect(tmp_path) as conn:
        conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('c','clips/c.mp4','sha',10,320,240)")
        conn.commit()
        run_id = create_run(conn, {}, 1)
        revision_id = conn.execute("SELECT current_revision_id FROM runs WHERE id=?", (run_id,)).fetchone()[0]
        (tmp_path / "video.mp4").write_bytes(b"video")
        conn.execute("UPDATE revisions SET video_path='video.mp4',posting_copy_json=? WHERE id=?", (json.dumps({
            "title": "Story title", "caption": "A story caption", "hashtags": ["#story"]}), revision_id))
        conn.execute("UPDATE runs SET status='awaiting_review' WHERE id=?", (run_id,))
        conn.commit()
    client = TestClient(create_app(tmp_path))
    route = f"/api/v1/runs/{run_id}/publish/youtube"
    body = {"revision_no": 1}
    assert client.post(route, json=body).status_code == 409
    assert client.post(f"/api/v1/runs/{run_id}/approve", json={"revision_no": 1}).status_code == 200
    monkeypatch.setattr("story_teller.youtube.token_path", lambda root: tmp_path / "token.json")
    (tmp_path / "token.json").write_text("{}")
    calls = []
    def start(root, path, title, description, privacy):
        calls.append((title, description, privacy))
        return "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test"
    monkeypatch.setattr("story_teller.youtube.start_upload", start)
    monkeypatch.setattr("story_teller.youtube.finish_upload", lambda root, path, session: "video123")
    first = client.post(route, json=body)
    assert first.status_code == 200
    assert first.json() == {"status": "published", "url": "https://www.youtube.com/watch?v=video123"}
    assert calls == [("[Full-Story] Story title", "A story caption #story", "public")]
    assert client.post(route, json=body).json() == first.json()
    assert len(calls) == 1
    assert client.get(f"/api/v1/runs/{run_id}/revisions/1").json()["youtube_publication"]["status"] == "published"


def test_youtube_upload_resumes_same_session(tmp_path: Path, monkeypatch):
    with connect(tmp_path) as conn:
        conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('c','clips/c.mp4','sha',10,320,240)")
        conn.commit()
        run_id = create_run(conn, {}, 1)
        revision_id = conn.execute("SELECT current_revision_id FROM runs WHERE id=?", (run_id,)).fetchone()[0]
        (tmp_path / "video.mp4").write_bytes(b"video")
        conn.execute("UPDATE revisions SET video_path='video.mp4' WHERE id=?", (revision_id,))
        conn.execute("UPDATE runs SET status='approved',approved_revision_id=? WHERE id=?", (revision_id, run_id))
        conn.execute("INSERT INTO publications(revision_id,privacy,status,session_url) VALUES(?,?,'uploading',?)", (revision_id, "unlisted", "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=test"))
        conn.commit()
    monkeypatch.setattr("story_teller.youtube.finish_upload", lambda root, path, session: "resumed123")
    client = TestClient(create_app(tmp_path))
    route = f"/api/v1/runs/{run_id}/publish/youtube"
    assert client.post(route, json={"revision_no": 1, "privacy": "public"}).status_code == 409
    assert client.post(route, json={"revision_no": 1, "privacy": "unlisted"}).json()["url"].endswith("resumed123")


def test_youtube_connect_checks_oauth_state(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_CLIENT_ID", "client-id")
    monkeypatch.setenv("YOUTUBE_CLIENT_SECRET", "client-secret")
    client = TestClient(create_app(tmp_path))
    assert client.get("/api/v1/youtube/status").json() == {"configured": True, "connected": False}
    assert client.get("/api/v1/youtube/callback?state=wrong&code=abc").status_code == 400
    response = client.get("/api/v1/youtube/connect", follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"].startswith("https://accounts.google.com/o/oauth2/v2/auth?")
