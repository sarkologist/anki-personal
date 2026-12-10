# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""Repairing a book card the learner rejected: a writer revises it from the
book's text, code checks the passage is verbatim, and an independent
reviewer must test every answer that could fill the blank."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol

from .book import Book, Excerpt
from .cards import Candidate, problems

MAX_EXCERPTS = 40
MAX_EXCERPT_CHARS = 40_000
CONTEXT_PARAGRAPHS = 2

RULES = """\
Each note makes two cloze cards from one passage of the book:
- term card: the passage with the term blanked (the cue, if any, shown inside
  the blank), then "<lang>, <pos>" and "[blank] — <meaning>". The learner must
  produce the term.
- meaning card: the passage with the term visible and the meaning hidden (the
  inline gloss, if any, hidden too). The learner must produce the meaning.
The headword line, literal translation and note are shown only on the back
of both cards, after the answer.

Rules:
1. One target per note.
2. The context is the book's own passage, which the learner has read closely.
   Keep it short: the sentence containing the term, plus neighbouring text
   only when needed to make the term recoverable. Max ~70 words.
3. The term card must have one answer. List every answer the learner could
   give for the blank given passage + lang/pos + meaning + cue: English
   synonyms, French near-synonyms (the learner studies French), other terms
   from this book. If more than the term fits, fix it with the least
   revealing change, in this order: (a) more of the passage, (b) a short
   semantic cue such as a literal gloss or the source ("Vulgate", "Rig
   Veda"), (c) last resort, a first-letters cue like "d…". Remove a
   first-letters cue that is not needed. The meaning line aids
   understanding; the passage should carry the recall wherever possible.
4. A word the learner reported answering instead must be ruled out by the
   card, and tested as an alternative exactly as the learner wrote it.
5. The meaning card must not give the meaning away: nothing visible on it
   may state the meaning except the hidden inline gloss.
6. One sense: the meaning is the sense used in this passage. Facts in the
   note must be right; say less rather than guess.

The passage must be copied character for character from the book excerpts
below: keep «» (italics) exactly, keep blank lines between paragraphs as
"\\n\\n", and wrap one occurrence of the term in [[ ]]. It is checked
mechanically; anything else is rejected. You may use another occurrence of
the term from the excerpts if its passage pins the term better.
"""

STRING_OR_NULL = {"type": ["string", "null"]}
CANDIDATE_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "headword",
        "term",
        "lang",
        "pos",
        "passage",
        "meaning",
        "inline_gloss",
        "literal",
        "note",
        "cue",
    ],
    "properties": {
        "headword": {"type": "string"},
        "term": {"type": "string"},
        "lang": {"type": "string"},
        "pos": {"type": "string"},
        "passage": {"type": "string"},
        "meaning": {"type": "string"},
        "inline_gloss": STRING_OR_NULL,
        "literal": STRING_OR_NULL,
        "note": STRING_OR_NULL,
        "cue": STRING_OR_NULL,
    },
}
WRITER_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "candidate", "competitors", "reason"],
    "properties": {
        "verdict": {"type": "string", "enum": ["revise", "drop"]},
        "candidate": CANDIDATE_SCHEMA,
        "competitors": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
    },
}
REVIEW_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["alternatives", "problems", "approved"],
    "properties": {
        "alternatives": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["answer", "fits", "why"],
                "properties": {
                    "answer": {"type": "string"},
                    "fits": {"type": "boolean"},
                    "why": {"type": "string"},
                },
            },
        },
        "problems": {"type": "array", "items": {"type": "string"}},
        "approved": {"type": "boolean"},
    },
}


