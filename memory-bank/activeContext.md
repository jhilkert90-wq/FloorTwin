# Active context

_Last updated: 2026-12-01 (afternoon)_

## Current focus
FloorTwin 0.4.0 is released (image built, CI green). Rollout to the user's Home Assistant is
starting.

## Next steps (owner)
1. Make the repository and the GHCR packages `floortwin-amd64` / `floortwin-aarch64` public.
2. In Home Assistant, add the repository `https://github.com/jhilkert90-wq/FloorTwin`, install
   FloorTwin and run `mode: shadow` next to the legacy add-on. Copy the options and leave
   `flow_rate_entity` empty.
3. After 1–2 weeks: "Log-Auswertung" in the dashboard, then `mode: active` with
   `active_hours: "08:00-20:00"` (legacy stopped).

## Findings from the first legacy shadow night (2026-11-30/12-01, see learnings.md)
- Config set (old 30 °C fit): 4-h prediction MAE 0.08–0.09 K, 3.9× better than the legacy model.
- Auto set (55 °C fit, s0 +1.25): disturbance ran to −2.6 kW, MAE 0.18 K. Cause: s0 is
  inconsistent between fit and observer. **Fix this before `mode: active` with
  `two_node_params_source: auto`.**
- The fit accepts sets that are not better (2 % tolerance): parameter drift.

## Open questions
- Dew point / 17–18 °C cooling limit (see productContext.md).
- Summer data export for the cooling work (0.6).
- Should the dashboard UI be translated to English as well? It is German for now.
- The owner's grid store (`two_node_data/grid.csv.gz` with HA data up to 2026-12-01) would allow
  checking the s0 fix on HA-sourced data, not only on the CSV seed.

## Recently done
- 2026-12-01: moved into its own repository; review fixes (baseline after switching modes,
  bounds after the step limit, `active_hours` curve, legacy codes on the shared state, exact
  interval power); memory bank, release tooling and English docs.
