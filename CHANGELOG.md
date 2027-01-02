# Changelog

## 2027-01-02

- The repo instructions now match the shared agent policy: work lands through a PR that Justin
  approves. Why: the old wording told agents to commit to main (instruction audit, thejdubb02/devbox#269).

## 2026-12-29

- Repo copy of the myglpshot.com nginx vhost now includes the live agentview line. Why: copying the repo file to the server would have switched off the AI-crawler copy of the site.
- Patched build tool dependencies (tar 8 via override, cross-spawn, minimatch), clearing the Dependabot alerts. Building the Android shell now needs Node 22 or newer. Browser test scripts load `puppeteer-core` through normal module resolution (set `NODE_PATH`), not from `/tmp/node_modules`. Why: a world-writable folder should not be a code source.
- Landing site security headers: HSTS, nosniff, frame and referrer headers, plus a report-only content security policy. Why: myglpshot.com sent none. Needs the new nginx snippet installed on vps1. https://github.com/thejdubb02/my-glp-shot/issues/60
- Review follow-up: lab info popup, llms files, supply wording, account FAQ; app version 0.67.35.
- Removed marketing and help claims for features the app does not have: photo logs, PDF charts, measurement and lab trend charts, re-order alerts, cost per shot, CSV export. Corrected the CSV import, sign-in FAQ and delete-button wording. Why: the site advertised things a user could not do. https://github.com/thejdubb02/my-glp-shot/issues/76
