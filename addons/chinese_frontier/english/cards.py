# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""A book term card: its structured candidate, and the note fields it renders
to. The HTML is the Kasch pipeline's (`~/anki-kasch-frontier/build.py`), so
notes it added parse back exactly."""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass, fields
from typing import Any

from .book import Book

MAX_WORDS = 90


@dataclass(frozen=True)
class Candidate:
    headword: str
    term: str
    lang: str
    pos: str
    chapter: str
    page: int
    # Verbatim book text, `«»` for italics, the clozed term in `[[ ]]` once.
    passage: str
    meaning: str
    inline_gloss: str | None = None
    literal: str | None = None
    note: str | None = None
    cue: str | None = None

    def stored(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Candidate:
        names = {f.name for f in fields(cls)}
        values = {k: v for k, v in data.items() if k in names}
        for key in ("inline_gloss", "literal", "note", "cue"):
            values[key] = values.get(key) or None
        values["page"] = int(values.get("page") or 0)
        return cls(**{k: values.get(k, "") for k in names})


@dataclass(frozen=True)
class Parsed:
    candidate: Candidate
    label: str
    page: int
    title: str


def _esc(text: str) -> str:
    return html.escape(text, quote=False)


def _italics(text: str) -> str:
    return re.sub(r"«(.*?)»", r"<i>\1</i>", text, flags=re.S)


def _plain(text: str) -> str:
    return html.unescape(text.replace("<i>", "«").replace("</i>", "»"))


def render(c: Candidate, *, label: str, title: str) -> dict[str, str]:
    p = c.passage
    m = re.search(r"\[\[(.*?)\]\]", p)
    assert m, "passage has no [[term]]"
    cloze = "{{c1::" + m[1] + ("::" + c.cue.replace("}", "") if c.cue else "") + "}}"
    p = p[: m.start()] + "\x00" + p[m.end() :]
    gloss = c.inline_gloss
    if gloss and gloss in p:
        p = p.replace(gloss, "\x01", 1)
    p = (
        _esc(p)
        .replace("\x00", cloze)
        .replace("\x01", "{{c2::" + _esc(gloss or "") + "}}")
    )
    p = _italics(p)
    text = (
        f"<div>{p}</div><div><br></div>"
        f"<div><i>{_esc(c.lang)}</i>, {_esc(c.pos)}</div>"
        f"<div>{{{{c1::{_esc(c.headword)}}}}} — {{{{c2::{_esc(c.meaning)}}}}}</div>"
    )
    extra = f"<div><b>{_esc(c.headword)}</b> · {_esc(c.lang)} · {_esc(c.pos)}</div>"
    if c.literal:
        extra += f"<div>literally ‘{_esc(c.literal)}’</div>"
    if c.note:
        extra += f"<div><br></div><div>{_italics(_esc(c.note))}</div>"
    return {"Text": text, "Extra": extra, "source": f"{label}, p. {c.page} ({title})"}


TEXT = re.compile(
    r"<div>(?P<passage>.*)</div><div><br></div>"
    r"<div><i>(?P<lang>[^<]*)</i>, (?P<pos>[^<]*)</div>"
    r"<div>\{\{c1::(?P<headword>[^{}]*)\}\} — \{\{c2::(?P<meaning>[^{}]*)\}\}</div>",
    re.S,
)
EXTRA = re.compile(
    r"<div><b>(?P<headword>[^<]*)</b> · (?P<lang>[^<]*) · (?P<pos>[^<]*)</div>"
    r"(?:<div>literally ‘(?P<literal>.*?)’</div>)?"
    r"(?:<div><br></div><div>(?P<note>.*)</div>)?",
    re.S,
)
SOURCE = re.compile(r"(?P<label>.+), p\. (?P<page>\d+) \((?P<title>.*)\)", re.S)
C1 = re.compile(r"\{\{c1::((?:(?!::|\}\}).)*)(?:::((?:(?!\}\}).)*))?\}\}", re.S)
C2 = re.compile(r"\{\{c2::((?:(?!\}\}).)*)\}\}", re.S)


def parse(note_fields: dict[str, str]) -> Parsed | None:
    """The candidate a note's fields render from; None unless they match exactly.

    The chapter is not in the fields: locate the passage in the book for it."""
    text = TEXT.fullmatch(note_fields.get("Text", ""))
    # Keep the illustration out of the book annotation on the next repair.
    extra_html = re.sub(
        r'<div class="frontier-image">(?:<a [^>]*>)?<img src="agent-[0-9a-f]{24}(?:-[0-9a-f]{40})?[.]jpg">(?:</a>)?</div>$',
        "",
        note_fields.get("Extra", ""),
    )
    extra = EXTRA.fullmatch(extra_html)
    source = SOURCE.fullmatch(note_fields.get("source", ""))
    if not (text and extra and source):
        return None
    if any(text[k] != extra[k] for k in ("headword", "lang", "pos")):
        return None
    passage = text["passage"]
    terms = list(C1.finditer(passage))
    glosses = list(C2.finditer(passage))
    if len(terms) != 1 or len(glosses) > 1:
        return None
    term = terms[0]
    gloss = _plain(glosses[0][1]) if glosses else None
    marked = passage.replace(term[0], "\x00")
    if glosses:
        marked = marked.replace(glosses[0][0], "\x01")
    # render() puts the raw term in the cloze before turning «» into <i>.
    raw_term = term[1].replace("<i>", "«").replace("</i>", "»")
    plain = (
        _plain(marked).replace("\x00", f"[[{raw_term}]]").replace("\x01", gloss or "")
    )
    candidate = Candidate(
        headword=_plain(text["headword"]),
        term=raw_term,
        lang=_plain(text["lang"]),
        pos=_plain(text["pos"]),
        chapter="",
        page=int(source["page"]),
        passage=plain,
        meaning=_plain(text["meaning"]),
        inline_gloss=gloss,
        literal=_plain(extra["literal"]) if extra["literal"] else None,
        note=_plain(extra["note"]) if extra["note"] else None,
        cue=term[2] or None,
    )
    parsed = Parsed(candidate, source["label"], int(source["page"]), source["title"])
    if render(candidate, label=parsed.label, title=parsed.title) != dict(
        Text=note_fields["Text"],
        Extra=extra_html,
        source=note_fields["source"],
    ):
        return None
    return parsed


def problems(c: Candidate, book: Book) -> list[str]:
    """What stops the candidate becoming a card; checked before any review."""
    errors = [
        f"missing {name}"
        for name in ("headword", "term", "lang", "pos", "passage", "meaning")
        if not str(getattr(c, name) or "").strip()
    ]
    if errors:
        return errors
    clozes = re.findall(r"\[\[(.*?)\]\]", c.passage)
    if len(clozes) != 1 or c.passage.count("[[") != 1 or c.passage.count("]]") != 1:
        return ["passage must contain exactly one [[ ]]"]
    if clozes[0] != c.term:
        errors.append(f"the [[ ]] holds {clozes[0]!r}, not the term {c.term!r}")
    if book.locate(c.passage) is None:
        errors.append("passage is not verbatim from the book")
    outside = re.sub(r"\[\[.*?\]\]", "\x00", c.passage)
    if c.inline_gloss and c.inline_gloss not in outside:
        errors.append("inline_gloss is not in the passage outside the term")
    words = len(c.passage.replace("[[", "").replace("]]", "").split())
    if words > MAX_WORDS:
        errors.append(f"passage is {words} words; keep it under {MAX_WORDS}")
    # The cue and term go into the note unescaped, as the pipeline wrote them.
    for name in ("cue", "term"):
        value = getattr(c, name) or ""
        if any(ch in value for ch in "<>&") or "}}" in value or "::" in value:
            errors.append(f"{name} may not contain <, >, &, :: or }}}}")
    return errors
