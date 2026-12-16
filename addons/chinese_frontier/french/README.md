# French Frontier

Tools → French Frontier selects the French destination, pauses generation, or
switches between signed-in Codex and Claude subscription CLIs. French settings and
profile state are independent of Chinese settings. Desktop Anki must remain open;
there is no paid API fallback. Existing French notes, their templates, suspension
state, card IDs and review histories remain intact. Only notes created with the
French Frontier model and generated tag can be repaired.

## Sources

The first run downloads and caches resources; dictionary senses are fetched as
needed. No dictionary or corpus data is bundled in the add-on.

- [FLELex CRF and Beacco](https://cental.uclouvain.be/cefrlex/flelex/download/):
  learner frequency and level, CC BY-NC-SA 4.0. Cite François et al. (2014),
  and Pintard & François (2020). Only entries also present in the morphological
  index are eligible; this conservatively excludes many multiword expressions.
- [Lexique 4.1](https://www.lexique.org/): subtitle frequencies, lemmas and
  pronunciation, CC BY-SA 4.0. Cite New et al. (2026).
- [Lefff 3.4](https://pauillac.inria.fr/~sagot/): cross-checks every candidate
  verb analysis, LGPL-LR; cite Sagot (2010). Its original GForge download is
  unavailable, so the add-on uses the pinned redistribution in
  [FrenchLefffLemmatizer](https://github.com/ClaudeCoulombe/FrenchLefffLemmatizer).
  Unsupported or conflicting verb analyses are excluded. Its complete paradigms
  also supply the conjugation tables on the back of conjugation cards: for a
  finite form, the tested tense with the tested form highlighted, plus the
  present indicative; for an infinitive or participle, the present indicative.
  Variant spellings absent from Lexique are hidden. Unmodified existing
  conjugation notes gain tables in place, without regeneration.
- [DBnary](https://kaiko.getalp.org/about-dbnary/download/): dictionary senses
  extracted from Wiktionary. Preserve Wiktionary attribution and share-alike
  terms when reusing the cached data. Source sense URIs are saved on notes.
- [French Wiktionary](https://fr.wiktionary.org/) and
  [kaikki.org](https://kaikki.org/dictionary/French/) (English glosses):
  fallback senses when DBnary is unreachable, under the same Wiktionary
  terms. A source that fails is skipped for 30 minutes.

These resources identify targets, not familiar vocabulary. Vocabulary targets come
from every source level, most frequent first (Lexique subtitle frequency). Neither
source levels nor the learner's cards show what the learner already knows, so the
add-on asks: under "Words to check" in Tools → French Frontier, the next 50 untested
words are listed in frequency order. Ticked words are known and never become
targets; the rest are new. Only words checked as new become vocabulary targets, so
vocabulary waits, and the status says so, until the learner checks more words. The
check is saved in the profile's add-on state, not the collection, and does not sync.
Checked-known words are not context evidence. `minimum_vocabulary_level` (1=A1
through 6=C2; 0=none) excludes lower source levels from both.

Explicitly obsolete dictionary senses are skipped. For intermediate inventories,
the subscription model then selects targets from that pool using actual reviewed
examples. It chooses among up to four senses of each lemma, picks at most one
(preferring the current, common sense), and can skip a lemma whose common sense
cannot be written from established vocabulary; it never omits a word for being
basic. Selection cannot add targets outside the pool. A short selection defers
omitted targets so subsequent batches can explore farther; without the model, the
first dictionary sense is tried.

Conjugation targets still follow the demonstrated level: once the 90th percentile
of established content-word levels reaches B1 (at least 30 such words, capped at
B2), conjugation work is reserved for new conditional/subjunctive forms instead of
elementary indicative drills. Smaller inventories normally reserve one place for a
frequent missing conjugation of an established verb. Deferred targets yield to
other targets. Legacy knowledge does not claim exhaustive sense coverage.
Already-established headwords are skipped conservatively, rather than automatically
introducing their other senses.

## Evidence

Only the answers tested by live cloze ordinals can establish context. Good/Easy on
two different Anki study days since the last Again is required. Buried cards remain
eligible; suspended, unseen and leech cards do not. Source context provides meaning
metadata, never evidence that visible words are learned. Basic notes are currently
not used as evidence; this user's French deck consists of cloze notes.

Accents, apostrophes, expressions and inflections are preserved. Each learned
surface, lemma/POS and exact verb form is tracked separately. An elided clitic
such as l', d' or qu' is familiar context when its full form is established. Explicit adjacent
subjects, supplied infinitive hints and an immediately preceding avoir auxiliary
can resolve legacy analyses. A following infinitive can distinguish a finite verb
from a noun homograph without guessing its person or tense. Standalone present subjects can distinguish present indicative from a syncretic present subjunctive; genuine tense ambiguity remains unresolved. Reviewed negation and avoir-participle frames establish construction recognition without promoting their visible words. Unresolved person or tense readings stay ambiguous.
This is conservative inference from sentence context, not a full linguistic parse.

A separate coverage inventory records whole answers and the component words of
phrase answers on all unsuspended cloze ordinals, including unseen, struggling and morphologically ambiguous cards. It
prevents reintroducing an already tested headword or possible verb reading without
granting any context knowledge. A pending card reserves its target but supplies no
familiar context. Admission rechecks this coverage after generation as well.

Regular spelling-preserving -er forms can transfer after the same form has been
learned on two distinct verbs. Each transferred form must still exist in Lefff and
Lexique. Irregular verbs and stem changes require specific evidence. Infinitives
do not establish whole paradigms; partial-word cards do not establish whole words.
Constructions have a separate inventory and cannot be introduced implicitly by a
vocabulary card. Automatic extraction of broad grammar rules from old cards is
intentionally conservative; unsupported constructions are deferred.

## Cards and audits

Vocabulary cards introduce one meaning using established grammar. Conjugation
cards introduce one dictionary-verified form of an established verb and supply its
infinitive on the front. Complete English translations are visible beside the
French blank. Vocabulary translations must not reveal the French answer verbatim.
The translation aids understanding but never disambiguates: the French context
(with any infinitive cue or visible prefix) must rule out competing answers.
Target verb morphology is resolved from its declared grammar rather than the
ordering of dictionary readings. Context verb analyses are checked explicitly, including auxiliary
and participle forms. A context reading of an answered syncretic surface (fais,
dit) is accepted when its answers could only be that verb and its verb meaning
is established: recognising a form is not producing it. A surface answered as a
noun (été, bois) is never recognised as its verb homograph. Every context verb homograph needs an explicit analysis. When
its established meaning is a unique non-verb or its non-verb reading is more
frequent (plus, affaire), an omitted analysis is filled with that non-verb
reading, which the review then checks. Pronunciation metadata remains available in the cached
lexicon; this version does not create pronunciation or listening cards.

Independent subscription-model review checks sense, grammar, translation, known
context, and competing substitutions for the actual clozed target. Context-verb
analysis stays in the review rationale rather than being mislabeled as a competing
noun completion. A fitting alternative overrides
approval. On a whole-word vocabulary blank (word or contrast mode) nothing
visible can exclude a competitor, so one that fits the context counts as fitting
whatever the reviewer says about the blank; conjugation and stem blanks keep the
reviewer's judgment of their infinitive or prefix cue. Rewrites and known-word contrast pairs precede a stem cue fallback;
fallbacks must leave at least two letters to recall. All modes create one card.
Contrast and stem cards display only **Disambiguation** on both sides. The hidden
editor field `Disambiguation` records the checked alternatives, judgments,
provider, content fingerprint and referenced context evidence. Review templates
never display that field. Model review is not an exhaustive ambiguity proof.
The `Source`, `Dependencies` and `Disambiguation` metadata fields are collapsed
in the editor and excluded from unqualified searches.

Source and presentation hashes bind approved drafts to their actual content.
Admission rechecks current evidence, settings, duplicates and native budgets.
Approved drafts are checkpointed immediately after each independent review and
persist through later request failures, pauses and profile reopenings. A later
timeout admits already approved work and automatically retries remaining slots
with a smaller batch after two minutes; repeated timeouts back off up to fifteen
minutes. Two completed batches restore the configured batch size. Account errors
retain the thirty-minute backoff.

Generation retains the complete established-word inventory but omits duplicate
non-verb morphology/headword lists and inadmissible target forms. Audit prompts
contain the actual sentence dependencies, tested contrast/verb-meaning examples
and their exact relevant forms, rather than repeating the entire inventory. Every
used evidence record remains bound to the draft and rechecked at admission.
Independent review criteria and deterministic quality checks remain unchanged.
Tools → French Frontier displays the writing/audit phase, attempt and elapsed
seconds, disables duplicate checks while busy, and records the last thirty model
call timings, input sizes and errors in profile state. Complete prompts and response bodies are not retained
in this timing log.
Automatic refill continues while native admission slots remain. Its cycle allowance
adapts to the remaining slots and observed proposal approval rate, up to 32 batches
per cycle. An exhausted cycle or no eligible targets pauses for 30 minutes, then
retries automatically on the same day. Deferred targets still back off, and account
errors still pause generation. Statistics and cooldowns survive profile reopening;
a new Anki day resets them. This bounds each burst of subscription work without
making a low fixed daily cap prevent filling the deck. Ten remains an admission
ceiling, not a guarantee that ten acceptable cards exist. All existing new cards,
including buried cards, reserve capacity. Deck/ancestor limits, today overrides
and the review-limit switch share the Chinese workflow's conservative accounting.
Vocabulary and conjugation consume the same French new-card budget; missed days
never accumulate introductions.

Only generated French notes are automatically rechecked when their visible fields
or policy change. Right-click one during review and choose **Fix this sentence...** (or press `x`)
to say what's wrong: the same reasons as Chinese, words to avoid and a free note.
The replacement must fix every complaint, never reuses a rejected sentence, and the
feedback stays in `Source` (tags `french-frontier::feedback::<reason>`) for later
repairs. Until the new sentence passes review, the card stays suspended and tagged
`french-frontier::held`; the repair unsuspends it. Cards automation cannot finish are
listed from the main screen's "French Frontier: N cards need your attention" (see
the Chinese README). After three repairs the note is tagged `french-frontier::manual` for you to
edit instead. "I'm confusing it with" records the word you mix it up with and
rejects the sentence: the new context must rule that word out, and the reviewer
must test it. A contrast pair against it is allowed when one sentence cannot (it
may be a word you have not learned yet; the rest of both sentences must be
established), and contrast pairs on that note may only use a reported word. Repairs
preserve card IDs/history/scheduling, reject concurrent edits, and consume no new
slot because this implementation keeps exactly one card per note. Originals never
enter the repair queue. Native operations are grouped for undo.

**Split into several cards**, ticked or asked for in the note, works as in Chinese
(see its README). A part is a meaning of a word, or one verb form to produce.

Your own French cloze cards in the French deck tree (not leeches or
`french-frontier::exclude`) also offer **Fix this sentence...** when the reviewed
ordinal hides one word. Choose the lemma it tests (the word's dictionary readings,
most frequent first, or type another) and the meaning, plus the same feedback. The
card is suspended at once and its note tagged `french-frontier::fix-pending`; the
request waits under the `frenchFrontierFixes` config key. A vocabulary target with
the sense `learner card` and your meaning is written first in the next batch,
without a new-card slot, and must already satisfy the feedback. On admission the
new note goes to the card's deck, its card takes over the original card's
scheduling and review history, and it is tagged `french-frontier::adopted`; your
note's fields are never edited. **Restore the original card** on the new note moves
the progress back and leaves the new note suspended with
`french-frontier::restored`. A request stalls, with the card still suspended, if the
card is unsuspended, edited, deleted or moved out of the French deck; Tools → French
Frontier lists waiting fixes and cancels one, which unsuspends the card. Use one desktop
generator per collection; unsynced devices cannot share admission reservations.

French context must carry the meaning with the entire target hidden, before the
reviewer considers English or spelling cues. Describe behavior, causes, consequences
or contrasts; generic frames such as “Il explique sa…” do not qualify. The hidden
`Disambiguation` field records a French-only judgment and exact situational clues
for each example, followed by the alternative-answer checks. A prefix can resolve
remaining synonym ambiguity, but cannot compensate for missing semantic context.
Conjugation cards supply the infinitive, so their French-only check asks whether
the French fixes the form's mood, tense and person instead.
Existing generated notes are queued for repair when this policy changes; original
notes remain untouched and repairs preserve card IDs and scheduling.

## Preparation

Both languages use the shared approved-note buffer (`buffer_notes`, default 4,
0 disables it). Preparation may run when today's slots are full; native admission
limits and all source, context, conjugation and ambiguity checks still apply.
Writers receive every established surface with the admissible analyses of each
verb homograph, a compact, relevant selection of reviewed usage, plus persistent
rejection lessons. Examples do not establish additional words.
French can fill a missing context analysis only when exactly one dictionary reading
has direct learned-form evidence, and never reads an established noun or adjective
(bois) as its proven verb homograph. Explicit model annotations are never overwritten;
ambiguous or unproven forms still require valid annotations and independent review.
No new paradigm or grammar permission is inferred by annotation completion.

## Development eval

`tools/frontier_eval/run_french_eval.py` runs the generator on cases taken from
real runs (`tools/frontier_eval/french_cases.json`) with the signed-in CLI.
Graders are deterministic: a generate case passes when a draft is approved and
its card passes the format checks (it revalidates, one cloze per example,
translation and meaning present, conjugation tables, a stem leaves two letters,
no fitting alternative on a whole-word vocabulary blank). Refusals, timeouts and
errors count as failures. Audit cases replay a stored candidate through
validation and the independent audit, and compare its verdict with the user's
keep/suspend/repair label.

Repair cases replay learner feedback: the case keeps the note's recorded
complaints, and the runner attaches them to the target as the daily run does. A
repair passes when its card also has a new sentence and every reported confusion
was tested and does not fit the French, or is the other half of a contrast pair.
A complaint is not a label for the old sentence's audit: learners also confuse
words that the sentence already excludes ("ira" for "aille"). Repairs have their
own row in the summary and their own knowledge snapshot (cached beside the main
one as `knowledge-repair.json`). It leaves out the notes complained about, whose
cards now show the accepted repair. `must_rule_out` names a confusion that the
learner only described in a comment: it is graded but never sent to the model.

    PYTHONPATH=out/pylib:pylib:out/qt out/pyenv/bin/python \
      tools/frontier_eval/run_french_eval.py --runs 3 --workers 4 \
      --knowledge-cache tools/frontier_eval/cache/knowledge.json

Knowledge is read from a temporary copy of the profile collection, never from
the open profile; the cache reuses it across runs. `--only`, `--group`,
`--max-calls` and `--results DIR` narrow or bound a run; rerunning into the
same directory resumes it. The repository is public, so results omit audit
evidence, note dependencies and all other text from reviewed cards.

`summary.md` reports yield (approved case-runs over attempted), pass@1 (mean
pass over case-runs), pass^k (cases passing every run) and pass@k (cases
passing at least once), then failure reasons, groups and a per-case table.
`--compare OLD NEW` lists wins and regressions on pass^k and the metric
changes, written to `NEW/compare.md`; `--summarize DIR` rebuilds a summary.
The baseline is `tools/frontier_eval/results/baseline-2026-10-29/`.
