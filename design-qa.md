# Line selector design QA

- Source: `C:\Users\wangm\AppData\Local\Temp\codex-clipboard-c0cf7e9d-065d-4df3-b2e6-d3cfe3d32b61.png`
- Windows selector: `C:\Users\wangm\Documents\ChatGPT\Sam‘s Private Shadowsocks\output\design-qa\windows-selector-premium-purple.png`
- Windows main state: `C:\Users\wangm\Documents\ChatGPT\Sam‘s Private Shadowsocks\output\design-qa\windows-main-shield-check.png`
- Windows viewport: 920 × 720 CSS px at device scale factor 1
- Source dimensions: 2127 × 1390 px
- Android implementation screenshot: unavailable because no emulator or Android device is connected

## Full and focused comparison

The Windows selector was compared in its open state with Malaysia selected, Hong Kong available, and Japan unavailable. The implementation matches the reference's centered white panel, compact heading, flat divided rows, 5 px vertical color strips, selected and disabled states, node hierarchy, and right-aligned status. The selected Malaysia line shows the native Windows LightningBolt icon; the connection heading uses layered native Shield and CheckMark glyphs instead of the rejected circle symbol. The main connection, usage, tip, status, and mode accents switch to the approved purple theme. The Malaysia accent and CN2 GIA note use the user's final purple treatment and full copy. Native radio controls and truthful availability labels intentionally replace the reference's illustrative latency values.

The Android implementation uses the same row geometry and wording in a Material bottom sheet. Its layout could not be visually captured on this machine, so only source inspection, compilation, unit tests, and lint are recorded for Android.

## Interaction and verification

- Windows: node selection, Escape, backdrop close, and focus restoration verified.
- Windows: final dynamic purple Malaysia treatment and LightningBolt were captured in Firefox; production unavailable-state codes are mapped to Chinese labels.
- Android: native selectable semantics expose the selected radio state and announce the selected premium line as a high-speed line; the visible Material Bolt is decorative to avoid duplicate speech.
- Windows: TypeScript build and 22 Rust tests passed.
- Android: 14 unit tests, lint, debug build, and signed release build passed.
- Browser console: 0 errors and 0 warnings in the captured Windows state.

## Findings and history

- Initial review found English production status codes on Windows and missing selected semantics on Android.
- Both findings were fixed and both platform builds passed again.
- No remaining Windows visual P0, P1, or P2 finding.
- Android visual parity remains unverified until a device or emulator is available.

final result: blocked
