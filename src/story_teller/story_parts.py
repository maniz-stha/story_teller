import math
import re
from dataclasses import dataclass
from difflib import SequenceMatcher

from .captions import CaptionCue

PART_LIMIT_MS = 180_000
_WORD = re.compile(r"\w+(?:['’]\w+)*")
# A following lowercase dialogue attribution continues the same sentence.
_BREAK = re.compile(r'''[.!?]+["”’')\]]*(?P<space>\s+)(?=["“‘'(]*[A-Z0-9])''')
_ABBREVIATION = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|St|Jr|Sr|Capt|Lt|Sgt|Gen|Rev|vs|etc|[A-Z]|(?:[A-Za-z]\.)+[A-Za-z])\.$")
_SUSPENSE = re.compile(
    r"\b(?:until|unless|deadline|before I could|about to|had one chance|"
    r"something was wrong|didn't know|had no idea|knock(?:ed)?|rang|went silent|long pause)\b", re.IGNORECASE)
_RESPONSE = re.compile(r"""["“']?(?:I (?:said|asked|answered|opened|refused)|(?:he|she|they) (?:answered|replied|refused)|inside was|it was)\b""", re.IGNORECASE)
_QUOTED_QUESTION = re.compile(r'["“][^.!?\n]+\?')
_ATTRIBUTION = re.compile(r"[A-Z]\w*(?: [A-Z]\w*)* (?:asked|said|replied|whispered|shouted|added)\b")


@dataclass(frozen=True)
class Breakpoint:
    ms: int
    ending: str
    hook: float


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower().replace("’", "'"))


def _breakpoints(story: str, cues: list[CaptionCue], total_ms: int) -> list[Breakpoint]:
    script_words: list[str] = []
    sentences = {}
    start = 0
    for match in _BREAK.finditer(story):
        line = story[start:match.start("space")].strip()
        if _ABBREVIATION.search(line) or line.rstrip('"”’').endswith(("...", "…")):
            continue
        if line.endswith(('"', '”', '’')) and _ATTRIBUTION.match(story, match.end()):
            continue
        script_words.extend(_words(line))
        hook = 0.15 if "\n" in match["space"] else 0.0
        if line.rstrip('"”’\')]').endswith("?"):
            hook += 0.65
        if _SUSPENSE.search(line):
            hook += 0.25
        if _RESPONSE.match(story, match.end()):
            hook += 0.15
        if _QUOTED_QUESTION.match(story, match.end()):
            hook += 0.5
        sentences[len(script_words)] = (line, hook)
        start = match.end()
    script_words.extend(_words(story[start:]))

    spoken: list[str] = []
    gaps = {}
    for i, cue in enumerate(cues):
        spoken.extend(_words(cue.text))
        if i + 1 < len(cues):
            following = cues[i + 1].start
            if 0 < cue.end <= following < total_ms / 1000:
                midpoint = round((cue.end + following) * 500)
                if cue.end <= midpoint / 1000 <= following:
                    gaps[len(spoken)] = midpoint

    # Match the words on both sides. A sentence ending inside a saved cue has no exact timestamp.
    points: list[Breakpoint] = []
    for block in SequenceMatcher(None, script_words, spoken, autojunk=False).get_matching_blocks():
        for offset in range(1, block.size):
            line_info = sentences.get(block.a + offset)
            ms = gaps.get(block.b + offset)
            if ms and ms < total_ms and line_info and (not points or ms > points[-1].ms):
                points.append(Breakpoint(ms, *line_info))
    return points


def suggested_parts(story: str, cues: list[CaptionCue], total_ms: int) -> list[dict[str, object]]:
    if total_ms <= PART_LIMIT_MS:
        return []
    points = [Breakpoint(0, "", 0), *_breakpoints(story, cues, total_ms), Breakpoint(total_ms, "", 0)]
    target = total_ms / math.ceil(total_ms / PART_LIMIT_MS)
    # Minimize part count first. Among feasible plans prefer hooks and reasonably balanced durations.
    costs = [(math.inf, math.inf)] * len(points)
    costs[0] = (0, 0)
    parents = [-1] * len(points)
    for i, end in enumerate(points[1:], 1):
        for j in range(i - 1, -1, -1):
            duration = end.ms - points[j].ms
            if duration > PART_LIMIT_MS:
                break
            count, penalty = costs[j]
            cost = (count + 1, penalty + ((duration - target) / target) ** 2 - end.hook)
            if cost < costs[i]:
                costs[i], parents[i] = cost, j
    if parents[-1] == -1:
        return []
    parts = []
    i = len(points) - 1
    while i:
        parts.append({"end_ms": points[i].ms, "ending": points[i].ending})
        i = parents[i]
    return parts[::-1]
