import math
import re
from pathlib import Path
from typing import Any, Literal, TypeVar

import httpx
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .config import local_secret

ANIMATED_CAST = ("Tara", "Reed", "Moss", "June", "Vera", "Pip")


def script_word_budget(inputs: dict[str, Any]) -> int:
    speed = float(inputs["narration_speed"])
    # Allow room for turn changes and reactions at the animated cast's natural pace.
    if inputs.get("story_format") == "animated_dialogue":
        speed = 155 * float(inputs.get("dialogue_playback_speed", 1))
    return round(int(inputs["target_duration"]) * speed / 60)


class VisualAction(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    turn_index: int = Field(ge=0)
    motion: Literal["point", "present_papers", "hold_phone", "type_laptop", "open_book",
                    "carry_box", "sit", "stand", "step_back", "nod", "shake_head", "look_away"]


VisualSetting = Literal["meeting_room", "office_pantry", "office_desk", "living_room",
                        "kitchen", "bedroom", "library", "sidewalk", "other", "offscreen"]


class CharacterLocation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    start_turn: int = Field(ge=0)
    setting: VisualSetting


class VisualPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    setting: VisualSetting
    props: list[Literal["laptop", "books", "papers", "report", "phone", "mug", "fridge", "table", "sofa", "box", "quilt"]] = Field(max_length=6)
    document_title: str = Field(default="", max_length=45)
    document_lines: list[str] = Field(default_factory=list, max_length=4)
    actions: list[VisualAction] = Field(default_factory=list, max_length=24)
    locations: list[CharacterLocation] = Field(default_factory=list, max_length=18)


def plan_visuals(dialogue: "Dialogue", llm: "Ollama | OpenAI") -> VisualPlan:
    plan = llm.structured(
        "Choose a setting and visible props for this animated dialogue. Ground every choice in "
        "the supplied plot or spoken words. For a report or paper, use a concise title and up to "
        "four short lines that accurately restate facts actually spoken. Avoid invented names, "
        "figures, dates, promises or outcomes. If there is no document, leave document fields empty. "
        "For a long conversation, choose 12 to 20 purposeful actions spread across its beginning, "
        "middle, and ending using zero-based dialogue turn_index. Include reactions as well as prop "
        "actions: nod for agreement, shake_head for refusal, look_away for hesitation, and step_back "
        "for surprise. Avoid repeating one motion across the story. Use an action "
        "supported by that turn or the plot, such as presenting a report, typing a laptop, "
        "picking up a phone, stepping back in surprise, or nodding at an agreement. "
        "Leave actions empty when the conversation has no physical cue. "
        "List character location changes as name, start_turn, setting. Use offscreen when a person "
        "leaves and stops speaking. During a phone call, place each speaker in their actual room or "
        "outdoor location; never show remote speakers standing together. When someone returns, "
        "add a new location change at the first turn where they are back. Leave locations empty "
        "when everyone remains together. "
        f"Plot: {dialogue.plan.model_dump_json()}. Dialogue: {dialogue.labelled_text()}",
        VisualPlan,
    )
    if len({action.turn_index for action in plan.actions}) != len(plan.actions):
        raise ValueError("Only one visual action is allowed per dialogue turn")
    for action in plan.actions:
        if action.turn_index >= len(dialogue.turns):
            raise ValueError("Visual action refers to a missing dialogue turn")
        needed = {"present_papers": {"papers", "report"}, "hold_phone": {"phone"},
                  "type_laptop": {"laptop"}, "open_book": {"books"}, "carry_box": {"box"}}
        if action.motion in needed and not needed[action.motion].intersection(plan.props):
            raise ValueError("Visual action needs its prop in the scene")
    if plan.setting == "offscreen":
        raise ValueError("The main setting must be visible")
    cast = {person.name for person in dialogue.plan.cast}
    if any(location.name not in cast or location.start_turn >= len(dialogue.turns)
           for location in plan.locations):
        raise ValueError("Visual location refers to a missing character or turn")
    if len({(location.name, location.start_turn) for location in plan.locations}) != len(plan.locations):
        raise ValueError("A character cannot have two locations at the same turn")
    for index, turn in enumerate(dialogue.turns):
        changes = [location for location in plan.locations
                   if location.name == turn.speaker and location.start_turn <= index]
        if changes and max(changes, key=lambda item: item.start_turn).setting == "offscreen":
            raise ValueError("A speaking character cannot be offscreen")
    if "report" not in plan.props and "papers" not in plan.props:
        plan.document_title = ""
        plan.document_lines = []
    return plan


class Speaker(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=60, pattern=r"^[^:\r\n]+$")
    voice: Literal["female", "male", "builtin", "female_clara", "female_yan", "male_sam", "male_william"]


class Plot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    setup: str = Field(min_length=10, max_length=1000)
    turning_point: str = Field(min_length=10, max_length=1000)
    resolution: str = Field(min_length=10, max_length=1000)


class DialoguePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    title: str = Field(min_length=3, max_length=120)
    plot: Plot
    summary: str = Field(min_length=10, max_length=400)
    cast: list[Speaker] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def distinct_speakers(self) -> "DialoguePlan":
        if len({person.name.casefold() for person in self.cast}) != len(self.cast):
            raise ValueError("Each character needs a distinct name")
        if len({person.voice for person in self.cast}) != len(self.cast):
            raise ValueError("Each character needs a distinct voice")
        return self


class NewSpeaker(Speaker):
    voice: Literal["female_clara", "female_yan", "male_sam", "male_william"]


class NewDialoguePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    title: str = Field(min_length=3, max_length=120)
    plot: Plot
    summary: str = Field(min_length=10, max_length=400)
    cast: list[NewSpeaker] = Field(min_length=2, max_length=3)


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)
    speaker: str = Field(min_length=1, max_length=60)
    text: str = Field(min_length=1, max_length=800)
    emotion: Literal["neutral", "angry", "happy", "surprised", "sad"] = "neutral"


