// The editor's building blocks (2.2.1 editor.js, editor-page.js): buttons,
// fields, the header with the removal undo, saving a change through the
// store, move controls, file import, and item export. Also the editor's
// screen state: the tree (set while the full-page editor is open) and the
// last link check's results. Moved in rewrite phase 6b.
import { destinationKey, pathsForKey } from '../../core/destination.js';
import * as mapOps from '../../core/map-ops.js';
import * as fileIo from '../../services/file-io.js';
import { store } from '../../state/page-store.js';
import { element } from '../dom.js';
import { confirmed } from '../dialogs/confirm.js';
import { icon } from '../icons.js';
import { modes } from '../page-modes.js';
import { showOpenAllNotice } from '../notices/area.js';
import { hideTooltip, tip } from '../tooltip.js';
import { removeMapItem } from '../remove-item.js';
import { nav } from './nav.js';
import { groups, menuContent, setStorageWarning, storageWarning } from '../page.js';
import { team } from '../team-map.js';

/**
 * The full-page editor's tree, or null when it isn't open.
 * @type {HTMLElement | null}
 */
export let editorTree = null;
/** @param {HTMLElement | null} tree */
export function setEditorTree(tree) { editorTree = tree; }

/**
 * The sun, planet, or moon open in the editor, as its tree row's data-path
 * ("2", "2:0", "2:0:1"), or null on other screens and for unsaved items.
 * @type {string | null}
 */
let activeTreePath = null;

/**
 * Scroll the editor tree, and nothing else, just far enough to show the open
 * item's row. Immediate rather than smooth, so reduced motion and Animations
 * Off need nothing extra; focus is left alone.
 */
export function revealEditorTreeRow() {
  const tree = editorTree;
  if (!tree || activeTreePath === null) return;
  const row = /** @type {HTMLElement | null} */ (tree.querySelector(`[data-path="${activeTreePath}"]`));
  // Layout offsets, not screen rectangles: the menu may still be scaling in.
  // The tree is position: relative, so offsetTop is measured within it.
  if (!row || row.offsetParent !== tree) return;
  const top = row.offsetTop;
  const bottom = top + row.offsetHeight;
  if (top < tree.scrollTop) tree.scrollTop = top;
  else if (bottom > tree.scrollTop + tree.clientHeight) tree.scrollTop = Math.min(top, bottom - tree.clientHeight);
}

/** The last link check's results in this page session, by destination key. */
export const linkCheckResults = new Map();

/**
 * @param {any} label
 * @param {any} action
 * @param {any} [className]
 */
export function editorButton(label, action, className = 'editor-button') {
  const button = element('button', className, label);
  button.type = 'button';
  button.addEventListener('click', action);
  return button;
}

/** @param {string} name A Lucide icon name (src/ui/icons.js). */
function editorIcon(name) {
  return icon(name, { className: 'editor-icon' });
}

/**
 * @param {string} label
 * @param {string} iconName A Lucide icon name.
 * @param {() => void} action
 * @param {string} [className]
 * @param {string} [description]
 */
function editorIconButton(label, iconName, action, className = 'editor-button', description = label) {
  const button = editorButton('', action, `${className} editor-icon-button`);
  button.append(editorIcon(iconName));
  button.setAttribute('aria-label', label);
  return tip(button, description);
}

/**
 * @typedef {object} ItemToolbarOptions
 * @property {'planet' | 'moon'} kind
 * @property {() => {name: string}} getItem
 * @property {number} index
 * @property {number} count
 * @property {(amount: number) => void} reorder
 * @property {() => void} move
 * @property {() => void} remove
 * @property {{label: string, icon: string, action: () => void, available?: () => boolean}} [extra]
 * @property {{label: string, action: () => void}} [changeLevel] Make a moon a planet, or a moonless planet a moon.
 */

/** @param {ItemToolbarOptions} options */
function itemMoveMenu({ kind, index, count, reorder, move, changeLevel }) {
  const choices = element('details', 'editor-move-menu');
  const label = `Move ${kind}`;
  const trigger = element('summary', 'editor-button editor-icon-button');
  trigger.setAttribute('role', 'button');
  trigger.setAttribute('aria-label', label);
  trigger.append(editorIcon('arrow-up-down'));
  tip(trigger, label);
  const panel = element('div', 'editor-move-choices');
  editorMoveControls(panel, index, count, reorder);
  panel.append(editorButton(kind === 'planet' ? 'Move to another sun' : 'Move to another planet', move));
  if (changeLevel) panel.append(editorButton(changeLevel.label, changeLevel.action));
  choices.append(trigger, panel);
  choices.addEventListener('focusout', event => {
    const next = event.relatedTarget;
    if (!(next instanceof Node) || !choices.contains(next)) choices.open = false;
  });
  choices.addEventListener('keydown', event => {
    if (event.key !== 'Escape' || !choices.open) return;
    event.preventDefault();
    if (hideTooltip()) return;
    choices.open = false;
    trigger.focus();
  });
  return choices;
}

