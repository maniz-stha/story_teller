from story_teller.captions import CaptionCue
from story_teller.story_parts import suggested_parts


def test_question_beats_nearer_clock_split_and_preserves_payoff():
    cues = [
        CaptionCue("Who signed my name?", 0, 133),
        CaptionCue("I put the envelope down.", 135, 159),
        CaptionCue("My sister finally recognized the handwriting.", 161, 309),
    ]
    story = "Who signed my name? I put the envelope down. My sister finally recognized the handwriting."
    assert suggested_parts(story, cues, 310000) == [
        {"end_ms": 134000, "ending": "Who signed my name?"}, {"end_ms": 310000, "ending": ""}]


def test_plan_can_add_a_part_to_avoid_mid_sentence_cuts():
    cues = [CaptionCue("I waited.", 0, 119), CaptionCue("Someone knocked.", 121, 239),
            CaptionCue("My brother opened the door.", 241, 360)]
    plan = suggested_parts("I waited. Someone knocked. My brother opened the door.", cues, 360000)
    assert [part["end_ms"] for part in plan] == [120000, 240000, 360000]


def test_no_cut_inside_cue_abbreviation_or_reported_dialogue():
    cues = [CaptionCue("I met Dr.", 0, 80), CaptionCue("Brown. “Who?”", 80, 142),
            CaptionCue("Claire asked. Then she left.", 144, 300)]
    assert suggested_parts("I met Dr. Brown. “Who?” Claire asked. Then she left.", cues, 300000) == []


def test_uses_script_punctuation_and_rejects_misaligned_words():
    story = "I found the key. What would it open? I tried the shed."
    cues = [CaptionCue("I found the key. What", 0, 81), CaptionCue("would it open", 81, 129),
            CaptionCue("I tried the shed.", 131, 299)]
    assert suggested_parts(story, cues, 300000)[0] == {"end_ms": 130000, "ending": "What would it open?"}
    assert suggested_parts(story, [cues[0], CaptionCue("new words", 81, 129), cues[-1]], 300000) == []
