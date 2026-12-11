// Operations on the map: moving an item, merging an import, finding
// duplicates, and copying team items into the personal map. Pure: each takes
// the map and returns a new value, never changing its input. Moved from
// drag.js, tools.js, routines.js, team.js, sharing.js, and storage.js (2.2.1).
import { destinationKey, isGroup } from './destination.js';
import { uniqueSunId } from './schema.js';
import { effectiveRdpProfile, parseRdpProfile } from './rdp.js';

export { uniqueSunId };

/** @typedef {import('./types.js').Sun} Sun */
/** @typedef {import('./types.js').Planet} Planet */
/** @typedef {import('./types.js').Destination} Destination */

/**
 * Where an item sits, by array index (team suns first, as on the page).
 * @typedef {{kind: 'sun', sun: number} | {kind: 'planet', sun: number, planet: number} | {kind: 'moon', sun: number, planet: number, moon: number}} MapPath
 */
/**
 * A move target: a parent (append) or a sibling with `place`.
 * @typedef {MapPath & {place?: 'before' | 'after'}} MoveTarget
 */
/**
 * @typedef {{status: 'moved', groups: Sun[], path: MapPath, total: number} | {status: 'same'} | {status: 'invalid'}} MoveResult
 */

/** @param {any} value */
const clone = value => JSON.parse(JSON.stringify(value));

/**
 * The sun, planet, or moon at a path: the very object in `list`, or null.
 * @param {Sun[]} list
 * @param {any} path
 * @returns {any}
 */
export function mapItemAt(list, path) {
  const sun = list[path.sun];
  if (path.kind === 'sun') return sun || null;
  const planet = sun?.links[path.planet];
  if (path.kind === 'planet') return planet || null;
  return path.kind === 'moon' ? planet?.moons[path.moon] || null : null;
}

/** @param {any} a @param {any} b */
export function samePath(a, b) {
  return a.kind === b.kind && a.sun === b.sun && a.planet === b.planet && a.moon === b.moon;
}

/**
 * Move one item. A parent target ({kind: 'sun'} for a planet, {kind: 'planet'}
 * for a moon) appends. A sibling target (same kind as the source, with place
 * 'before' or 'after') reorders within one parent or inserts under another;
 * suns can only be reordered. Nothing moves out of, into, or around the team map.
 * @param {Sun[]} list The combined map.
 * @param {any} source
 * @param {any} target
 * @returns {MoveResult}
 */
export function moveMapItem(list, source, target) {
  /** @type {'sun'|'planet'|'moon'} */
  const key = source.kind;
  const parentKind = /** @type {Record<string, string>} */ ({ planet: 'sun', moon: 'planet' })[key];
  const sibling = target.kind === key && (target.place === 'before' || target.place === 'after');
  if (!['sun', 'planet', 'moon'].includes(key)) return { status: 'invalid' };
  if (!sibling && (!parentKind || target.kind !== parentKind)) return { status: 'invalid' };
  if (!mapItemAt(list, source) || !mapItemAt(list, target)) return { status: 'invalid' };
  if (sibling && samePath(source, target)) return { status: 'invalid' };
  if (list[source.sun]?.team || list[target.sun]?.team) return { status: 'invalid' };
  /** @type {Sun[]} */
  const next = clone(list);
  /** @param {any} path @returns {any[]} */
  const siblingsAt = path => key === 'sun' ? next
    : key === 'planet' ? next[path.sun].links : next[path.sun].links[path.planet].moons;
  const from = siblingsAt(source);
  const to = siblingsAt(target);
  let index = sibling ? target[key] + (target.place === 'after' ? 1 : 0) : to.length;
  if (from === to) {
    if (!sibling) return { status: 'same' };
    // Removing the source first shifts every later sibling down by one.
    if (source[key] < index) index--;
    if (index === source[key]) return { status: 'same' };
  }
  const [moved] = from.splice(source[key], 1);
  to.splice(index, 0, moved);
  /** @type {any} */
  const path = { kind: key, sun: key === 'sun' ? index : target.sun };
  if (key !== 'sun') path.planet = key === 'planet' ? index : target.planet;
  if (key === 'moon') path.moon = index;
  return { status: 'moved', groups: next, path, total: to.length };
}

