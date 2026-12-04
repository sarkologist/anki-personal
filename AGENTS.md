# Agent Configuration

## Project Overview

Anki is a spaced repetition flashcard program with a multi-layered architecture. Main components:

- Web frontend: Svelte/TypeScript in ts/
- PyQt GUI, which embeds the web components in aqt/
- Python library which wraps our rust Layer (pylib/, with Rust module in pylib/rsbridge)
- Core Rust layer in rslib/
- Protobuf definitions in proto/ that are used by the different layers to
  talk to each other.

## Platform

This fork targets macOS only, and isn't meant to be merged upstream. Don't
spend effort on Linux or Windows: no cross-platform guards, builds or checks
for them, in new code or when fixing old code. Platform-specific code for
other platforms that's already here can stay as it is.

## Building/checking

./check (check.bat) will format the code and run the main build & checks.
Please do this as a final step before marking a task as completed.

## Quick iteration

During development, you can build/check subsections of our code:

- Rust: 'cargo check'
- Python: './tools/dmypy', and if wheel-related, './ninja wheels'
- TypeScript/Svelte: './ninja check:svelte'

Be mindful that some changes (such as modifications to .proto files) may
need a full build with './check' first.

## Build tooling

'./check' and './ninja' invoke our build system, which is implemented in build/. It takes care of downloading required deps and invoking our build
steps.

## Translations

ftl/ contains our Fluent translation files. We have scripts in rslib/i18n
to auto-generate an API for Rust, TypeScript and Python so that our code can
access the translations in a type-safe manner. Changes should be made to
ftl/core or ftl/qt. Except for features specific to our Qt interface, prefer
the core module. When adding new strings, confirm the appropriate ftl file
first, and try to match the existing style.

## Protobuf and IPC

Our build scripts use the .proto files to define our Rust library's
non-Rust API. pylib/rsbridge exposes that API, and _backend.py exposes
snake_case methods for each protobuf RPC that call into the API.
Similar tooling creates a @generated/backend TypeScript module for
communicating with the Rust backend (which happens over POST requests).

## Testing (red/green TDD)

Use red/green test-driven development for new behavior and bug fixes.

Minimize failing counterexamples before adding regression tests. Keep only the
input and setup needed to reproduce the bug, and verify that the minimized test
fails without the fix and passes with it. Cover independent edge cases in
separate focused tests.

Prefer declaring static constraints in code where possible. Avoid tests that
only restate those declarations; test behavior that can fail independently.

## Testing in the running app

Unit tests are not enough: before reporting a user-visible fix as done,
reproduce it in a running dev build and confirm the fix there.

Always do this in a throwaway test profile, never the user's main one:

- Launch with a temporary base folder (`-b <tmp dir>`), seeded with test
  notes, so the user's collection, media and add-ons are never opened.
- Don't disturb the user's running Anki. `-b` alone doesn't isolate the
  instance: the single-instance key (`AnkiApp.KEY`) depends only on the OS
  user, so a second launch hands off to the user's Anki, raises its window,
  and exits. Give the test instance its own key (patch `aqt.AnkiApp.KEY` in
  a launcher, or run it with its own `TMPDIR`). Also keep off AnkiConnect
  port 8765, and keep the test window from taking focus.
- If a test must use a shared resource such as the system clipboard, save it
  first and restore it afterwards.
- Run the same scenario on the pre-fix build too, so you know it reproduces
  the bug. Stop the old test instance before relaunching: a leftover one
  takes the same hand-off and silently answers with stale code.

## Fixing errors

When dealing with build errors or failing tests, invoke 'check' or one
of the quick iteration commands regularly. This helps verify your changes
are correct. To locate other instances of a problem, run the check again -
don't attempt to grep the codebase.

## Ignores

The files in out/ are auto-generated. Mostly you should ignore that folder,
though you may sometimes find it useful to view out/{pylib/anki,qt/_aqt,ts/lib/generated} when dealing with cross-language communication or our other generated sourcecode.

## Launcher/installer

The code for our launcher is in qt/launcher, with separate code for each
platform.

## Rust dependencies

Prefer adding to the root workspace, and using dep.workspace = true in the individual Rust project.

## Rust utilities

