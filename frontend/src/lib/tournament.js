import { confirmDialog, alertDialog } from './confirm.js';
import { api, apiJson } from './api.js';
import { t } from './i18n.js';

// The name of a round counted from the final: Final, Semi-final, Quarter-final, then Round of 16 and so on.
// `index` 1 in the last round is the third-place match.
export function roundName(round, rounds, index = 0) {
  const left = rounds - round;
  if (left === 1 && index === 1) return t('Third-place match');
  if (left === 1) return t('Final');
  if (left === 2) return t('Semi-final');
  if (left === 3) return t('Quarter-final');
  if (left === 4) return t('Round of 16');
  if (left === 5) return t('Round of 32');
  if (left === 6) return t('Preliminary round');
  return t('Round of {n}', { n: 2 ** left, f: 2 ** (left - 1) });
}

// The legs to win in match `index` of `round`: those of its round; the third-place match (index 1 of the last
// round) those of the semi-finals.
export function legsToWin(legsByRound, round, index, rounds) {
  return (round === rounds - 1 && index === 1 ? legsByRound[round - 1] : legsByRound[round]) || 1;
}

// The letter of group g: A, B, C, ...
export function groupLetter(g) {
  return String.fromCharCode(65 + g);
}

export function groupName(g) {
  return t('Group {g}', { g: groupLetter(g) });
}

// The name of a match for headings: its group in the group stage ({group, index}), else its round ({round, index}).
// With `snap` a deciding leg of a group is named as one.
export function matchName(key, rounds, snap = null) {
  if (!key) return '';
  if (key.group == null) return roundName(key.round, rounds, key.index);
  return matchAt(snap, key)?.decider ? `${groupName(key.group)} · ${t('Deciding leg')}` : groupName(key.group);
}

// The players of a match: both of a pairing, all who are still in a deciding leg.
export function matchPlayers(m) {
  if (!m) return [];
  return m.players || [m.a, m.b];
}

// Two match addresses are the same match: {round, index} in the bracket, {group, index} in the group stage.
export function sameMatch(a, b) {
  return !!a && !!b && a.index === b.index && (a.group ?? null) === (b.group ?? null)
    && (a.group != null || a.round === b.round);
}

// The match at an address of a snapshot.
export function matchAt(snap, key) {
  if (!snap || !key) return null;
  if (key.group != null) return snap.groups?.[key.group]?.matches?.[key.index] || null;
  return snap.rounds?.[key.round]?.[key.index] || null;
}

// The label of a bracket seat during the group stage: the group place that will sit there ({group, place}).
export function seedLabel(seed) {
  if (!seed) return '';
  return t('{place} group {g}', { place: t(seed.place === 1 ? '1st' : '2nd'), g: groupLetter(seed.group) });
}

// The numbers of groups this many players can be split into, with 3 to 6 per group, like the backend.
export function groupCounts(players) {
  const found = [];
  for (let g = 1; g <= Math.floor(players / 3); g++) {
    if (Math.floor(players / g) >= 3 && Math.ceil(players / g) <= 6) found.push(g);
  }
  return found;
}

export function legsLabel(n) {
  return n > 1 ? t('First to {n} legs', { n }) : t('One leg');
}

// The number of rounds for this many players: the bracket is rounded up to the next power of two.
export function roundsFor(players) {
  let size = 2;
  while (size < players) size *= 2;
  return Math.log2(size);
}

// The suggested split in percent for 1, 2 or 3 paying places.
export const SPLIT_SUGGESTIONS = { 1: [100], 2: [60, 40], 3: [50, 30, 20] };
export const MIN_PLAYERS_THIRD = 4;

// The amount per paying place in whole units, like the backend: each share rounded down, the remainder to 1st.
export function prizeAmounts(prize) {
  if (!prize || !(prize.pot > 0) || !prize.split?.length) return null;
  const amounts = prize.split.map((p) => Math.floor((prize.pot * p) / 100));
  amounts[0] += prize.pot - amounts.reduce((a, b) => a + b, 0);
  return amounts;
}

export function money(amount, currency) {
  return currency ? `${amount} ${currency}` : `${amount}`;
}

