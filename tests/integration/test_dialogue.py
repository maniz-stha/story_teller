import json
from pathlib import Path

import pytest
import torch
from fastapi.testclient import TestClient
from pydantic import ValidationError

from story_teller.app import create_app
from story_teller.captions import TimedWord
from story_teller.pipeline import run_stage
from story_teller.posting import GeneratedPostingCopy
from story_teller.service import approve_story, connect, create_run, request_revision
from story_teller.story import (
    Dialogue,
    DialogueEvaluation,
    DialoguePlan,
    NewDialogueLines,
    NewDialoguePlan,
    NewTurn,
    StoryDraft,
    VisualPlan,
)
from story_teller.worker import process_next_run


@pytest.fixture
def scene():
    return Dialogue.model_validate({
        "plan": {
            "title": "The spare key", "summary": "Three siblings recover a missing key.",
            "plot": {"setup": "Three siblings need their spare key.",
                     "turning_point": "A note tells them to look inside their clock.",
                     "resolution": "Jo finds the key inside the clock."},
            "cast": [{"name": "Jo", "voice": "female"}, {"name": "Ben", "voice": "male"},
                     {"name": "Lee", "voice": "builtin"}],
        },
        "turns": [
            {"speaker": "Jo", "text": "Who took the spare key?"},
            {"speaker": "Ben", "text": "Read the note under the clock."},
            {"speaker": "Lee", "text": "It says to open the little door."},
            {"speaker": "Jo", "text": "There it is. How long has it been ticking in there?"},
        ],
    })


def test_dialogue_rejects_duplicate_voices_names_and_one_person_cast(scene):
    for field in ("name", "voice"):
        data = scene.plan.model_dump()
        data["cast"][1][field] = data["cast"][0][field]
        with pytest.raises(ValidationError, match="distinct"):
            DialoguePlan.model_validate(data)
    with pytest.raises(ValidationError):
        DialoguePlan.model_validate({**scene.plan.model_dump(), "cast": scene.plan.cast[:1]})


def test_new_cast_requires_reference_voices_and_turn_emotion_is_constrained(scene):
    with pytest.raises(ValidationError, match="voice"):
        NewDialoguePlan.model_validate(scene.plan.model_dump())
    scene.turns[0].emotion = "furious"
    with pytest.raises(ValidationError, match="emotion"):
        Dialogue.model_validate(scene.model_dump())
    with pytest.raises(ValidationError, match="emotion"):
        NewDialogueLines.model_validate({"turns": [{"speaker": "Jo", "text": "Wait."},
                                                    {"speaker": "Ben", "text": "Okay."}]})


def test_short_dialogue_adds_turns_without_rewriting_its_plot(tmp_path, monkeypatch, scene):
    original = scene.model_copy(deep=True)
    draft = StoryDraft(script=scene.spoken_text(), summary=scene.plan.summary, narrator=None,
                       title=scene.plan.title, dialogue=scene)
    calls = []

    class Writer:
        def structured(self, prompt, schema):
            calls.append((prompt, schema))
            assert schema is NewDialogueLines
            assert "Insert after:" in prompt and "Full plot and script:" in prompt
            return schema.model_validate({"turns": [
                {"speaker": "Jo", "text": "I checked the kitchen table and every coat pocket. Nobody left the door open, so how did it disappear?", "emotion": "surprised"},
                {"speaker": "Lee", "text": "The movers came through this morning, but they never touched the clock. I watched them carry the boxes outside.", "emotion": "neutral"},
                {"speaker": "Ben", "text": "Read the note under the clock.", "emotion": "neutral"},
            ]})

    writer = Writer()
    monkeypatch.setattr("story_teller.pipeline._model", lambda name: writer)
    monkeypatch.setattr("story_teller.pipeline.generate_story", lambda *args, **kwargs: draft)
    monkeypatch.setattr("story_teller.pipeline.evaluate_story", lambda *args: DialogueEvaluation.model_validate({
        "pass": True, "hook": 4, "coherence": 4, "ending": 4, "resolved": True,
        "reasons": [], "resolution_quote": "There it is.", "plot_mismatches": [],
    }))
    monkeypatch.setattr("story_teller.pipeline.plan_visuals", lambda *args: VisualPlan(setting="living_room", props=[]))
    with connect(tmp_path) as conn:
        run_id = create_run(conn, {"story_format": "animated_dialogue", "target_duration": 25}, 1)
        run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        revision = conn.execute("SELECT * FROM revisions WHERE id=?", (run["current_revision_id"],)).fetchone()
        run_stage("writing", conn, tmp_path, run, revision)
        run_stage("evaluating", conn, tmp_path, run, revision)
        saved = conn.execute("SELECT story,dialogue_json,evaluation_json FROM revisions WHERE id=?",
                             (revision["id"],)).fetchone()
    expanded = Dialogue.model_validate_json(saved["dialogue_json"])
    assert len(calls) == 1
    assert [turn.text for turn in expanded.turns if turn.text in {t.text for t in original.turns}] == [t.text for t in original.turns]
    assert expanded.plan == original.plan
    assert 59 <= len(saved["story"].split()) <= 71
    assert json.loads(saved["evaluation_json"])["pass"]


