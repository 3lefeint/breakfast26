import { t } from './i18n.js';

// The stored form of a name typed by the user: names are stored in lower case (names.py in the backend).
export const storedName = (s) => s.trim().toLowerCase();

// A player name as the interface shows it: in upper case, names are stored in lower case. The placeholder of a deleted
// player ("deleted player", "deleted player 2") and the neutral name of a deleted account ("deleted-1a2b3c") are translated,
// a guest of another site ("name@site") shows the site in brackets.
export function shownName(s) {
  if (!s) return s;
  const guest = /^(.+)@([^@]+)$/.exec(s);
  const deleted = /^deleted(?: player( \d+)?|-([0-9a-f]{6}))$/.exec(guest ? guest[1] : s);
  const name = deleted ? t('Deleted player') + (deleted[2] ? ` ${deleted[2]}` : deleted[1] ?? '') : guest ? guest[1] : s;
  return (guest ? `${name} (${guest[2]})` : name).toUpperCase();
}

// A date and time as dd/mm/yyyy hh:mm in the 24-hour format, whatever the locale of the browser.
export function formatDateTime(iso) {
  return new Date(iso).toLocaleString('en-GB', {
    day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
  }).replace(', ', ' ');
}

// The board manager's status when the board stopped (camera standby time): the raw one, or the one made from the event.
export const isBoardStopped = (status) => status === 'Stopped' || status === 'Board Stopped';