class DialogueLines(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    turns: list[Turn] = Field(min_length=2)


class NewTurn(Turn):
    emotion: Literal["neutral", "angry", "happy", "surprised", "sad"]


class NewDialogueLines(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    turns: list[NewTurn] = Field(min_length=2)


class Dialogue(DialogueLines):
    plan: DialoguePlan

    def spoken_text(self) -> str:
        return "\n\n".join(turn.text for turn in self.turns)

    def labelled_text(self) -> str:
        return "\n".join(f"{turn.speaker}: {turn.text}" for turn in self.turns)

    def validate_delivery(self) -> None:
        names = {person.name for person in self.plan.cast}
        if {turn.speaker for turn in self.turns} != names:
            raise ValueError("Every planned speaker must speak under their exact cast name")
        names_pattern = "|".join(re.escape(name) for name in names)
        label = re.compile(
            rf"(?:^|[.!?]\s+)(?:{names_pattern}|narrator|(?:speaker|voice|character)(?:\s+\d+)?)"
            r"\s*(?:[:：]|\s[—–-]\s)",
            re.IGNORECASE,
        )
        for turn in self.turns:
            if re.search(r"[\r\n\[\](){}*]", turn.text):
                raise ValueError("Put only spoken words in each turn, without labels or directions")
            if label.search(turn.text):
                raise ValueError("Remove the speaker label from the spoken words")


class StoryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    script: str = Field(min_length=100)
    summary: str = Field(min_length=10, max_length=400)
    narrator: Literal["female", "male"] | None
    dialogue: Dialogue | None = None
    title: str | None = Field(default=None, min_length=3, max_length=120)

    @model_validator(mode="after")
    def matching_script(self) -> "StoryDraft":
        if self.dialogue:
            if self.narrator is not None or self.script != self.dialogue.spoken_text():
                raise ValueError("Dialogue and transcript must describe the same performance")
        elif self.narrator is None:
            raise ValueError("A narrated story requires a narrator")
        return self

    def review_text(self) -> str:
        if self.dialogue:
            lines = "\n".join(f"{turn.speaker}{f' ({turn.emotion})' if turn.emotion != 'neutral' else ''}: {turn.text}"
                              for turn in self.dialogue.turns)
            return f"Plot: {self.dialogue.plan.plot.model_dump_json()}\n{lines}"
        return self.script


class StoryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(min_length=3, max_length=120)
    narration: str = Field(min_length=100)
    word_count: int = Field(gt=0)
    estimated_duration_seconds: float = Field(gt=0)
    continuity_note: str = Field(min_length=10, max_length=400)
    narrator: Literal["female", "male"]


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, populate_by_name=True)
    passed: bool = Field(alias="pass")
    hook: int = Field(ge=1, le=5)
    coherence: int = Field(ge=1, le=5)
    ending: int = Field(ge=1, le=5)
    resolved: bool
    reasons: list[str] = Field(max_length=5)


class DialogueEvaluation(Evaluation):
    resolution_quote: str = Field(max_length=800)
    plot_mismatches: list[str] = Field(max_length=5)


T = TypeVar("T", bound=BaseModel)


class Ollama:
    def __init__(self, model: str = "qwen3:4b-instruct", base_url: str = "http://127.0.0.1:11434"):
        self.model = model
        self.base_url = base_url

    def structured(self, prompt: str, schema: type[T]) -> T:
        last_error: Exception | None = None
        for _ in range(2):
            try:
                response = httpx.post(
                    f"{self.base_url}/api/chat",
                    json={"model": self.model, "stream": False, "think": False, "format": schema.model_json_schema(), "options": {"num_ctx": 8192}, "messages": [{"role": "user", "content": prompt}]},
                    timeout=240,
                )
                response.raise_for_status()
                return schema.model_validate_json(response.json()["message"]["content"])
            except (httpx.HTTPError, ValueError, KeyError) as exc:
                last_error = exc
        raise ValueError(f"Ollama did not return valid {schema.__name__}: {last_error}")


def openai_api_key() -> str | None:
    return local_secret("OPENAI_API_KEY", Path(__file__).resolve().parents[2] / ".env")


class OpenAI:
    def __init__(self, model: str):
        self.model = model

    def structured(self, prompt: str, schema: type[T]) -> T:
        key = openai_api_key()
        if not key:
            raise ValueError("OPENAI_API_KEY is required for the selected OpenAI model; set it in .env")
        # OpenAI strict schemas reject defaults; preserve supported limits and validate locally too.
        def strict_shape(value: Any) -> Any:
            if isinstance(value, dict):
                shape = {k: strict_shape(v) for k, v in value.items() if k != "default"}
                if "properties" in shape:
                    shape["required"] = list(shape["properties"])
                return shape
            if isinstance(value, list):
                return [strict_shape(item) for item in value]
            return value

        last_error: Exception | None = None
        for _ in range(2):
            try:
                response = httpx.post(
                    "https://api.openai.com/v1/responses",
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": self.model, "input": prompt, "store": False,
                        "text": {"format": {"type": "json_schema", "name": schema.__name__.lower(),
                                            "schema": strict_shape(schema.model_json_schema()), "strict": True}},
                    },
                    timeout=240,
                )
                response.raise_for_status()
                body = response.json()
                if body["status"] != "completed":
                    raise ValueError(f"OpenAI response status: {body['status']}")
                content = [item for output in body["output"] if output.get("type") == "message"
                           for item in output["content"] if item.get("type") == "output_text"]
                if not content:
                    raise ValueError("OpenAI returned no structured text (possibly refused)")
                return schema.model_validate_json(content[0]["text"])
            except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
                last_error = exc
        raise ValueError(f"OpenAI did not return valid {schema.__name__}: {last_error}")