def test_premise_without_a_resolution_cannot_be_used_as_a_plot(scene):
    data = scene.plan.model_dump()
    del data["plot"]["resolution"]
    with pytest.raises(ValidationError, match="resolution"):
        DialoguePlan.model_validate(data)


def test_every_character_speaks_only_their_lines(scene):
    scene.validate_delivery()
    scene.turns[0].speaker = "Stranger"
    with pytest.raises(ValueError, match="exact cast name"):
        scene.validate_delivery()
    scene.turns[0].speaker = "Jo"
    for text in ("Jo: Who took the key?", "[whispering] The key is gone.", "Ben — Try the door.", "Speaker 2: Hand it over."):
        scene.turns[0].text = text
        with pytest.raises(ValueError):
            scene.validate_delivery()
    scene.turns = [turn for turn in scene.turns if turn.speaker != "Lee"]
    with pytest.raises(ValueError, match="exact cast name"):
        scene.validate_delivery()


@pytest.mark.parametrize("story_format", ["dialogue", "animated_dialogue"])
def test_dialogue_revision_approval_speech_and_captions(tmp_path: Path, monkeypatch, scene, story_format):
    for person, voice in zip(scene.plan.cast, ("female_clara", "male_sam", "male_william"), strict=True):
        person.voice = voice
    animated = story_format == "animated_dialogue"
    if animated:
        scene.turns[-1].text += " Next time leave the note by the door where we can see it."
    from chatterbox.tts import ChatterboxTTS

    if animated:
        scene.turns[0].text += " We have spent the whole morning looking for this key."
        scene.turns[1].text += " We can collect our boxes before the moving truck arrives."
        scene.turns[2].text += " Look carefully inside it."
    prompts = []
    spoken = []
    prepared = []

    def structured(self, prompt, schema):
        prompts.append(schema)
        if schema is NewDialoguePlan:
            assert "female_clara" in prompt and "male_sam" in prompt
            if prompts.count(NewDialoguePlan) == 2:
                assert "Move the clue earlier" in prompt and '"speaker":"Lee"' in prompt
            return NewDialoguePlan.model_validate(scene.plan.model_dump())
        if schema is NewDialogueLines:
            assert "emotion" in prompt
            assert scene.plan.plot.resolution in prompt
            if prompts.count(NewDialogueLines) == 2:
                assert "ending contradicts the clock" in prompt
            return NewDialogueLines(turns=[NewTurn.model_validate(turn.model_dump()) for turn in scene.turns])
        if schema is VisualPlan:
            return schema(setting="living_room", props=["books", "papers"],
                          document_title="The spare key", document_lines=["Look inside the clock"],
                          actions=[{"turn_index": 1, "motion": "point"}])
        if schema is GeneratedPostingCopy:
            assert "Jo: Who took the spare key?" in prompt
            return schema(caption="A clock kept a family secret.", hashtags=["#story"],
                          pinned_comment="Where would you hide the key?")
        assert schema is DialogueEvaluation
        assert scene.plan.plot.resolution in prompt and "Ben: Read the note" in prompt
        passed = prompts.count(DialogueEvaluation) > 1
        return schema.model_validate({
            "pass": True, "hook": 4, "coherence": 4, "ending": 4, "resolved": True,
            "resolution_quote": "There it is.", "reasons": [],
            "plot_mismatches": [] if passed else ["ending contradicts the clock"],
        })

    class VoiceModel:
        sr = 24000
        conds = "builtin"

        def prepare_conditionals(self, path, **kwargs):
            self.conds = Path(path).name
            prepared.append(self.conds)

        def generate(self, words, **kwargs):
            spoken.append((self.conds, words))
            return torch.full((1, self.sr * 3), .15)

    monkeypatch.setattr("story_teller.story.Ollama.structured", structured)
    monkeypatch.setattr(ChatterboxTTS, "from_pretrained", lambda device: VoiceModel())

    def recognize(audio, script):
        assert audio.is_file() and script == scene.spoken_text()
        return [TimedWord(w, i * 0.2, (i + 1) * 0.2) for i, w in enumerate(script.split())]

    monkeypatch.setattr("story_teller.pipeline.time_words", recognize)
    monkeypatch.setattr("story_teller.pipeline.render_video", lambda source, audio, cues, placement, output: output.touch())
    renders = []
    def animate(dialogue, cast, visual, audio, cues, placement, output):
        assert visual.setting == "living_room"
        assert visual.actions[0].turn_index == 1 and visual.actions[0].motion == "point"
        assert cast == {"Jo": "Tara", "Ben": "Reed", "Lee": "Pip"}
        bounds = json.loads(audio.with_suffix(".turns.json").read_text())
        assert len(bounds) == len(dialogue.turns)
        assert bounds[0][0] == pytest.approx(.4)
        assert all(len(turn.text.split()) * 60 / (end - start) <= 171
                   for turn, (start, end) in zip(dialogue.turns, bounds, strict=True)
                   if len(turn.text.split()) >= 7)
        assert all(any(a - 1e-9 <= cue.start < cue.end <= b + 1e-9 for a, b in bounds) for cue in cues), (bounds, cues)
        renders.append((audio, placement))
        output.touch()
    monkeypatch.setattr("story_teller.pipeline.render_animation", animate)
    monkeypatch.setattr("story_teller.api.renderer_home", lambda: tmp_path)
    (tmp_path / "clip").touch()
    client = TestClient(create_app(tmp_path))
    with connect(tmp_path) as conn:
        if not animated:
            conn.execute("INSERT INTO clips(id,path,sha256,duration,width,height) VALUES('c','clip','sha',1,320,240)")
        conn.commit()
        settings = {"theme": "everyday mystery", "story_format": story_format, "narration_speed": 120,
                    "target_duration": 26 if animated else 15}
        if animated:
            response = client.post("/api/v1/runs", json={"overrides": settings})
            assert response.status_code == 202, response.text
            run_id = response.json()["id"]
        else:
            run_id = create_run(conn, settings, 1)
        assert process_next_run(conn, tmp_path)
        run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        assert run["status"] == "awaiting_story_approval", run["error"]
        if animated:
            assert run["clip_id"] is None and json.loads(run["inputs_json"])["dialogue_playback_speed"] == 1
        assert prompts == [NewDialoguePlan, NewDialogueLines, DialogueEvaluation, NewDialogueLines,
                           DialogueEvaluation, *([VisualPlan] if animated else [])]
        assert not spoken
        detail = client.get(f"/api/v1/runs/{run_id}/revisions/1").json()
        assert detail["dialogue"] == scene.model_dump()
        assert detail["story"] == scene.spoken_text()
        assert detail["model_info"]["word_count"] == len(scene.spoken_text().split())
        approve_story(conn, run_id, 1)
        assert process_next_run(conn, tmp_path)
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "awaiting_review", client.get(f"/api/v1/runs/{run_id}").json()["error"]
        assert spoken == list(zip(["female_voice-ClaraNeural.mp3", "male_voice-SamNeural.mp3",
                                   "male_voice-WilliamNeural.mp3", "female_voice-ClaraNeural.mp3"], [t.text for t in scene.turns], strict=True))
        assert len(prepared) == 3
        request_revision(conn, run_id, "subtitle_position", "higher")
        second = client.get(f"/api/v1/runs/{run_id}/revisions/2").json()
        assert second["dialogue"] == detail["dialogue"]
        captions = json.loads((tmp_path / second["captions_path"]).read_text())
        assert " ".join(cue["text"] for cue in captions) == " ".join(scene.spoken_text().split())
        assert process_next_run(conn, tmp_path)
        if animated:
            assert len(renders) == 2 and renders[0][0] == renders[1][0]
            assert [placement for _, placement in renders] == ["lower_middle", "upper_middle"]
        request_revision(conn, run_id, "story", "Move the clue earlier")
        assert process_next_run(conn, tmp_path)
        assert client.get(f"/api/v1/runs/{run_id}").json()["status"] == "awaiting_story_approval"
        assert len(spoken) == len(scene.turns)


