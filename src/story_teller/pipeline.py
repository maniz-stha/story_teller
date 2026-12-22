import hashlib
import json
import sqlite3
from dataclasses import asdict
from pathlib import Path

from .animation import cast_artwork, render_animation, turn_bounds
from .captions import CaptionCue, dialogue_cues, group_cues, time_words
from .posting import generate_posting_copy
from .render import render_video
from .service import resolve_artifact, selected_model
from .speech import managed_voice, synthesize
from .story import (
    Dialogue,
    Ollama,
    OpenAI,
    StoryDraft,
    VisualPlan,
    evaluate_story,
    expand_dialogue,
    generate_story,
    plan_visuals,
    script_word_budget,
    validate_story,
)


def _model(name: str) -> Ollama | OpenAI:
    provider, model = selected_model(name)
    clients = {"ollama": Ollama, "openai": OpenAI}
    try:
        return clients[provider](model)
    except KeyError as exc:
        raise ValueError(f"Unsupported model provider: {provider}") from exc


def _story_note(conn: sqlite3.Connection, revision: sqlite3.Row) -> str | None:
    note = revision["note"]
    if revision["parent_id"]:
        parent = conn.execute("SELECT story,dialogue_json FROM revisions WHERE id=?", (revision["parent_id"],)).fetchone()
        previous = parent["dialogue_json"] or parent["story"]
        return f"Previous story: {previous}. Requested change: {note}"
    return note


def _load_draft(revision: sqlite3.Row, title: str | None, dialogue_expected: bool) -> StoryDraft:
    dialogue = Dialogue.model_validate_json(revision["dialogue_json"]) if revision["dialogue_json"] else None
    if dialogue_expected != (dialogue is not None):
        raise ValueError("Stored story format does not match the run")
    return StoryDraft(script=revision["story"], summary=revision["summary"], narrator=revision["narrator"],
                      title=title, dialogue=dialogue)


