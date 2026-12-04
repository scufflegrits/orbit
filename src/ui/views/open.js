// Opening links from the page (2.2.1 favorites.js, routines.js): one
// destination, a planet with its moons, every favorite, or a routine. The
// opening itself is services/opener.js; this asks the confirm question and
// shows the report. Moved in rewrite phase 6a.
import { isGroup, itemAt, pathsForKey } from '../../core/destination.js';
import { counted } from '../../core/words.js';
import * as opener from '../../services/opener.js';
import { askForVariables } from '../dialogs/placeholder.js';
import { confirmed } from '../dialogs/confirm.js';
import { showOpenAllNotice, showRdpSizeNotice } from '../notices/area.js';
import { favoriteItems, noteOpened } from './favorites.js';
import { groups, rdpLaunchMode } from '../page.js';
import { modes } from '../page-modes.js';
import { presetsForDestination } from '../team-map.js';

/**
 * Open one destination the way its circle on the map would.
 * @param {any} item
 * @param {number[]} [path]
 */
export function openDestination(item, path) {
  if (item.type === 'ssh' && modes.inEditMode()) return;
  const result = opener.openDestination(item, { presets: presetsForDestination(path), launchMode: rdpLaunchMode });
  if (result === 'ask') return askForVariables(item);
  if (result === 'rdp-too-large') return showRdpSizeNotice();
  if (result === 'skipped') return;
  noteOpened(item);
}

/**
 * @param {HTMLButtonElement} button
 * @param {import('../../core/types.js').SshDestination} item
 * @param {number[]} [path]
 */
export function attachSshAction(button, item, path) {
  button.type = 'button';
  button.dataset.ssh = 'true';
  button.title = `Connect to ${item.name} with SSH`;
  button.setAttribute('aria-label', button.title);
  button.addEventListener('click', event => {
    if (!event.defaultPrevented && !event.shiftKey) openDestination(item, path);
  });
}

/**
 * Open a list of links in new tabs. Remote Desktop links are left out: each
 * one would need its own download or helper prompt. `confirm` asks first when
 * more than one tab would open (`question(count)` words it); `extra` is added
 * to the report.
 * @param {any[]} items
 * @param {string} label
 * @param {{confirm?: boolean, question?: ((count: number) => string) | null, extra?: string}} [options]
 */
export function openLinks(items, label, { confirm = true, question = null, extra = '' } = {}) {
  const result = opener.openLinks(items, label, { confirm, question, extra, ask: confirmed, onOpened: noteOpened });
  return result ? showOpenAllNotice(result.message, result.isError) : null;
}

/**
 * A planet with all its moons.
 * @param {number} sunIndex
 * @param {number} planetIndex
 */
export function openAll(sunIndex, planetIndex) {
  const planet = groups[sunIndex]?.links[planetIndex];
  if (!planet) return null;
  if (isGroup(planet)) return openLinks(planet.moons, planet.name);
  return openLinks([planet, ...planet.moons], planet.name,
    { question: count => `Open ${count} tabs for ${planet.name} and its moons?` });
}

export function openAllFavorites() {
  return openLinks(favoriteItems().map(entry => entry.item), 'your favorites');
}

/**
 * The routine's links that are still on the map, in its order.
 * @param {any} routine
 */
export function routineItems(routine) {
  /** @type {{path: number[], item: any}[]} */
  const items = [];
  let missing = 0;
  let missingSsh = 0;
  for (const link of routine.links) {
    const path = pathsForKey(groups, link.key)[0];
    const item = path && itemAt(groups, path);
    if (item && !isGroup(item)) items.push({ path, item });
    else if (link.key.startsWith('ssh:')) missingSsh++;
    else missing++;
  }
  return { items, missing, missingSsh };
}

/** @param {any} routine */
export function runRoutine(routine) {
  const { items, missing, missingSsh } = routineItems(routine);
  const missingNote = missing ? ` ${counted(missing, 'link')} in this routine ${missing === 1 ? 'is' : 'are'} no longer on the map.` : '';
  const eligible = items.filter(entry => entry.item.type !== 'ssh');
  const skippedSsh = missingSsh + items.length - eligible.length;
  const extra = (skippedSsh ? ` ${counted(skippedSsh, 'SSH link')} left out.` : '') + missingNote;
  if (!eligible.length && !skippedSsh) return showOpenAllNotice(`${routine.name} has no links on the map.${extra}`, true);
  // Choosing a routine by name already says what will open.
  return openLinks(eligible.map(entry => entry.item), routine.name, { confirm: false, extra });
}
