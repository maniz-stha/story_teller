import hashlib
import subprocess

from fastapi.testclient import TestClient

from story_teller.app import create_app
from story_teller.service import connect, create_run
from story_teller.speech import audio_duration
from story_teller.split_export import process_next_split
from story_teller.worker import recover_interrupted


def test_split_and_download_with_custom_times(tmp_path):
    client = TestClient(create_app(tmp_path))
    with connect(tmp_path) as conn:
        conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('c','clip','sha',1,320,240)")
        run_id = create_run(conn, {}, 1)
        conn.execute("UPDATE revisions SET video_path='approved.mp4',model_info_json=? WHERE run_id=?",
                     ('{"story_title":"A surprise"}', run_id))
    url = f"/api/v1/runs/{run_id}"
    splits = f"{url}/revisions/1/splits"
    cuts = {"cuts_ms": [1267, 3500]}
    assert client.post(splits, json=cuts).status_code == 409
    source = tmp_path / "approved.mp4"
    subprocess.run([
        "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=128x192:r=30:d=5",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=5", "-c:v", "libx264", "-c:a", "aac", str(source),
    ], check=True)
    original = hashlib.sha256(source.read_bytes()).digest()
    with connect(tmp_path) as conn:
        conn.execute("UPDATE runs SET status='approved',approved_revision_id=current_revision_id WHERE id=?", (run_id,))
    for invalid in ([], [0], [5000], [2000, 1900], [1000, 1000], ["500"], [-1]):
        assert client.post(splits, json={"cuts_ms": invalid}).status_code == 422
    response = client.post(splits, json=cuts)
    assert response.status_code == 202
    export_id = response.json()["id"]
    part_url = f"{splits}/{export_id}/parts"
    assert client.get(f"{part_url}/1").status_code == 404
    assert client.post(splits, json=cuts).json()["id"] == export_id
    assert client.post(splits, json={"cuts_ms": [2000]}).status_code == 409
    with connect(tmp_path) as conn:
        assert process_next_split(conn, tmp_path)
    completed = client.get(url).json()["split_export"]
    assert completed["status"] == "complete"
    assert completed["cuts_ms"] == cuts["cuts_ms"]
    for i, duration in enumerate([1.267, 2.233, 1.5], 1):
        response = client.get(f"{part_url}/{i}")
        assert response.status_code == 200
        assert f"A%20surprise%20-%20Part%20{i}.mp4" in response.headers["content-disposition"]
        part = tmp_path / f"download-{i}.mp4"
        part.write_bytes(response.content)
        assert abs(audio_duration(part) - duration) <= .05
    assert client.get(f"{part_url}/4").status_code == 404
    assert hashlib.sha256(client.get(f"{url}/video?download=true").content).digest() == original
    assert client.post(splits, json=cuts).json()["id"] == export_id


def test_split_failure_is_retryable_and_cannot_publish_partial_files(tmp_path, monkeypatch):
    client = TestClient(create_app(tmp_path))
    with connect(tmp_path) as conn:
        conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('c','clip','sha',1,320,240)")
        run_id = create_run(conn, {}, 1)
        (tmp_path / "source.mp4").touch()
        conn.execute("UPDATE revisions SET video_path='source.mp4' WHERE run_id=?", (run_id,))
        conn.execute("UPDATE runs SET approved_revision_id=current_revision_id,status='approved' WHERE id=?", (run_id,))
    monkeypatch.setattr("story_teller.split_export.audio_duration", lambda path: 360)
    url = f"/api/v1/runs/{run_id}"
    splits = f"{url}/revisions/1/splits"
    assert client.post(splits, json={"cuts_ms": [179000]}).status_code == 422
    cuts = {"cuts_ms":[180000]}
    job = client.post(splits, json=cuts).json()["id"]
    def fail(source, output, start, end):
        output.write_bytes(b"partial")
        raise ValueError("Failed verification")

    monkeypatch.setattr("story_teller.split_export.encode_part", fail)
    with connect(tmp_path) as conn:
        conn.execute("UPDATE split_exports SET status='running' WHERE id=?", (job,))
        recover_interrupted(conn)
        assert process_next_split(conn, tmp_path)
    assert client.get(url).json()["split_export"]["status"] == "failed"
    assert client.get(f"{splits}/{job}/parts/1").status_code == 404
    assert not (tmp_path / "runs" / run_id / "splits" / str(job)).exists()
    assert client.post(splits, json=cuts).json()["id"] != job
