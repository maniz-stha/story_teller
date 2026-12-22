"""Stage approved conversations with the local Lemo-Opuscar renderer."""
import json
import math
import os
import shutil
import subprocess
import tempfile
from dataclasses import asdict
from pathlib import Path

from .captions import CaptionCue
from .render import POSITIONS, finish_video
from .story import ANIMATED_CAST, Dialogue, VisualPlan

SCENE = Path(__file__).with_name("animation_scene")


def cast_artwork(dialogue: Dialogue) -> dict[str, str]:
    actors = dialogue.plan.cast
    known = {actor.casefold(): actor for actor in ANIMATED_CAST}
    cast = {p.name: known[p.name.casefold()] for p in actors if p.name.casefold() in known}
    preferred = {"female": ("Tara", "June", "Vera"), "male": ("Reed", "Pip"), "builtin": ("Moss",)}
    for person in actors:
        if person.name not in cast:
            voice = person.voice.split("_")[0]
            cast[person.name] = next(actor for actor in (*preferred[voice], *ANIMATED_CAST)
                                     if actor not in cast.values())
    return cast


def renderer_home() -> Path:
    home = Path(os.environ.get("LEMO_OPUSCAR_HOME", "~/lemo-opuscar")).expanduser().resolve()
    if not shutil.which("node") or not all((home / f).exists() for f in (
        "core/render/video.mjs", "core/render/mux.sh", "node_modules/playwright-core",
    )):
        raise ValueError("Animated dialogue needs Node and an installed Lemo-Opuscar renderer. "
                         "Set LEMO_OPUSCAR_HOME to the library after installing its core dependencies.")
    return home


def turn_bounds(audio: Path, count: int, duration: float) -> list[tuple[float, float]]:
    times = json.loads(audio.with_suffix(".turns.json").read_text())
    if len(times) != count:
        raise ValueError("Narration timing does not match the approved turns")
    previous = 0.
    for start, end in times:
        if not previous <= start < end <= duration + .001:
            raise ValueError("Invalid narration turn timing")
        previous = end
    return [(a, b) for a, b in times]


def render_animation(dialogue: Dialogue, cast: dict[str, str], visual: VisualPlan, audio: Path,
                     cues: list[CaptionCue], placement: str, output: Path) -> None:
    import numpy as np
    import soundfile as sf

    home = renderer_home()
    if set(cast) != {p.name for p in dialogue.plan.cast} or len(set(cast.values())) != len(cast) or not set(cast.values()) <= set(ANIMATED_CAST):
        raise ValueError("Invalid artwork for approved cast")
    if placement not in POSITIONS or not cues:
        raise ValueError("Animated dialogue needs timed captions and a valid position")
    samples, rate = sf.read(audio, dtype="float32")
    duration = len(samples) / rate
    bounds = turn_bounds(audio, len(dialogue.turns), duration)
    fps = 60
    # RMS is measured from the delivered take so silent beats close the mouth.
    starts = np.arange(math.ceil(duration * fps)) * rate // fps
    starts = starts[starts < len(samples)]
    power = np.add.reduceat(samples ** 2, starts) / np.diff(np.append(starts, len(samples)))
    envelope = np.minimum(1, np.sqrt(power) * 7).round(3).tolist()
    def setting_at(name: str, index: int) -> str:
        changes = [location for location in visual.locations
                   if location.name == name and location.start_turn <= index]
        return max(changes, key=lambda location: location.start_turn).setting if changes else visual.setting

    timeline = {"title": dialogue.plan.title, "visual": visual.model_dump(), "duration": duration, "fps": fps,
                "cast": [cast[p.name] for p in dialogue.plan.cast], "envelope": envelope,
                "turns": [{"actor": cast[t.speaker], "text": t.text, "start": a, "end": b, "index": i,
                           "setting": setting_at(t.speaker, i),
                           "visible": [cast[p.name] for p in dialogue.plan.cast
                                       if setting_at(p.name, i) == setting_at(t.speaker, i)],
                           "motion": next((x.motion for x in visual.actions if x.turn_index == i), None)}
                          for i, (t, (a, b)) in enumerate(zip(dialogue.turns, bounds, strict=True))],
                "cues": [asdict(cue) for cue in cues], "placement": placement}
    assets = SCENE / "cast"
    if not assets.is_dir():  # Source checkout; the wheel includes these in animation_scene/cast.
        assets = Path(__file__).resolve().parents[2] / "assets/characters"
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        project = Path(temp).resolve()
        for name in ("index.html", "scene.js"):
            shutil.copyfile(SCENE / name, project / name)
        (project / "cast").mkdir()
        for actor in cast.values():
            filename = actor.lower() + ".png"
            shutil.copyfile(assets / filename, project / "cast" / filename)
        (project / "timeline.json").write_text(json.dumps(timeline))
        picture, final = project / "picture.mp4", project / "final.mp4"
        commands = [
            ["node", str(home / "core/render/video.mjs"), str(project), "--fps", str(fps),
             "--workers", "4", "--size", "1080x1920", "--out", str(picture)],
            ["sh", str(home / "core/render/mux.sh"), str(picture), str(audio.resolve()), str(final), str(fps), "0"],
        ]
        for command in commands:
            result = subprocess.run(command, check=False, cwd=project, env={**os.environ, "LEMO_COLOR": "bt709"},
                                    capture_output=True, text=True)
            if result.returncode:
                raise ValueError(f"Lemo-Opuscar failed: {(result.stderr or result.stdout).strip()[-440:]}")
        finish_video(final, output, duration, 1080, 1920)
