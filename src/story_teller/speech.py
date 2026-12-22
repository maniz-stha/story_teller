import gc
import hashlib
import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .story import StoryDraft

VOICE_FILES = {
    "female": "female_voice-ClaraNeural.mp3",
    "male": "male_voice-WilliamNeural.mp3",
    "female_clara": "female_voice-ClaraNeural.mp3",
    "female_yan": "female_voice-YanNeural.mp3",
    "male_sam": "male_voice-SamNeural.mp3",
    "male_william": "male_voice-WilliamNeural.mp3",
}
EMOTION_STRENGTH = {"neutral": .5, "angry": .85, "happy": .72, "surprised": .8, "sad": .62}


@dataclass(frozen=True)
class AudioInfo:
    path: Path
    duration: float


def audio_duration(path: Path) -> float:
    result = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)], capture_output=True, text=True, check=True)
    return float(result.stdout.strip())


def voice_reference(voice: str) -> Path:
    if voice not in VOICE_FILES:
        raise ValueError("Invalid voice")
    return Path(__file__).resolve().parents[2] / "samples" / VOICE_FILES[voice]


def managed_voice(root: Path, narrator: str) -> Path:
    source = voice_reference(narrator)
    if not source.is_file():
        raise FileNotFoundError(source)
    target = root / "voices" / source.name
    target.parent.mkdir(parents=True, exist_ok=True)
    checksum = target.with_suffix(".sha256")
    if not target.exists():
        if audio_duration(source) <= 0:
            raise ValueError("Voice reference is not decodable")
        shutil.copy2(source, target)
        checksum.write_text(hashlib.sha256(target.read_bytes()).hexdigest() + "\n")
    elif not checksum.exists() and hashlib.sha256(target.read_bytes()).digest() == hashlib.sha256(source.read_bytes()).digest():
        checksum.write_text(hashlib.sha256(target.read_bytes()).hexdigest() + "\n")
    if not checksum.exists() or checksum.read_text().strip() != hashlib.sha256(target.read_bytes()).hexdigest():
        raise ValueError("Managed voice reference checksum mismatch")
    return target


def adjust_duration(source: Path, output: Path, target_seconds: float) -> None:
    ratio = audio_duration(source) / target_seconds
    if not 0.5 <= ratio <= 2:
        raise ValueError("Required narration speed adjustment is too large")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(source), "-af", f"atempo={ratio:.6f}", str(output)], check=True)


def synthesize(story: StoryDraft, voice_ref: Path | dict[str, Path | None], output: Path, target_seconds: float | None, playback_speed: float = 1) -> AudioInfo:
    import torch

    if not 0.5 <= playback_speed <= 2:
        raise ValueError("Playback speed must be between 0.5 and 2")
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    if device == "mps":
        try:
            return _synthesize_on_device(story, voice_ref, output, target_seconds, device, playback_speed)
        except RuntimeError as exc:
            if "MPS backend out of memory" not in str(exc):
                raise
        logging.getLogger(__name__).warning("MPS ran out of memory; retrying narration on CPU")
        gc.collect()
        torch.mps.empty_cache()
    return _synthesize_on_device(story, voice_ref, output, target_seconds, "cpu", playback_speed)


