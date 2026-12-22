import json
import re
import secrets
import subprocess
from pathlib import Path

import httpx
from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field, StrictInt, ValidationError

from . import youtube
from .animation import renderer_home
from .captions import CaptionCue
from .posting import PostingCopy, full_story_title
from .service import (
    MODELS,
    Settings,
    add_clip,
    approve_revision,
    approve_story,
    connect,
    create_run,
    delete_run,
    get_settings,
    request_revision,
    save_settings,
    sync_clips,
)
from .split_export import part_path, queue_split
from .storage import resolve_artifact
from .story_parts import suggested_parts


class RunRequest(BaseModel):
    overrides: dict[str, object] = Field(default_factory=dict)
    clip_id: str | None = None


class RevisionRequest(BaseModel):
    kind: str
    note: str = Field(min_length=1, max_length=1000)


class ApprovalRequest(BaseModel):
    revision_no: int


class SplitRequest(BaseModel):
    cuts_ms: list[StrictInt] = Field(min_length=1)


def video_title(metadata: str | None) -> str:
    title = json.loads(metadata or "{}").get("story_title") or "story"
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', title).strip(' .') or "story"


class PublishRequest(ApprovalRequest):
    privacy: str = Field(default="public", pattern="^(public|unlisted|private)$")


def router(root: Path) -> APIRouter:
    api = APIRouter(prefix="/api/v1")
    oauth_states: set[str] = set()

    @api.get("/youtube/status")
    def youtube_status() -> dict[str, bool]:
        try:
            youtube.credentials()
            configured = True
        except ValueError:
            configured = False
        return {"configured": configured, "connected": configured and youtube.token_path(root).is_file()}

    @api.get("/youtube/connect")
    def youtube_connect() -> RedirectResponse:
        try:
            state = secrets.token_urlsafe(32)
            url = youtube.authorization_url(state)
        except ValueError as exc:
            raise HTTPException(409, detail={"code": "youtube_not_configured", "message": str(exc)}) from exc
        oauth_states.add(state)
        return RedirectResponse(url)

    @api.get("/youtube/callback")
    def youtube_callback(state: str = "", code: str = "") -> RedirectResponse:
        if state not in oauth_states or not code:
            raise HTTPException(400, detail={"code": "invalid_oauth_callback", "message": "Invalid Google authorization response"})
        oauth_states.remove(state)
        try:
            youtube.save_refresh_token(root, code)
        except (ValueError, KeyError, httpx.HTTPError) as exc:
            raise HTTPException(502, detail={"code": "youtube_connection_failed", "message": "Google authorization failed; retry connection"}) from exc
        return RedirectResponse("/?youtube=connected")

    @api.get("/models")
    def list_models() -> list[dict[str, str]]:
        return [{"id": f"{provider}/{model}", "provider": provider, "model": model}
                for provider, models in MODELS.items() for model in models]

    @api.get("/settings")
    def read_settings() -> Settings:
        with connect(root) as conn:
            return get_settings(conn)

    @api.put("/settings")
    def update_settings(settings: Settings) -> Settings:
        with connect(root) as conn:
            save_settings(conn, settings)
        return settings

    @api.get("/clips")
    def list_clips() -> list[dict[str, object]]:
        with connect(root) as conn:
            sync_clips(conn, root)
            items = [dict(row) for row in conn.execute("SELECT id,path,duration,width,height,created_at FROM clips WHERE active=1 ORDER BY created_at DESC")]
            for item in items:
                item["name"] = Path(str(item.pop("path"))).name
            return items

    @api.post("/clips", status_code=201)
    async def upload_clip(file: UploadFile) -> dict[str, object]:
        with connect(root) as conn:
            return await add_clip(conn, root, file)

    @api.delete("/clips/{clip_id}", status_code=204)
    def deactivate_clip(clip_id: str) -> None:
        with connect(root) as conn:
            result = conn.execute("UPDATE clips SET active=0 WHERE id=? AND active=1", (clip_id,))
            conn.commit()
            if not result.rowcount:
                raise HTTPException(404, detail={"code": "clip_not_found", "message": "Clip not found"})

    @api.get("/runs")
    def list_runs() -> list[dict[str, object]]:
        with connect(root) as conn:
            rows = conn.execute("SELECT r.id,r.status,r.theme,r.created_at,r.error,v.model_info_json FROM runs r JOIN revisions v ON v.id=r.current_revision_id ORDER BY r.created_at DESC,r.id DESC LIMIT 100")
            result = []
            for row in rows:
                item = dict(row)
                item["title"] = json.loads(item.pop("model_info_json") or "{}").get("story_title")
                result.append(item)
            return result

    @api.post("/runs", status_code=202)
    def start_run(request: RunRequest) -> dict[str, str]:
        with connect(root) as conn:
            try:
                if request.overrides.get("story_format", get_settings(conn).story_format) != "animated_dialogue":
                    sync_clips(conn, root)
                else:
                    renderer_home()
                run_id = create_run(conn, request.overrides, secrets.randbits(31), request.clip_id)
            except (ValueError, ValidationError) as exc:
                raise HTTPException(422, detail={"code": "invalid_run", "message": str(exc)}) from exc
        return {"id": run_id, "status": "queued"}

    @api.get("/runs/{run_id}")
    def read_run(run_id: str) -> dict[str, object]:
        with connect(root) as conn:
            row = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise HTTPException(404, detail={"code": "run_not_found", "message": "Run not found"})
            result = dict(row)
            result["inputs"] = json.loads(result.pop("inputs_json"))
            export = conn.execute("SELECT id,cuts_json,duration_ms,status,error FROM split_exports WHERE revision_id=? ORDER BY id DESC LIMIT 1", (row["current_revision_id"],)).fetchone()
            if export:
                latest = dict(export)
                latest["cuts_ms"] = json.loads(latest.pop("cuts_json"))
                result["split_export"] = latest
            result["revisions"] = [dict(r) for r in conn.execute("SELECT id,number,kind,placement,created_at FROM revisions WHERE run_id=? ORDER BY number", (run_id,))]
            return result

    @api.delete("/runs/{run_id}", status_code=204)
    def remove_run(run_id: str) -> None:
        with connect(root) as conn:
            try:
                delete_run(conn, root, run_id)
            except LookupError as exc:
                raise HTTPException(404, detail={"code": "run_not_found", "message": str(exc)}) from exc
            except ValueError as exc:
                raise HTTPException(409, detail={"code": "delete_conflict", "message": str(exc)}) from exc

    @api.get("/runs/{run_id}/revisions/{number}")
    def read_revision(run_id: str, number: int) -> dict[str, object]:
        with connect(root) as conn:
            row = conn.execute("SELECT * FROM revisions WHERE run_id=? AND number=?", (run_id, number)).fetchone()
            if not row:
                raise HTTPException(404, detail={"code": "revision_not_found", "message": "Revision not found"})
            result = dict(row)
            for field in ("evaluation_json", "posting_copy_json", "model_info_json", "dialogue_json"):
                result[field.removesuffix("_json")] = json.loads(result.pop(field)) if result[field] else None
            copy = result["posting_copy"]
            if isinstance(copy, dict) and "title" not in copy:
                copy = next(iter(copy.values()), None)
                result["posting_copy"] = copy
            if isinstance(copy, dict) and isinstance(copy.get("title"), str):
                copy["title"] = full_story_title(copy["title"])
            publication = conn.execute("SELECT status,privacy,video_id FROM publications WHERE revision_id=?", (row["id"],)).fetchone()
            result["youtube_publication"] = dict(publication) if publication else None
            return result

    @api.get("/runs/{run_id}/revisions/{number}/suggested-parts")
    def review_parts(run_id: str, number: int, duration_ms: int = Query(gt=0, le=2**53-1)) -> list[dict[str, object]]:
        with connect(root) as conn:
            row = conn.execute("SELECT story,captions_path,video_path FROM revisions WHERE run_id=? AND number=?", (run_id, number)).fetchone()
        if not row or not row["video_path"]:
            raise HTTPException(404, "Video is not ready for split review")
        if not row["captions_path"] or not row["story"]:
            return []
        try:
            data = json.loads(resolve_artifact(root, row["captions_path"]).read_text(encoding="utf-8"))
            cues = [CaptionCue(**cue) for cue in data]
            return suggested_parts(row["story"], cues, duration_ms)
        except (OSError, ValueError, TypeError, AttributeError):
            raise HTTPException(422, "Could not read the timed captions for this revision")

    @api.post("/runs/{run_id}/revisions/{number}/splits", status_code=202)
    def split_video(run_id: str, number: int, request: SplitRequest) -> dict[str, int]:
        try:
            with connect(root) as conn:
                export_id = queue_split(conn, root, run_id, number, request.cuts_ms)
        except (PermissionError, FileExistsError) as exc:
            raise HTTPException(409, str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except subprocess.SubprocessError as exc:
            raise HTTPException(422, "Could not measure the approved video.") from exc
        return {"id": export_id}

    @api.get("/runs/{run_id}/revisions/{number}/splits/{export_id}/parts/{part}")
    def download_part(run_id: str, number: int, export_id: int, part: int) -> FileResponse:
        with connect(root) as conn:
            row = conn.execute(
                "SELECT e.cuts_json,v.model_info_json FROM split_exports e JOIN revisions v ON v.id=e.revision_id "
                "JOIN runs r ON r.approved_revision_id=v.id WHERE r.id=? AND v.number=? AND e.id=? AND e.status='complete'",
                (run_id, number, export_id),
            ).fetchone()
        if not row or not 1 <= part <= len(json.loads(row["cuts_json"])) + 1:
            raise HTTPException(404, "Approved part is unavailable")
        path = part_path(root, run_id, export_id, part)
        if not path.is_file():
            raise HTTPException(404, "Part file is missing")
        return FileResponse(path, media_type="video/mp4", filename=f"{video_title(row['model_info_json'])} - Part {part}.mp4")

    @api.post("/runs/{run_id}/revisions", status_code=202)
    def revise(run_id: str, request: RevisionRequest) -> dict[str, int]:
        with connect(root) as conn:
            try:
                number = request_revision(conn, run_id, request.kind, request.note)
            except ValueError as exc:
                raise HTTPException(409, detail={"code": "revision_conflict", "message": str(exc)}) from exc
            return {"number": number}

    @api.put("/runs/{run_id}/revisions/{number}/posting-copy")
    def edit_copy(run_id: str, number: int, copy: PostingCopy) -> dict[str, object]:
        with connect(root) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT r.status,r.current_revision_id,v.id FROM runs r JOIN revisions v ON v.run_id=r.id WHERE r.id=? AND v.number=?", (run_id, number)).fetchone()
            if not row or row["status"] != "awaiting_review" or row["current_revision_id"] != row["id"]:
                raise HTTPException(409, detail={"code": "copy_conflict", "message": "Only current review copy can be edited"})
            conn.execute("UPDATE revisions SET posting_copy_json=? WHERE id=?", (copy.model_dump_json(), row["id"]))
            conn.commit()
        return {"posting_copy": copy.model_dump()}

    @api.post("/runs/{run_id}/retry", status_code=202)
    def retry(run_id: str) -> dict[str, str]:
        with connect(root) as conn:
            result = conn.execute("UPDATE runs SET status='queued',error=NULL WHERE id=? AND status='failed'", (run_id,))
            conn.commit()
            if not result.rowcount:
                raise HTTPException(409, detail={"code": "retry_conflict", "message": "Run is not failed"})
        return {"status": "queued"}

    @api.post("/runs/{run_id}/approve")
    def approve(run_id: str, request: ApprovalRequest) -> dict[str, str]:
        with connect(root) as conn:
            try:
                approve_revision(conn, run_id, request.revision_no)
            except ValueError as exc:
                raise HTTPException(409, detail={"code": "approval_conflict", "message": str(exc)}) from exc
        return {"status": "approved"}

    @api.post("/runs/{run_id}/publish/youtube")
    def publish_youtube(run_id: str, request: PublishRequest) -> dict[str, str]:
        with connect(root) as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT r.approved_revision_id,v.id,v.video_path,v.posting_copy_json,p.status,p.session_url,p.video_id "
                "FROM runs r JOIN revisions v ON v.run_id=r.id AND v.number=? "
                "LEFT JOIN publications p ON p.revision_id=v.id WHERE r.id=?",
                (request.revision_no, run_id),
            ).fetchone()
            if not row or row["approved_revision_id"] != row["id"] or not row["video_path"]:
                raise HTTPException(409, detail={"code": "not_approved", "message": "Approve this video before publishing"})
            if row["status"] == "published":
                return {"status": "published", "url": f"https://www.youtube.com/watch?v={row['video_id']}"}
            if row["status"] == "uploading":
                saved_privacy = conn.execute("SELECT privacy FROM publications WHERE revision_id=?", (row["id"],)).fetchone()[0]
                if saved_privacy != request.privacy:
                    raise HTTPException(409, detail={"code": "privacy_conflict", "message": "Resume with the original visibility choice"})
            if row["status"] in ("starting", "uncertain"):
                raise HTTPException(409, detail={"code": "upload_uncertain", "message": "Upload outcome is uncertain; check YouTube Studio before trying again"})
            if row["status"] == "uploading" and row["session_url"]:
                session = row["session_url"]
            else:
                if not youtube.token_path(root).is_file():
                    raise HTTPException(409, detail={"code": "youtube_not_connected", "message": "Connect YouTube first"})
                copy_data = json.loads(row["posting_copy_json"] or "null")
                if isinstance(copy_data, dict) and "title" not in copy_data:
                    copy_data = next(iter(copy_data.values()), None)
                try:
                    copy = PostingCopy.model_validate(copy_data)
                except ValidationError as exc:
                    raise HTTPException(409, detail={"code": "missing_copy", "message": "Valid posting copy is required"}) from exc
                conn.execute("INSERT INTO publications(revision_id,privacy,status) VALUES(?,?,'starting')", (row["id"], request.privacy))
                session = None
            path = resolve_artifact(root, row["video_path"])
            if not path.is_file():
                raise HTTPException(404, detail={"code": "video_missing", "message": "Video file is missing"})
            conn.commit()
        if session is None:
            try:
                description = " ".join((copy.caption, *copy.hashtags))
                session = youtube.start_upload(root, path, copy.title, description, request.privacy)
            except (ValueError, KeyError, OSError, httpx.HTTPError) as exc:
                with connect(root) as conn:
                    conn.execute("DELETE FROM publications WHERE revision_id=? AND status='starting'", (row["id"],))
                    conn.commit()
                raise HTTPException(502, detail={"code": "youtube_upload_failed", "message": "Could not start YouTube upload; check the account and reconnect if needed"}) from exc
            with connect(root) as conn:
                conn.execute("UPDATE publications SET status='uploading',session_url=?,updated_at=CURRENT_TIMESTAMP WHERE revision_id=?", (session, row["id"]))
                conn.commit()
        try:
            video_id = youtube.finish_upload(root, path, session)
        except (ValueError, KeyError, OSError, httpx.HTTPError) as exc:
            raise HTTPException(502, detail={"code": "youtube_upload_failed", "message": "YouTube upload interrupted; retry to resume"}) from exc
        if not video_id:
            return {"status": "uploading", "url": ""}
        with connect(root) as conn:
            conn.execute("UPDATE publications SET status='published',video_id=?,error=NULL,updated_at=CURRENT_TIMESTAMP WHERE revision_id=?", (video_id, row["id"]))
            conn.commit()
        return {"status": "published", "url": f"https://www.youtube.com/watch?v={video_id}"}

    @api.post("/runs/{run_id}/approve-story", status_code=202)
    def approve_story_review(run_id: str, request: ApprovalRequest) -> dict[str, str]:
        with connect(root) as conn:
            try:
                approve_story(conn, run_id, request.revision_no)
            except ValueError as exc:
                raise HTTPException(409, detail={"code": "story_approval_conflict", "message": str(exc)}) from exc
        return {"status": "queued"}

    @api.get("/runs/{run_id}/video")
    def video(run_id: str, download: bool = False) -> FileResponse:
        with connect(root) as conn:
            run = conn.execute("SELECT status,current_revision_id,approved_revision_id FROM runs WHERE id=?", (run_id,)).fetchone()
            if not run:
                raise HTTPException(404, detail={"code": "run_not_found", "message": "Run not found"})
            revision_id = run["approved_revision_id"] if download or run["status"] != "awaiting_review" else run["current_revision_id"]
            row = conn.execute("SELECT video_path,model_info_json FROM revisions WHERE id=?", (revision_id,)).fetchone() if revision_id else None
            if not row or not row["video_path"]:
                raise HTTPException(404, detail={"code": "video_not_ready", "message": "Video is not ready"})
            path = resolve_artifact(root, row["video_path"])
            if not path.is_file():
                raise HTTPException(404, detail={"code": "video_missing", "message": "Video file is missing"})
        filename = None
        if download:
            filename = f"{video_title(row['model_info_json'])}.mp4"
        return FileResponse(path, media_type="video/mp4", filename=filename)

    return api
