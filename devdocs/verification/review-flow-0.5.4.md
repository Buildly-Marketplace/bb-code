# Read-only review regression, 0.5.4

The reuse question stopped with needs_review, exploration prose and a command
transcript. The retained run had one missing-path read (modern/settings.py);
subsequent inspection found modern/config/settings.py. All 17 shell commands
exited zero. Exploration also visited the original checkout and dependencies.

Source questions now use bounded read-only inspection followed by a fresh,
tool-free answer session. The final response replaces intermediate exploration.
Missing read paths remain visible as inspection warnings; other failures retain
their classification. An empty answer or short promise to continue cannot
complete a review. The answer agent uses two steps: a one-step budget produced
an empty response in the real OpenCode 1.2.27/Qwen replay.

## Validation

- Python suite: 158 passed, 4 skipped.
- Targeted review/release tests after version update: 5 passed.
- Browser: Markdown and single chat scroll, preserved reading position, no empty
  details; approvals, cancellation, progress, completion/diff and reload passed.
- Qwen 3.5 9B on Alderaan, 32K context: the exact reuse question completed in
  approximately 70 seconds against isolated TolaGrants, with no file changes.
- Response identified a fresh implementation and declined an unmeasured
  percentage. It still requires factual review: a dependency list alone does not
  demonstrate that code was not copied.
- Packaged backend smoke test and macOS signature verification passed.

## Independent comparison

An exact comparison checked 183 legacy Python files against 16 modern runtime
Python files (1,295 lines, excluding tests/migrations/dependencies). There were no
identical non-empty files and no exact matches among 77 substantive class/function
AST definitions (AST dump length greater than 250 characters). Eight legacy files
could not be parsed by the current Python parser and were excluded from AST
matching. File-byte comparison still included them.

This supports an implementation rewrite; it is not a semantic similarity score
or proof of zero reuse. Domain concepts and data import compatibility remain.


## Installed-app follow-up (0.5.5)

The first installed 0.5.4 replay completed but invented a less-than-five-percent
reuse estimate alongside an admission that no comparison measured it. This was
not accepted as successful factual validation. A follow-up guard detects this
contradiction, requests one fresh tool-free correction, and retains needs_review
if the contradiction persists. A subprocess integration fixture exercises the
bad-answer-to-corrected-answer path. This is a targeted guard, not a general
factual correctness guarantee.

The next live replay produced a qualitative answer with no invented percentage,
but attempted an unavailable shell tool. This operation was never executed. The
classifier now retains that runtime error as an inspection warning, while actual
permission denial and command failures still need review. Reclassification of
the retained real tool trace is completed with one warning and zero tool errors.
Final targeted regression suite: 36 passed. Full suite before this classification
adjustment: 160 passed, 4 skipped.

## Source-path correction (0.5.6)

The installed 0.5.5 review still followed original-checkout paths from conversation
history, which correctly triggered permission denials. Inspection context now
maps original and historical worktree paths to the current isolated checkout.
Answer context retains actual runtime locations. Permissions were not relaxed.
A regression covers worktrees nested inside the original root to prevent repeated
prefix substitution. Full suite: 161 passed, 4 skipped; final review/release
configuration checks: 7 passed.

Final verification: the canonical-path replay with copied real conversation
history completed in 54 seconds. Installed 0.5.6 replay YuscqzcZ completed with
no file changes, no unsupported reuse percentage, and evidence from import grep,
settings and project documentation. Final package signature and frozen-backend
smoke checks passed. The installed app is 0.5.6; TolaGrants was left open.
