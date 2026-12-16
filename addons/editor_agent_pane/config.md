# Editor Agent Pane

This prototype adds an editor-side chat pane backed by the Codex CLI. Sign in to
Codex with ChatGPT to use your ChatGPT Codex subscription entitlement instead of
direct OpenAI API billing.

## Images

Request each image on its own line. Use `Web photo: pear` for Wikimedia Commons
or `Generate image: pear cut in half` for Codex. Put placement instructions on
another line. “Add a web photo of a pear to the back” and “Generate an
illustration of a pear cut in half” also work.

Anki sends only the subject you specify to that image provider before preview,
even when the text agent is Claude or Ollama. Generation uses ChatGPT sign-in
and subscription quota. A proposal can contain up to four images. Replies can
reuse previews without a new request.

Check the preview and choose **Apply proposal** to save the JPEG in Anki media.
Discarding a proposal leaves collection media untouched. Web photos link to their
source and license. This requires the fork's Anki build with `anki.agent_images`.

## Settings

- `provider`: Agent backend selected in the Provider pulldown. `codex` uses the Codex CLI; `ollama` uses a local Ollama model; `claude` uses the Claude Code CLI.
- `codex_path`: Optional path to the Codex CLI. Leave blank to use `/Applications/Codex.app/Contents/Resources/codex` when present, otherwise `codex` from `PATH`.
- `codex_model`: Optional Codex model override selected from the Model pulldown. `Codex default` stores an empty value and uses Codex's default for your signed-in account. The agent pane and Agent Queue load visible models from the Codex CLI in the background. If discovery is unavailable, the pickers use the last successful list or the built-in list and keep the selected model.
- `ollama_path`: Optional path to the Ollama CLI. Leave blank to use `ollama` from `PATH`, then common macOS Ollama install locations.
- `ollama_host`: Ollama host used for model discovery and as `OLLAMA_HOST` for `ollama run`. Defaults to `http://127.0.0.1:11434`.
- `ollama_model`: Local Ollama model selected from discovered models. The pane discovers installed models from `/api/tags`, falling back to `ollama list`.
- `claude_path`: Optional path to the Claude CLI. Leave blank to use `claude` from `PATH`, then common install locations such as `~/.local/bin/claude`.
- `claude_model`: Optional Claude model override selected from the Model pulldown. `Claude default` stores an empty value and uses your Claude CLI's default model. `Fable`, `Opus (latest)`, `Sonnet`, and `Haiku` pass the matching alias to `--model`, so each one follows the latest model of that family as the installed CLI resolves it. `Opus 5` passes the full `claude-opus-5` id, because a CLI that still maps `opus` to Opus 4.8 has no alias for it.
- `reasoning_effort`: Optional reasoning effort override selected from the
  Effort pulldown, shared by the Codex and Claude providers. `Codex default` /
  `Claude default` stores an empty value and uses the CLI's normal effort
  setting. Codex does not offer `minimal` (it rejects it when default hosted
  tools are available). The rest of the levels are per-model: the pulldown only
  lists what the selected model takes - `low` through `ultra` for gpt-6.1 Sol
  and gpt-6 Astra (which do not support `none`), `max` for gpt-6 Sol, `max` and `ultra`
  for gpt-5.6 Sol and Terra, `max` for gpt-5.6 Luna, up to `xhigh` for the older
  Codex models, and up to `max` for every Claude alias except `haiku`, which
  stops at `high`. A
  model left on the CLI default keeps every level on offer, since the CLI picks
  the model from its own config. Values the selected provider or model does not
  support are ignored when the CLI is invoked.
- `custom_instructions`: Legacy/default instructions fallback inserted into the agent prompt when the selected provider/model does not have scoped instructions.
- `custom_instructions_by_model`: Instructions saved per provider and model. The map is keyed first by provider (`codex`, `ollama`, or `claude`), then by the selected model value; an empty model key stores the provider's default model choice.
- `instructions_collapsed`: Whether the optional instructions editor is collapsed in the pane.
- `prompt_history_by_model`: Latest user prompts saved per provider and model for message-box recall. Each provider/model bucket keeps at most 10 prompts, newest first.
- `project_folder`: Optional source folder for the agent. The pane stores an
  empty value when "Don't work in a folder" is selected.
