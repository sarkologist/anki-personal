# Chinese cloze feedback

- Treat a learner's plausible competing answer as evidence that the card needs a clearer distinction, even if the original sentence is grammatical.
- A reported confusion rejects the sentence and requires a reviewed contrast pair with the latest word the learner supplied, even when that word was an incorrect answer. The generation and admission checks enforce the pair. Record the reported word as `disambiguation.with` in `Source`.
- Reviews before a contrast word joined a card do not establish familiarity with that word. Both languages track its introduction in `Source.contrast_at` and preserve earlier evidence for the primary word.
- A contrast pair has short examples side by side, whole competing words clozed with the same ordinal, and an explanation of the distinction. Editing the existing note keeps its first card and its scheduling history. On a note with character cards, the siblings are removed and earlier character answers never become whole-word evidence (`Source.folded_at`).
- A contrast pair's explanation teaches how its two words differ, so a real usage difference it states (register, collocation, what each word can describe) may rule the other word out of an example. It must be true of everyday Chinese; outside contrast pairs, never rely on one.
- Contrast pairs answer reported confusions only. Never use one to make an ambiguous example unambiguous, and never pair the target with a word the learner did not supply.
- Make the distinguishing relation visible in the Chinese context. Connector examples should distinguish contrast, cause, or an outcome holding across alternatives; an English hint alone does not establish that relation.
- The Chinese context alone must rule out competing words. The full translation is shown to aid understanding, never to disambiguate.
- Validate other context words against live-card evidence. A competing word explicitly supplied by the learner may be tested in the contrast; do not infer familiarity for additional words.

- Show the complete, unclozed English translation alongside each Chinese example on the front. Do not use declarative definition hints inside the blank: the task is contextual recall.
- Supply the least context that rules out every competitor: learners skim long sentences, which bypasses the context review checked. When several examples pass review, admit the shortest. Outside contrast pairs, do not rely on prior knowledge of idiomatic preference. Consider plausible competing words for every target, and acknowledge genuine synonym overlap rather than calling an alternative wrong.
- A competing word counts only if the learner could answer it: a known word, a word with a reviewed card, or a reported confusion. Unless reported, a word containing the target (玩耍 for 玩) does not count.
- A word with fewer than two different characters has no character fallback; its last resort is `initial` mode, a form cue the code derives from the target's pinyin (`[p…]`). It is a cue about sound, not a definition hint.
- If fuller context and translation still cannot disambiguate, character clozes are an allowed last resort. Keep each character card contextual and count every resulting card against the deck limit; never infer whole-word familiarity from one character answer.

- Automatically audit every generated blank, including every contrast example and character sibling. For a reported confusion, the review validator requires testing each answer in the other example. Store the actual checked alternatives and judgments in the hidden `Disambiguation` field; never treat model approval as stronger than its own report of a fitting alternative.
- Use only `Disambiguation` as the label, without an elaborating subtitle, on both review sides for contrast pairs and character fallback. Multiple clozes alone do not identify a disambiguation card.
- Preserve existing IDs/history when repairing (a contrast pair on a character note keeps only its first card). Count every additional sibling against daily limits, stage across days if necessary, and establish whole-word evidence only when all siblings are learned. Record unresolved ambiguity honestly and defer rather than invent exclusive synonym rules.

# Fixing the learner's own cards

- Never write the fields of a note the add-on did not generate. A fix suspends only the reviewed card and tags its note `chinese-frontier::fix-pending`; the request lives in the `chineseFrontierFixes` config, with the same feedback entry shape as `Source.feedback`.
- A fix becomes a new linked Chinese Frontier note with `Source.adopted`; its first card inherits the original card's scheduling verbatim. Later repairs synthesize their source from `Source.adopted`, and the original card's review log keeps counting as evidence.
- Design record: `FIX_USER_CARDS.md`.

# French feedback

- French generated notes keep learner feedback in `Source.feedback`, read by the shared `_learner_feedback`. The learner fields ride on `french.core.Target` but stay out of its key and its stored `target` metadata; a draft whose target feedback differs from the current note is stale.
- A reported confusion (`answered` in a feedback entry) rejects the sentence and requires a contrast pair against the latest reported surface or lemma, with an explanation of the distinction. The generation and draft verification checks enforce the pair. The reported word may be unlearned (`validate(..., supplied=True)` skips only its own grammar and meaning checks), while its context words must still be established. Without a reported confusion, French can still contrast established words.

# Splitting a card

- Only the learner splits a card: the `split` reason, or a comment that asks for it. The writer and the reviewer never split or merge on their own.
- Chinese and French plan the split in one model call before any sentence is written (`split.py`). While a feedback entry says `split: "pending"`, nothing is written for that card. The answer is checked in code: 2 to 4 parts, each a different target, each word already on the card or in the feedback.
- The first part keeps the note, its IDs and its schedule under a new key. The others wait in that note's `Source.waiting` (tag `<lang>-frontier::split-waiting`), or in the fix record, and become ordinary new notes within the daily limits. Never move them to the collection config: sync replaces it whole. Restoring or cancelling the card drops them.
- `Source.split` records the split and what it replaced: the old Chinese key is not converted again, and the old French word is not introduced again. Neither blocks a part or a fix.
- Undoing a split means no split: the card is repaired whole. A planning call that fails backs off, and from the third failure the card is listed as needing attention.
- If the kept part tests something else (another word, or another French verb form), `folded_at` marks where its own reviews start. Reviews before it are not evidence for the new word.
- English cards split in their repair: the writer returns `more` cards, every card is reviewed, and they land together or not at all.

# Feedback categories

- Learnt categories live in the synced `frontierFeedbackCategories` config, shared by both languages. Keys, labels and input kinds never change once created; classifications are assigned once per entry (`categories`, `classified`). A promoted category's text is copied into the entry (`reason_text`), so `_learner_feedback` never reads the registry. Classified categories are statistics and tags only: they never reach the writer or the reviewer.
- Design record: `FEEDBACK_CATEGORIES.md`.
