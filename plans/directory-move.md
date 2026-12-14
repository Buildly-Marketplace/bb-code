# Moving Buildly Code and TolaGrants

## Before moving

- Stop app servers and agent runs. Back up the complete folders including hidden files and verify the copy before removing anything. Move the working directories, including their .git directories. A new clone alone will lose local changes.
- Verify Buildly Code main matches origin/main before moving. Keep the whole checkout. Keep ~/.bb-code in place for profiles, usage and isolated candidates.
- The original TolaGrants checkout has local edits, untracked modern/ and notes. Preserve modern/db.sqlite3 and any SQLite sidecars privately. Keep secrets and databases out of Git. TolaActivity is a separate local directory. Do not delete it as part of this move.
- The merged [PR](https://github.com/toladata/TolaGrants/pull/1185) contains the modern baseline, legacy removal and issue fix. The original working directory still contains legacy files. Avoid pulling the branch over the untracked app. For a clean review copy, run the following in a new parent folder.

```sh
git clone --branch master git@github.com:toladata/TolaGrants.git TolaGrants-review
```

- The [primary website](https://github.com/toladata-ce/toladata-ce.github.io) publishes from master to https://toladata-ce.github.io/. Keep both the toladata-ce.github.io and website checkouts. The latter serves the secondary address.

## After moving

1. Compare git status --short --branch and git remote -v in each destination against the originals. Leave the old copies intact until verified.
2. Recreate Python virtual environments at the new paths. The scripts inside .venv contain absolute paths. In Buildly Code and separately inside modern/ use a fresh environment and run the following.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
.venv/bin/python -m pytest -q
```

3. Run .venv/bin/python manage.py check inside modern/. Use a review database for testing. Do not migrate the original data until backed up and verified.
4. Reopen the new folders in Buildly Code, update saved project roots and check MCP command paths. Confirm the active model and GitHub origin. Historical usage remains keyed to previous paths. Reauthorize any API fallback rules explicitly for new paths.
5. Run .venv/bin/bcode /new/path/to/TolaGrants-review --cli -- repo overview from Buildly Code. Check PR #1185. The installed Mac client has not been updated by the source changes.
