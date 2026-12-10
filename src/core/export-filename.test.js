import test from 'node:test';
import assert from 'node:assert/strict';
import { wholeMapExportFilename } from './export-filename.js';

test('stamps whole-map exports with the local date and 24-hour time', () => {
  // new Date(y, m, d, h, min) is local time, like the browser's clock.
  assert.equal(wholeMapExportFilename(new Date(2026, 0, 2, 3, 4)), 'orbitlinks-20260102-0304.json');
  assert.equal(wholeMapExportFilename(new Date(2026, 11, 31, 0, 0)), 'orbitlinks-20261231-0000.json');
  assert.equal(wholeMapExportFilename(new Date(2026, 11, 31, 23, 59)), 'orbitlinks-20261231-2359.json');
  assert.equal(wholeMapExportFilename(new Date(2026, 5, 15, 13, 7, 59, 999)), 'orbitlinks-20260615-1307.json');
});

test('defaults to now', () => {
  assert.match(wholeMapExportFilename(), /^orbitlinks-\d{8}-\d{4}\.json$/);
});
