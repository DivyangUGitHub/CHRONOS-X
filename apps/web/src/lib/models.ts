const LABEL: Record<string, string> = {
  seasonal_naive: "Weekly seasonal naive (baseline)",
  gbt_quantile: "Gradient-boosted trees (quantile)",
  last_value: "Last value",
  trailing_mean: "Trailing mean",
  drift: "Drift",
  croston: "Croston",
  ets: "ETS (state space)",
  arima: "ARIMA",
  sarima: "SARIMA",
  sarimax: "SARIMAX with events and weather",
  random_forest: "Quantile random forest",
  xgboost: "XGBoost (quantile)",
  lightgbm: "LightGBM (quantile)",
  lstm: "LSTM",
  nbeats: "N-BEATS",
  tft: "Temporal Fusion Transformer (compact)",
  patchtst: "PatchTST (compact)",
  ensemble_equal: "Ensemble: equal weights",
  ensemble_weighted: "Ensemble: validation weights",
  ensemble_selector: "Ensemble: best earlier model",
  champion: "Approved champion",
};

/** The forecasters themselves: no ensembles, no alias for whichever one is approved. */
export const MODEL_NAMES = Object.keys(LABEL)
  .filter((k) => k !== "champion" && !k.startsWith("ensemble"))
  .map((k) => LABEL[k]);

const INPUT: Record<string, string> = {
  lead: "Days ahead",
  dow: "Day of week",
  doy_sin: "Time of year (sine)",
  doy_cos: "Time of year (cosine)",
  seasonal_1: "Same weekday, latest week",
  seasonal_2: "Same weekday, one week earlier",
  seasonal_3: "Same weekday, two weeks earlier",
  seasonal_8: "Same weekday, eighth week back",
  same_dow_mean: "Mean of recent same weekdays",
  mean_7: "Mean of last 7 days",
  mean_28: "Mean of last 28 days",
  std_7: "Spread of last 7 days",
  std_28: "Spread of last 28 days",
  q90_28: "High day in last 28 days",
  last: "Latest value",
  trend_7_28: "Last week against last month",
};

export const inputLabel = (name: string) => INPUT[name] ?? name.replaceAll("_", " ");

/** `+cqr` marks the variant with conformally calibrated intervals. */
export function modelLabel(name: string): string {
  const base = name.replace(/\+cqr$/, "");
  return (LABEL[base] ?? base) + (base === name ? "" : " + CQR");
}