/**
 * Keep the form's native submit behavior with the button associated by id.
 * @param {HTMLElement} header
 * @param {HTMLFormElement} form
 * @param {string} label
 * @param {ItemToolbarOptions} [options]
 */
export function attachItemToolbar(header, form, label, options) {
  form.id = 'item-editor-form';
  const actions = element('div', 'editor-item-actions');
  actions.setAttribute('role', 'group');
  actions.setAttribute('aria-label', 'Item actions');
  const save = element('button', 'editor-primary editor-save-button', label);
  save.type = 'submit';
  save.setAttribute('form', form.id);
  if (options) save.prepend(editorIcon('save'));
  actions.append(save);
  /** @type {HTMLButtonElement | undefined} */
  let extraButton;
  if (options) {
    const { kind, getItem, extra, remove } = options;
    actions.append(editorIconButton(`Export ${kind}`, 'download', () => exportItem(kind, getItem())), itemMoveMenu(options));
    if (extra) {
      extraButton = editorIconButton(extra.label, extra.icon, extra.action);
      actions.append(extraButton);
    }
    actions.append(editorIconButton(`Remove ${kind}`, 'trash-2', remove, 'editor-danger editor-item-remove'));
  }
  header.classList.add('editor-header-sticky');
  header.insertBefore(actions, header.querySelector('.editor-back'));
  menuContent.scrollTop = 0;
  const refresh = () => {
    if (extraButton) extraButton.hidden = !(options?.extra?.available?.() ?? true);
  };
  refresh();
  return refresh;
}

/**
 * @param {any} label
 * @param {any} value
 * @param {any} [type]
 */
export function editorField(label, value, type = 'text') {
  const wrapper = element('label', 'editor-field');
  wrapper.append(element('span', '', label));
  const input = /** @type {HTMLInputElement} */ (type === 'textarea' ? document.createElement('textarea') : document.createElement('input'));
  if (type !== 'textarea') input.type = type;
  input.value = value;
  wrapper.append(input);
  return { wrapper, input };
}

/**
 * @param {any} message
 */
export function editorError(message) {
  const previous = menuContent.querySelector('.editor-error');
  if (previous) previous.remove();
  const error = element('p', 'editor-error', message);
  const stickyHeader = menuContent.querySelector('.editor-header-sticky');
  if (stickyHeader) {
    stickyHeader.after(error);
    menuContent.scrollTop = 0;
  } else {
    menuContent.prepend(error);
  }
}

/** @type {string | null} */
let directEditorPath = null;
/** @type {(() => boolean) | null} */
let restoreFocus = null;

/** @param {number[]} indices @param {() => boolean} restore */
export function rememberEditorOrigin(indices, restore) {
  directEditorPath = indices.join(':');
  restoreFocus = restore;
}

export function restoreEditorOrigin() {
  const restore = restoreFocus;
  restoreFocus = null;
  directEditorPath = null;
  return restore?.() ?? false;
}

/**
 * @param {any} title
 * @param {any} back
 * @param {(number | null)[]} [path]
 */
export function editorHeader(title, back, path) {
  const direct = directEditorPath !== null && path?.join(':') === directEditorPath;
  if (!direct) directEditorPath = null;
  menuContent.replaceChildren();
  const header = element('div', 'editor-header');
  const backButton = editorButton('Back', direct ? () => modes.send('closeOverlay') : back, 'editor-back');
  backButton.prepend(editorIcon('arrow-left'));
  header.append(element('h3', '', title), backButton);
  menuContent.append(header);
  refreshEditorUndo();
  activeTreePath = path?.every(Number.isInteger) ? path.join(':') : null;
  // After the caller fills the pane, which can change the tree's width and row
  // wrapping, and before the browser paints.
  queueMicrotask(revealEditorTreeRow);
  return header;
}

/** @param {() => void} [after] Refresh the current editor after Undo. */
export function refreshEditorUndo(after) {
  menuContent.querySelector('.editor-undo')?.remove();
  const undo = store.loadUndoRecord();
  if (!undo) return;
  const notice = element('div', 'editor-undo');
  notice.append(element('span', '', `Last removed: ${undo.label}`));
  notice.append(editorButton('Undo removal', () => undoRemoval(after)));
  menuContent.querySelector('.editor-header')?.after(notice);
}

