# References

What each source influenced in the code. Papers are cited for ideas; no code was copied from them.

| Source | Used for |
|---|---|
| Hyndman & Athanasopoulos, [Forecasting: Principles and Practice](https://otexts.com/fpp3/) | seasonal naive, drift method, MASE, rolling origins |
| Croston (1972) | `croston` baseline for intermittent demand |
| Romano, Patterson & Candès (2019), Conformalized Quantile Regression | interval calibration; its exchangeability assumption is stated as unmet |
| Wickramasuriya, Athanasopoulos & Hyndman (2019), MinT | `mint` reconciliation with shrinkage covariance |
| Schäfer & Strimmer (2005) | the shrinkage estimator |
| Hochreiter & Schmidhuber (1997); Oreshkin et al. (2020), N-BEATS; Lim et al. (2021), TFT; Nie et al. (2023), PatchTST | structure of the reduced networks in `networks.py` |
| Page (1954); Bifet & Gavaldà (2007), ADWIN | drift detectors |
| Rockafellar & Uryasev (2000), CVaR | linear form of the risk term in the allocation |
| [Decision-focused learning](https://arxiv.org/abs/1710.08005) | motivation for scoring decisions as well as forecasts. Training is **not** decision-focused here. |
| [M5 methods](https://github.com/Mcompetitions/M5-methods) | pooled tree models with lag features as strong baselines. M5 data is not used. |
| [GIFT-Eval](https://arxiv.org/abs/2410.10393) | listed by the specification; no benchmark data or result from it is used |
| [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/), [File Upload Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) | session, access and upload controls; see [SECURITY_CONTROLS](SECURITY_CONTROLS.md) |
| [PostgreSQL row security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html) | forced policies and non-owner roles |
| [scikit-learn model persistence](https://scikit-learn.org/stable/model_persistence.html) | the decision not to load pickles |

Main libraries: FastAPI, SQLAlchemy, Alembic, Polars, statsmodels, scikit-learn, XGBoost, LightGBM, PyTorch, OR-Tools,
React, ECharts. `scripts/licenses.py` checks every runtime licence against an allowlist.