def test_animation_keeps_named_artwork_and_uses_distinct_figures(scene):
    from story_teller.animation import cast_artwork
    scene.plan.cast[1].name = "tArA"
    assert cast_artwork(scene) == {"Jo": "June", "tArA": "Tara", "Lee": "Moss"}
    scene.plan.cast[0].voice = "female_yan"
    scene.plan.cast[1].voice = "male_sam"
    scene.plan.cast[2].voice = "female_clara"
    assert cast_artwork(scene) == {"Jo": "June", "tArA": "Tara", "Lee": "Vera"}


def test_animation_defaults_without_clip_and_missing_renderer(tmp_path, monkeypatch):
    client = TestClient(create_app(tmp_path))
    settings = client.get("/api/v1/settings").json()
    assert settings["story_format"] == "narrated"
    settings["story_format"] = "animated_dialogue"
    assert client.put("/api/v1/settings", json=settings).status_code == 200
    monkeypatch.setenv("LEMO_OPUSCAR_HOME", str(tmp_path / "missing"))
    response = client.post("/api/v1/runs", json={"overrides": {}})
    assert response.status_code == 422 and "LEMO_OPUSCAR_HOME" in response.text
    monkeypatch.setattr("story_teller.api.renderer_home", lambda: tmp_path)
    assert client.post("/api/v1/runs", json={"overrides": {}, "clip_id": "unused"}).status_code == 422
    assert client.post("/api/v1/runs", json={"overrides": {}}).status_code == 202
    assert client.post("/api/v1/runs", json={"overrides": {"story_format": "narrated"}}).status_code == 422