export function copyGroups() {
  return JSON.parse(JSON.stringify(groups));
}

/**
 * @param {any} nextGroups
 * @param {any} showNext
 * @param {any} [options]
 */
export function applyEditorChange(nextGroups, showNext, options = {}) {
  try {
    store.saveMap({ groups: nextGroups, ...(options.routines !== undefined ? { routines: options.routines } : {}),
      ...(options.rdpPresets !== undefined ? { rdpPresets: options.rdpPresets } : {}) },
    options.label || 'Edit links change', { undoRecord: options.undoRecord, clearUndo: options.clearUndo,
      invalidateUndo: options.invalidateUndo });
    store.clearWarning();
    setStorageWarning('');
    showNext();
    nav.renderEditorTree();
  } catch (error) {
    editorError(/** @type {any} */ (error).message);
  }
}

/**
 * @param {any} items
 * @param {any} index
 * @param {any} amount
 */
export function moveEntry(items, index, amount) {
  const target = index + amount;
  if (target < 0 || target >= items.length) return false;
  [items[index], items[target]] = [items[target], items[index]];
  return true;
}

/**
 * @param {any} actions
 * @param {any} index
 * @param {any} count
 * @param {any} onMove
 */
export function editorMoveControls(actions, index, count, onMove) {
  const up = editorButton('Move up', () => onMove(-1));
  up.disabled = index === 0;
  const down = editorButton('Move down', () => onMove(1));
  down.disabled = index === count - 1;
  actions.append(up, element('span', 'editor-position', `${index + 1} of ${count}`), down);
}

export function editorActions() {
  const actions = element('div', 'editor-actions');
  menuContent.append(actions);
  return actions;
}

/** Capture the map and editor screen that an import refers to. */
export function guardEditorImport() {
  const { workspace, revision } = store.state();
  const header = menuContent.querySelector('.editor-header');
  return () => {
    const currentEditor = modes.overlayIs('menuEditor');
    if (currentEditor && header && menuContent.contains(header) &&
        store.state().workspace === workspace && store.state().revision === revision) return true;
    const message = 'The map or editor changed. Reopen the import from its intended destination.';
    if (currentEditor) editorError(message);
    else showOpenAllNotice(message, true);
    return false;
  };
}

/**
 * @param {any} onData
 */
export function selectJsonFile(onData) {
  const current = guardEditorImport();
  fileIo.pickFile('.json,application/json', async file => {
    try {
      const data = await fileIo.readJsonFile(file);
      if (current()) onData(data);
    } catch (error) {
      if (current()) editorError(`Import failed: ${/** @type {any} */ (error).message}`);
    }
  });
}

/**
 * @param {any} kind
 * @param {any} item
 * @param {boolean} [teamItem]
 */
export function exportItem(kind, item, teamItem = false) {
  const slug = item.name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || kind;
  const { data, omitted } = teamItem ? mapOps.exportTeamItem(kind, item, team.rdpPresets)
    : { data: mapOps.itemExport(kind, item), omitted: [] };
  if (omitted.length && !confirmed(`Export without the team preset settings for ${omitted.join(', ')}? To keep those settings, open the links with Download .rdp file selected in Settings.`)) return;
  fileIo.downloadJson(data, `orbit-${kind}-${slug}.json`);
}

/**
 * @param {'sun' | 'planet' | 'moon'} kind
 * @param {{name: string}} item
 * @param {string} summary
 * @param {'Edit' | 'View'} actionLabel
 * @param {() => void} open
 * @param {boolean} teamItem
 * @param {...HTMLButtonElement} extraActions
 */
export function editorExportRow(kind, item, summary, actionLabel, open, teamItem, ...extraActions) {
  const row = element('div', 'editor-list-row editor-export-row');
  const actions = element('div', 'editor-row-actions');
  actions.append(
    editorIconButton(actionLabel, actionLabel === 'Edit' ? 'pencil' : 'eye', open, 'editor-button', `${actionLabel} ${item.name}`),
    editorIconButton(`Export ${item.name}`, 'download', () => exportItem(kind, item, teamItem)),
    ...extraActions,
  );
  row.append(element('span', '', summary), actions);
  return row;
}

/**
 * @param {string} name
 * @param {number} index
 * @param {number} count
 * @param {number[]} path
 * @param {(amount: number) => void} move
 * @param {() => void} afterRemove
 */
