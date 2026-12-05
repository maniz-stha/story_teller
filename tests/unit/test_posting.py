import pytest
from pydantic import ValidationError

from story_teller.posting import GeneratedPostingCopy, PostingCopy, generate_posting_copy
from story_teller.story import StoryDraft


class FakeLLM:
    calls = 0

    def structured(self, prompt, schema):
        assert schema is GeneratedPostingCopy
        assert "title" not in schema.model_fields
        assert "manual posting" in prompt
        assert "story-specific" in prompt
        assert "pinned comment" in prompt
        assert "I found a message" in prompt
        assert "Approved title: The Red Buoy" in prompt
        self.calls += 1
        return schema(caption="I never expected this. Would you have opened it?", hashtags=["#story"], pinned_comment="What would you have done with the message?")


def test_one_shared_copy_generated():
    story = StoryDraft(script="I found a message. " * 20, summary="A strange message appeared", narrator="female", title="The Red Buoy")
    llm = FakeLLM()
    copy = generate_posting_copy(story, llm)
    assert copy.title == "[Full-Story] The Red Buoy"
    assert copy.pinned_comment == "What would you have done with the message?"
    assert llm.calls == 1


def test_malformed_hashtag_is_rejected():
    from pydantic import ValidationError

    try:
        PostingCopy(title="Some title", caption="Some caption", hashtags=["not a hashtag"])
    except ValidationError:
        pass
    else:
        raise AssertionError("Expected invalid hashtag to be rejected")


def test_older_copy_without_pinned_comment_remains_valid():
    copy = PostingCopy(title="Some title", caption="Some caption", hashtags=["#story"])
    assert copy.pinned_comment == ""
    assert copy.title == "[Full-Story] Some title"


def test_full_story_title_is_idempotent_and_fits_platform_limit():
    title = "[Full-Story] The Red Buoy"
    assert PostingCopy(title=title, caption="Some caption", hashtags=["#story"]).title == title
    assert PostingCopy(title="[Full-Story] " + title, caption="Some caption", hashtags=["#story"]).title == title
    long_title = PostingCopy(title="A" * 100, caption="Some caption", hashtags=["#story"]).title
    assert long_title.startswith("[Full-Story] ")
    assert len(long_title) == 100
    with pytest.raises(ValidationError):
        PostingCopy(title="x", caption="Some caption", hashtags=["#story"])


def test_generated_copy_requires_a_pinned_comment():
    story = StoryDraft(script="I found a message. " * 20, summary="A strange message appeared", narrator="female", title="The Red Buoy")

    class MissingCommentLLM:
        def structured(self, prompt, schema):
            assert "concrete detail" in prompt
            return schema.model_validate({"caption": "Would you open it?", "hashtags": ["#story"]})

    with pytest.raises(ValidationError):
        generate_posting_copy(story, MissingCommentLLM())


def test_posting_copy_requires_saved_story_title():
    story = StoryDraft(script="I found a message. " * 20, summary="A strange message appeared", narrator="female")
    with pytest.raises(ValueError, match="Story title is missing"):
        generate_posting_copy(story, FakeLLM())


def test_copy_model_cannot_return_a_second_title():
    with pytest.raises(ValidationError):
        GeneratedPostingCopy.model_validate({"title": "Different title", "caption": "Some caption", "hashtags": ["#story"], "pinned_comment": "What happened next?"})
