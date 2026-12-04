# Group planet moon labels plan

Status: Complete (2026-12-04).

## Goal

Make it clear in Edit links that a group planet contains moons and that the action adds a moon.

## Current behavior

In `src/ui/editor/item-editors.js`, an ordinary planet's child section is headed **Moons** and its primary action is **Add moon**. A group planet's equivalent section is headed **Links**, and its primary action is **Add link**, even though both display and edit the same moon destinations. The global **Add a link** quick-add tool is a separate action that can add either a planet or a moon.

## Requested behavior

- In a group planet editor, label the child section **Links (Moons)**.
- In that same editor, label the primary action **Add moon**.
- Keep ordinary planet editors labeled **Moons** and **Add moon**.
- Keep the global **Add a link** quick-add action unchanged; it adds a planet or moon based on the selected destination.
- Keep **Import moon**, **Import .rdp files as moons**, and the RDP bulk action unchanged.

## Implementation

1. In `showPlanetEditor` in `src/ui/editor/item-editors.js`, change the group branch of the section heading from `Links` to `Links (Moons)`.
2. Change the group branch of the primary child action from `Add link` to `Add moon`. The non-group label is already **Add moon**.
3. Update the existing group planet browser coverage in `f30_group_planets` in `tests/features.py` to verify the group heading, the **Add moon** action, successful creation of a moon, and the saved group shape. Add an assertion that the group editor no longer offers a child action named **Add link**.
4. Keep the test in the existing F30 feature so it runs in both file and server modes. Update the F30 description in `docs/TEST_MATRIX.md` to mention group-editor labels and adding a moon.

## Acceptance checks

- An empty group editor shows **Links (Moons)** and **Add moon**.
- Choosing **Add moon** opens the moon editor; saving adds the destination under the group planet and returns to the group editor.
- Reopening the group shows the new moon and retains the clearer labels.
- An ordinary planet still shows **Moons** and **Add moon**.
- Global quick-add, import, and RDP bulk actions keep their existing behavior and labels.
- Focused F30 coverage passes in Chromium and Edge, in file and server modes.

## Scope limits

No map format, behavior, or schema changes are needed. Do not rename the global **Add a link** quick-add control or other link labels outside the group planet editor. This is a focused UI copy change; a full regression run is not part of this plan.

## Completion

Implemented the group heading **Links (Moons)** and the **Add moon** action. F30 passed in Chromium in file and server modes and Edge 158 in file and server modes on 2026-12-04. Rebuilt `orbit.js`, and the release smoke now verifies those labels and the Add moon action against the production bundle; it passed in Chromium in file and server modes.