def _synthesize_on_device(story: StoryDraft, voice_ref: Path | dict[str, Path | None], output: Path, target_seconds: float | None, device: str, playback_speed: float = 1) -> AudioInfo:
    import soundfile as sf
    import torch
    from chatterbox.tts import ChatterboxTTS, Conditionals

    model = ChatterboxTTS.from_pretrained(device=device)
    if story.dialogue and isinstance(voice_ref, dict):
        deliveries = [(voice_ref[turn.speaker], turn.text, turn.emotion) for turn in story.dialogue.turns]
    elif story.dialogue is None and isinstance(voice_ref, Path):
        deliveries = [(voice_ref, story.script, "neutral")]
    else:
        raise ValueError("Voice selection does not match the story format")

    voices: dict[Path | None, Conditionals] = {}
    if any(reference is None for reference, _, _ in deliveries):
        if model.conds is None:
            raise ValueError("Chatterbox built-in voice is missing")
        voices[None] = model.conds
    natural = target_seconds is None
    if natural and not story.dialogue:
        raise ValueError("Natural turn timing requires dialogue")
    output.parent.mkdir(parents=True, exist_ok=True)
    parts: list[torch.Tensor] = []
    boundaries: list[list[float]] = []
    cursor = 0
    for reference, text, emotion in deliveries:
        exaggeration = EMOTION_STRENGTH[emotion] if story.dialogue else .8
        if reference is not None and reference not in voices:
            model.prepare_conditionals(str(reference), exaggeration=exaggeration)
            voices[reference] = model.conds
        model.conds = voices[reference]
        chunks: list[str] = []
        for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
            if chunks and len((chunks[-1] + " " + sentence).split()) <= 45:
                chunks[-1] += " " + sentence
            else:
                chunks.append(sentence)
        turn_start = len(parts)
        for chunk in chunks:
            if not chunk.strip():
                continue
            wav = model.generate(chunk, exaggeration=exaggeration, cfg_weight=0.5).detach().cpu()
            if wav.ndim != 2 or wav.shape[-1] == 0:
                raise ValueError("Narration model returned empty audio")
            if parts and (not natural or len(parts) > turn_start):
                parts.append(wav.new_zeros((wav.shape[0], int(model.sr * .15))))
            parts.append(wav)
        if natural:
            take = torch.cat(parts[turn_start:], dim=-1)
            del parts[turn_start:]
            audible = (take.abs().amax(dim=0) > .011).nonzero().flatten()
            if not len(audible):
                raise ValueError("Dialogue turn contains no audible speech")
            take = take[:, max(0, int(audible[0]) - int(.03*model.sr)):int(audible[-1]) + int(.06*model.sr)]
            words = len(text.split())
            seconds = take.shape[-1] / model.sr
            minimum = words * 60 / 170
            maximum = words * 60 / (130 if emotion == "sad" else 145)
            if words >= 7 and (seconds < minimum or seconds > maximum):
                # atempo preserves pitch when a generated line is rushed or sluggish.
                pcm = take.float().numpy().T.astype("<f4").tobytes()
                ratio = seconds / (minimum if seconds < minimum else maximum)
                filters = []
                while ratio < .5:
                    filters.append("atempo=0.5")
                    ratio *= 2
                while ratio > 2:
                    filters.append("atempo=2")
                    ratio /= 2
                filters.append(f"atempo={ratio:.6f}")
                result = subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(model.sr),
                                         "-ac", "1", "-i", "pipe:0", "-af", ",".join(filters),
                                         "-f", "f32le", "pipe:1"], input=pcm, capture_output=True, check=True)
                take = torch.frombuffer(bytearray(result.stdout), dtype=torch.float32).reshape(1, -1)
            gap = int(model.sr * (.25 if boundaries else .4))
            parts.extend([take.new_zeros((1, gap)), take])
            cursor += gap
            boundaries.append([cursor / model.sr, (cursor + take.shape[-1]) / model.sr])
            cursor += take.shape[-1]
    if not parts:
        raise ValueError("Story has no spoken text")
    if target_seconds is None:
        parts.append(parts[-1].new_zeros((1, int(model.sr * .7))))
        sf.write(str(output), torch.cat(parts, dim=-1).float().numpy().T, model.sr, subtype="PCM_16")
        if playback_speed != 1:
            paced = output.with_name("paced.wav")
            adjust_duration(output, paced, audio_duration(output) / playback_speed)
            paced.replace(output)
            boundaries = [[start / playback_speed, end / playback_speed] for start, end in boundaries]
        output.with_suffix(".turns.json").write_text(json.dumps(boundaries))
        return AudioInfo(output, audio_duration(output))
    raw = output.with_name("raw.wav")
    sf.write(str(raw), torch.cat(parts, dim=-1).float().numpy().T, model.sr, subtype="PCM_16")
    adjust_duration(raw, output, target_seconds)
    raw.unlink()
    duration = audio_duration(output)
    if abs(duration - target_seconds) > 10:
        raise ValueError(f"Narration duration {duration:.1f}s is outside target")
    return AudioInfo(output, duration)
