// SSH destination validation and the browser-to-Windows wire format.

/** @typedef {Pick<import('./types.js').SshDestination, 'host'|'username'|'port'>} SshFields */

const DNS_LABEL = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i;
const ALIAS = /^[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?$/i;
const USERNAME = /^[a-z0-9_][a-z0-9_.-]{0,63}$/i;

/** @param {string} host */
function validHost(host) {
  if (!host || host.length > 253 || /[^a-z0-9_.-]/i.test(host)) return false;
  if (/^[0-9.]+$/.test(host)) {
    const octets = host.split('.');
    return octets.length === 4 && octets.every(octet =>
      /^(?:0|[1-9][0-9]{0,2})$/.test(octet) && Number(octet) <= 255);
  }
  const dns = host.endsWith('.') ? host.slice(0, -1) : host;
  return ALIAS.test(host) || dns.split('.').every(part => DNS_LABEL.test(part));
}

/**
 * @param {{host?: unknown, username?: unknown, port?: unknown}} value
 * @param {string} label
 * @returns {SshFields}
 */
export function validSshFields(value, label) {
  const host = typeof value.host === 'string' ? value.host.trim() : '';
  if (!validHost(host)) throw new Error(`${label} needs an SSH hostname, IPv4 address, or alias.`);

  const rawUsername = value.username;
  if (rawUsername !== undefined && typeof rawUsername !== 'string') {
    throw new Error(`${label} needs an SSH username as text.`);
  }
  const username = rawUsername?.trim();
  if (username && !USERNAME.test(username)) {
    throw new Error(`${label} needs an SSH username of up to 64 letters, digits, dots, hyphens, or underscores, starting with a letter, digit, or underscore.`);
  }
  const { port } = value;
  if (port !== undefined && (typeof port !== 'number' || !Number.isInteger(port) || port < 1 || port > 65535)) {
    throw new Error(`${label} needs an SSH port from 1 to 65535.`);
  }
  return { host, ...(username ? { username } : {}), ...(port !== undefined ? { port } : {}) };
}

/** @param {SshFields} fields */
export function sshCommand({ host, username, port }) {
  return `ssh${username ? ` -l ${username}` : ''}${port ? ` -p ${port}` : ''} ${host}`;
}

/** @param {SshFields} fields */
export function sshAddress({ host, username, port }) {
  return `${username ? `${username}@` : ''}${host}${port ? `:${port}` : ''}`;
}

/** @param {SshFields} fields */
export function sshUri({ host, username, port }) {
  const token = btoa(`${host}|${username ?? ''}|${port ?? ''}`).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
  return `orbit-ssh://connect/v1/${token}`;
}