rslib/{process,io} contain some helpers for file and process operations,
which provide better error messages/context and some ergonomics. Use them
when possible.

## Rust error handling

in rslib, use error/mod.rs's AnkiError/Result and snafu. In our other Rust modules, prefer anyhow + additional context where appropriate. Unwrapping
in build scripts/tests is fine.

## Commit workflow

<!-- shared:git-basics -->

- Stage explicit paths; never `git add -A`, `git add .` or `git commit -a`.
- Never fold edits you did not make into your own commit, and never discard or overwrite them. Whether to commit them separately is the repository's rule, else leave them and say so.
- When another session is working in the checkout (a hook refuses your edit saying so, or edits you did not make appear while you work), move your work to a git worktree under `~/worktrees/<repo>/`, outside any synced folder. Land it the repository's way: through its pull request, or, where it commits to the default branch directly, by rebasing onto that branch and running `git merge --ff-only` in the main checkout, which refuses rather than overwrite edits there. Resolve conflicts keeping both sides' intent and re-run the checks; if you cannot tell what the other side intended, stop and say so. Where you cannot create or remove a worktree (a Cowork folder), work in the checkout and stage only the files you changed; if one of them also holds edits you did not make, leave it and say so.
- Once the work has landed (its pull request merged, or its commits on the default branch), clean up in this order. If it has not landed when you finish, leave the worktree and say where it is.
  1. Update the main checkout: there, `git pull --ff-only` if it has the default branch checked out, else `git fetch <remote> <default>:<default>`, `<remote>` being the one the default branch tracks. Both refuse rather than overwrite; if one refuses, leave the main checkout as it is, say so and go on.
  2. Remove the worktree. It deletes ignored files (`.env`, local config) without asking, so first copy any you still need. If your shell or session is inside it, move out of it first; then run `git -C <main checkout> worktree remove <path>` without `--force`. If it refuses, stop there and say why.
  3. Delete the local branch, from the main checkout, once nothing would be lost: note its tip, `git rev-parse refs/heads/<branch>`, and check that the tip is in the default branch (`git merge-base --is-ancestor <tip> <default>`) or that `gh pr list --head <branch> --state merged --limit 100 --json headRefOid,baseRefName` shows a pull request into the default branch whose head is that tip. If neither holds (the branch moved after the merge, or gh looks at another repository than the one merged into), leave the branch, skip step 4 and say so; `git branch -d` alone is no such check, since it also passes when the branch is merged only into its own remote copy. Otherwise note its push remote: `git rev-parse --abbrev-ref <branch>@{push}` without the trailing `/<branch>` (in a fork, not necessarily step 1's remote; if it fails, skip step 4 and say the branch may not have been pushed). Then run `git branch -d <branch>`, or `git branch -D <branch>` if that refuses after a squash or rebase merge, as its own command. If a hook refuses, leave the branch and say so.
  4. Clean up the remote branch: `git fetch --prune <push remote>`. If the branch is still there (the repository does not delete merged branches), delete it only if `git ls-remote <push remote> refs/heads/<branch>` shows the tip from step 3: first move any open pull request based on it to the default branch, asking the push remote's repository (`<owner>/<repo>` from `git remote get-url <push remote>`, without `.git`; `<host>/<owner>/<repo>` outside github.com): `gh pr list -R <owner>/<repo> --base <branch>`, then `gh pr edit <number> -R <owner>/<repo> --base <default>`. Then delete it with a lease on that tip, so that a push made since the check is not deleted with it: `git push --force-with-lease=refs/heads/<branch>:<tip> <push remote> --delete <branch>`, as its own command. If it shows another commit, or git or a hook refuses, leave it and say so.
- `AGENTS.md` is the repository's one source of agent instructions; `CLAUDE.md`, if there is one, holds only `@AGENTS.md`. Add rules to `AGENTS.md`.

<!-- /shared:git-basics -->

Before implementing changes, create or switch to a dedicated git branch. Prefix
the branch with the agent's name (`codex/`, `claude/`) unless the user
requests a different branch name.

After completing work, create a git commit unless the user says not to or the
current interaction is quick development iteration that should remain
uncommitted.

## Individual preferences

See @.Codex/user.md
