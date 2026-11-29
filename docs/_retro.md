# ShiftRelay — delivery retrospective snapshot

November 29, 2026. Phase 8 remains in progress; this is not a final-release claim.

## Budget

The original effort allocation remains in `docs/_presupuesto.md`. Actual labor
hours were not measured, so no planned-versus-actual numeric savings are claimed.
Spending remains free-tier-only. Prioritize remaining written release conditions,
not optional polish or repeated completed checks.

## Verified progress

- Reporting reconciliation and surviving-trigger rejected-accept focus repair
  independently reviewed; exact `47e941c` local verifier and both CI runs passed.
- One automatic stale-accept NVDA error announcement captured with nonce-proven
  liveness; DOM alert/focus recorded independently. See verification §33.
- Approved v006 demo retained; publication and submission remain separate.

## What failed and what changes

- An outside-root reader config omitted dependency resolution. Require
  nonexecuting test discovery before a new runtime permit.
- Focus repair's first candidate failed. The disabled-trigger guard corrected the
  source-level mechanism; record failed candidates instead of rewriting history.
- Extra combined execution exceeded its assigned limit, and later runs overwrote
  intermediate failure artifacts. Save uniquely identified artifacts before any
  subsequent command; causal fixes do not erase process deviations.
- Historical `af76089` PR CI failed with unknown inner check while its push CI
  passed. Do not label unexplained failures flaky or attribute them to product
  defects without evidence; both newer `47e941c` runs passed independently.
- Agent result summaries mixed keyed-build scan classification with a keyless
  checkpoint scan. Use the sanitized report as authority: zero findings here.

## Remaining limits

Final Gates C/D, model/token-record gaps, remaining reader/device evidence,
new sealed-artifact review and release/judging conditions are not closed by these
checks. `docs/HANDOFF.md` carries the exact next action and permission boundaries.
