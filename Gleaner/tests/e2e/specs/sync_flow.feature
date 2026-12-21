Feature: Full Gleaner E2E sync flow (TDD, spec-driven)
  Default test user: usful.web@gmail.com

  Background:
    Given a test user "usful.web@gmail.com" created via POST /admin/users with ADMIN_TOKEN
    And the user is logged in with Google OAuth (gmail.modify, access_type=offline, prompt=consent)
    And Gmail API is enabled and usful.web@gmail.com is an allow-listed test user
    And PROCESSED_LABEL is "bijlagen-verwerkt"

  Scenario: Successful "NU synchroniseren" (POST /api/gmail/sync)
    Given the user clicks "NU synchroniseren"
    When POST /api/gmail/sync is called with gleaner_session
    Then GET /gmail/v1/users/me/labels returns 200 (not 403 Forbidden)
    And label "bijlagen-verwerkt" is created if missing
    And response is { processed, skipped, errors, query }
    And no "Fout: Sync mislukt" is shown

  Scenario: 403 Forbidden on GET /gmail/v1/users/me/labels
    Given Gmail returns 403 for users.me.labels.list
    Then sync surfaces a clear GmailForbidden error
    And original 401/invalid_grant -> GmailAuthError -> HTTP 428 (re-authorize)
    And scope is gmail.modify (not gmail.readonly only); no WEBHOOK_SECRET

  Scenario: Mutual exclusion
    Given POST /api/gmail/sync is used
    Then Apps Script hourly trigger is not enabled (paused) on same mailbox
    And -label:bijlagen-verwerkt excludes already processed

  Scenario: E2E (Playwright, modular OO)
    Given webServer in Gleaner/tests/e2e/playwright.config.ts -> Gleaner (not attachment-webhook-server)
    When a real test user is logged in with Gmail
    Then dashboard shows items; sync button shows syncResult; download + /api/eml rollback work