/**
 * @typedef {'team' | 'group' | 'has-moons' | 'self' | 'kind' | 'missing'} LevelRefusal
 * @typedef {{status: 'moved', groups: Sun[], path: MapPath, total: number} | {status: 'invalid', reason: LevelRefusal}} LevelResult
 */

/**
 * Change an item's level: a moon becomes the last planet of a sun, or a
 * planet without moons (not a group) becomes the last moon of a planet.
 * Separate from moveMapItem, whose 2.2.1 rules (a moon onto a sun, a planet
 * onto a planet: invalid) stay exactly as they were. Never changes `list`.
 * @param {Sun[]} list
 * @param {MapPath} source
 * @param {MapPath} target A sun for a moon, or a planet for a planet.
 * @returns {LevelResult}
 */
export function changeItemLevel(list, source, target) {
  /** @param {LevelRefusal} reason @returns {LevelResult} */
  const refuse = reason => ({ status: 'invalid', reason });
  const toPlanet = source.kind === 'moon' && target.kind === 'sun';
  const toMoon = source.kind === 'planet' && target.kind === 'planet';
  if (!toPlanet && !toMoon) return refuse('kind');
  const item = mapItemAt(list, source);
  if (!item || !mapItemAt(list, target)) return refuse('missing');
  if (list[source.sun]?.team || list[target.sun]?.team) return refuse('team');
  if (toMoon) {
    if (samePath(source, target)) return refuse('self');
    if (isGroup(item)) return refuse('group');
    if (item.moons?.length) return refuse('has-moons');
  }
  /** @type {Sun[]} */
  const next = clone(list);
  if (toPlanet) {
    const s = /** @type {{sun: number, planet: number, moon: number}} */ (source);
    const [moon] = next[s.sun].links[s.planet].moons.splice(s.moon, 1);
    const links = next[target.sun].links;
    links.push({ ...moon, moons: [] });
    return { status: 'moved', groups: next, path: { kind: 'planet', sun: target.sun, planet: links.length - 1 }, total: links.length };
  }
  const s = /** @type {{sun: number, planet: number}} */ (source);
  const t = /** @type {{sun: number, planet: number}} */ (target);
  const [planet] = next[s.sun].links.splice(s.planet, 1);
  // Removing the source first shifts a later planet in the same sun down by one.
  const targetIndex = s.sun === t.sun && s.planet < t.planet ? t.planet - 1 : t.planet;
  const { moons: _moons, planetId: _planetId, ...moon } = /** @type {any} */ (planet);
  const moons = next[t.sun].links[targetIndex].moons;
  moons.push(moon);
  return { status: 'moved', groups: next, path: { kind: 'moon', sun: t.sun, planet: targetIndex, moon: moons.length - 1 }, total: moons.length };
}

/**
 * A team item copied into the personal map, as an independent item: no `team`
 * flag, and a sun id without its `team:` prefix.
 * @template T
 * @param {T} item
 * @returns {T}
 */
export function plainCopy(item) {
  const copy = clone(item);
  delete copy.team;
  delete copy.planetId;
  if (Array.isArray(copy.links)) copy.links = copy.links.map(withoutPlanetId);
  if (typeof copy.id === 'string' && copy.id.startsWith('team:')) copy.id = copy.id.slice(5);
  return copy;
}

/**
 * A new browser-local planet identity: 32 lowercase hex digits, the form
 * validateMap keeps. Given to a planet when something must find it again
 * after its index changes (removal undo, the add form's last destination).
 */
