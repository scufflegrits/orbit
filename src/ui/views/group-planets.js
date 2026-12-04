// Group pins belong to the current tab. The rendered classes are a view of that state.
import { isGroup } from '../../core/destination.js';
import { activeWorkspace, store } from '../../state/page-store.js';
import { modes } from '../page-modes.js';
import { app, groups, quickFind, setFindQuery } from '../page.js';

/** @typedef {{id: string, team: boolean, planet: number, planets: string}} Pin */
/** @type {Map<string, Pin>} */
const pins = new Map();
/** @type {{workspace: string, pin: Pin} | null} */
let pendingGroup = null;
/** @type {string | null} */
let renderedWorkspace = null;
/** @type {string | null} */
let renderedSystem = null;

/** @param {number} sunIndex @param {number} planet */
function pinAt(sunIndex, planet) {
  const sun = groups[sunIndex];
  if (!sun || !isGroup(sun.links[planet])) return null;
  return { id: sun.id, team: Boolean(sun.team), planet, planets: JSON.stringify(sun.links) };
}

/** @param {HTMLElement} button */
function pinFor(button) {
  if (renderedWorkspace !== activeWorkspace() || !app.contains(button)) return null;
  return pinAt(Number(button.dataset.sun), Number(button.dataset.planet));
}

/** @param {Pin | undefined} a @param {Pin} b */
function samePin(a, b) {
  return a?.id === b.id && a.team === b.team && a.planet === b.planet && a.planets === b.planets;
}

/** @param {Pin} pin */
function renderedButton(pin) {
  const index = groups.findIndex(sun => sun.id === pin.id && Boolean(sun.team) === pin.team);
  return /** @type {HTMLButtonElement | null} */ (
    app.querySelector(`button.group-planet[data-sun="${index}"][data-planet="${pin.planet}"]`));
}

/** @param {Element} cluster @param {boolean} expanded */
function setGroupExpanded(cluster, expanded) {
  cluster.classList.toggle('pinned', expanded);
  cluster.querySelector('.group-planet')?.setAttribute('aria-expanded', String(expanded));
}

/** @param {HTMLElement} node @param {boolean} [preventScroll] */
export function focusMapItem(node, preventScroll = true) {
  const containers = [node.closest('.home-orbit'), node.closest('.planet-cluster, .overflow-planet')];
  for (const container of containers) container?.classList.add('restoring-map-focus');
  node.focus({ preventScroll });
  for (const container of containers) container?.classList.remove('restoring-map-focus');
  return document.activeElement === node;
}

/** Clear a visible pin and return focus from a moon to its group button. */
export function collapseGroup() {
  const cluster = app.querySelector('.pinned');
  const button = /** @type {HTMLButtonElement | null | undefined} */ (cluster?.querySelector('.group-planet'));
  if (!cluster || !button || cluster.closest('[hidden]')) return false;
  const pin = pinFor(button);
  if (!pin || !samePin(pins.get(activeWorkspace()), pin)) return false;
  if (cluster.contains(document.activeElement) && document.activeElement !== button) button.focus();
  pins.delete(activeWorkspace());
  setGroupExpanded(cluster, false);
  return true;
}

/** @param {HTMLElement} button @param {Pin} pin */
function showPin(button, pin) {
  const previous = app.querySelector('.pinned');
  if (previous) setGroupExpanded(previous, false);
  pins.set(activeWorkspace(), pin);
  if (button.parentElement) setGroupExpanded(button.parentElement, true);
}

/** @param {HTMLElement} button */
export function pinGroup(button) {
  const pin = pinFor(button);
  if (pin) showPin(button, pin);
}

/** @param {HTMLElement} button */
export function toggleGroupPin(button) {
  const pin = pinFor(button);
  if (!pin) return;
  if (samePin(pins.get(activeWorkspace()), pin) && button.getAttribute('aria-expanded') === 'true') collapseGroup();
  else showPin(button, pin);
}

/** @param {string} workspace */
export function forgetWorkspacePin(workspace) {
  pins.delete(workspace);
  if (pendingGroup?.workspace === workspace) pendingGroup = null;
}

export function cancelOtherWorkspaceSelection() {
  if (pendingGroup && pendingGroup.workspace !== activeWorkspace()) pendingGroup = null;
}

/** @param {number} sun @param {number} planet */
export function openGroup(sun, planet) {
  const workspace = activeWorkspace();
  if (renderedWorkspace !== workspace) return;
  const pin = pinAt(sun, planet);
  if (!pin) return;
  const hash = `#group/${encodeURIComponent(pin.id)}`;
  pendingGroup = { workspace, pin };
  setFindQuery('');
  quickFind.value = '';
  if (location.hash !== hash) location.hash = hash;
  else if (renderedSystem === pin.id) revealPendingGroup();
}

function revealPendingGroup() {
  const next = pendingGroup;
  pendingGroup = null;
  if (!next || next.workspace !== activeWorkspace() || next.pin.id !== renderedSystem || modes.inEditMode()) return false;
  const button = renderedButton(next.pin);
  const pin = button && pinFor(button);
  if (!button || !pin || !samePin(pin, next.pin)) return false;
  showPin(button, pin);
  button.focus();
  button.scrollIntoView({ block: 'nearest' });
  return true;
}

/** @param {string | null} system */
export function restoreGroupPin(system) {
  renderedWorkspace = activeWorkspace();
  renderedSystem = system;
  if (revealPendingGroup()) return;
  const pin = pins.get(renderedWorkspace);
  if (!pin) return;
  const suns = pin.team ? store.state().team : groups;
  const sun = suns.find(sun => sun.id === pin.id && Boolean(sun.team) === pin.team);
  if (!sun || JSON.stringify(sun.links) !== pin.planets || !isGroup(sun.links[pin.planet])) {
    forgetWorkspacePin(renderedWorkspace);
    return;
  }
  // An identical sibling could have swapped places without changing the snapshot.
  const planet = JSON.stringify(sun.links[pin.planet]);
  if (sun.links.some((/** @type {unknown} */ link, /** @type {number} */ index) =>
    index !== pin.planet && JSON.stringify(link) === planet)) {
    forgetWorkspacePin(renderedWorkspace);
    return;
  }
  if (modes.inEditMode()) return;
  const cluster = renderedButton(pin)?.parentElement;
  if (cluster) setGroupExpanded(cluster, true);
}
