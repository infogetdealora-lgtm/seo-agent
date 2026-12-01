# Health score formula (dashboard)

`health = 0.4 × visibility + 0.4 × ctr_health + 0.2 × trend` (0–100)

- **visibility**: share of tracked queries (28 days, ≥30 impressions) whose best
  position is in the top 10. 100 = every meaningful query ranks on page one.
- **ctr_health**: actual clicks on top-10 queries divided by the clicks an
  expected-CTR curve predicts for their positions (position → expected CTR table
  in `app/core/opportunities/finders.py`), capped at 100.
- **trend**: clicks in the last 7 days vs the 7 before. 50 = flat, 100 = doubled
  or more, 0 = collapsed.

Data source: the project's synced Search Console rows only (`gsc_queries`).
No estimates beyond the published expected-CTR table; the score is recomputed
on every dashboard load.
