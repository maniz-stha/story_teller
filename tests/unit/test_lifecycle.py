import json
from pathlib import Path

from story_teller import service
from story_teller.service import Settings, connect, create_run, sync_clips


def test_default_narration_pace_is_about_1_75_times_reviewed_audio():
    assert Settings().narration_speed == 260


def test_run_resolves_seeded_theme_and_clip(tmp_path: Path):
    with connect(tmp_path) as conn:
        for clip_id in ("a", "b"):
            conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES(?,?,?,?,?,?)", (clip_id, f"clips/{clip_id}/source.mp4", "sha", 10, 320, 240))
        conn.commit()
        run_id = create_run(conn, {}, seed=7)
        row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        assert row["theme"] != "other"
        assert row["clip_id"] in ("a", "b")
        assert json.loads(row["inputs_json"])["theme"] == row["theme"]
        assert row["status"] == "queued"


def test_run_requires_clip(tmp_path: Path):
    with connect(tmp_path) as conn:
        try:
            create_run(conn, {}, seed=1)
        except ValueError as exc:
            assert "clip" in str(exc).lower()
        else:
            raise AssertionError("Expected missing clip failure")


def test_aitah_theme_is_selectable_and_in_random_pool(tmp_path: Path):
    theme = "AITAH - Am I The Asshole"
    assert Settings(theme=theme).theme == theme
    with connect(tmp_path) as conn:
        conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('c','clips/c/source.mp4','sha',10,320,240)")
        conn.commit()
        chosen = conn.execute("SELECT inputs_json FROM runs WHERE id=?", (create_run(conn, {"theme": theme}, seed=1),)).fetchone()
        assert json.loads(chosen[0])["tone"] == "conflicted, believable, emotionally engaging"
        random_run = conn.execute("SELECT theme FROM runs WHERE id=?", (create_run(conn, {}, seed=19),)).fetchone()
        assert random_run[0] == theme


def test_missing_legacy_clip_cannot_be_selected_for_new_run(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(service, "BACKGROUND_DIR", tmp_path / "backgrounds")
    with connect(tmp_path) as conn:
        conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('missing','clips/missing/source.mp4','old',10,320,240)")
        conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('available','clips/library/available.mp4','new',10,320,240)")
        conn.commit()
        available = tmp_path / "clips/library/available.mp4"
        available.parent.mkdir(parents=True)
        available.write_bytes(b"present")
        service.BACKGROUND_DIR.mkdir()
        (service.BACKGROUND_DIR / "available.mp4").write_bytes(b"present")

        sync_clips(conn, tmp_path)

        assert conn.execute("SELECT active FROM clips WHERE id='missing'").fetchone()[0] == 0
        assert conn.execute("SELECT active FROM clips WHERE id='available'").fetchone()[0] == 1
        run_id = create_run(conn, {}, seed=1)
        assert conn.execute("SELECT clip_id FROM runs WHERE id=?", (run_id,)).fetchone()[0] == "available"
