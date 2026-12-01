# Active context

_Last updated: 2026-12-01_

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

## Open questions
- Dew point / 17–18 °C cooling limit (see productContext.md).
- Summer data export for the cooling work (0.6).
- Should the dashboard UI be translated to English as well? It is German for now.

## Recently done
- 2026-12-01: moved into its own repository; review fixes (baseline after switching modes,
  bounds after the step limit, `active_hours` curve, legacy codes on the shared state, exact
  interval power); memory bank, release tooling and English docs.