def test_evaluator_accepts_resolution_quoted_across_speakers(scene):
    from story_teller.story import evaluate_story

    scene.turns[-1].text = "There it is. I found the key."
    scene.turns.append(type(scene.turns[0])(speaker="Ben", text="Yes. The key was inside the clock."))
    draft = StoryDraft(
        script=scene.spoken_text(), summary=scene.plan.summary, narrator=None,
        title=scene.plan.title, dialogue=scene,
    )

    class Evaluator:
        def structured(self, prompt, schema):
            return schema.model_validate({
                "pass": True, "hook": 4, "coherence": 5, "ending": 5, "resolved": True,
                "reasons": [], "plot_mismatches": [],
                "resolution_quote": "Jo: There it is. I found the key. Ben: Yes. The key was inside the clock.",
            })

    assert evaluate_story(draft, {"theme": "everyday mystery"}, Evaluator()).passed


def test_offstage_wrongdoer_does_not_require_punishment(scene):
    from story_teller.story import evaluate_story

    draft = StoryDraft(script=scene.spoken_text(), summary=scene.plan.summary,
                       narrator=None, title=scene.plan.title, dialogue=scene)

    class Evaluator:
        def structured(self, prompt, schema):
            assert "Do not require punishment or a confrontation with an offstage wrongdoer" in prompt
            assert "only concrete failures" in prompt
            return schema.model_validate({
                "pass": True, "hook": 4, "coherence": 4, "ending": 4, "resolved": True,
                "reasons": [], "plot_mismatches": [], "resolution_quote": "There it is.",
            })

    assert evaluate_story(draft, {"theme": "family conflict"}, Evaluator()).passed


def test_resolution_quote_can_skip_an_intervening_reply(scene):
    from story_teller.story import evaluate_story

    scene.turns = [
        type(scene.turns[0])(speaker="Jo", text="I found the key inside the clock."),
        type(scene.turns[0])(speaker="Ben", text="Check that it opens the door before we call everyone back here."),
        type(scene.turns[0])(speaker="Lee", text="It opened. We can get our things."),
    ]
    draft = StoryDraft(script=scene.spoken_text(), summary=scene.plan.summary,
                       narrator=None, title=scene.plan.title, dialogue=scene)

    class Evaluator:
        def structured(self, prompt, schema):
            assert "without saying 'I am sliding it'" in prompt or "without paraphrasing" in prompt
            return schema.model_validate({
                "pass": True, "hook": 4, "coherence": 4, "ending": 4, "resolved": True,
                "reasons": [], "plot_mismatches": [],
                "resolution_quote": '“I found the key inside the clock.” “It opened. We can get our things.”',
            })

    assert evaluate_story(draft, {"theme": "everyday mystery"}, Evaluator()).passed


