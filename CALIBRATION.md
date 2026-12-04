# Probability calibration and independent evaluation

## Current research metrics

`/api/research/metrics` reports multiclass Brier score and log loss from independently confirmed forecast outcomes. It also reports selected-side ECE/MCE and reliability bins; pushes are excluded from directional calibration.

## Shadow calibrators

Directional calibration uses the **first frozen forecast checkpoint per whole game** so a game with many snapshots cannot dominate the sample. The split is chronological and game-level:

- 60% earliest games: reserved for model development / historical training;
- 20% middle games: fit the calibration mapping;
- 20% latest games: untouched test.

No game ID may cross partitions. There is no random shuffle.

Two standard-library calibrators are evaluated:

- Platt scaling: logistic mapping of the raw selected-side confidence;
- Isotonic regression: monotonic pool-adjacent-violators mapping.

Platt requires at least 30 calibration games; isotonic requires at least 100. At least 30 later test games are required for an evaluation report. The chosen method is selected by the predeclared calibration-sample threshold, not by whichever method scores best on the test set.

The metrics endpoint reports raw and calibrated Brier/log-loss/ECE/MCE on the untouched test partition. If the sample is too small or lacks both outcomes, it reports that calibration is not fitted.

## Safety

The calibrator is an evaluation artifact only. It is **not applied to live predictions**, does not change model output, does not alter signal thresholds, and cannot send Telegram messages. Production promotion remains disabled until independent prospective evidence demonstrates stable improvement over the existing baseline and market comparison.
