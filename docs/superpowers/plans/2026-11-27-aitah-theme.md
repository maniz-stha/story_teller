# AITAH Theme Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add original AITAH stories to selectable and Random themes without changing existing themes' narration rules.

**Architecture:** Reuse the existing theme resolution and shared writer/evaluator, with theme-conditional AITAH instructions. No new runtime dependencies or API fields.

**Tech Stack:** Python, FastAPI, plain HTML, pytest.

**Spec:** [AITAH theme design](../specs/2026-11-27-aitah-theme-design.md).

## Global Constraints

- AITAH narration opens “Am I the Asshole for…” and closes by asking listeners for a verdict.
- Other themes retain their current endings. Stories are original fiction.
- Tests make no live model calls.

## Review Focus

- The Random pool includes AITAH but never `other`.
- Saved AITAH settings remain valid on reload.
- The writer's general no-engagement-question rule has only the AITAH exception.
- The evaluator checks AITAH format only for AITAH runs.

---

### Task 1: Theme selection and interface

**Files:** `src/story_teller/service.py`, `src/story_teller/templates/index.html`, `tests/unit/test_lifecycle.py`, `tests/integration/test_api_inputs.py`.

- [x] Write and run failing tests for AITAH settings, resolved tone, and Random selection.
- [x] Add the theme to the existing pool and selector, and a fitting default tone.
- [x] Run focused tests to green.

### Task 2: Writer and evaluator

**Files:** `src/story_teller/story_prompt.txt`, `src/story_teller/story.py`, `src/story_teller/pipeline.py`, `tests/unit/test_story.py`, `tests/integration/test_story_pipeline.py`.

- [x] Write and run failing tests for the rendered AITAH prompt and scoped evaluation.
- [x] Add AITAH-specific writing and evaluation instructions; update prompt versions.
- [x] Run focused tests to green.

### Task 3: Documentation and verification

**Files:** `docs/product-requirements.md`.

- [x] Document the new theme and its narration exception.
- [x] Run full pytest, Ruff, mypy, and diff checks. Review the full diff.