def validate_story(draft: StoryDraft, target_words: int, recent: list[str], theme: str = "") -> None:
    words = draft.script.split()
    if not 0.9 * target_words <= len(words) <= 1.1 * target_words:
        raise ValueError(f"Story has {len(words)} words; target is {target_words}")
    if draft.dialogue:
        draft.dialogue.validate_delivery()
    elif not re.search(r"\b(I|me|my|mine|we|our)\b", draft.script, re.IGNORECASE):
        raise ValueError("Story must be first person")
    if theme == "AITAH - Am I The Asshole":
        if not re.match(r"\s*Am I the Asshole for\b[^.!?]+\?", draft.script, re.IGNORECASE):
            raise ValueError("AITAH story must open with an 'Am I the Asshole for…?' question")
        if not re.search(r"\bam I the asshole(?: for [^?]+)?\?\s*$", draft.script, re.IGNORECASE):
            raise ValueError("AITAH story must end with an 'Am I the asshole?' question")
    normalized = set(re.findall(r"\w+", draft.summary.lower()))
    for previous in recent:
        other = set(re.findall(r"\w+", previous.lower()))
        if len(normalized & other) >= 6 and len(normalized & other) / max(1, len(normalized | other)) > 0.6:
            raise ValueError("Story repeats a recent plot")


