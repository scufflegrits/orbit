// Adding a planet or moon (2.2.1 variables.js, editor.js): one form for every
// way in (Edit links' Add a link, a sun's Add planet, a planet's Add moon, the
// palette, and an address typed into Quick find). It can put the new link in
// any personal sun, as a planet, or under any of its planets, as a moon, with
// any kind of destination.
import { isGroup } from '../../core/destination.js';
import { newPlanetId } from '../../core/map-ops.js';
import { PLACEHOLDER } from '../../core/templates.js';
import { activeWorkspace } from '../../state/page-store.js';
import { element } from '../dom.js';
import { applyEditorChange, attachItemToolbar, copyGroups, editorActions, editorButton, editorError, editorField, editorHeader, editorTree } from './kit.js';
import { destinationFields } from './fields.js';
import { nav } from './nav.js';
import { openEditorPage } from './page.js';
import { openMenu } from '../menu/menu.js';
import { modes } from '../page-modes.js';
import { groups, menuContent } from '../page.js';

/**
 * A typed web address, or null. "www.example.com" becomes https://.
 * @param {unknown} text
 */
export function typedAddress(text) {
  const value = String(text || '').trim();
  if (/\s/.test(value) || !value) return null;
  const candidate = /^https?:\/\//i.test(value) ? value : /^www\.[^.\s]+\.[^\s]+$/i.test(value) ? `https://${value}` : null;
  if (!candidate) return null;
  try {
    const url = new URL(candidate);
    return url.hostname.includes('.') || url.hostname === 'localhost' ? candidate : null;
  } catch {
    return null;
  }
}

/**
 * A name from the address's host: "docs.example.com" → "Docs".
 * @param {string} address
 */
function suggestedName(address) {
  try {
    const host = new URL(address.replace(PLACEHOLDER, 'x')).hostname.replace(/^www\./, '');
    const word = host.split('.')[0];
    return word ? word[0].toUpperCase() + word.slice(1) : host;
  } catch {
    return '';
  }
}

/**
 * The "Add this link" card at the top of Quick find results.
 * @param {string} address
 */
export function quickAddResult(address) {
  const node = element('button', 'find-item find-add');
  node.type = 'button';
  node.append(element('span', 'find-kind', 'Add'));
  const copy = element('span', 'find-copy');
  copy.append(element('strong', '', 'Add this link to your map'), element('small', '', address));
  node.append(copy, element('span', 'find-arrow', '+'));
  node.addEventListener('click', () => showAddLink({ address }));
  return node;
}

/**
 * Where the last link added in this tab went, by workspace: its sun's id and,
 * for a moon, its planet's planetId. Kept by identity, not index, so moves,
 * removals, and undo can't point it at another item; a reload forgets it.
 * @type {Map<string, {sun: string, planet: string | null}>}
 */
const lastDestination = new Map();

/**
 * The sun and planet indices the form starts with: the ones given, else the
 * last destination if it still exists, else the first personal sun.
 * @param {{sun?: number, planet?: number | null}} options
 * @param {number} firstPersonal
 */
function startingDestination(options, firstPersonal) {
  if (options.sun !== undefined) return { sun: options.sun, planet: options.planet ?? null };
  const last = lastDestination.get(activeWorkspace());
  const sun = last ? groups.findIndex(item => !item.team && item.id === last.sun) : -1;
  if (sun < 0) return { sun: firstPersonal, planet: null };
  const planet = last?.planet ? groups[sun].links.findIndex((/** @type {any} */ item) => item.planetId === last.planet) : -1;
  return { sun, planet: planet < 0 ? null : planet };
}

/**
 * @param {string} label
 * @param {[string, string][]} options
 */
function selectField(label, options) {
  const field = element('label', 'editor-field');
  field.append(element('span', '', label));
  const select = document.createElement('select');
  select.setAttribute('aria-label', label);
  field.append(select);
  fillSelect(select, options);
  return { field, select };
}

/**
 * @param {HTMLSelectElement} select
 * @param {[string, string][]} options
 */
function fillSelect(select, options) {
  select.replaceChildren(...options.map(([value, text]) => {
    const option = /** @type {HTMLOptionElement} */ (element('option', '', text));
    option.value = value;
    return option;
  }));
}

/** @param {any} sun @returns {[string, string][]} */
function planetOptions(sun) {
  return [['', 'None: add as a planet'],
    ...sun.links.map((/** @type {any} */ planet, /** @type {number} */ index) =>
      /** @type {[string, string]} */ ([String(index), isGroup(planet) ? `${planet.name} (group)` : planet.name]))];
}

/**
 * Add a planet or moon. With `sun` (and `planet`) the form starts there;
 * without, it starts at the last destination used in this tab. `address`
 * fills the website field; Back runs `back`, or shows the sun list.
 * @param {{sun?: number, planet?: number | null, address?: string, back?: () => void}} [options]
 */