def test_resolution_quote_accepts_labelled_nonadjacent_lines(scene):
    from story_teller.story import evaluate_story

    scene.turns = [
        type(scene.turns[0])(speaker="Jo", text="I found the key inside the clock."),
        type(scene.turns[0])(speaker="Ben", text="Check that it opens the door before we call everyone back here."),
        type(scene.turns[0])(speaker="Lee", text="It opened. We can get our things."),
    ]
    draft = StoryDraft(script=scene.spoken_text(), summary=scene.plan.summary,
                       narrator=None, title=scene.plan.title, dialogue=scene)

    class Evaluator:
        def structured(self, prompt, schema):
            return schema.model_validate({
                "pass": True, "hook": 4, "coherence": 4, "ending": 4, "resolved": True,
                "reasons": [], "plot_mismatches": [],
                "resolution_quote": "Jo: I found the key inside the clock.\nLee: It opened. We can get our things.",
            })

    assert evaluate_story(draft, {"theme": "everyday mystery"}, Evaluator()).passed


def test_resolution_quote_accepts_contractions_and_ellipsis_but_not_invented_lines(scene):
    from story_teller.story import evaluate_story

    scene.turns[-1].text = "I am putting the key in the lock. I will tell everyone where it was hidden."
    draft = StoryDraft(script=scene.spoken_text(), summary=scene.plan.summary,
                       narrator=None, title=scene.plan.title, dialogue=scene)

    class Evaluator:
        quote = "I'm putting the key in the lock. ... I will tell everyone where it was hidden."

        def structured(self, prompt, schema):
            return schema.model_validate({"pass": True, "hook": 4, "coherence": 4, "ending": 4,
                                          "resolved": True, "reasons": [], "plot_mismatches": [],
                                          "resolution_quote": self.quote})

    evaluator = Evaluator()
    assert evaluate_story(draft, {"theme": "everyday mystery"}, evaluator).passed
    evaluator.quote = "I'm replacing the lock without telling anyone."
    assert not evaluate_story(draft, {"theme": "everyday mystery"}, evaluator).passed


def test_animation_shows_remote_speaker_in_separate_scene(tmp_path, monkeypatch, scene):
    from types import SimpleNamespace

    import numpy as np
    import soundfile as sf

    from story_teller.animation import cast_artwork, render_animation
    from story_teller.captions import CaptionCue
    from story_teller.story import VisualPlan

    audio = tmp_path / "narration.wav"
    sf.write(audio, np.zeros(48000, dtype="float32"), 24000)
    audio.with_suffix(".turns.json").write_text(json.dumps(
        [[.1, .4], [.5, .8], [.9, 1.2], [1.3, 1.6]]
    ))
    visual = VisualPlan(setting="office_desk", props=["phone"], locations=[
        {"name": "Ben", "start_turn": 1, "setting": "sidewalk"},
    ])
    timelines = []

    def run(command, **kwargs):
        timelines.append(json.loads((Path(kwargs["cwd"]) / "timeline.json").read_text()))
        return SimpleNamespace(returncode=0, stderr="", stdout="")

    monkeypatch.setattr("story_teller.animation.renderer_home", lambda: tmp_path)
    monkeypatch.setattr("story_teller.animation.subprocess.run", run)
    monkeypatch.setattr("story_teller.animation.finish_video", lambda *args: None)
    render_animation(scene, cast_artwork(scene), visual, audio,
                     [CaptionCue("Who took the key?", .1, .4)], "lower_middle", tmp_path / "preview.mp4")
    turns = timelines[0]["turns"]
    assert turns[1]["setting"] == "sidewalk" and turns[1]["visible"] == ["Reed"]
    assert turns[2]["setting"] == "office_desk" and "Reed" not in turns[2]["visible"]
