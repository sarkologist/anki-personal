# Copyright: Ankitects Pty Ltd and contributors
# License: GNU AGPL, version 3 or later; http://www.gnu.org/licenses/agpl.html

from __future__ import annotations

import base64
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock

import pytest

from .test_agent_queue import FakeAgent, Harness, context, note_patch, result, settings
from .test_agent_queue import store as store  # noqa: PLC0414
from .test_chinese_frontier import admit, setup_sentence
from .test_chinese_frontier import collection as collection  # noqa: PLC0414
from .test_chinese_frontier import lexicon as lexicon  # noqa: PLC0414
from .test_english_frontier import book as book  # noqa: PLC0414

MARKER = "[[image:web:pear fruit]]"


def sample():
    from anki.agent_images import encode_image

    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    )
    return encode_image(png, 42)


def test_queue_stages_images_until_apply(store, collection, monkeypatch):
    patch = replace(note_patch(), field_updates={"Back": "fruit<br>" + MARKER})
    thread = store.create_thread(
        context(), settings(), "Add a web photo of pear fruit to the back", 11
    )
    harness = Harness(
        store, FakeAgent([result("ok", (patch,)), result("ok", (patch,))])
    )
    calls = []

    def fetch(kind, query, *args):
        calls.append((kind, query))
        return sample()

    monkeypatch.setattr("anki.agent_images.fetch_image", fetch)
    harness.runner.run_once()
    proposal = store.current_proposal(thread.id)
    assert proposal and "images" in proposal.base
    from editor_agent_pane.proposal_images import image_preview, import_images

    assert "data:image/jpeg;base64," in image_preview(proposal.base)
    store.reply(thread.id, "Keep it")
    harness.runner.run_once()
    assert calls == [("web", "pear fruit")]
    assert sample()["data"] not in harness.agent.calls[-1]["prompt"]
    assert not list(Path(collection.media.dir()).glob("agent-*"))
    applied = import_images(collection, patch, proposal.base)
    back = applied.field_updates["Back"]
    assert "fruit<br>" in back and MARKER not in back
    assert "curid=42" in back
    assert (
        len(
            collection.media.files_in_str(
                collection.models.by_name("Basic")["id"], back
            )
        )
        == 1
    )


def test_frontier_image_only_on_back(collection, lexicon):
    settings_, original, _, draft = setup_sentence(collection)
    draft = replace(draft, image=sample())
    restored = type(draft).from_dict(draft.as_dict())
    result_ = admit(collection, settings_, {"images": "web"}, [restored], lexicon)
    note = collection.get_note(result_.admitted[0])
    card = note.cards()[0]
    assert "<img" in card.answer() and "<img" not in card.question()
    assert "<img" not in collection.get_note(original.id)["Back"]


def test_rejects_non_raster_data():
    from anki.agent_images import encode_image

    with pytest.raises(ValueError):
        encode_image(b"<svg><script/></svg>", 0)


def test_image_generation_never_reads_a_path_from_model(tmp_path):
    from anki.agent_images import generated_file

    file = tmp_path / "personal.png"
    file.write_bytes(b"private")
    with pytest.raises(ValueError):
        generated_file(tmp_path, [{"type": "agent_message", "text": str(file)}])


def test_generated_images_respect_frontier_budget(monkeypatch):
    from chinese_frontier.illustrations import illustrate
    from chinese_frontier.providers import CALL_BUDGET, CallBudget

    monkeypatch.setattr(
        "chinese_frontier.illustrations.resolve_cli", lambda *_: "codex"
    )
    config = {"images": "generate", CALL_BUDGET: CallBudget(1)}
    events = []
    monkeypatch.setattr("anki.agent_images.fetch_image", lambda *args: sample())
    assert illustrate("pear", config, Event(), events.append) == sample()
    assert illustrate("apple", config, Event(), events.append) is None
    assert len([e for e in events if e["type"] == "call" and e["finished"]]) == 1


def test_no_external_image_request_from_note_text(store, monkeypatch):
    thread = store.create_thread(context(), settings(), "Fix grammar", 11)
    patch = replace(note_patch(), field_updates={"Back": MARKER})
    harness = Harness(store, FakeAgent([result("done", (patch,))]))
    monkeypatch.setattr("anki.agent_images.fetch_image", lambda *args: pytest.fail())
    harness.runner.run_once()
    assert store.get_thread(thread.id).status == "failed"


def test_english_illustration_does_not_become_a_book_annotation(collection, book):
    from chinese_frontier.english.cards import parse
    from chinese_frontier.english.collection import (
        apply_repair,
        record_feedback,
        repair_job,
    )

    from .test_english_frontier import attached, repaired

    note = attached(collection, book)
    record_feedback(collection, note.id, answered="dharma")
    job = repair_job(collection, note.id, book)
    candidate = repaired(chapter="introduction")
    apply_repair(collection, job, candidate, "Introduction", images=(sample(),))
    fields = dict(collection.get_note(note.id).items())
    assert "<img" in fields["Extra"]
    assert parse(fields).candidate.note == candidate.note


