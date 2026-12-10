# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html
"""A book's text from its epub: chapters in reading order, paragraphs split
by blank lines, `⟨pN⟩` where printed page N starts, `«»` around italics."""

from __future__ import annotations

import bisect
import html
import json
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import asdict, dataclass, field
from functools import cached_property
from html.parser import HTMLParser
from pathlib import Path

PAGE = re.compile(r"⟨p(\d+)⟩")
BLOCKS = {
    "p",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "blockquote",
    "section",
    "tr",
}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
SKIPPED = {"head", "script", "style", "title"}


@dataclass(frozen=True)
class Chapter:
    name: str
    title: str
    text: str


@dataclass(frozen=True)
class Excerpt:
    chapter: str
    page: int
    text: str


@dataclass(frozen=True)
class _Index:
    """A chapter's text without page markers, and where each page starts in it."""

    plain: str
    starts: list[int]
    pages: list[int]
    first_page: int

    def page_at(self, offset: int) -> int:
        i = bisect.bisect_right(self.starts, offset) - 1
        return self.pages[i] if i >= 0 else self.first_page


@dataclass(frozen=True)
class Book:
    slug: str
    title: str
    author: str
    chapters: list[Chapter] = field(default_factory=list)

    def chapter(self, name: str) -> Chapter:
        return next(c for c in self.chapters if c.name == name)

    @cached_property
    def _indexes(self) -> dict[str, _Index]:
        indexes = {}
        page = 0
        for chapter in self.chapters:
            plain, starts, pages = "", [], []
            last = 0
            for m in PAGE.finditer(chapter.text):
                plain += chapter.text[last : m.start()]
                starts.append(len(plain))
                pages.append(int(m[1]))
                last = m.end()
            plain += chapter.text[last:]
            indexes[chapter.name] = _Index(plain, starts, pages, page)
            page = pages[-1] if pages else page
        return indexes

    def plain(self, name: str) -> str:
        return self._indexes[name].plain

    def locate(self, passage: str) -> tuple[str, int] | None:
        """The chapter holding the passage verbatim (`[[ ]]` removed), and the
        page its `[[` falls on."""
        term_at = passage.find("[[")
        plain = passage.replace("[[", "").replace("]]", "")
        for chapter in self.chapters:
            index = self._indexes[chapter.name]
            at = index.plain.find(plain)
            if at >= 0:
                return chapter.name, index.page_at(at + max(term_at, 0))
        return None

    def passages(self, term: str) -> list[Excerpt]:
        """Every paragraph containing the term, ignoring case."""
        wanted = term.casefold()
        found = []
        for chapter in self.chapters:
            index = self._indexes[chapter.name]
            offset = 0
            for paragraph in index.plain.split("\n\n"):
                if wanted in paragraph.casefold():
                    found.append(
                        Excerpt(chapter.name, index.page_at(offset), paragraph)
                    )
                offset += len(paragraph) + 2
        return found

    def save(self, folder: Path) -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self.slug}.json"
        data = {k: v for k, v in asdict(self).items()}
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    @classmethod
    def load(cls, folder: Path, slug: str) -> Book:
        data = json.loads((folder / f"{slug}.json").read_text(encoding="utf-8"))
        return cls(
            data["slug"],
            data["title"],
            data["author"],
            [Chapter(**c) for c in data["chapters"]],
        )


def slugify(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-") or "book"


def _italic_classes(css: str) -> set[str]:
    classes: set[str] = set()
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", css):
        if re.search(r"font-style\s*:\s*(italic|oblique)", body):
            classes.update(re.findall(r"\.([\w-]+)", selectors))
    return classes


class _Text(HTMLParser):
    """One xhtml file's paragraphs, with page markers and italics marked."""

    def __init__(self, italic: set[str]) -> None:
        super().__init__(convert_charrefs=True)
        self.italic_classes = italic
        self.paragraphs: list[str] = []
        self.headings: list[str] = []
        self.current: list[str] = []
        self.stack: list[tuple[str, bool, bool, bool]] = []
        self.italic = 0
        self.skip = 0
        self.heading = 0
        self.carry = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: v or "" for k, v in attrs}
        classes = set(a.get("class", "").split())
        pagebreak = "pagebreak" in a.get("epub:type", "") or a.get("role") == (
            "doc-pagebreak"
        )
        if pagebreak:
            number = a.get("title") or a.get("aria-label") or a.get("id", "")
            if digits := re.search(r"\d+", number):
                self.current.append(f"⟨p{int(digits[0])}⟩")
        if tag in BLOCKS:
            self._end_paragraph()
        heading = tag in HEADINGS or any(re.fullmatch(r"h\d", c, re.I) for c in classes)
        italic = tag in ("i", "em") or bool(classes & self.italic_classes)
        skip = tag in SKIPPED or pagebreak
        if italic and not self.italic and not self.skip:
            self.current.append("«")
        self.italic += italic
        self.skip += skip
        self.heading += heading
        self.stack.append((tag, italic, skip, heading))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        while self.stack:
            name, italic, skip, heading = self.stack.pop()
            self.italic -= italic
            self.skip -= skip
            if italic and not self.italic and not self.skip:
                self.current.append("»")
            if name in BLOCKS:
                self._end_paragraph()
            self.heading -= heading
            if name == tag:
                break

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.current.append(data)

    def _end_paragraph(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.current)).strip()
        text = re.sub(r"«(\s*)»", r"\1", text)
        text = re.sub(r"«\s+", " «", text).replace(" »", "» ").strip()
        text = re.sub(r"\s+", " ", text)
        self.current = []
        if not text:
            return
        words = PAGE.sub("", text).replace("«", "").replace("»", "").strip()
        if self.heading and not self.headings and not self.paragraphs and words:
            # The chapter's title; later headings are part of its text.
            self.headings.append(words)
            self.carry += _markers(text)
            return
        if not PAGE.sub("", text).strip():
            self.carry += text
            return
        self.paragraphs.append(self.carry + text)
        self.carry = ""

    def close(self) -> None:
        super().close()
        self._end_paragraph()