export function newPlanetId() {
  return Array.from(globalThis.crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
}

/** @param {Planet} planet */
function withoutPlanetId({ planetId: _, ...planet }) {
  return planet;
}

/** Remove browser-local identity when publishing or replacing a map. @param {Sun[]} groups */
export function withoutPlanetIds(groups) {
  return groups.map(sun => ({ ...sun, links: sun.links.map(withoutPlanetId) }));
}

/**
 * The personal suns of a combined map (team suns are never stored).
 * @param {Sun[]} list
 */
export function personalGroups(list) {
  return list.filter(sun => !sun.team);
}

/**
 * Add what is new in `incoming` to `personal`, never changing what is there.
 * Suns match by id, then by name (ignoring case); planets match inside their
 * sun, and moons inside their planet, by destination key. Groups match groups by name within the sun. When two planets in
 * a sun share an address, moons merge into the first.
 * @param {Sun[]} personal
 * @param {Sun[]} incoming
 */
export function mergeMaps(personal, incoming) {
  /** @type {Sun[]} */
  const next = clone(personal);
  const added = { suns: 0, planets: 0, moons: 0 };
  const skipped = { suns: 0, planets: 0, moons: 0 };
  const usedIds = new Set(next.map(sun => sun.id));
  for (const source of incoming) {
    const sun = next.find(item => item.id === source.id) ||
      next.find(item => item.name.toLocaleLowerCase() === source.name.toLocaleLowerCase());
    if (!sun) {
      const copy = plainCopy(source);
      if (usedIds.has(copy.id)) copy.id = uniqueSunId(copy.name, usedIds);
      usedIds.add(copy.id);
      next.push(copy);
      added.suns++;
      added.planets += copy.links.length;
      added.moons += copy.links.reduce((sum, planet) => sum + planet.moons.length, 0);
      continue;
    }
    skipped.suns++;
    for (const sourcePlanet of source.links) {
      const key = destinationKey(sourcePlanet);
      const planet = isGroup(sourcePlanet)
        ? sun.links.find(item => isGroup(item) && item.name.toLocaleLowerCase() === sourcePlanet.name.toLocaleLowerCase())
        : sun.links.find(item => destinationKey(item) === key);
      if (!planet) {
        sun.links.push(plainCopy(sourcePlanet));
        added.planets++;
        added.moons += sourcePlanet.moons.length;
        continue;
      }
      skipped.planets++;
      for (const moon of sourcePlanet.moons) {
        const moonKey = destinationKey(moon);
        if (planet.moons.some(item => destinationKey(item) === moonKey)) {
          skipped.moons++;
        } else {
          planet.moons.push(plainCopy(moon));
          added.moons++;
        }
      }
    }
  }
  return { groups: next, added, skipped };
}

/**
 * What each incoming sun would add on its own, for the import review's sun
 * picker: a new sun brings all its planets and moons; a sun matching one of
 * yours (by id, then name, as mergeMaps does) brings only what is missing.
 * @param {Sun[]} personal
 * @param {Sun[]} incoming
 * @returns {{isNew: boolean, planets: number, moons: number}[]}
 */
export function sunAdditions(personal, incoming) {
  return incoming.map(source => {
    const { added } = mergeMaps(personal, [source]);
    return { isNew: added.suns === 1, planets: added.planets, moons: added.moons };
  });
}

/**
 * Add incoming routines (or Remote Desktop presets) whose names are new,
 * ignoring case. A clashing id is replaced with one made from the name.
 * @template {{id: string, name: string}} T
 * @param {T[]} current
 * @param {T[]} incoming
 * @returns {T[]}
 */
export function mergeRoutines(current, incoming) {
  const names = new Set(current.map(routine => routine.name.toLocaleLowerCase()));
  const used = new Set(current.map(routine => routine.id));
  const next = [...current];
  for (const routine of incoming) {
    if (names.has(routine.name.toLocaleLowerCase())) continue;
    names.add(routine.name.toLocaleLowerCase());
    const copy = clone(routine);
    if (used.has(copy.id)) copy.id = uniqueSunId(copy.name, used);
    used.add(copy.id);
    next.push(copy);
  }
  return next;
}

/**
 * Every destination found more than once in the combined map, each with
 * every place it appears ([sun, planet] or [sun, planet, moon]).
 * @param {Sun[]} list
 * @returns {{item: Destination, path: number[]}[][]}
 */
export function duplicateGroups(list) {
  /** @type {Map<string, {item: Destination, path: number[]}[]>} */
  const byKey = new Map();
  list.forEach((sun, sunIndex) => sun.links.forEach((planet, planetIndex) => {
    /** @type {[Destination, number[]][]} */
    const entries = planet.moons.map((moon, moonIndex) =>
      /** @type {[Destination, number[]]} */ ([moon, [sunIndex, planetIndex, moonIndex]]));
    if (!isGroup(planet)) entries.unshift([planet, [sunIndex, planetIndex]]);
    for (const [item, path] of entries) {
      const key = destinationKey(item);
      const found = byKey.get(key) || [];
      found.push({ item, path });
      byKey.set(key, found);
    }
  }));
  return [...byKey.values()].filter(found => found.length > 1);
}

/**
 * A link as it goes into a link pack: never its moons, favorite mark, or preset.
 * @param {any} item
 */
export function packLink(item) {
  const copy = plainCopy(item);
  delete copy.moons;
  delete copy.favorite;
  delete copy.rdpPreset;
  return copy;
}

/**
 * The content of a single-item export file (orbit-item-v1).
 * @param {'sun'|'planet'|'moon'} kind
 * @param {any} item
 */
export function itemExport(kind, item) {
  return { format: 'orbit-item-v1', kind, item: plainCopy(item) };
}

/** @param {'sun'|'planet'|'moon'} kind @param {any} item @returns {any[]} */
function itemDestinations(kind, item) {
  if (kind === 'moon') return [item];
  if (kind === 'planet') return [item, ...item.moons];
  return item.links.flatMap((/** @type {Planet} */ planet) => [planet, ...planet.moons]);
}

/**
 * @param {'sun'|'planet'|'moon'} kind
 * @param {any} item
 * @param {import('./types.js').RdpPreset[]} source
 * @param {import('./types.js').RdpPreset[]} personal
 */
export function copyTeamItem(kind, item, source, personal) {
  const copy = plainCopy(item);
  const presets = [...personal];
  const ids = new Set(personal.map(preset => preset.id));
  const names = new Set(personal.map(preset => preset.name.toLocaleLowerCase()));
  for (const destination of itemDestinations(kind, copy)) {
    if (destination.type !== 'rdp' || !destination.rdpPreset) continue;
    const preset = source.find(entry => entry.id === destination.rdpPreset);
    if (!preset) {
      delete destination.rdpPreset;
      continue;
    }
    let local = presets.find(entry => entry.settings === preset.settings);
    if (!local) {
      let name = preset.name;
      for (let i = 2; names.has(name.toLocaleLowerCase()); i++) {
        const suffix = ` (${i})`;
        name = preset.name.slice(0, 60 - suffix.length).trimEnd() + suffix;
      }
      const id = ids.has(preset.id) ? uniqueSunId(name, ids) : preset.id;
      ids.add(id);
      names.add(name.toLocaleLowerCase());
      local = { ...preset, id, name };
      presets.push(local);
    }
    destination.rdpPreset = local.id;
  }
  return { item: copy, presets };
}

/**
 * @param {'sun'|'planet'|'moon'} kind
 * @param {any} item
 * @param {import('./types.js').RdpPreset[]} presets
 */
export function exportTeamItem(kind, item, presets) {
  const data = itemExport(kind, item);
  const omitted = [];
  for (const destination of itemDestinations(kind, data.item)) {
    if (destination.type !== 'rdp' || !destination.rdpPreset) continue;
    const profile = effectiveRdpProfile(destination, presets);
    delete destination.rdpPreset;
    if (!profile) continue;
    try {
      destination.rdpProfile = parseRdpProfile(profile, destination.host).content;
    } catch {
      omitted.push(destination.name);
    }
  }
  return { data, omitted };
}

/**
 * Rebind imported RDP links to the merged presets by name: merging can
 * rename an incoming id or reuse an existing preset with the same name.
 * Missing or deselected presets must not bind to an unrelated local id.
 * @param {Sun[]} groups
 * @param {import('./types.js').RdpPreset[]} incoming
 * @param {import('./types.js').RdpPreset[]} available
 * @returns {Sun[]}
 */
export function rebindImportedPresets(groups, incoming, available) {
  const next = clone(groups);
  for (const sun of next) for (const planet of sun.links) {
    for (const item of [planet, ...planet.moons]) {
      if (item.type !== 'rdp' || !item.rdpPreset) continue;
      const source = incoming.find(preset => preset.id === item.rdpPreset);
      const target = source && available.find(preset => preset.name.toLocaleLowerCase() === source.name.toLocaleLowerCase());
      if (target) item.rdpPreset = target.id;
      else delete item.rdpPreset;
    }
  }
  return next;
}