export function showAddLink(options = {}) {
  const { address = '' } = options;
  const back = options.back || nav.showSunList;
  if (!modes.menuOpen()) openMenu();
  if (!editorTree) openEditorPage();
  const firstPersonal = groups.findIndex(sun => !sun.team);
  if (firstPersonal < 0) {
    editorHeader('Add a link', back);
    menuContent.append(element('p', 'editor-note', 'Add a sun to your map first; links are added to a sun as planets or to a planet as moons.'));
    editorActions().append(editorButton('Add sun', () => nav.showSunEditor(null), 'editor-primary'));
    return;
  }
  const start = startingDestination(options, firstPersonal);
  const startLabel = start.planet === null ? 'Add planet' : 'Add moon';
  // A path ending in null: no tree row, so the tree stays where it is.
  const header = editorHeader(startLabel, back, start.planet === null ? [start.sun, null] : [start.sun, start.planet, null]);
  const title = /** @type {HTMLElement} */ (header.querySelector('h3'));
  const status = element('p', 'editor-add-status');
  status.setAttribute('role', 'status');
  menuContent.append(status);

  const form = /** @type {HTMLFormElement} */ (element('form', 'editor-form'));
  // "www.example.com" is not a valid type=url value until submit adds https://,
  // and saving reports any real problem, so skip the browser's own check.
  form.noValidate = true;
  const sunField = selectField('Sun', groups.flatMap((sun, index) => sun.team ? [] : [/** @type {[string, string]} */ ([sun.id, sun.name])]));
  sunField.select.value = groups[start.sun].id;
  const planetField = selectField('Planet', planetOptions(groups[start.sun]));
  planetField.select.value = start.planet === null ? '' : String(start.planet);
  const name = editorField(start.planet === null ? 'Planet name' : 'Moon name', address ? suggestedName(address) : '');
  const nameLabel = /** @type {HTMLElement} */ (name.wrapper.firstChild);
  // The name is a suggestion until the user types one: a website address or
  // an imported .rdp file may replace a suggestion, never a typed name.
  let nameTyped = false;
  name.input.addEventListener('input', () => { nameTyped = name.input.value.trim() !== ''; });
  const suggest = (/** @type {string} */ value) => { if (!nameTyped) name.input.value = value; };
  form.append(sunField.field, planetField.field, name.wrapper);
  const fields = destinationFields(form, address ? { url: address } : {},
    (/** @type {File} */ file) => { suggest(file.name.replace(/\.rdp$/i, '')); syncPaste(); }, start.planet === null);
  fields.url.input.addEventListener('input', () => suggest(suggestedName(typedAddress(fields.url.input.value) || fields.url.input.value)));
  const paste = editorButton('Paste from clipboard', async () => {
    try {
      const text = (await navigator.clipboard.readText()).trim();
      fields.url.input.value = typedAddress(text) || text;
      fields.url.input.dispatchEvent(new Event('input'));
    } catch {
      editorError('The browser did not allow Orbit to read the clipboard. Click in Destination URL and press Ctrl+V instead.');
    }
  });
  fields.url.wrapper.after(paste);
  const syncPaste = () => { paste.hidden = fields.kind() !== 'web'; };
  form.addEventListener('change', syncPaste);
  attachItemToolbar(header, form, startLabel);
  const save = /** @type {HTMLElement} */ (header.querySelector('.editor-save-button'));

  const sunIndex = () => groups.findIndex(sun => !sun.team && sun.id === sunField.select.value);
  /** @param {string} [note] */
  const refresh = (note = '') => {
    const sun = groups[sunIndex()];
    const planet = planetField.select.value === '' ? null : sun.links[Number(planetField.select.value)];
    const label = planet ? 'Add moon' : 'Add planet';
    title.textContent = label;
    save.textContent = label;
    nameLabel.textContent = planet ? 'Moon name' : 'Planet name';
    if (fields.setGroupAllowed(!planet)) note = 'Moons can\'t be groups, so Kind is now Website.';
    status.textContent = `${planet ? `Adds a moon to ${sun.name} → ${planet.name}.` : `Adds a planet to ${sun.name}.`}${note ? ` ${note}` : ''}`;
    syncPaste();
  };
  let shownSun = sunField.select.value;
  sunField.select.addEventListener('change', () => {
    // Only a different sun resets Planet (arrowing through a closed select fires change too).
    if (sunField.select.value === shownSun) return;
    shownSun = sunField.select.value;
    fillSelect(planetField.select, planetOptions(groups[sunIndex()]));
    refresh();
  });
  planetField.select.addEventListener('change', () => refresh());
  refresh();

  form.addEventListener('submit', event => {
    event.preventDefault();
    const sunAt = sunIndex();
    if (sunAt < 0) return editorError('That sun is no longer on your map.');
    const planetAt = planetField.select.value === '' ? null : Number(planetField.select.value);
    const destination = /** @type {any} */ (fields.read());
    const website = !destination.type;
    if (website) destination.url = typedAddress(destination.url) || destination.url;
    // A website may go without a name: use the one its address suggests.
    const typed = name.input.value.trim();
    const value = { name: typed || (website && typedAddress(destination.url) ? suggestedName(destination.url) : ''), ...destination };
    const next = copyGroups();
    const sunId = next[sunAt].id;
    const workspace = activeWorkspace();
    if (planetAt === null) {
      next[sunAt].links.push({ ...value, moons: [] });
      applyEditorChange(next, () => {
        lastDestination.set(workspace, { sun: sunId, planet: null });
        nav.showPlanetEditor(sunAt, next[sunAt].links.length - 1);
      }, { label: `Added planet ${value.name}` });
    } else {
      const parent = next[sunAt].links[planetAt];
      // An identity for finding this planet again as the last destination.
      parent.planetId ??= newPlanetId();
      parent.moons.push(value);
      applyEditorChange(next, () => {
        lastDestination.set(workspace, { sun: sunId, planet: parent.planetId });
        nav.showMoonEditor(sunAt, planetAt, parent.moons.length - 1);
      }, { label: `Added moon ${value.name}` });
    }
  });
  menuContent.append(form);
  (address ? name.input : fields.url.input).focus();
}
