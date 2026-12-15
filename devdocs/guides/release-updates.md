# GitHub release updates

Buildly Code 0.5.0 adds updates to the native Mac client. The update replaces the packaged frontend, Python backend, bundled runtime, and CLI together through the existing macOS installer. It does not run `git pull` in a user's project, install Python packages into their environment, or change their project files.

## User experience

- **Buildly Code → Check for Updates…** opens the update sheet.
- Automatic checks and downloads are enabled by default. Both toggles are visible in the sheet.
- Checks run at app launch and every six hours while open. No helper, daemon, scheduled task, or background service runs while the app is closed.
- A published release appears on the next check, after its installer assets are uploaded. Drafts, prereleases, equal versions, and older versions are not offered.
- The status bar shows **Update available…** or **Update ready…**. The sheet shows release notes and a GitHub link.
- Downloads are asynchronous and cancellable. They can run while an agent is working. A single verified installer is cached under `~/Library/Caches/Buildly Code/Updates/BuildlyCodeUpdate.pkg`, then reused across launches after checksum validation. A new verified download replaces the cache atomically.
- **Install Update…** checks the backend's current run state and unsaved editor drafts, hashes the package again, asks for confirmation, stops the idle backend, quits the app, and opens macOS Installer. Installation is blocked when the backend's state cannot be verified. Complete Installer, then reopen Buildly Code.
- macOS Installer handles normal administrator permission prompts. Installation is never silent or forced during a task.

The first installation of 0.5.0 is manual; previous versions do not contain this updater. Browser/CLI-only Python installations do not self-update through this Mac-specific mechanism.

## Feed and download checks

The fixed public feed is `https://api.github.com/repos/Buildly-Marketplace/bcode/releases/latest`. No GitHub token is required or transmitted. The repository name is defined in `ReleaseUpdate.repository`; a deliberate fork must change it in source and rebuild.

A release tag must be `vMAJOR.MINOR.PATCH` or `MAJOR.MINOR.PATCH`, with no prerelease/build suffix. Expected assets:

- `buildly-code-MAJOR.MINOR.PATCH-arm64.pkg`
- `buildly-code-MAJOR.MINOR.PATCH-x86_64.pkg`
- Each installer's matching `.pkg.sha256` file

Only the running app's architecture is selected. A GitHub asset `digest` of `sha256:...` is preferred, with the attached checksum file as fallback. Installer size and SHA-256 must match; missing or mismatched data is rejected. Packages are capped at 512 MiB. URLs must name the exact repository/tag/asset over HTTPS; redirects are restricted to GitHub and its known release asset hosts. These checks establish integrity relative to the trusted GitHub release; Developer ID signing and notarization establish publisher/OS trust and are required by the release workflow.

Offline errors, GitHub rate limits, a missing stable release, and incomplete release assets are reported without changing the installed app. A failed check does not trigger repeated rapid retries. Existing valid cached bytes are retained if a replacement download fails.

## One-time repository setup

Commit and push the updater, version-validation script, packaging changes, and `.github/workflows/release.yml` to the repository before publishing a release containing them. Configure these GitHub Actions secrets; never place private keys or passwords in source:

| Secret | Value |
|---|---|
| `MACOS_CERTIFICATES_P12` | Base64 P12 export containing Developer ID Application and Developer ID Installer identities with private keys |
| `MACOS_CERTIFICATE_PASSWORD` | Password protecting that P12 export |
| `MACOS_SIGN_ID` | Full `Developer ID Application: ...` identity name |
| `MACOS_INSTALLER_SIGN_ID` | Full `Developer ID Installer: ...` identity name |
| `NOTARY_APPLE_ID` | Apple account used for notarization |
| `NOTARY_TEAM_ID` | Apple developer team ID |
| `NOTARY_PASSWORD` | App-specific password for notarytool |

Development or ad-hoc signatures are permitted for local builds but are deliberately rejected by the public release workflow. The development machine's earlier builds do not supply these GitHub secrets automatically.

## Publishing a version

1. Update `pyproject.toml`, `bb_code/__init__.py`, `macos/Info.plist` (`CFBundleShortVersionString`, plus increment `CFBundleVersion`), and `BUILDLY.yaml` to the same version.
2. Run `python ops/release-version.py --tag vVERSION`, the Python tests, and `swift test --package-path macos`.
3. Commit/push that version and create the matching tag. Publish a stable GitHub Release for that tag.
4. **Publish Mac release installers** builds Apple Silicon and Intel packages on separate runners, runs regressions, signs and notarizes, validates Gatekeeper acceptance, and smoke-tests the extracted payloads. Only after both jobs pass does it attach the packages/checksums to the release.
5. Use **Check for Updates…** in an older app to verify discovery. This does not require another code change.

For retrying a failed release build, run the workflow manually with the existing tag. Uploads do not use `--clobber`: a published asset cannot be silently replaced by rerunning this workflow. If uploads partially succeeded, inspect the release before retrying; prefer a new patch release for changed binaries. Automatic release discovery can see a release before its build finishes; it reports the installer as not ready until uploaded.

The build script derives filenames, package receipts, and installer titles from the validated version, so a newly tagged release cannot accidentally publish an old-version installer name.

## Verification and current rollout

- Native tests cover numeric version selection, architecture, draft/prerelease handling, trusted URLs/redirects, checksum parsing, downloaded-content verification, tampering, cache reuse, rate limits/offline errors, and fresh active-run installation guards.
- `BB_UPDATE_PREVIEW=/tmp/bcode-update-preview.png swift test --package-path macos` also renders the actual SwiftUI update sheet without contacting GitHub or running Installer.
- Python tests cover matching release metadata and reject mismatched/injected tags.
- Local packaging remains available without release secrets for development testing.

At implementation time the public repository was reachable (HTTP 200), but `/releases/latest` returned HTTP 404: there was no published stable release. This code and workflow have not been pushed or executed on GitHub by this task. Production signing/notarization and a real published-release upgrade remain rollout checks after the secrets and first release are configured.

References: [GitHub release API](https://docs.github.com/en/rest/releases/releases#get-the-latest-release), [GitHub-hosted Mac runners](https://docs.github.com/en/actions/reference/runners/github-hosted-runners).

### Upgrading from 0.8.0

Install 0.8.1 manually once. Older clients require the former repository path in asset URLs. A redirect to the new feed cannot change that check. Keep the release in draft until signed and notarized installers for both architectures are available.
