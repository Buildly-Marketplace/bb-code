# Business social sign-in across organizations

**Pilot scope** — Pilot Google sign-in for existing ProductLabs users in Buildly Code. Keep local coding available without an account. The pilot would cover one provider and existing organization memberships only.

[Buildly Code in ProductLabs](https://productlabs.app/products/99f9a826-eb95-437f-9002-7c1a27942d78) · Feature `d4f7c979-ddb6-4e4e-8b73-efc969e64a0c` · Backlog

The feature has a title and no detailed requirements. This proposal combines Alderaan’s draft with a code review. The approved pilot is implemented locally in the ProductLabs frontend and awaits a hosted test.

## What we know

Bcode opens hosted sign-in in the system browser, verifies state, uses PKCE and returns through a local callback. Project folders store organization and product identifiers. The access token lives in the backend session. We verified an ordinary sign-in and two products in one organization.

The local Labs frontend has optional Google and GitHub paths. We have not verified which providers are configured in production. The social paths can lead to organization selection and the dashboard. Alderaan assumed they resume the desktop request. That remains an acceptance test.

## Proposed flow

1. From a project, choose Sign in with Buildly. On the hosted page, choose Google or an existing login method.
2. ProductLabs authenticates the account and offers only organizations it can access. An email domain alone grants nothing. If there are no memberships, show an access request path and leave the project unlinked.
3. Complete organization selection and consent, then resume the original bcode request. A generic dashboard landing does not count as success.
4. Choose an authorized product and explicitly confirm the folder association. Show organization and product together. Changing organizations clears previous results and requires confirmation before replacing a link.
5. On expiry, request sign-in again. On access denial, clear stale remote data, block remote work and leave local files and local coding available.

## Ownership and limits

**ProductLabs** owns provider configuration, account matching, membership checks, authorization and preserving the pending desktop request through sign-in. Verify existing Google support before adding anything.

**Bcode** keeps its Buildly browser flow, shows the active organization and product, and handles cancellation, denied access and reconnection. No Google client secret belongs in the desktop app.

Defer Microsoft, enterprise SSO, automatic account linking, domain-based provisioning, cross-device sessions and mandatory login.

## Evidence required before release

| Scenario | Required result |
| --- | --- |
| One person belongs to A and B, both have a product called Demo | Pick A and see only A’s issues. Switch to B and see only B’s. No silent folder relink. |
| A-only user opens a B-linked folder | No B metadata, issues or writes. Local work remains available. |
| A membership is revoked mid-session | Subsequent remote reads and writes are denied. Cached A results disappear. |
| User cancels, session expires or callback is stale | No new binding. Retry restores only the authorized project. |
| Signed out and offline | Local projects, chat history and local coding remain usable. |

## Local pilot results

The Google handoff uses the active account's primary organization. Matching
Google-hosted email must be verified. No new user or organization is created.
The desktop does not receive Google credentials. The browser returns to the
existing Buildly consent screen. The pilot binds access to that organization
and requires sign-in again after expiry. Arbitrary membership switching is
outside this iteration. Test two real organizations on staging before release.

The local callback and token tests use synthetic providers and accounts.
Google configuration, live consent, session expiry and the hosted callback
still require staging validation. Local test evidence is recorded in the
bcode feature chat.
