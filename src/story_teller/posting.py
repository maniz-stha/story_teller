from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, field_validator

from .story import Ollama, OpenAI, StoryDraft

FULL_STORY_PREFIX = "[Full-Story] "


def full_story_title(title: str) -> str:
    base = title.strip()
    while base.startswith(FULL_STORY_PREFIX):
        base = base[len(FULL_STORY_PREFIX):].strip()
    return FULL_STORY_PREFIX + base[:100 - len(FULL_STORY_PREFIX)].rstrip()


class PostingCopy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: str = Field(min_length=3, max_length=100)
    caption: str = Field(min_length=3, max_length=2200)
    hashtags: list[Annotated[str, Field(min_length=2, max_length=50, pattern=r"^#[A-Za-z0-9_]+$")]] = Field(min_length=1, max_length=10)
    pinned_comment: str = Field(default="", max_length=300)

    @field_validator("title", mode="before")
    @classmethod
    def prefix_title(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        title = full_story_title(value)
        if len(title) < len(FULL_STORY_PREFIX) + 3:
            raise ValueError("Title must have at least three characters after the prefix")
        return title


class GeneratedPostingCopy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    caption: str = Field(min_length=3, max_length=2200)
    hashtags: list[Annotated[str, Field(min_length=2, max_length=50, pattern=r"^#[A-Za-z0-9_]+$")]] = Field(min_length=1, max_length=10)
    pinned_comment: str = Field(min_length=3, max_length=300)


def generate_posting_copy(story: StoryDraft, llm: Ollama | OpenAI) -> PostingCopy:
    if not story.title:
        raise ValueError("Story title is missing; cannot prepare posting copy")
    generated = llm.structured(
        "Create a caption, relevant hashtags, and a pinned comment for manual posting on short-video platforms. "
        "The approved story title is provided for context; do not return a new title. "
        "Keep the caption spoiler-free and end it with one story-specific invitation to respond. "
        "Write the first pinned comment as one concrete question that names a concrete detail, "
        "choice, or consequence unique to this story; "
        "do not repeat the caption verbatim. Avoid generic engagement bait, requests for likes or follows, "
        "spoilers, and false claims. Each hashtag starts with # and contains no spaces. Return JSON only. "
        f"Approved title: {story.title}. Story: {story.review_text()}",
        GeneratedPostingCopy,
    )
    return PostingCopy(title=story.title, **generated.model_dump())
