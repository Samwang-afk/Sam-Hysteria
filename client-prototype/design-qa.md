# Design QA

## Visual target

- Reference: `design-qa/reference.png` (`852 × 1846` source pixels).
- Implementation: `design-qa/home-pixel.png` (`427 × 968` output pixels).
- Side-by-side review: `design-qa/comparison.png`; reference on the left, implementation on the right.
- Browser: Microsoft Edge 151, `1400 × 1200` browser viewport, device scale factor `1`.
- Device runtime: Pixel 10, `427 × 952` device screen. The protected Android status and navigation chrome remains visible.

## Checks

- P0: none.
- P1: none.
- P2: none.
- The selected card layout, warm off-white background, pale-green surfaces, rounded corners, type hierarchy and compact connect control are preserved.
- Intentional differences are limited to the approved changes: `Signed in as sam #9178` replaces the node switch, and the scan/node/log shortcut row is removed.
- The title fits on one line (`259px` client width and `259px` scroll width).
- The connect control toggles to disconnected and back; the final screenshot is in the connected state.
- Browser console and failed-request checks pass.
- Runtime integrity, TypeScript/Vite build and Sites packaging tests pass.