// The bracket for these seats, shaped like the snapshot of a running tournament, for the setup page: the
// first round from the seats, a bye moves its player on, the later rounds are still empty. With a `prize` of three
// places the last round gets the third-place match.
export function previewSnap(seats, legsByRound, prize = null) {
  // A match with one player is a bye only in the first round; later a slot is empty because it is not decided yet.
  const match = (a, b, first) => {
    const bye = first && !a !== !b;
    return { a: a || null, b: b || null, winner: bye ? (a || b) : null, bye, match_id: null, legs: null };
  };
  const rounds = [Array.from({ length: seats.length / 2 }, (_, i) => match(seats[2 * i], seats[2 * i + 1], true))];
  while (rounds[rounds.length - 1].length > 1) {
    const prev = rounds[rounds.length - 1];
    rounds.push(Array.from({ length: prev.length / 2 }, (_, i) => match(prev[2 * i].winner, prev[2 * i + 1].winner, false)));
  }
  if (prize?.split?.length === 3 && rounds.length >= 2) rounds[rounds.length - 1].push(match(null, null, false));
  return { active: true, rounds, config: { legs_by_round: legsByRound, prize }, prizes: prizeAmounts(prize),
           current: null, next: null, pending: null };
}

// The setup of a group tournament shaped like a snapshot: the groups with their empty tables and the bracket
// whose seats are named by the group places.
export function previewGroups(groups, seeds, legsByRound, groupLegs, prize = null) {
  const empty = () => ({ a: null, b: null, winner: null, bye: false, match_id: null, legs: null });
  const rounds = [];
  for (let n = seeds.length / 2; n >= 1; n /= 2) rounds.push(Array.from({ length: n }, empty));
  rounds[0].forEach((m, i) => { m.bye = !seeds[2 * i] !== !seeds[2 * i + 1]; });
  if (prize?.split?.length === 3 && rounds.length >= 2) rounds[rounds.length - 1].push(empty());
  return {
    active: true, stage: 'groups', rounds, seeds, prizes: prizeAmounts(prize),
    config: { legs_by_round: legsByRound, group_legs: groupLegs, prize },
    groups: groups.map((players, g) => ({
      name: groupLetter(g), players, matches: [],
      table: players.map((name) => ({ name, played: 0, won: 0, lost: 0, legs_for: 0, legs_against: 0, diff: 0, avg3: 0 })),
    })),
    current: null, next: null, pending: null,
  };
}

export async function drawGroups(players, groups, advance) {
  const res = await apiJson('POST', '/api/tournament/draw', { players, groups, advance });
  if (res.error) { alertDialog(t(res.error)); return null; }
  return res;
}

export async function drawSeats(players) {
  const res = await apiJson('POST', '/api/tournament/draw', { players });
  if (res.error) { alertDialog(t(res.error)); return null; }
  return res.seats;
}

export async function startTournament(setup) {
  const res = await apiJson('POST', '/api/tournament/start', setup);
  if (res.error) { alertDialog(t(res.error)); return false; }
  return true;
}

// Start the next match, or the pairing `pick` ({round, index} or {group, index}) when it is given.
export async function nextMatch(pick = null) {
  const res = pick ? await apiJson('POST', '/api/tournament/next', keyBody(pick))
    : await apiJson('POST', '/api/tournament/next');
  if (res.error && pick) alertDialog(t(res.error));
  return !res.error;
}

async function post(path, body) {
  const res = await apiJson('POST', path, body);
  if (res.error) { alertDialog(t(res.error)); return false; }
  return true;
}

// End the practice throws and start the match.
export function beginMatch() {
  return post('/api/tournament/begin');
}

// Leave the practice throws without a match: the pairing stays open.
export function leavePractice() {
  return post('/api/tournament/back');
}

export function pauseTournament() {
  return post('/api/tournament/pause');
}

export function resumeTournament(id) {
  return post('/api/tournament/resume', { id });
}

function keyBody(key) {
  return key.group != null ? { group: key.group, index: key.index } : { round: key.round, index: key.index };
}

export function giveWalkover(key, absent) {
  return post('/api/tournament/walkover', { ...keyBody(key), absent });
}

export function undoWalkover(key) {
  return post('/api/tournament/walkover/undo', keyBody(key));
}

// `id`: a paused tournament; without it the running one.
export async function abortTournament(id = null) {
  if (!await confirmDialog(t('Abort the tournament? The matches played and their statistics stay.'))) return false;
  if (id) await apiJson('POST', '/api/tournament/abort', { id });
  else await api('POST', '/api/tournament/abort');
  return true;
}

// The match `key` can be chosen: an open pairing (to start it or give a walkover), or a walkover that can still be
// taken back. Only while the tournament runs.
export function isPickable(snap, key) {
  if (!snap || snap.status !== 'running') return false;
  return [...(snap.open || []), ...(snap.undoable || [])].some((m) => sameMatch(m, key));
}

export function closeTournament() {
  return api('POST', '/api/tournament/close');
}
