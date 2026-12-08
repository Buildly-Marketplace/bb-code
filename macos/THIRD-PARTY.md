# Bundled software

- Buildly Code: Buildly Forge License (included).
- Portable Python 3.12.13 and its installed dependencies: licenses and package metadata under `licenses/python` and `licenses/python-standalone`, including the exact standalone build metadata and archive digest.
- Monaco Editor 0.58.0: MIT. The self-hosted editor, language workers, and license are bundled under `bb_code/static/vendor/monaco`.
- OpenCode 1.2.27: MIT, https://github.com/anomalyco/opencode/tree/v1.2.27 . The architecture-specific executable embeds its runtime; Node/npm is not required on the destination Mac.
- Git 2.56.1: GPL-2.0. COPYING, exact corresponding source archive, and build recipe are included. This build contains local Git commands used for snapshots, worktrees, and diffs; HTTP transport and Perl/Tcl helpers are excluded. Install a full Git separately for workflows that require those extras.

The installer includes no model weights. Configure an existing Ollama or compatible model endpoint. Project-specific build tools and dependencies are not included.
