// The file name for a whole-map export, stamped with the local date and time.

/** @param {number} value */
const two = value => String(value).padStart(2, '0');

/**
 * "orbitlinks-YYYYMMDD-HHMM.json" in the browser's local time, 24-hour clock.
 * Local getters, not toISOString(), which is UTC and can give another day.
 * @param {Date} [date]
 */
export function wholeMapExportFilename(date = new Date()) {
  const day = `${String(date.getFullYear()).padStart(4, '0')}${two(date.getMonth() + 1)}${two(date.getDate())}`;
  return `orbitlinks-${day}-${two(date.getHours())}${two(date.getMinutes())}.json`;
}
