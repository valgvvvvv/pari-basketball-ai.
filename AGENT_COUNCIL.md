# Shadow agent council

## Purpose

The council is a secondary reviewer inside the existing **Обучаемая модель · дополнительный прогноз** panel. It does not replace the primary forecast or the learning challenger.

## Composition

There are 19 independent specialist checks and one coordinator:

1. Source integrity
2. Timer and competition format
3. Score timeline
4. Snapshot freshness
5. Model holdout quality
6. Training coverage
7. Prediction interval width
8. Difference from the baseline
9. Recent tempo
10. Current-period pace
11. Field-goal attempt coverage
12. Free-throw attempt coverage
13. Offensive rebounds
14. Turnovers
15. Team fouls
16. Team-history coverage
17. Market context
18. Target-window applicability
19. Contradiction and anomaly review
20. Coordinator

## Four rounds

1. **Independent analysis** — each specialist records its own initial position.
2. **Cross-examination** — specialists receive other categories' objections and their stated evidence.
3. **Revision** — an agent can retain its position or weaken support to abstention; it cannot reverse its position without new source data.
4. **Coordinator** — the coordinator summarizes the revised votes. A directional consensus requires at least five non-abstaining specialists and at least 70% agreement.

Positions are support, challenge, or abstain. They are not calibrated probabilities.

## Recalculation and history

The council runs as part of the existing 30-second LIVE snapshot refresh. A changed score, period, clock, format, statistic, recent tempo, forecast, interval, market line, team-history summary, or conflict creates a new history entry. Identical inputs are recalculated but do not create duplicate history entries. The in-memory view is bounded to eight changes per event/target; immutable learning observations retain the council snapshot when the learning challenger has a shadow forecast.

## Per-agent outcome review

The learning pipeline joins frozen council opinions to independently reconciled two-source completed period totals. It keeps only the latest observation per event/period, then reports each specialist's support interval-coverage rate, challenge interval-miss rate, and combined diagnostic accuracy. At least ten completed game-periods are required before the summary is marked available. The aggregate is stored with the GitHub learning checkpoint and shown in the existing learning panel. Match-level agent accuracy is not claimed here; only completed period outcomes are included.

## Safety boundary

- Shadow mode only.
- No changes to the main forecast, learning forecast, confidence, signal eligibility, or Telegram delivery.
- No production promotion or automatic priority.
- Missing statistics are abstentions, never synthetic zeros.
- The council is isolated so a council error cannot block the PARI LIVE response.

## Important implementation disclosure

This release contains **19 deterministic, rule-based specialist reviewers and one deterministic coordinator**. It does not make 20 independent hosted LLM/API calls. No LLM provider or API credential is connected to this runtime. The interface states this explicitly; real LLM-based debate must not be claimed until a provider is configured and its outputs are independently validated.