def test_french_repair_includes_image_in_presentation_hash(collection):
    from chinese_frontier.french.collection import (
        admit,
        json_field,
        presentation_hash,
        record_feedback,
    )

    from .test_french_frontier import (
        admitted_french_note,
        candidate,
        dictionary,
        repair_draft,
    )

    cfg, note = admitted_french_note(collection, candidate())
    record_feedback(collection, note.id)
    draft = repair_draft(
        collection, cfg, replace(candidate(), sentence="Le train, je emprunte.")
    )
    draft = replace(draft, image=sample())
    draft = type(draft).read(draft.as_dict())
    assert admit(collection, cfg, {}, [draft], dictionary()).admitted == [note.id]
    saved = collection.get_note(note.id)
    card = saved.cards()[0]
    assert "<img" in card.answer() and "<img" not in card.question()
    assert json_field(saved["Source"])["presentation_hash"] == presentation_hash(
        dict(saved.items())
    )


def test_only_import_checked_images_and_new_notes(collection):
    from editor_agent_pane.patches import (
        FieldSnapshot,
        MultiNotePatch,
        MultiNoteUpdate,
        NoteCreate,
    )
    from editor_agent_pane.proposal_images import import_images

    unselected = "[[image:generate:apple]]"
    patch = MultiNotePatch(
        "photos",
        (
            MultiNoteUpdate(1, 7, {"Back": MARKER}),
            MultiNoteUpdate(2, 7, {"Back": unselected}),
        ),
        (
            NoteCreate(
                collection.models.by_name("Basic")["id"],
                1,
                (FieldSnapshot("Front", MARKER),),
            ),
        ),
    )
    saved = import_images(
        collection, patch, {"images": {MARKER: sample(), unselected: None}}, {1}
    )
    assert "<img" in saved.note_updates[0].field_updates["Back"]
    assert (
        saved.note_creates[0].fields[0].html
        == saved.note_updates[0].field_updates["Back"]
    )
    assert len(list(Path(collection.media.dir()).glob("agent-*"))) == 1


def test_english_writer_illustrates_only_approved_concrete_targets(monkeypatch, book):
    from chinese_frontier.english.generation import repair

    from .test_english_frontier import APPROVED, FakeGenerator, job, written

    reply = written()
    reply["candidate"]["illustration"] = "pear"
    client = FakeGenerator(reply, APPROVED)

    def fetch(*args):
        assert not client.replies
        return sample()

    monkeypatch.setattr("anki.agent_images.fetch_image", fetch)
    repaired = repair(client, job(book), book, config={"images": "web"}, stop=Event())
    assert repaired.images == (sample(),)
    assert (
        "illustration"
        in client.prompts[0][1]["properties"]["more"]["items"]["required"]
    )


def test_web_search_only_downloads_wikimedia_results(monkeypatch):
    import json

    from anki import agent_images

    requested = []

    def download(url, stop, deadline):
        requested.append(url)
        return json.dumps(
            {
                "query": {
                    "pages": {
                        "1": {
                            "index": 1,
                            "pageid": 1,
                            "imageinfo": [
                                {
                                    "mime": "image/jpeg",
                                    "thumburl": "https://other.example/upload.wikimedia.org/a.jpg",
                                }
                            ],
                        }
                    }
                }
            }
        ).encode()

    monkeypatch.setattr(agent_images, "_download", download)
    with pytest.raises(ValueError, match="No usable"):
        agent_images.fetch_image("web", "pear", Event(), "", 30)
    assert len(requested) == 1


def test_unavailable_photo_leaves_frontier_text_usable(monkeypatch):
    from chinese_frontier.illustrations import illustrate

    def offline(*args):
        raise TimeoutError("offline")

    monkeypatch.setattr("anki.agent_images.fetch_image", offline)
    assert illustrate("pear", {"images": "web"}, Event()) is None


@pytest.mark.parametrize(
    "request_text,previous,marker",
    [
        ("Remove the photo", {}, MARKER),
        ("Fix grammar only", {MARKER: {}}, "[[image:generate:pear]]"),
        ("Add a web photo of a pear", {}, "[[image:generate:a pear]]"),
        ("Add a web photo of a pear", {}, "[[image:web:private note text]]"),
    ],
)
def test_only_user_authorized_images(monkeypatch, request_text, previous, marker):
    from editor_agent_pane.proposal_images import stage_images

    patch = replace(note_patch(), field_updates={"Back": marker})
    monkeypatch.setattr(
        "anki.agent_images.fetch_image", lambda *args: pytest.fail("external request")
    )
    with pytest.raises(ValueError):
        stage_images(
            patch,
            previous,
            request_text,
            {"paths": {}, "timeout_seconds": 10},
            Event(),
            lambda _: None,
        )