export function editorRowActions(name, index, count, path, move, afterRemove) {
  const up = editorIconButton(`Move ${name} up`, 'arrow-up', () => move(-1), 'editor-button editor-row-move-up');
  const down = editorIconButton(`Move ${name} down`, 'arrow-down', () => move(1), 'editor-button editor-row-move-down');
  up.disabled = index === 0;
  down.disabled = index === count - 1;
  const remove = editorIconButton(`Remove ${name}`, 'trash-2', () => removeEditorItem(path, () => {
    afterRemove();
    /** @type {HTMLButtonElement | null} */ (menuContent.querySelector('.editor-undo button'))?.focus();
  }), 'editor-danger editor-item-remove');
  return [up, down, remove];
}

/** @param {Element | null} list @param {number} index @param {number} amount @param {number} scroll */
export function focusMovedRow(list, index, amount, scroll) {
  menuContent.scrollTop = scroll;
  const row = list?.children[index];
  const direction = amount < 0 ? 'up' : 'down';
  const button = /** @type {HTMLButtonElement | null | undefined} */ (
    row?.querySelector(`.editor-row-move-${direction}:enabled`) ?? row?.querySelector('button'));
  button?.focus();
}

/**
 * @param {any} path
 */
export function pathLabel(path) {
  const sun = groups[path[0]];
  const planet = sun?.links[path[1]];
  if (!planet) return '';
  return path.length === 3 ? `${sun.name} → ${planet.name} → ${planet.moons[path[2]]?.name}` : `${sun.name} → ${planet.name}`;
}

/**
 * @param {any} item
 * @param {any} path
 */
export function duplicateNote(item, path) {
  if (!item?.name) return null;
  const key = destinationKey(item);
  if (key === null) return null;
  const others = pathsForKey(groups, key).filter(other => other.join(':') !== path.join(':'));
  if (!others.length) return null;
  const where = others.slice(0, 3).map(other => pathLabel(other)).join('; ');
  return element('p', 'editor-note', `Also in ${where}${others.length > 3 ? `, and ${others.length - 3} more` : ''}. This is fine for a deliberate copy.`);
}

/**
 * @param {any} options
 */
export function moveTargetField(options) {
  const field = element('label', 'editor-field');
  field.append(element('span', '', 'Move to'));
  const select = document.createElement('select');
  select.setAttribute('aria-label', 'Move to');
  options.forEach((/** @type {[string, string]} */ [value, label]) => {
    const option = element('option', '', label);
    option.value = value;
    select.append(option);
  });
  field.append(select);
  menuContent.append(field);
  return select;
}

/**
 * @param {any} targetSelect
 * @param {any} siblingNames
 */
export function movePositionField(targetSelect, siblingNames) {
  const field = element('label', 'editor-field');
  field.append(element('span', '', 'Position'));
  const select = document.createElement('select');
  select.setAttribute('aria-label', 'Position');
  const refresh = () => {
    select.replaceChildren();
    const end = element('option', '', 'At the end');
    end.value = 'end';
    select.append(end);
    siblingNames(targetSelect.value).forEach((/** @type {any} */ name, /** @type {any} */ index) => {
      const option = element('option', '', `Before ${name}`);
      option.value = index;
      select.append(option);
    });
  };
  targetSelect.addEventListener('change', refresh);
  refresh();
  field.append(select);
  menuContent.append(field);
  return select;
}

/**
 * @param {any} text
 */
export function profileRows(text) {
  return text.split(/\r\n|\n|\r/).filter(Boolean);
}

/**
 * @param {any} path
 */
export function editPath(path) {
  if (path.length === 3) nav.showMoonEditor(path[0], path[1], path[2]);
  else nav.showPlanetEditor(path[0], path[1]);
}

/** @param {number[]} path @param {() => void} after */
export function removeEditorItem(path, after) {
  try {
    if (!removeMapItem(path)) return;
    after();
    nav.renderEditorTree();
  } catch (error) {
    editorError(/** @type {Error} */ (error).message);
  }
}

/** Put back the last removed sun, planet, or moon (the header's Undo removal). */
/** @param {() => void} [after] */
function undoRemoval(after) {
  try {
    if (!store.undoRemoval()) return editorError('There is no removal to undo.');
    if (after) {
      after();
      nav.renderEditorTree();
    } else {
      nav.showSunList();
    }
  } catch (error) {
    editorError(`Could not undo removal: ${/** @type {Error} */ (error).message}`);
  }
}