def _generate_dialogue(inputs: dict[str, Any], recent: list[str], llm: Ollama | OpenAI,
                       target_words: int, note: str | None, feedback: str | None,
                       plan: DialoguePlan | None) -> StoryDraft:
    brief = (f"Theme: {inputs.get('theme')}. Premise: {inputs.get('premise')}. Tone: {inputs.get('tone')}. "
             f"Audience: {inputs.get('audience')}. English. Avoid: {inputs.get('avoid')}. "
             f"Recent plots to avoid: {recent}. Owner revision request: {note or ''}.")
    if inputs.get("story_format") == "animated_dialogue":
        brief += (f" Stage this as one conversation for a stick-figure short. Cast from {', '.join(ANIMATED_CAST)} "
                  "unless the premise or revision names specific people. Tara, June and Vera are women. "
                  "Use female_clara or female_yan for women and male_sam or male_william for men. "
                  "Do not choose a built-in or legacy voice for a new cast.")
    if plan is None:
        new_plan = llm.structured(
            "Plan an original short audio drama that works entirely through conversation. "
            "Use two characters, or three when the premise or action calls for it. Give each a "
            "distinct name and voice from female_clara, female_yan, male_sam, male_william. "
            "Use at most two women or two men when choosing three characters. The plot must specify who wants "
            "what, the opening pressure, the action or discovery that changes things, and the concrete "
            "ending. Spell out the actual explanation and the characters' final choice. No teasers "
            "or unresolved mysteries. All events must be legible through conversation. Write a "
            f"one-sentence plot summary for story history. Budget: {target_words} spoken words. {brief}",
            NewDialoguePlan,
        )
        plan = DialoguePlan.model_validate(new_plan.model_dump())
    aitah = ("Open with 'Am I the Asshole for ...?' and end with a specific 'am I the asshole' "
             "verdict question. Give both sides credible reasons." if inputs.get("theme") == "AITAH - Am I The Asshole" else "")
    minimum_words = math.ceil(target_words * 0.9)
    maximum_words = math.floor(target_words * 1.1)
    lines = llm.structured(
        "Dramatize the supplied plot faithfully, preserving relationships, choices, chronology "
        "and outcome, including what a revealed object is for or what someone decides to do with it. "
        "Make every material fact in the resolution audible. Tell the entire story through natural dialogue. Start mid-situation with "
        "a hook. Let each reply react to what was just said, reveal stakes or change a decision. "
        "Give characters distinct rhythms, interruptions, and intentions. Use short playable "
        "turns. Avoid exposition dumps, a narrator, attributions, stage directions and spoken "
        "speaker labels. Let the animation show physical actions. Refer to objects naturally, for "
        "example 'Here is the report' or 'Can you read this?', without saying 'I am sliding it' "
        "or describing every gesture aloud. Put the exact cast name only in speaker, and only the words to say in "
        "text. For each turn, set emotion to neutral, angry, happy, surprised, or sad based on what "
        "that character feels at that moment; vary it when the situation changes and avoid exaggerated "
        "reactions for ordinary lines. Use punctuation that fits the delivery without adding stage "
        f"directions. Use every cast member. Aim for {target_words} spoken words total. Count only "
        f"the text fields. Before returning, edit them into the range {minimum_words}–{maximum_words} words. "
        f"{aitah} {brief} Fixed plot and cast: {plan.model_dump_json()}. Revision feedback: {feedback or ''}",
        NewDialogueLines,
    )
    dialogue = Dialogue(plan=plan, turns=[Turn.model_validate(turn.model_dump()) for turn in lines.turns])
    script = dialogue.spoken_text()
    if len(script) > max(10_000, target_words * 16):
        raise ValueError("Dialogue is too long for the requested word budget")
    return StoryDraft(script=script, summary=plan.summary, title=plan.title, narrator=None, dialogue=dialogue)