def _markers(text: str) -> str:
    return "".join(m[0] for m in PAGE.finditer(text))


def read_epub(path: Path, slug: str = "") -> Book:
    with zipfile.ZipFile(path) as z:
        container = ET.fromstring(z.read("META-INF/container.xml"))
        opf_path = next(e for e in container.iter() if e.tag.endswith("rootfile")).get(
            "full-path", ""
        )
        base = posixpath.dirname(opf_path)
        opf = ET.fromstring(z.read(opf_path))

        def text_of(name: str) -> str:
            e = next((e for e in opf.iter() if e.tag.endswith("}" + name)), None)
            return (e.text or "").strip() if e is not None else ""

        manifest = {
            item.get("id"): item
            for item in opf.iter()
            if item.tag.endswith("}item") and item.get("id")
        }
        css = "".join(
            z.read(name).decode("utf-8", "replace")
            for name in z.namelist()
            if name.lower().endswith(".css")
        )
        italic = _italic_classes(css)
        toc = _toc_titles(z, base, manifest)
        chapters = []
        for ref in opf.iter():
            if not ref.tag.endswith("}itemref"):
                continue
            item = manifest.get(ref.get("idref"))
            if item is None:
                continue
            href = posixpath.normpath(posixpath.join(base, item.get("href", "")))
            parser = _Text(italic)
            parser.feed(z.read(href).decode("utf-8", "replace"))
            parser.close()
            name = posixpath.splitext(posixpath.basename(href))[0]
            heading = " ".join(parser.headings[:1])
            title = (
                toc.get(href)
                or (heading and _capwords(heading))
                or name.replace("_", " ").capitalize()
            )
            chapters.append(Chapter(name, title, "\n\n".join(parser.paragraphs)))
    title = text_of("title") or Path(path).stem
    return Book(slug or slugify(title), title, text_of("creator"), chapters)


def _capwords(heading: str) -> str:
    return (
        " ".join(w.capitalize() for w in heading.split())
        if heading.isupper()
        else heading
    )


def _toc_titles(z: zipfile.ZipFile, base: str, manifest: dict) -> dict[str, str]:
    """Spine file path → its table-of-contents label (EPUB 3 nav, else NCX)."""
    titles: dict[str, str] = {}
    for item in manifest.values():
        props = item.get("properties", "")
        href = posixpath.join(base, item.get("href", ""))
        folder = posixpath.dirname(href)
        if "nav" in props.split():
            raw = z.read(href).decode("utf-8", "replace")
            # Only the table of contents: a page list links every page number.
            navs = re.findall(r"<nav\b([^>]*)>(.*?)</nav>", raw, re.S)
            raw = "".join(
                body for attrs, body in navs if "toc" in attrs or len(navs) == 1
            )
            for target, label in re.findall(
                r'<a[^>]*href="([^"#]+)[^"]*"[^>]*>(.*?)</a>', raw, re.S
            ):
                label = html.unescape(re.sub(r"<[^>]+>", "", label)).strip()
                path = posixpath.normpath(posixpath.join(folder, target))
                if label:
                    titles.setdefault(path, label)
        elif item.get("media-type") == "application/x-dtbncx+xml" and not titles:
            ncx = ET.fromstring(z.read(href))
            for point in ncx.iter():
                if not point.tag.endswith("}navPoint"):
                    continue
                label = "".join(
                    t.text or "" for t in point.iter() if t.tag.endswith("}text")
                ).strip()
                src = next(
                    (c.get("src", "") for c in point if c.tag.endswith("}content")), ""
                )
                path = posixpath.normpath(posixpath.join(folder, src.split("#")[0]))
                if label and src:
                    titles.setdefault(path, label)
    return titles