def run_stage(stage: str, conn: sqlite3.Connection, root: Path, run: sqlite3.Row, revision: sqlite3.Row) -> None:
    inputs = json.loads(run["inputs_json"])
    revision = conn.execute("SELECT * FROM revisions WHERE id=?", (revision["id"],)).fetchone()
    rel_dir = f"runs/{run['id']}/revisions/{revision['number']}"
    directory = resolve_artifact(root, rel_dir)
    directory.mkdir(parents=True, exist_ok=True)
    models = {"writing": ("writing_model", "ollama/gemma4:12b"),
              "evaluating": ("evaluation_model", "ollama/gemma4:12b"),
              "copy": ("posting_model", "ollama/qwen3:4b-instruct")}
    choice = inputs.get(*models[stage]) if stage in models else None
    llm = _model(choice) if choice else None
    animated = inputs.get("story_format") == "animated_dialogue"
    is_dialogue = animated or inputs.get("story_format") == "dialogue"
    if stage == "writing":
        recent = [row[0] for row in conn.execute("SELECT v.summary FROM revisions v JOIN runs r ON r.approved_revision_id=v.id WHERE v.summary IS NOT NULL ORDER BY r.updated_at DESC LIMIT 20")]
        assert llm is not None
        draft = generate_story(inputs, recent, llm, note=_story_note(conn, revision))
        metadata = {"writer": choice, "writer_prompt": 10 if animated else 9 if is_dialogue else 6, "story_title": draft.title, "word_count": len(draft.script.split()), "estimated_duration_seconds": len(draft.script.split()) * inputs["target_duration"] / script_word_budget(inputs)}
        conn.execute("UPDATE revisions SET story=?,summary=?,narrator=?,dialogue_json=?,model_info_json=? WHERE id=?", (draft.script, draft.summary, draft.narrator, draft.dialogue.model_dump_json() if draft.dialogue else None, json.dumps(metadata), revision["id"]))
        conn.commit()
    elif stage == "evaluating":
        recent = [row[0] for row in conn.execute("SELECT v.summary FROM revisions v JOIN runs r ON r.approved_revision_id=v.id WHERE v.summary IS NOT NULL ORDER BY r.updated_at DESC LIMIT 20")]
        metadata = json.loads(revision["model_info_json"] or "{}")
        draft = _load_draft(revision, metadata.get("story_title"), is_dialogue)
        assert llm is not None
        metadata.update({"evaluator": choice, "evaluation_prompt": 8 if is_dialogue else 7})
        for retry in range(3):
            try:
                target_words = script_word_budget(inputs)
                validate_story(draft, target_words, recent, inputs["theme"])
            except ValueError as exc:
                passed = False
                reasons = [str(exc)]
                evaluation_json = json.dumps({"pass": False, "reasons": reasons, "source": "deterministic"})
            else:
                evaluation = evaluate_story(draft, inputs, llm)
                passed = evaluation.passed
                reasons = evaluation.reasons
                evaluation_json = evaluation.model_dump_json(by_alias=True)
            if animated and draft.dialogue:
                metadata["cast_artwork"] = cast_artwork(draft.dialogue)
            metadata.update({"story_title": draft.title, "word_count": len(draft.script.split()), "estimated_duration_seconds": len(draft.script.split()) * inputs["target_duration"] / script_word_budget(inputs)})
            conn.execute("UPDATE revisions SET story=?,summary=?,narrator=?,dialogue_json=?,evaluation_json=?,model_info_json=? WHERE id=?", (draft.script, draft.summary, draft.narrator, draft.dialogue.model_dump_json() if draft.dialogue else None, evaluation_json, json.dumps(metadata), revision["id"]))
            conn.commit()
            if passed:
                if animated and draft.dialogue:
                    metadata["visual_plan"] = plan_visuals(draft.dialogue, llm).model_dump()
                    conn.execute("UPDATE revisions SET model_info_json=? WHERE id=?",
                                 (json.dumps(metadata), revision["id"]))
                    conn.commit()
                break
            if retry == 2:
                raise ValueError("Story failed evaluation after two revisions: " + "; ".join(reasons))
            plan = draft.dialogue.plan if draft.dialogue else None
            if "Story repeats a recent plot" in reasons:
                plan = None
            writer = _model(inputs.get("writing_model", "ollama/gemma4:12b"))
            if draft.dialogue and len(draft.script.split()) < .9 * target_words:
                draft = expand_dialogue(draft, target_words, writer, retry)
            else:
                draft = generate_story(
                    inputs, recent, writer, note=_story_note(conn, revision), plan=plan,
                    feedback=f"Previous draft: {draft.review_text()}. Evaluation: {'; '.join(reasons)}",
                )
    elif stage == "narrating":
        metadata = json.loads(revision["model_info_json"] or "{}")
        draft = _load_draft(revision, metadata.get("story_title"), is_dialogue)
        output = directory / "narration.wav"
        target_seconds = len(draft.script.split()) * 60 / int(inputs["narration_speed"])
        voices: Path | dict[str, Path | None]
        if draft.dialogue:
            draft.dialogue.validate_delivery()
            voices = {person.name: None if person.voice == "builtin" else managed_voice(root, person.voice)
                      for person in draft.dialogue.plan.cast}
        else:
            assert draft.narrator is not None
            voices = managed_voice(root, draft.narrator)
        if animated:
            info = synthesize(draft, voices, output, None, playback_speed=inputs.get("dialogue_playback_speed", 1))
        else:
            info = synthesize(draft, voices, output, target_seconds)
        conn.execute("UPDATE revisions SET audio_path=?,audio_duration=? WHERE id=?", (f"{rel_dir}/narration.wav", info.duration, revision["id"]))
        conn.commit()
    elif stage == "timing":
        audio = resolve_artifact(root, revision["audio_path"])
        words = time_words(audio, revision["story"])
        if animated:
            dialogue = Dialogue.model_validate_json(revision["dialogue_json"])
            bounds = turn_bounds(audio, len(dialogue.turns), revision["audio_duration"])
            cues = dialogue_cues(words, dialogue, bounds)
        else:
            cues = group_cues(words, revision["audio_duration"])
        output = directory / "captions.json"
        output.write_text(json.dumps([asdict(cue) for cue in cues]), encoding="utf-8")
        conn.execute("UPDATE revisions SET captions_path=? WHERE id=?", (f"{rel_dir}/captions.json", revision["id"]))
        conn.commit()
    elif stage == "rendering":
        cues = [CaptionCue(**cue) for cue in json.loads(resolve_artifact(root, revision["captions_path"]).read_text())]
        output = directory / "preview.mp4"
        audio = resolve_artifact(root, revision["audio_path"])
        if animated:
            dialogue = Dialogue.model_validate_json(revision["dialogue_json"])
            cast = json.loads(revision["model_info_json"])["cast_artwork"]
            visual_data = json.loads(revision["model_info_json"]).get("visual_plan")
            visual = VisualPlan.model_validate(visual_data) if visual_data else VisualPlan(
                setting="office_desk" if "office" in inputs["theme"] else "other", props=[]
            )
            render_animation(dialogue, cast, visual, audio, cues, revision["placement"], output)
        else:
            clip = conn.execute("SELECT path,sha256 FROM clips WHERE id=?", (run["clip_id"],)).fetchone()
            source = resolve_artifact(root, clip["path"])
            if not source.is_file():
                for candidate in conn.execute("SELECT path FROM clips WHERE sha256=?", (clip["sha256"],)):
                    source = resolve_artifact(root, candidate["path"])
                    if source.is_file():
                        with source.open("rb") as file:
                            if hashlib.file_digest(file, "sha256").hexdigest() == clip["sha256"]:
                                break
                else:
                    raise ValueError("Background clip is missing; no matching copy is available")
            render_video(source, audio, cues, revision["placement"], output)
        conn.execute("UPDATE revisions SET video_path=? WHERE id=?", (f"{rel_dir}/preview.mp4", revision["id"]))
        conn.commit()
    elif stage == "copy":
        metadata = json.loads(revision["model_info_json"] or "{}")
        draft = _load_draft(revision, metadata.get("story_title"), is_dialogue)
        assert llm is not None
        copy = generate_posting_copy(draft, llm)
        metadata.update({"posting": choice, "posting_prompt": 5 if is_dialogue else 4})
        conn.execute("UPDATE revisions SET posting_copy_json=?,model_info_json=? WHERE id=?", (copy.model_dump_json(), json.dumps(metadata), revision["id"]))
        conn.commit()
    else:
        raise ValueError(f"Unknown stage: {stage}")