def expand_dialogue(draft: StoryDraft, target_words: int, llm: Ollama | OpenAI,
                    attempt: int) -> StoryDraft:
    if draft.dialogue is None:
        raise ValueError("Only dialogue can be expanded turn by turn")
    dialogue = draft.dialogue
    index = max(1, (len(dialogue.turns) // 3, 2 * len(dialogue.turns) // 3)[attempt % 2])
    missing = math.ceil(target_words * .98) - len(draft.script.split())
    additions = llm.structured(
        "Insert new, short spoken turns between the two marked lines of this dialogue. "
        "Keep the plot, chronology, cast, existing lines, and ending intact. Add a meaningful "
        "reaction, obstacle, or inference that develops the current conflict; no filler, repetition, "
        "new character, or invented outcome. Return only the new turns, each with an exact cast "
        "speaker name, spoken text, and a fitting emotion cue. The added text should total about "
        f"{missing} words. Count only text fields. The complete dialogue currently has "
        f"{len(draft.script.split())} words and needs {target_words} (acceptable range "
        f"{math.ceil(target_words * .9)}–{math.floor(target_words * 1.1)}). "
        f"Insert after: {dialogue.turns[index - 1].model_dump_json()}. "
        f"Continue into: {dialogue.turns[index].model_dump_json()}. "
        f"Full plot and script: {draft.review_text()}",
        NewDialogueLines,
    )
    seen = {" ".join(turn.text.casefold().split()) for turn in dialogue.turns}
    fresh: list[Turn] = []
    for turn in additions.turns:
        key = " ".join(turn.text.casefold().split())
        if key not in seen:
            fresh.append(Turn.model_validate(turn.model_dump()))
            seen.add(key)
    expanded = Dialogue(plan=dialogue.plan,
                        turns=[*dialogue.turns[:index], *fresh, *dialogue.turns[index:]])
    expanded.validate_delivery()
    return StoryDraft(script=expanded.spoken_text(), summary=draft.summary, title=draft.title,
                      narrator=None, dialogue=expanded)


def generate_story(inputs: dict[str, Any], recent: list[str], llm: Ollama | OpenAI, note: str | None = None, feedback: str | None = None, plan: DialoguePlan | None = None) -> StoryDraft:
    target_words = script_word_budget(inputs)
    if inputs.get("story_format") in ("dialogue", "animated_dialogue"):
        return _generate_dialogue(inputs, recent, llm, target_words, note, feedback, plan)
    prompt = (Path(__file__).with_name("story_prompt.txt").read_text(encoding="utf-8").format(
        theme=inputs.get("theme", "random"),
        target_duration=inputs["target_duration"],
        narration_speed=inputs["narration_speed"],
        tone=inputs.get("tone") or "",
        perspective=inputs.get("perspective") or "",
        audience=inputs.get("audience") or "",
        language=inputs.get("language") or "",
        premise=inputs.get("premise") or "",
        recent="; ".join(recent),
        avoid=inputs.get("avoid") or "",
        note=note or "",
        feedback=feedback or "",
        target_words=target_words,
    ))
    result = llm.structured(prompt, StoryOutput)
    # Bound model output before storage while allowing longer requested stories.
    if len(result.narration) > max(10_000, target_words * 16):
        raise ValueError("Narration is too long for the requested word budget")
    return StoryDraft(script=result.narration, summary=result.continuity_note, narrator=result.narrator, title=result.title)


def evaluate_story(draft: StoryDraft, inputs: dict[str, object], llm: Ollama | OpenAI) -> Evaluation:
    aitah_guidance = (
        "For AITAH, check that the narrator's own consequential choice creates the dilemma, both sides "
        "have credible reasons, the story is original rather than a copied or closely retold post, "
        "the practical outcome is clear, and the closing verdict question invites listeners to judge "
        "without forcing a moral answer. "
        if inputs.get("theme") == "AITAH - Am I The Asshole" else ""
    )
    dialogue_guidance = (
        "A consequential admission, discovery or promise can change the situation entirely through "
        "conversation. Do not require physical action or a change of location. Compare the performance "
        "against the supplied plot beat by beat. Reject missing or invented "
        "events, changed motives or outcome, generic interchangeable speakers, artificial exposition, "
        "unspoken action needed to understand events, spoken labels or pervasive stage directions. "
        "A single brief reference to a visible action can be natural in conversation and is not a "
        "standalone reason to reject an otherwise coherent story. The listener should hear the "
        "intended emotion in the wording; flag a delivery cue that contradicts the line. The listener "
        "should understand what happened from the replies alone. Check the purpose and consequences "
        "of each discovery. A reveal that stops before explaining the planned outcome is incomplete. "
        "For resolution_quote, quote exact spoken words that establish the outcome. If the outcome "
        "takes several turns, quote each relevant line separately in order, without paraphrasing "
        "or requiring adjacent turns. Return an "
        "empty string if absent. In plot_mismatches, list each material plot fact missing, contradicted "
        "or invented in the spoken lines. Only give credit for facts the listener can hear. "
        "Set pass=false for a dialogue failure "
        "even when the numeric scores pass. "
        if draft.dialogue else ""
    )
    prompt = (
        "Evaluate this spoken story against its requested theme, premise, and length. Check an "
        "immediate specific hook, personal stakes, connected scenes that change the situation, "
        "meaningful protagonist action, developing curiosity through changed expectations, a supported development, a decisive climax, "
        "and a concrete payoff with brief closing tied to an earlier detail. Identify the central question "
        "and whether the ending answers it. Check plausible causality, clear relationships, natural speech, "
        "and a satisfying emotional result appropriate to the theme. For deliberate wrongdoing in workplace, "
        "family, or betrayal stories, check that the affected characters respond and the wrongdoing has "
        "a visible consequence for their choices, trust, or practical situation. Follow the supplied plot. "
        "Do not require punishment or a confrontation with an offstage wrongdoer when the planned "
        "resolution is about how the affected characters respond. "
        "do not demand an antagonist or punishment in wholesome stories or an everyday mystery. For mystery, "
        "check that earlier clues support the reveal; for wholesome stories, check that earlier details "
        "support the emotional payoff. Flashbacks and twists are optional; do not require identical beats "
        "or scene counts across stories. Rate hook, coherence, and ending "
        "from 1 to 5. Set resolved=false if the main question remains unanswered, the protagonist has no "
        "material effect, or the payoff relies on coincidence or a sudden rescuer. Set pass=false only for "
        "a specific unmet requirement; put only concrete failures and their evidence in reasons. Put "
        "positive observations only in the scores. If all scores are at "
        "least 3, resolved=true, and the core progression is present, set pass=true. Do not reject a story "
        "solely because its closing refers to an earlier detail rather than the opening itself. "
        f"{aitah_guidance}{dialogue_guidance}"
        f"Inputs: {inputs}. Story: {draft.review_text()}. Summary: {draft.summary}. Return only JSON."
    )
    result: Evaluation
    if draft.dialogue:
        review = llm.structured(prompt, DialogueEvaluation)
        problems = list(review.plot_mismatches)
        quote = review.resolution_quote.strip()
        names = "|".join(re.escape(person.name) for person in draft.dialogue.plan.cast)
        fragments = [part.strip() for part in re.split(rf"(?:^|\s)(?:{names}):\s*", quote) if part.strip()]
        if len(fragments) == 1:
            fragments = re.findall(r'[“"]([^“”"]+)[”"]', quote) or fragments
        contractions = {"i'm": "i am", "we're": "we are", "you're": "you are",
                        "they're": "they are", "it's": "it is", "that's": "that is",
                        "don't": "do not", "can't": "cannot", "won't": "will not", "isn't": "is not"}
        def canonical(value: str) -> str:
            value = value.casefold().replace("’", "'")
            value = re.sub(r"\b(?:" + "|".join(contractions) + r")\b",
                           lambda match: contractions[match.group()], value)
            return re.sub(r"[^\w]+", " ", value).strip()

        fragments = [part for fragment in fragments for part in re.split(r"\s*(?:\.{3}|…)\s*", fragment) if part.strip()]
        spoken = canonical(" ".join(turn.text for turn in draft.dialogue.turns))
        matched = bool(quote)
        cursor = 0
        for fragment in fragments:
            words = canonical(fragment)
            position = spoken.find(words, cursor) if words else -1
            if position < 0:
                matched = False
                break
            cursor = position + len(words)
        if not matched:
            problems.append("The dialogue needs a spoken line establishing the planned outcome")
        if problems:
            review.passed = False
            review.reasons = list(dict.fromkeys(problems + review.reasons))[:5]
        result = review
    else:
        result = llm.structured(prompt, Evaluation)
    if min(result.hook, result.coherence, result.ending) < 3 or not result.resolved:
        result.passed = False
    return result
