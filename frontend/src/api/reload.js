// src/api/reload.js
//
// When a page that shows data read once reads it again on its own: when it
// comes back into view (the tab is shown again, or the window takes the
// focus), since a document may have been deleted or added meanwhile in
// another tab, by another person, or on the desktop. Plain JavaScript, so
// Node's test runner can test it (reload.test.js).

// The least time between two such reads: a tab switch and the focus that
// follows it are one return, not two.
export const RELOAD_GAP_MS = 5000;

// Whether to read again now:
// - only when the page is visible;
// - not while it is busy (a load, a poll, a build being started, a print
//   being prepared), which reads or will read anyway, or must not change
//   under the person;
// - at most once every `gap` ms since the last read started.
export function shouldReload({ visible, busy, lastLoad, now, gap = RELOAD_GAP_MS }) {
  if (!visible || busy) return false;
  return lastLoad == null || now - lastLoad >= gap;
}
