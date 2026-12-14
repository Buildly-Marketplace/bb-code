# Output-limit recovery, 0.5.7

The Programs implementation run hKAA-RmJ stopped with finish=length after emitting
4,096 output tokens. No edit was collected. The runner previously treated length
as an immediate fatal error.

The response allowance is now 8,192 tokens within the existing 32,768-token
context. Up to two continuation prompts use the same session, checkout, model and
permission rules. They instruct the model to inspect state before retrying edits,
preserve completed work and use small changes. A response identity checkpoint
prevents stale polling responses from causing duplicate continuations. Exhaustion
is explicitly incomplete/needs_review, with partial changes retained.
Content-filter stops are not retried; cancellation and the run deadline still
apply. Coding context now uses the same source-path rebasing as read-only reviews.

Regression tests exercise successful continuation, repeated exhaustion, stale
poll responses, preserved worktree edits and unchanged original source.
Full suite: 163 passed, 4 skipped. Packaged backend smoke checks and app signature
verification passed. Model-generated feature correctness is a separate check.

## Streaming recovery follow-up (0.5.8)

The first real Programs replay got past the original 4K allowance but ended in
an OpenCode UnknownError: SSE read timed out. Ollama logs showed generation had
finished (4,633 tokens, approximately 105 seconds), while the client continued
waiting for the stream. This was not a successful feature implementation.

The same session-preserving recovery now handles this specific stream timeout.
Length and stream interruptions share a total budget of two continuations;
unrelated provider errors and content filters are not retried. The suite now
covers stream recovery and repeated stream exhaustion too: 165 passed, 4 skipped.

## Empty-answer follow-up (0.5.9)

The second broad Programs replay ended with finish=stop but no final text and no
changes. Previously the generic fallback marked this completed. Empty final
responses now consume the same bounded recovery budget; repeated empty output
ends needs_review, explicitly incomplete. The tests cover recovery and exhaustion
for length, stream timeout and empty output, with retained edits and original
source isolation. Final suite: 167 passed, 4 skipped.

The full Programs feature did not pass live acceptance in those broad replays.
Do not infer feature correctness from the runtime regression suite.

## Final local acceptance and hardware finding

Installed app version verified: 0.5.9. Signature and packaged-backend smoke checks
passed. TolaGrants was reopened.

A smaller Programs foundation run produced models and an additive migration and
repaired its initial syntax error after Django reported it. Independent tests
then yielded 2 passed, 1 failed: cross-organization ProgramFunding.full_clean()
did not raise ValidationError. The draft was not applied. Its generated test file
was empty at cancellation; the independent tests were external to that draft.

At 12:39:29 America/Los_Angeles on December 10, Alderaan logged NVIDIA Xid 79:
GPU has fallen off the bus, followed by Xid 154: Node Reboot Required. nvidia-smi
could no longer access the RTX 3060. Ollama reported size_vram=0 for the agent
model and prompt processing around 10 tokens/second on CPU. This happened during
testing; it does not explain away the earlier 4,096-token limit bug.

The test was cancelled cleanly. Its temporary interpreter symlink was removed
from the retained diff. Reboot approval was requested because Alderaan also
runs other services and video-transcoding work. No reboot was performed.