def test_queue_metadata_does_not_load_image_history(store, monkeypatch):
    thread = store.create_thread(context(), settings(), "p")
    store.add_proposal(thread.id, {}, {"images": {MARKER: sample()}})
    store.set_proposal_result(thread.id, 1, {"created_note_ids": [12]})
    store.add_proposal(thread.id, {}, {})
    monkeypatch.setattr(
        "editor_agent_pane.queue_store._proposal",
        lambda row: pytest.fail("loaded full proposal"),
    )
    assert store.latest_version(thread.id) == 2
    assert store.created_note_ids(thread.id) == [12]


def test_failed_second_sibling_image_does_not_interrupt_split(
    collection, book, monkeypatch
):
    from chinese_frontier.english.collection import (
        apply_repair,
        record_feedback,
        repair_job,
    )

    from .test_english_frontier import attached, repaired

    note = attached(collection, book)
    record_feedback(collection, note.id, answered="dharma")
    job = repair_job(collection, note.id, book)
    candidate = repaired(chapter="introduction")

    def fail(*args):
        raise OSError("media unavailable")

    monkeypatch.setattr(collection.media, "write_data", fail)
    apply_repair(
        collection,
        job,
        candidate,
        "Introduction",
        ((candidate, "A"), (candidate, "B")),
        images=(None, None, sample()),
    )
    assert collection.note_count() == 3
    assert apply_repair(collection, job, candidate, "Introduction") is None


def test_english_repair_after_filename_collision(collection):
    from chinese_frontier.english.cards import parse
    from chinese_frontier.illustrations import answer_image

    from anki.agent_images import save_image

    from .test_english_frontier import RTA_FIELDS

    image = sample()
    save_image(collection, image)
    original = next(Path(collection.media.dir()).glob("agent-*"))
    original.write_bytes(b"edited")
    tag = answer_image(collection, image)
    assert parse({**RTA_FIELDS, "Extra": RTA_FIELDS["Extra"] + tag})


def test_invalid_creation_does_not_save_images(collection):
    from editor_agent_pane.patches import (
        FieldSnapshot,
        NoteCreate,
        PatchValidationError,
    )
    from editor_agent_pane.proposal_images import import_images

    create = NoteCreate(
        collection.models.by_name("Basic")["id"], 1, (FieldSnapshot("Renamed", MARKER),)
    )
    with pytest.raises(PatchValidationError):
        import_images(
            collection,
            replace(note_patch(), note_creates=(create,)),
            {"images": {MARKER: sample()}},
        )
    assert not list(Path(collection.media.dir()).glob("agent-*"))


def test_commons_skips_unusable_thumbnail(monkeypatch):
    import json

    from anki import agent_images

    def download(url, stop, *args):
        if "api.php" in url:
            return json.dumps(
                {
                    "query": {
                        "pages": {
                            str(i): {
                                "pageid": i,
                                "index": i,
                                "imageinfo": [
                                    {
                                        "mime": "image/jpeg",
                                        "thumburl": f"https://upload.wikimedia.org/{i}.jpg",
                                    }
                                ],
                            }
                            for i in (1, 2)
                        }
                    }
                }
            ).encode()
        if url.endswith("1.jpg"):
            raise ValueError("HTTP 404")
        return base64.b64decode(sample()["data"])

    monkeypatch.setattr(agent_images, "_download", download)
    assert agent_images.fetch_image("web", "pear", Event(), "", 30)["page"] == 2


def test_expired_commons_deadline_never_starts_request(monkeypatch):
    from anki import agent_images

    monkeypatch.setattr(
        agent_images, "_download", lambda *args: pytest.fail("late request")
    )
    with pytest.raises(TimeoutError):
        agent_images.fetch_image("web", "pear", Event(), "", 0)


def test_discard_original_png_after_conversion(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from anki import agent_images

    thread = "a" * 36
    original = tmp_path / "generated_images" / thread / "image.png"
    original.parent.mkdir(parents=True)
    original.write_bytes(b"png")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    monkeypatch.setattr(
        agent_images.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(
            returncode=0, stdout="Logged in using ChatGPT", stderr=""
        ),
    )
    process = MagicMock()
    process.__enter__.return_value = process
    process.returncode = 0
    process.communicate.return_value = (
        ('{"type":"thread.started","thread_id":"' + thread + '"}').encode(),
        None,
    )
    monkeypatch.setattr(agent_images.subprocess, "Popen", lambda *a, **kw: process)
    monkeypatch.setattr(agent_images, "encode_image", lambda data, page: {"page": page})
    assert agent_images.fetch_image("generate", "pear", Event(), "codex", 30) == {
        "page": 0
    }
    assert not original.exists()


def test_stop_interrupts_pending_download(monkeypatch):
    import subprocess

    from anki import agent_images

    stop = Event()

    def stalled(timeout):
        stop.set()
        raise subprocess.TimeoutExpired("curl", timeout)

    process = MagicMock()
    process.__enter__.return_value = process
    process.poll.return_value = None
    process.communicate.side_effect = stalled
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: process)
    with pytest.raises(InterruptedError):
        agent_images.fetch_image("web", "pear", stop, "", 30)
    process.kill.assert_called_once()