class Generator(Protocol):
    def request(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class Repaired:
    candidate: Candidate
    title: str
    review: dict[str, Any]


@dataclass(frozen=True)
class Failed:
    reason: str
    # The writer judged the term uncardable; hand over without retrying.
    give_up: bool = False


def term_card(c: Candidate) -> str:
    """The term card as the learner sees it, in plain text."""
    blank = "[" + (c.cue or "...") + "]"
    start, end = c.passage.index("[["), c.passage.index("]]") + 2
    return (
        c.passage[:start]
        + blank
        + c.passage[end:]
        + f"\n\n{c.lang}, {c.pos}\n{blank} — {c.meaning}"
    )


def reported(job: Any) -> list[str]:
    return list(dict.fromkeys(e["answered"] for e in job.feedback if e.get("answered")))


def _excerpts(book: Book, c: Candidate) -> list[Excerpt]:
    """The paragraphs around the card's passage, then every paragraph with the term."""
    excerpts: list[Excerpt] = []
    plain = book.plain(c.chapter)
    first_line = c.passage.replace("[[", "").replace("]]", "").split("\n\n")[0]
    paragraphs = plain.split("\n\n")
    here = next((i for i, p in enumerate(paragraphs) if first_line in p), None)
    if here is not None:
        around = paragraphs[
            max(0, here - CONTEXT_PARAGRAPHS) : here + CONTEXT_PARAGRAPHS + 1
        ]
        excerpts.append(Excerpt(c.chapter, c.page, "\n\n".join(around)))
    # A term across italic runs ("stoicheīa toū» «kósmou") is found by its first run.
    searches = dict.fromkeys(w.split("»")[0].strip("«» ") for w in (c.term, c.headword))
    total = sum(len(e.text) for e in excerpts)
    for excerpt in (e for w in searches if w for e in book.passages(w)):
        if (
            total + len(excerpt.text) > MAX_EXCERPT_CHARS
            or len(excerpts) >= MAX_EXCERPTS
        ):
            break
        if any(excerpt.text in e.text for e in excerpts):
            continue
        excerpts.append(excerpt)
        total += len(excerpt.text)
    return excerpts


def _card_json(c: Candidate) -> str:
    data = c.stored()
    for key in ("chapter", "page"):
        data.pop(key)
    return json.dumps(data, ensure_ascii=False, indent=1)


def writer_prompt(job: Any, book: Book, problems_found: Sequence[str] = ()) -> str:
    c = job.candidate
    lines = [
        f"You are repairing one Anki card for a close reader of {book.title}"
        f" by {book.author}. The learner rejected the current card.",
        "",
        RULES,
        "## The card now",
        "",
        "Term card as shown:",
        term_card(c),
        "",
        "As data:",
        _card_json(c),
        "",
        "## The learner's feedback, oldest first",
    ]
    for entry in job.feedback:
        parts = []
        if entry.get("answered"):
            parts.append(f'answered "{entry["answered"]}" instead')
        if entry.get("note"):
            parts.append(f"said: {entry['note']}")
        lines.append("- " + ("; ".join(parts) or "asked for a different card"))
    if words := reported(job):
        lines += [
            "",
            "The revised card must rule out: " + ", ".join(f'"{w}"' for w in words),
        ]
    if job.lessons:
        lines += ["", "## Earlier revisions were rejected because"]
        lines += [f"- {lesson}" for lesson in job.lessons]
    if problems_found:
        lines += ["", "## Your last answer failed these checks; fix them"]
        lines += [f"- {p}" for p in problems_found]
    lines += ["", "## Book excerpts", ""]
    for e in _excerpts(book, c):
        lines += [f"[{e.chapter}, p. {e.page}]", e.text, ""]
    lines += [
        'Reply with verdict "revise" and the revised card, listing in'
        " competitors each answer you considered and how the card rules it"
        ' out. Reply "drop" only if no passage in the book can make the term'
        " card answerable without giving the term away; say why in reason.",
    ]
    return "\n".join(lines)


def reviewer_prompt(job: Any, candidate: Candidate, book: Book) -> str:
    lines = [
        f"You are the independent reviewer of one Anki card for a close reader"
        f" of {book.title} by {book.author}. Another model wrote it; assume"
        " nothing in it is right until you have checked it.",
        "",
        RULES,
        "## The card",
        "",
        "Term card as shown:",
        term_card(candidate),
        "",
        "As data:",
        _card_json(candidate),
        "",
    ]
    words = reported(job)
    if words:
        lines += [
            "The learner answered "
            + ", ".join(f'"{w}"' for w in words)
            + " on an earlier version. List each as an alternative, exactly as"
            " written, and say whether it still fits.",
            "",
        ]
    lines += [
        "The passage has already been checked by code to be verbatim from the"
        " book; do not check that again. The book text around it, for its sense:",
        "",
        *(e.text for e in _excerpts(book, candidate)[:1]),
        "",
        "Answer the term card yourself as the learner: someone who has read the"
        " book closely, knows English well, has intermediate French and knows"
        " the book's other terms. In alternatives, list every answer you"
        " considered other than the term; fits is true if it fills the blank as"
        " well as the term given everything shown. In problems, list only what"
        " is definitely wrong with the card as given: a wrong meaning, literal"
        " or fact in the note, a meaning card that gives the meaning away, a cue"
        " that is not needed. No conditional or possible problems, and nothing"
        " the card already does right. approved is true only if no alternative"
        " fits and there are no problems.",
    ]
    return "\n".join(lines)


def _bare(answer: Any) -> str:
    return str(answer or "").replace("«", "").replace("»", "").strip().casefold()


def _rejection(
    review: dict[str, Any], words: list[str], candidate: Candidate
) -> str | None:
    # Reviewers sometimes list the card's own answer; it is no competitor.
    own = {_bare(candidate.term), _bare(candidate.headword)}
    alternatives = [
        a for a in review.get("alternatives") or [] if _bare(a.get("answer")) not in own
    ]
    tested = {str(a.get("answer", "")).strip().casefold() for a in alternatives}
    if missing := [w for w in words if w.casefold() not in tested]:
        return "the reviewer did not test " + ", ".join(missing)
    fitting = [a for a in alternatives if a.get("fits")]
    if fitting:
        return "; ".join(
            f"{a.get('answer')} also fits: {a.get('why', '')}".strip() for a in fitting
        )
    if found := review.get("problems"):
        return "; ".join(str(p) for p in found)
    if not review.get("approved"):
        return "the reviewer did not approve it"
    return None


def repair(generator: Generator, job: Any, book: Book) -> Repaired | Failed:
    """One repair attempt: a writer call (plus one retry if its card fails the
    mechanical checks) and a review call."""
    found: list[str] = []
    candidate = None
    for _attempt in range(2):
        reply = generator.request(writer_prompt(job, book, found), WRITER_SCHEMA)
        if reply.get("verdict") == "drop":
            return Failed(str(reply.get("reason") or "the writer dropped it"), True)
        draft = Candidate.from_dict(
            {**reply.get("candidate", {}), "chapter": "", "page": 0}
        )
        located = book.locate(draft.passage) if "[[" in draft.passage else None
        if located:
            draft = replace(draft, chapter=located[0], page=located[1])
        found = problems(draft, book)
        if not found:
            candidate = draft
            break
    if candidate is None:
        return Failed("the revised card failed checks: " + "; ".join(found))
    review = generator.request(reviewer_prompt(job, candidate, book), REVIEW_SCHEMA)
    if reason := _rejection(review, reported(job), candidate):
        return Failed(reason)
    title = (
        job.title
        if candidate.chapter == job.candidate.chapter
        else book.chapter(candidate.chapter).title
    )
    return Repaired(candidate, title, review)
