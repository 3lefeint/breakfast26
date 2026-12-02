import { alertDialog } from './confirm.js';
import { api, apiJson } from './api.js';
import { shownName } from './util.js';
import { t } from './i18n.js';

// Start the game that just finished once more: same players in the same order, same options. Every
// player gets a new number.
export async function rematch(k) {
  const res = await apiJson('POST', '/api/killer/start', {
    players: k.order,
    own_goal: k.setup.own_goal,
    singles: k.setup.singles,
    bull_off: k.setup.bull_off,
    throw_numbers: k.setup.throw_numbers,
    killer_by: k.setup.killer_by,
    triple_swap: k.setup.triple_swap,
    triple_life: k.setup.triple_life,
  });
  if (res.error) alertDialog(t(res.error));
  return !res.error;
}

// Clear the finished game so a new one can be set up.
export function stopGame() {
  return api('POST', '/api/killer/stop');
}

const KILLER_BY_CHIP = {
  two_singles: () => t('Killer with 2 singles in one round'),
  three_singles: () => t('Killer with 3 singles'),
};

// The rules that are on, for the chips on the screens: which darts take a life, how singles make a killer, the
// own goal and the triple rules.
export function ruleChips(k) {
  const rules = k?.rules || {};
  return [rules.singles ? t('Singles and doubles take lives') : t('Only doubles take lives'),
          ...(KILLER_BY_CHIP[rules.killer_by] ? [KILLER_BY_CHIP[rules.killer_by]()] : []),
          ...(rules.own_goal ? [t('Own goals cost a life')] : []),
          ...(rules.triple_swap ? [t('Triples swap the killer status')] : []),
          ...(rules.triple_life ? [t('Triples give a life')] : []),
          ...(rules.bull_off ? [t('Bull-off')] : []),
          ...(rules.throw_numbers ? [t('Numbers thrown')] : [])];
}

// A dart of the board view as the chip shows it: its field, or "Miss" outside every field.
export function dartLabel(dart) {
  if (!dart || !dart.field || /^M\d*$/i.test(dart.field)) return t('Miss');
  return dart.field;
}

// One event of a turn as a line of text.
export function eventText(e) {
  const who = shownName(e.player);
  const victim = e.victim ? shownName(e.victim) : '';
  switch (e.kind) {
    case 'killer':
    case 'killer_singles': return t('{who} is a killer', { who });
    case 'killer_gained': return t('{who} is a killer', { who: victim });
    case 'killer_lost': return t('{victim} is no longer a killer', { victim });
    case 'life_gained': return t('{victim} gets a life, {lives} now', { victim, lives: e.lives });
    case 'single_counted': return t('{who}: single {count} of {need}', { who, count: e.count, need: e.need });
    case 'hit': return t('{who} hits {victim}, {lives} left', { who, victim, lives: e.lives });
    case 'own_goal': return t('{who} own goal, {lives} left', { who, lives: e.lives });
    case 'out': return t('{victim} is out', { victim });
    case 'bull_off': return t('{who}: {distance} mm from the bull', { who, distance: e.distance });
    case 'bull_off_tie': return t('Tied for the closest, they throw again');
    case 'starts': return t('{who} starts', { who });
    case 'number': return t('{who} gets {number}', { who, number: e.number });
    case 'again': return e.reason === 'taken' ? t('{number} is taken, {who} throws again', { number: e.number, who }) : t('No number, {who} throws again', { who });
    default: return '';
  }
}

// What the board shows. The field of every number that belongs to a player is colored in the
// player's color for the whole game, darkened once the player is out. On top of that, what is open
// for the player who is up. Not a killer yet: the double of the own number, the singles too when they make a
// killer. A killer: the fields that
// take a life from each opponent still in (doubles, singles too with that option), and with own goals
// on a warning on the own number.
export function boardZones(k) {
  const players = k?.players || [];
  const zones = players.filter((p) => p.number != null).map((p) => (p.out
    ? { n: p.number, parts: 'all', level: 'dead' }
    : { n: p.number, color: p.color, parts: 'all', level: 'owned' }));
  const me = players.find((p) => p.current);
  if (!me || k.state !== 'playing' || k.phase !== 'playing' || me.out) return zones;
  if (!me.killer) {
    const own = k.singles_needed ? ['double', 'outerSingle', 'innerSingle'] : ['double'];
    return [...zones, { n: me.number, color: me.color, parts: own, level: 'strong' }];
  }
  const parts = k.rules?.singles ? ['double', 'outerSingle', 'innerSingle'] : ['double'];
  for (const p of players) {
    if (p !== me && !p.out) zones.push({ n: p.number, color: p.color, parts, level: 'strong' });
  }
  if (k.rules?.own_goal) zones.push({ n: me.number, parts, level: 'danger' });
  return zones;
}

// The players in the order of the turns, the one who is up first, so the list shows who throws next at the top.
export function fromCurrentPlayer(players) {
  const i = players.findIndex((p) => p.current);
  return i > 0 ? [...players.slice(i), ...players.slice(0, i)] : players;
}

// The line next to the name of the player who is up before the game, nothing in the game.
export function phaseLabel(k) {
  if (k?.phase === 'bull_off') return t('Bull-off: one dart at the bull');
  if (k?.phase === 'numbers') return t('Throw for the number, with the other hand');
  return '';
}