- `project_folder_access`: Project folder sandbox mode. `workspace-write` lets
  the agent edit files in the selected folder; `read-only` keeps it inspect-only.
- `recent_project_folders`: Recently used source folders shown in the project folder pulldown.
- `fast_mode`: Whether the pane forces Codex CLI Fast mode for runs by passing
  `features.fast_mode=true` and `service_tier="fast"`. Leave off to preserve
  your normal Codex CLI speed setting.
- `stream_reasoning_summaries`: Whether the pane asks Codex for reasoning
  summaries and shows summary events in the activity stream. This only uses
  summary fields from the JSON stream; hidden chain-of-thought/private
  scratchpad content is not displayed.
- `timeout_seconds`: Maximum time to wait for a Codex CLI response.
- `splitter_sizes`: Saved rich agent surface/prompt pane sizes.
- `queue_concurrency`: How many agent requests run at once (default 1). Every
  request is queued and run in the background, independent of the editor
  window that sent it.
- `queue_notify`: Whether to show a tooltip when a queued request finishes
  (proposal ready, reply ready, or failed). Default `true`.
- `queue_retention_days`: Applied and discarded requests older than this many
  days are deleted when the profile opens. Default 30.
- `queue_resume_sessions`: Whether a reply resumes the Codex/Claude CLI session
  of the thread's last run and sends only the new turn (plus the note, if it
  changed), instead of replaying the whole transcript. Applies only while the
  thread keeps the same provider and model; any resume failure falls back to a
  replay in the same run. Runs keep their CLI sessions on disk while this is
  on. Default `true`.
- `queue_catalog_limit`: At most this many decks and note types are listed in
  a prompt for new notes: the source deck's subdecks plus the Default deck,
  and the note types used there. Any other existing deck or note type is still
  accepted. Default 30.
- `queue_show_badge`: Whether the top toolbar shows "Agent: N ready" (requests
  with a proposal ready, an answer, or a stale proposal, not counting deferred
  ones), hidden while N is 0, and the main screen shows "Agent queue: N
  requests need your attention" (or "nothing needs your attention") under the
  deck list. Both open the queue window. Default `true`; takes effect the next
  time the toolbar and main screen are drawn.
- `queue_shortcut`: Opens the agent queue window from anywhere in Anki (also
  Tools > Agent Queue). Default `Ctrl+Alt+Shift+Q`; takes effect on restart.
- `queue_window_geometry`: Saved size and position of the queue window.
- `queue_window_splitter`: Saved widths of the queue window's list and detail.

The **queue window** lists every request across notes: results waiting on you
first (proposal ready, stale, answered, failed), then running and queued ones,
newest first; applied and discarded requests are hidden unless shown with the
checkbox. Select one to see its captured context, transcript and proposal, then
Apply (Ctrl+Shift+A), Apply and edit (Ctrl+Shift+E: applies, then opens the
note in the Browser), Reply (type below and press Enter, or Ctrl+Shift+R),
Re-run (Ctrl+Shift+N: the last request again, against the note as it is now),
Retry a failed run (Ctrl+Shift+T), Discard with an optional reason
(Ctrl+Shift+D), Defer (Ctrl+Shift+L: for an hour, until tomorrow 08:00, until
next Monday 08:00, or a chosen date and time), Open in Browser (Ctrl+Shift+B)
or Stop a running one (Ctrl+Shift+S). A reply, re-run or retry goes back to the
agent and the selection moves on; the request returns to the top when its new
proposal is ready. Deferred requests are hidden until their time (or shown,
marked ⏸ with the time they come back, with "Show deferred"). The **Next run**
row changes the provider, model, effort and card access a request's next reply,
re-run or retry uses ("Use for next run"); its other settings are kept. The
pane's **Queue** button opens the window filtered to the current note. Leaving
the reviewer with results waiting shows a tooltip once per session.

