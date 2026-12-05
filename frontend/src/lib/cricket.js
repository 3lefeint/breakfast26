import { alertDialog } from './confirm.js';
import { api, apiJson } from './api.js';
import { shownName } from './util.js';
import { t } from './i18n.js';

// The variants of Cricket (breakfast/cricket.py), in the order of the setup page.
export const VARIANTS = [
  ['standard', () => t('Standard')],
  ['cut_throat', () => t('Cut-Throat')],
  ['no_score', () => t('No Score')],
  ['tactics', () => t('Tactics')],
];

export const MAX_SIDES = 8;

export function variantName(variant) {
  const found = VARIANTS.find(([key]) => key === variant);
  return found ? found[1]() : variant;
}

// A number of the board as it is written in the table: the bull is "Bull".
export function numberLabel(n) {
  return n === 25 ? t('Bull') : String(n);
}

// The rules of the match for the chips on the screens: the variant, the legs, the max rounds.
export function ruleChips(c) {
  const rules = c?.rules || {};
  return [variantName(rules.variant),
          ...(rules.legs > 1 ? [t('First to {n} legs', { n: rules.legs })] : []),
          ...(rules.max_rounds ? [t('{n} rounds max', { n: rules.max_rounds })] : []),
          ...(rules.teams ? [t('Teams')] : [])];
}

// The bull-off is on the screen until its last darts are pulled.
export function inBullOff(c) {
  return c?.phase === 'bull_off' || !!c?.pull_darts;
}

// The info of the top bar while a match is on: the leg, the round, extra rounds after the max rounds.
export function roundInfo(c) {
  if (!c || inBullOff(c)) return t('Bull-Off');
  const parts = [];
  if (c.legs > 1) parts.push(t('Leg {n}', { n: c.leg }));
  parts.push(c.max_rounds ? t('Round {n} of {total}', { n: c.round, total: c.max_rounds }) : t('Round {n}', { n: c.round }));
  if (c.extra_rounds) parts.push(t('Extra round'));
  return parts.join(' · ');
}

// What a side that has closed everything still lacks for the leg, '' when nothing is missing.
export function shortText(side, c) {
  const points = side?.points_short;
  if (!points) return '';
  return c?.variant === 'cut_throat' ? t('All closed, still {points} points too many', { points }) : t('All closed, {points} more points needed', { points });
}

// What dart *no* (1 to 3) of the turn in progress did, short enough for its box: the number it closed, the points it
// scored, else its marks. '' for a dart that did nothing.
export function dartEffect(c, no) {
  const e = (c?.turn_events || []).find((x) => x.kind === 'marks' && x.dart === no);
  if (!e) return '';
  const points = e.points && (c.variant === 'cut_throat' ? t('opponents +{points}', { points: e.points }) : null);
  if (e.closed) {
    const closed = t('{number} closed', { number: numberLabel(e.number) });
    return e.points ? `${closed} · ${points || `+${e.points}`}` : closed;
  }
  if (e.points) return points || t('+{points} points', { points: e.points });
  return e.marks === 1 ? t('+1 mark') : t('+{n} marks', { n: e.marks });
}

// Start the match that just finished once more: same sides in the order they had, same options.
export async function rematch(c) {
  const setup = c.setup || {};
  const res = await apiJson('POST', '/api/cricket/start', {
    players: setup.players || [], teams: setup.teams || null, variant: setup.variant, legs: setup.legs,
    bull_off: setup.bull_off, max_rounds: setup.max_rounds, bots: c.bot_levels || {},
  });
  if (res.error) alertDialog(t(res.error));
  return !res.error;
}

// Clear the finished match so a new one can be set up.
export function stopGame() {
  return api('POST', '/api/cricket/stop');
}

// The board of the live view: the numbers the side that is up still has open are marked, those every side closed are
// darkened. With everything closed but points missing, the numbers an opponent still has open are marked instead. The
// bull is two zones (25 and 50).
export function boardZones(c) {
  const side = c?.sides?.[c?.current_side];
  if (!c || c.state !== 'playing' || inBullOff(c) || !side) return [];
  const closed = new Set(c.closed_by_all || []);
  const zones = [];
  for (const n of c.numbers || []) {
    const ns = n === 25 ? [25, 50] : [n];
    for (const z of ns) {
      if (closed.has(n)) zones.push({ n: z, parts: 'all', level: 'dead' });
      else if (side.points_short || (side.marks[String(n)] || 0) < 3) zones.push({ n: z, color: '#22c55e', parts: 'all', level: 'strong' });
    }
  }
  return zones;
}
