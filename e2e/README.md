# PitchFund end-to-end test

One browser test that plays the whole TST101 test campaign (the PitchFund Test Kit) against a
running PitchFund: the administrator adds a lecturer; the lecturer creates the campaign, uploads
and confirms the rubric and the brief, forms two teams and invites an investor; students accept
their invitations or sign up and join by code; the teams upload their work and use the Pitch
Coach; everybody invests; the lecturer locks the campaign, runs the AI Judge, checks the
integrity report, marks escalated criteria, overrides one score and publishes; students and the
investor read the results; then privacy, the audit chain, the evaluation lab, archiving and a
password reset are checked.

It drives the browser already installed on the computer (Chrome by default), so nothing large is
downloaded.

```bash
npm install
npx playwright test                       # against http://localhost:3000
npx playwright show-report                # the HTML report of the last run
```

| Setting | Meaning | Default |
|---|---|---|
| `PF_BASE_URL` | the site to test | `http://localhost:3000` |
| `PF_ADMIN_EMAIL`, `PF_ADMIN_PASSWORD` | the administrator (BOOTSTRAP_ADMIN_* in `.env`) | `admin@apu.edu.my`, `Test1234` |
| `PF_BROWSER_CHANNEL` | `chrome` or `msedge` | `chrome` |
| `PF_RUN_ID` | suffix for the new accounts; `""` on an empty database uses the Testing Guide's exact names | random |
| `PF_IGNORE_HTTPS_ERRORS` | `1` for a local HTTPS test with a self-signed certificate | off |
| `PF_HEADED` | `1` to watch the browser | off |

The test creates real accounts and a real campaign. Run it against a test server, never against
a live class. Each run uses new email addresses, so it can run many times on one database.
