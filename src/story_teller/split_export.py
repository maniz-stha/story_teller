import json
import math
import sqlite3
import subprocess
from itertools import pairwise
from pathlib import Path
from tempfile import TemporaryDirectory

from .speech import audio_duration
from .storage import resolve_artifact
from .story_parts import PART_LIMIT_MS


def queue_split(conn: sqlite3.Connection, root: Path, run_id: str, number: int, cuts: list[int]) -> int:
    conn.execute("BEGIN IMMEDIATE")
    revision = conn.execute(
        "SELECT v.id,v.video_path FROM revisions v JOIN runs r ON r.approved_revision_id=v.id "
        "WHERE r.id=? AND v.number=?", (run_id, number),
    ).fetchone()
    if not revision or not revision["video_path"]:
        raise PermissionError("Approve this video revision before splitting it.")
    path = resolve_artifact(root, revision["video_path"])
    if not path.is_file():
        raise FileNotFoundError("The approved video file is missing.")
    duration = math.ceil(audio_duration(path) * 1000)
    boundaries = [0, *cuts, duration]
    lengths = [end - start for start, end in pairwise(boundaries)]
    if not cuts or min(lengths) < 34:
        raise ValueError("Use increasing cut times inside the video, with at least one video frame per part.")
    if max(lengths) > PART_LIMIT_MS:
        raise ValueError("Each part must be at most 3:00. Adjust a cut or add another.")
    encoded = json.dumps(cuts)
    latest = conn.execute(
        "SELECT id,status,cuts_json FROM split_exports WHERE revision_id=? ORDER BY id DESC LIMIT 1",
        (revision["id"],),
    ).fetchone()
    if latest and latest["cuts_json"] == encoded and latest["status"] != "failed":
        return int(latest["id"])
    if latest and latest["status"] in ("queued", "running"):
        raise FileExistsError("A split is already in progress for this revision.")
    cursor = conn.execute(
        "INSERT INTO split_exports(revision_id,cuts_json,duration_ms,status) VALUES(?,?,?,'queued')",
        (revision["id"], encoded, duration),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def part_path(root: Path, run_id: str, export_id: int, part: int) -> Path:
    return resolve_artifact(root, f"runs/{run_id}/splits/{export_id}/part-{part}.mp4")


def process_next_split(conn: sqlite3.Connection, root: Path) -> bool:
    conn.execute("BEGIN IMMEDIATE")
    job = conn.execute(
        "SELECT e.*,v.run_id,v.video_path FROM split_exports e JOIN revisions v ON v.id=e.revision_id "
        "WHERE e.status='queued' ORDER BY e.id LIMIT 1"
    ).fetchone()
    if not job:
        conn.commit()
        return False
    conn.execute("UPDATE split_exports SET status='running' WHERE id=?", (job["id"],))
    conn.commit()
    try:
        source = resolve_artifact(root, job["video_path"])
        boundaries = [0, *json.loads(job["cuts_json"]), job["duration_ms"]]
        destination = part_path(root, job["run_id"], job["id"], 1).parent
        destination.parent.mkdir(parents=True, exist_ok=True)
        # A restart can land between the directory rename and the database commit.
        if not destination.exists():
            with TemporaryDirectory(dir=destination.parent) as folder:
                for i, (start, end) in enumerate(pairwise(boundaries), 1):
                    output = Path(folder) / f"part-{i}.mp4"
                    encode_part(source, output, start, end)
                Path(folder).rename(destination)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        message = "FFmpeg could not export the parts. Check the approved MP4 and available disk space." if isinstance(exc, subprocess.SubprocessError) else str(exc)
        conn.execute("UPDATE split_exports SET status='failed',error=? WHERE id=?", (message, job["id"]))
    else:
        conn.execute("UPDATE split_exports SET status='complete' WHERE id=?", (job["id"],))
    conn.commit()
    return True


def encode_part(source: Path, output: Path, start: int, end: int) -> None:
    length = (end - start) / 1000
    subprocess.run([
        "ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", f"{start / 1000:.3f}",
        "-i", str(source), "-t", f"{length:.3f}", "-map", "0:v:0", "-map", "0:a:0",
        "-c:v", "libx264", "-preset", "fast", "-c:a", "aac", "-movflags", "+faststart", str(output),
    ], check=True, capture_output=True)
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type:format=duration",
        "-of", "json", str(output),
    ], check=True, capture_output=True)
    info = json.loads(probe.stdout)
    measured = float(info["format"]["duration"])
    streams = {stream["codec_type"] for stream in info["streams"]}
    if streams != {"audio", "video"} or abs(measured - length) > .05 or measured > PART_LIMIT_MS / 1000:
        raise ValueError(f"{output.name} failed stream or duration verification. Adjust its cut and retry.")