Requests are stored per profile in `agent_queue.sqlite` in the profile folder.
Closing the editor or switching notes does not stop a request: reopen the
editor on the note to see its transcript and proposal. Send on a note whose
request has finished replies to it; **New request** starts a separate one.
Requests that were running when Anki quit run again at the next start. Before
applying, the pane and the queue window check that the note has not changed
since the agent made the proposal. A stale proposal is not applied: the request
is marked stale, with the reason in its transcript, and offers **Re-run**,
**Apply anyway** (the proposed fields and tags overwrite the note's current
ones; Ctrl+Shift+O in the window) or **Discard**. A failed request offers
**Retry**. In Edit Current opened from the reviewer, a
request also records the side you were shown, the rendered question and
answer, and the text you had selected in the reviewer, so the agent can
resolve references like "the example in blue".

For Codex, run `codex login` first and choose ChatGPT sign-in. The add-on invokes
`codex exec --json` with the selected project folder access and your normal
Codex CLI auth, config, and skills. The pane streams live activity while Codex
is running, including tool, web-search, status, and safe event metadata when
Codex provides it, then compacts that activity when the final response arrives.
Reasoning display is still limited to the concise summary fields controlled by
`stream_reasoning_summaries`; hidden chain-of-thought and private scratchpad
content are not displayed. Assistant responses and proposal previews render as
sanitized HTML with MathJax support. Anki never applies note changes without
your approval.

For Ollama, install/start Ollama locally and select the Ollama provider. The
pane invokes `ollama run MODEL --format json --hidethinking --nowordwrap`.
Ollama runs use only the provided Anki editor context; they do not get Codex
tooling, web access, or project folder access.

For Claude, sign in with the Claude Code CLI first (run `claude` once to log in,
or `claude setup-token`). The pane invokes `claude -p --output-format
stream-json --verbose --json-schema ...` with your normal Claude CLI auth,
config, and skills, and asks for the same fixed JSON response so proposals stay
reviewable. When a writable project folder is selected the pane passes
`--add-dir` with `--permission-mode acceptEdits`. Read-only access instead
allow-lists only the read-only tools (`Read`, `Grep`, `Glob`) via
`--allowedTools`, so the run cannot edit files, run shell commands, or reach the
network. Unlike Codex, this is enforced by tool restrictions rather than an OS
sandbox. With no project folder selected the pane disables tools (`--tools ""`)
so the run answers purely from the card context. Claude streams live
thinking and tool-use into the activity view (so a slow run is distinguishable
from a hang), then compacts that activity when the final response arrives; if a
run hits the timeout, the error reports how many activity events occurred and
how long since the last one. Note images are not attached to Claude runs.

To smoke-test the real CLI integration manually, run the editor agent pane tests
with `ANKI_CODEX_CLI_INTEGRATION=1`. Optionally set `ANKI_CODEX_CLI_PATH` to a
specific Codex binary.

`card_access` controls additional read-only card context: `current`, `deck`, or
`all` (default, since queued requests usually run while you are not watching
and often need to compare with other cards). Invalid values fall back to
`current`. This is independent of project folder access and applies to Codex,
Claude, and Ollama. Change it using **Card access** in the pane; changes save
immediately and apply to the next request (Send after a change starts a new
request; replies keep the access their request was made with). Current access
keeps the existing current-note or selected Browser-card context.

Deck scope uses exact home deck IDs (including cards in filtered decks), without
subdecks. In Add Cards it uses the selected target deck. A missing deck fails
closed. Lookups use Anki search syntax and return fields, tags, note type, template,
and deck metadata, ordered by card ID. Results are paginated at up to 20 cards per
lookup, with a maximum of 12 lookups per message. Agents can narrow searches or
request further pages; no collection write operation is exposed. Retrieved cards
do not become eligible patch targets. The permission applies to these
Anki-mediated lookups; project folder tools retain their separate access setting.
