# Repository manager follow-up

After the directory move, verify the CLI from the new locations first. Keep the following changes separate from the move.

1. The 0.9.0 branch starts with the ProductLabs issue queue. Keep issue edits, triage and priority in ProductLabs. Use the optional GitHub comparison for developers. Next verify server-side issue synchronization, add explicit sync previews and add a developer view for PRs and checks. Show the selected issue, model, elapsed time and test progress, then display the entire branch diff including prerequisite commits. Require confirmation for publishing. Test project switching, cancellation and retries after a partial push.
2. Improve isolation before broadening the scope of automated tasks. Execute generated tests with a restricted filesystem, network and credentials. Add support for multi-module fixes only after the single-module workflow is reliable.
3. Add a review screen for API fallback with exact outgoing content, a per-project spend ceiling, usage by stable repository identity and rule revocation. Test one live request per provider only with approval. Keep local inference as the default.
4. Rebuild and smoke-test the Mac installer from the new location. Confirm the bundled launcher can find GitHub CLI and the selected project interpreter. Leave existing coding clients installed until the API workflow covers the user's daily tasks.
5. PR #1185 merged and the website now links to the default branch README. Reconcile local-only Tola files from backup before retiring any old checkout.
