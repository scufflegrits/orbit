import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { destinationKey } from './destination.js';
import { copyTeamItem, itemExport, mergeMaps, moveMapItem, packLink } from './map-ops.js';
import { validDestination, validItemExport, validPack, validateMap } from './schema.js';
import { sshCommand, sshUri } from './ssh.js';

const { valid, invalid } = JSON.parse(readFileSync(new URL('../../tests/fixtures/ssh.json', import.meta.url), 'utf8'));
const item = fields => ({ type: 'ssh', name: 'Build', ...fields });

test('SSH validates, canonicalizes and encodes shared destinations', () => {
  for (const { input, saved, token } of valid) {
    const destination = validDestination(item({ ...input, url: 'https://example.test/', ignored: true }), 'Build');
    assert.deepEqual(destination, item(saved));
    if (token) assert.equal(sshUri(destination), `orbit-ssh://connect/v1/${token}`);
  }
  for (const fields of invalid) assert.throws(() => validDestination(item(fields), 'Build'), /SSH/);
  assert.equal(sshCommand(validDestination(item(valid[0].input), 'Build')), 'ssh -l Dev -p 2222 build.example.test');
  const host = [63, 63, 63, 60].map(length => 'a'.repeat(length)).join('.') + '.';
  const max = validDestination(item({ host, username: 'a'.repeat(64), port: 65535 }), 'Build');
  assert.equal(sshUri(max).split('/').at(-1).length, 432);
  assert.throws(() => validDestination(item({ host: `a${host}` }), 'Build'));
});

test('SSH keys match equivalent hosts and preserve SSH configuration choices', () => {
  const key = fields => destinationKey(validDestination(item(fields), 'Build'));
  assert.equal(key({ host: 'build.example.test', username: 'Dev', port: 2222 }), 'ssh:["build.example.test","Dev",2222]');
  assert.equal(key({ host: 'BUILD' }), key({ host: 'build' }));
  assert.notEqual(key({ host: 'build.' }), key({ host: 'build' }));
  assert.notEqual(key({ host: 'build', port: 22 }), key({ host: 'build' }));
  assert.notEqual(key({ host: 'build', username: 'Dev' }), key({ host: 'build', username: 'dev' }));
  assert.notEqual(key({ host: 'build', username: 'Dev' }), key({ host: 'build' }));
  assert.equal(destinationKey({ type: 'rdp', host: 'BUILD' }), 'rdp:build');
  assert.equal(destinationKey({ url: 'https://BUILD/#a' }), 'https://build');
});

test('SSH metadata and options survive import envelopes and moon validation', () => {
  const destination = item({ host: 'build', username: 'Dev', port: 2222, tags: ['work'], favorite: true, note: 'Hint' });
  const packed = packLink(destination);
  assert.deepEqual(validPack({ format: 'orbit-pack-v1', links: [packed] }).links, [
    item({ host: 'build', username: 'Dev', port: 2222, tags: ['work'], note: 'Hint' }),
  ]);
  assert.deepEqual(validItemExport(itemExport('moon', destination), 'moon'), destination);
  assert.deepEqual(copyTeamItem('moon', destination, [], []).item, destination);
  const map = validateMap({ groups: [{ name: 'Work', links: [{ ...destination, moons: [destination] }] }] });
  assert.deepEqual(map.groups[0].links[0], { ...destination, moons: [destination] });
  const duplicate = validateMap({ groups: [{ name: 'Work', links: [{ ...destination, host: 'BUILD' }] }] });
  assert.deepEqual(mergeMaps(map.groups, duplicate.groups).groups, map.groups);
  const empty = validateMap({ groups: [{ name: 'Other', links: [] }] }).groups;
  const moved = moveMapItem([...map.groups, ...empty], { kind: 'planet', sun: 0, planet: 0 }, { kind: 'sun', sun: 1 });
  assert.equal(moved.status, 'moved');
  assert.deepEqual(moved.groups[1].links[0], map.groups[0].links[0]);
});
