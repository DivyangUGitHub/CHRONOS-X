# Models

Every model implements one contract ([interfaces.py](../src/chronos_x/chronos/interfaces.py)): `fit(history, max_lead)`,
then `predict(targets, quantiles)`. A history is what was visible at a cutoff. Quantiles come back sorted and
non-negative. Only names in [registry.py](../src/chronos_x/chronos/registry.py) can be constructed, by a job or by the
artifact loader.

Measured results are in [EVALUATION.md](EVALUATION.md). This page says how each model works and when not to trust it.

## Shared rules

- **Sold-out days are not labels.** A censored day says demand was at least the sales figure. It is masked, never
  used as the exact answer. Demand above the usual preparation level is therefore under-represented.
- **Known-future inputs only.** Calendar fields, plus covariates as published on the evening of each training anchor.
- **Seeds.** Every randomised model takes the run's seed.
- **Short history.** A model that cannot fit says why, the run records the failure, and the other models continue.

## Statistical

| Name | Point forecast | Interval | Minimum | Weak at |
|---|---|---|---|---|
| `seasonal_naive` | same weekday, latest visible week | empirical seasonal residuals, times √k weeks ahead | 7 days | trends, level changes |
| `last_value` | last visible value | empirical errors per lead | 2 | weekly patterns |
| `trailing_mean` | mean of the last 28 days | same | 7 | weekly patterns |
| `drift` | straight line through first and last value | same | 2 | noisy end points |
| `croston` | demand size divided by interval | same | 2 | dense demand; made for intermittent series |
| `ets` | error, trend and weekly season in state-space form | Gaussian h-step variance | 42 | skewed counts, abrupt events |
| `arima` | lowest AIC of three small orders | same | 42 | weekly season, which it does not model |
| `sarima` | lowest AIC of three seasonal orders, period 7 | same | 42 | slow to fit |
| `sarimax` | `sarima` plus published covariates | same | 42 | poor covariate forecasts |

The Kalman filter skips missing and masked days, so nothing is imputed. At most two years of history are used.

## Trees

One pooled model per series is trained on rows of (anchor day, lead). Features read only values at or before the
anchor; the lead is a feature, so one model serves the whole horizon without feeding forecasts back into itself.
Training needs 84 days, and above 20,000 rows a seeded sample is used.

| Name | Quantiles | Size |
|---|---|---|
| `random_forest` | weighted empirical quantiles of the training labels that share leaves with the query | 80 trees |
| `gbt_quantile` | one scikit-learn histogram model per level, pinball loss | 100 rounds, depth 4 |
| `xgboost` | one model, joint multi-quantile objective | 150 rounds |
| `lightgbm` | one model per level, pinball loss | 120 rounds |

A tree cannot predict above the labels it has seen. After an upward level change it stays low until new labels arrive.

## Neural networks

Written for this project and small enough for a CPU. They follow the structure of the papers in reduced width and
depth, so **results here say nothing about the published full-size models**.

| Name | Structure in this repository |
|---|---|
| `lstm` | one LSTM layer of 32 units, a direct head over all leads |
| `nbeats` | four generic doubly residual blocks, width 64 |
| `tft` | variable selection, LSTM encoder and decoder, gated two-head attention, width 24 |
| `patchtst` | patches of 14 days with stride 7, instance normalisation, two encoder layers |

All look back 56 days and minimise mean pinball loss over seven levels with AdamW, gradient clipping and early
stopping. The latest 15% of anchors validate; training windows whose labels reach into that block are dropped, and
scaling statistics come from the training block only. `nbeats` and `patchtst` use past values alone. The `smoke`
budget trains for two epochs and only proves that the wiring works; `local` trains for up to 25.

## Ensembles

- `ensemble_equal`: mean of the members' quantiles.
- `ensemble_weighted`: weights ≥ 0 summing to 1 that minimise pinball loss on matured earlier folds, solved exactly
  as a linear programme.
- `ensemble_selector`: the member with the lowest matured loss in each lead bucket (1–3, 4–7, 8–28, beyond).

With fewer than 14 matured rows the last two fall back to equal weights, and the run counts the fallback.

## Interval calibration (`+cqr`)

Conformalized quantile regression. For the pair (lo, hi) the score of a matured day is
`max(q_lo − y, y − q_hi)`: positive outside the interval, negative inside. The interval is widened by the
`(hi − lo)(1 + 1/n)` quantile of those scores. Only labels visible at the forecast origin count, and below 10 of
them the raw interval is used. The usual coverage guarantee needs exchangeable data. Drifting demand is not
exchangeable, so only observed coverage is reported.

## Saved models

A registered version is a signed bundle: arrays as safetensors plus a manifest with the data digest, feature
version, configuration, seed, metrics and digest of each file. Signature and digests are checked before anything is
parsed, and no pickle is ever loaded. XGBoost, LightGBM and random-forest trees, state-space parameters and network
weights are stored as they are. The naive rules and `gbt_quantile` store history plus configuration and repeat the
same seeded fit on load.

## Do not use these models for

Anything other than daily, non-negative counts with a weekly rhythm; causal questions such as "what if we cut the
price"; or decisions about people. They have been tested on synthetic data only.
