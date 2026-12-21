<script>
  import { confirmDialog } from '../../lib/confirm.js';
  import { navigate } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // Ports #active X01 display of the former tv.html and migrates the
  // Scoreboard-tab controls of index.html here (Undo/Next Player/Next Leg/Reset Board,
  // throw-correction row, abandoned-match warning + force-clear) — the
  // Scoreboard tab itself goes away entirely per the decided
  // navigation redesign; the TV view is now the only place X01 controls live.
  import { shownName, isBoardStopped } from '../../lib/util.js';
  import { api } from '../../lib/api.js';
  import { health } from '../../lib/stores/health.js';
  import { abortTournament } from '../../lib/tournament.js';
  import { remoteTurn, ruleChips } from '../../lib/x01.js';
  import OnlineBanner from '../../lib/components/OnlineBanner.svelte';
  import BotPausedBanner from '../../lib/components/BotPausedBanner.svelte';
  import Avatar from '../../lib/components/Avatar.svelte';
  import { gameState } from '../../lib/stores/gameState.js';
  import Icon from '../../lib/components/Icon.svelte';
  import DartBoard from '../../lib/components/DartBoard.svelte';
  import DartCorrectModal from './DartCorrectModal.svelte';
  import LiveLayout from '../components/LiveLayout.svelte';

  const ABANDONED_MATCH_THRESHOLD_S = 900;

  // `own`: the snapshot of a match played in Breakfast. Its controls go to /api/x01/*, not to the
  // Autodarts match, and there is no next leg or board reset (the legs follow from the darts).
  let { game = {}, sessionStats = {}, hasCloudControl = false, boardDarts = [], own = null, tournament = null, online = null } = $props();
  let ownMatch = $derived(!!(own && own.active && own.phase === 'playing'));
  // Online: the darts and the Next button of a player at another site are theirs.
  let theirs = $derived(ownMatch && remoteTurn(own));
  let canControl = $derived(ownMatch || hasCloudControl);
  let inTournament = $derived(!!(tournament && tournament.active && tournament.current));

  let cur = $derived(game.current || {});
  // The board stopped (camera standby): Start brings it back, until then there is nothing to reset.
  let boardStopped = $derived(isBoardStopped(game.board_status));
  let isX01 = $derived(game.game_mode && (game.game_mode.includes('01') || game.game_mode === 'Random Checkout'));
  // The backend decides what to show: the standard route when the darts left in the turn can finish it, or the
  // bogey badge for a score no three darts can finish. A match played in Breakfast knows its rules (Double In).
  let hint = $derived((ownMatch ? own.checkout : game.checkout) || null);
  let checkoutHint = $derived(isX01 && hint?.route ? '→ ' + hint.route.map((f) => (f === '50' ? 'Bull' : f)).join('  ') : '');
  let isBogey = $derived(isX01 && !!hint?.bogey);

  // Round and darts of the leg come from the backend only (`round`, `darts_in_leg` of an own match, `current_round`,
  // `leg_darts` per player of a match at the board). Nothing is added here: no board dart, no hand-entered one.
  let round = $derived(ownMatch ? own.round ?? null : own ? null : game.current_round ?? null);
  let dartsInLeg = $derived.by(() => {
    if (round == null) return null;
    const counts = ownMatch ? Object.values(own.darts_in_leg || {})
      : own ? null
      : Object.values(game.players || {}).map((p) => p.leg_darts ?? 0);
    if (!counts || !counts.length) return null;
    return counts.reduce((a, b) => a + b, 0);
  });
  let rows = $derived.by(() => {
    const players = game.players || {};
    const scores = game.remaining_scores || {};
    return Object.entries(players).map(([idx, p]) => ({
      idx: parseInt(idx),
      name: p.name,
      score: p.remaining ?? scores[`player${parseInt(idx) + 1}`] ?? '—',
      legs_won: p.legs_won ?? 0,
      darts: p.leg_darts ?? 0,
    })).sort((a, b) => a.idx - b.idx);
  });

  // Who threw first in this leg (marked in the table), and the rules of the match as chips above the table: start
  // score, In and Out mode, legs to win, max rounds (only a match played in Breakfast knows them all; also in a
  // tournament, whose title has no room for them).
  let legStarter = $derived(game.leg_starter || null);
  let rules = $derived(ownMatch && own.rules ? [String(own.rules.start), ...ruleChips(own)] : []);

  let selectedDartNum = $state(1);
  let boardOpen = $state(false);
  let canCorrect = $derived(canControl && game.match_started && !theirs);

  function openCorrect(n) {
    if (!canCorrect) return;      // an empty box enters a dart the board did not see
    selectedDartNum = n;
    boardOpen = true;
  }

  const OWN_ACTIONS = { undo: 'undo', 'next-player': 'next' };
  async function ctrl(action) {
    await api('POST', ownMatch && OWN_ACTIONS[action] ? `/api/x01/${OWN_ACTIONS[action]}` : `/api/control/${action}`);
  }
  async function cancelMatch() {
    if (inTournament) {
      if (await abortTournament()) navigate('tournament');
      return;
    }
    if (!await confirmDialog(online ? t('Leave the online match?') : t('Cancel the current game?'))) return;
    await api('POST', '/api/x01/stop');
    navigate('home');
  }
  // Own dart detection: say that a dart bounced off (it takes its place in the turn as a miss).
  let detectionOn = $derived(!!$gameState.detection?.enabled);
  async function detectNote(what) {
    await api('POST', `/api/detection/${what}`, {});
  }
  async function forceClearMatch() {
    if (!await confirmDialog(t('Clear the current match locally? Only do this if it looks stuck/abandoned — this does not touch the match on the Autodarts side.'))) return;
    await api('POST', '/api/control/force-clear-match');
  }

  function dartBoxClass(raw, pts, isBust) {
    return [raw != null && pts === 0 ? 'miss' : '', isBust ? 'bust' : ''].filter(Boolean).join(' ');
  }

  let correctEndpoint = $derived(ownMatch ? '/api/x01/correct-dart' : '/api/control/correct-throw');

  let showAbandonedWarning = $derived(
    !ownMatch && $health.matchActive && $health.secondsSinceActivity != null && $health.secondsSinceActivity > ABANDONED_MATCH_THRESHOLD_S
  );
  let abandonedText = $derived.by(() => {
    if (!showAbandonedWarning) return '';
    const mins = Math.round($health.secondsSinceActivity / 60);
    return t('Match open for {mins} min with no activity — looks abandoned on the Autodarts side.', { mins });
  });
</script>

<LiveLayout cancelLabel={ownMatch ? (inTournament ? t('Abort tournament') : t('✕ Cancel')) : null} onCancel={cancelMatch}>
  {#snippet head()}
    {#if online}<OnlineBanner {online} currentPlayer={own?.current_player} />{/if}
    <BotPausedBanner paused={ownMatch && own.bot_paused} game="x01" />
    {#if showAbandonedWarning}
      <div class="abandoned-warning">
        <span>{abandonedText}</span>
        <button class="btn-ctrl danger" onclick={forceClearMatch}>{t('⚠ Force clear match')}</button>
      </div>
    {/if}
  {/snippet}

  {#snippet card()}
      <div class="name-row">
        <div class="who">
          <span class="swatch"><Avatar name={game.active_player_name || ''} color={$gameState.player_colors?.[game.active_player_name] || null} size={100} /></span>
          <div class="player-name">{shownName(game.active_player_name || '—')}</div>
        </div>
        <div id="coHint">
          {#if checkoutHint}{checkoutHint}{:else if isBogey}<span class="bogey-badge">{t('Bogey — no checkout')}</span>{/if}
        </div>
        <div class="turn-total">
          {#if round != null && dartsInLeg != null}
            <span class="round-line">{t('Round {n}', { n: round })} · {t('{n} darts', { n: dartsInLeg })}</span>
          {:else if round != null}
            <span class="round-line">{t('Round {n}', { n: round })}</span>
          {/if}
          <div class="total-line">
            <span class="tlabel">{t('Total')}</span>
            <span class="tval">{cur.turn_score ?? 0}</span>
            {#if cur.is_bust}<span class="bust-badge visible">{t('BUST')}</span>{/if}
          </div>
        </div>
      </div>
      <div class="darts-row">
        {#each [1, 2, 3] as n}
          {@const raw = cur[`throw${n}_raw`]}
          {@const pts = cur[`throw${n}_points`]}
          {@const isBust = cur.is_bust && cur.last_dart_number === n}
          <button type="button" class="dart-box {dartBoxClass(raw, pts, isBust)}" class:correctable={canCorrect}
                  onclick={() => openCorrect(n)}>
            <div class="dlabel">D{n}</div>
            <div class="dval">{raw != null ? String(raw).toUpperCase() : '—'}</div>
            <div class="dsub">{raw != null && pts != null ? `(${pts})` : ''}</div>
          </button>
        {/each}
        <div class="rest-col">{cur.remaining ?? '—'}</div>
      </div>
      <div class="control-bar">
        <button class="btn-ctrl" disabled={!canControl || !game.match_started} onclick={() => ctrl('undo')}>{t('↩ Undo')}</button>
        <button class="btn-ctrl" disabled={!canControl || !game.match_started || theirs} onclick={() => ctrl('next-player')}>{t('⏭ Next')}</button>
        {#if !ownMatch}
          <button class="btn-ctrl" disabled={!hasCloudControl || !game.match_started} onclick={() => ctrl('next-game')}>{t('▶▶ Next Leg')}</button>
        {/if}
        {#if ownMatch && detectionOn}
          <button class="btn-ctrl" onclick={() => detectNote('bouncer')}>{t('Bouncer')}</button>
        {/if}
        {#if boardStopped}
          <button class="btn-ctrl start" disabled={!hasCloudControl} onclick={() => ctrl('start-board')}><Icon name="board" size={20} />{t('Start')}</button>
        {:else}
          <button class="btn-ctrl danger" disabled={!hasCloudControl} onclick={() => ctrl('reset-board')}><Icon name="board" size={20} />{t('Reset')}</button>
        {/if}
      </div>
  {/snippet}

  {#snippet list()}
      {#if rules.length}
        <div class="format">{#each rules as rule (rule)}<span class="format-chip">{rule}</span>{/each}</div>
      {/if}
      <div class="list-fill"><div class="list-scroll"><table>
        <thead>
          <tr><th>{t('Player')}</th><th class="num-cell">{t('Remaining')}</th><th class="num-cell">{t('Legs')}</th><th class="num-cell">{t('Darts')}</th><th class="num-cell">{t('Avg')}</th></tr>
        </thead>
        <tbody>
          {#each rows as r (r.idx)}
            {@const ps = sessionStats[r.name] || {}}
            <tr class:current-row={r.idx === game.active_player_index}>
              <td class:starter={legStarter && r.name === legStarter}
                  title={legStarter && r.name === legStarter ? t('Threw first in this leg') : undefined}>{shownName(r.name || '—')}</td>
              <td class="num-cell">{r.score}</td>
              <td class="num-cell muted">{r.legs_won}</td>
              <td class="num-cell muted">{r.darts}</td>
              <td class="num-cell muted">{ps.avg3 != null ? ps.avg3.toFixed(1) : '—'}</td>
            </tr>
          {/each}
        </tbody>
      </table></div></div>
  {/snippet}

  {#snippet board()}
    <DartBoard readonly darts={boardDarts} />
  {/snippet}
</LiveLayout>

{#if boardOpen}
  <DartCorrectModal dartIndex={selectedDartNum - 1} darts={boardDarts} endpoint={correctEndpoint} onClose={() => (boardOpen = false)} />
{/if}

<style>
  .name-row { display: flex; align-items: center; justify-content: space-between; gap: 1.5vw; }
  .who { display: flex; align-items: center; gap: 1vw; min-width: 0; }
  .swatch { width: 1.5em; height: 1.5em; font-size: clamp(1.4rem, 3vw, 3rem); border-radius: 50%; flex-shrink: 0; overflow: visible; }
  .swatch :global(svg) { width: 100%; height: 100%; }
  .player-name { font-size: clamp(1.5rem, 3.5vw, 4rem); font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.1em; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  /* Fixed width for three digits, so the dart boxes do not move when the score gets shorter. */
  .rest-col {
    align-self: center;
    font-size: var(--rest-fs); font-weight: 900; color: var(--green); line-height: 1; text-align: right; font-variant-numeric: tabular-nums;
    text-shadow: 0 0 32px color-mix(in srgb, var(--green) 35%, transparent);
  }
  #coHint { flex: 1; text-align: right; font-size: clamp(1rem, 2.5vw, 2.5rem); font-weight: 700; color: var(--yellow); letter-spacing: 0.08em; white-space: nowrap; }
  .bogey-badge {
    display: inline-block; font-size: 0.5em; font-weight: 700; color: var(--red);
    background: color-mix(in srgb, var(--red) 15%, transparent);
    border: 1px solid var(--red); border-radius: 999px; padding: 0.2em 0.7em;
    letter-spacing: 0.04em; text-transform: uppercase;
  }
  .darts-row { display: grid; --rest-fs: clamp(3rem, 7vw, 8rem); grid-template-columns: 1fr 1fr 1fr calc(var(--rest-fs) * 2.1); gap: 1vw; align-items: stretch; min-height: 6.7vw; }
  .dart-box {
    background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
    border-radius: 16px; padding: 0.6vw 0.8vw; text-align: center;
    font-family: inherit; color: inherit; cursor: default;
    transition: border-color 0.15s, transform 0.15s, box-shadow 0.15s;
  }
  .dart-box.correctable { cursor: pointer; }
  .dart-box.correctable:hover {
    border-color: var(--accent);
    transform: translateY(-2px);
    box-shadow: 0 8px 20px -10px color-mix(in srgb, var(--accent) 50%, transparent);
  }
  .dart-box .dlabel { font-size: clamp(0.6rem, 0.9vw, 1rem); color: var(--muted); margin-bottom: 2px; }
  .dart-box .dval { font-size: clamp(1.2rem, 2.5vw, 3rem); font-weight: 800; }
  .dart-box .dsub { font-size: clamp(0.6rem, 0.9vw, 1rem); color: var(--muted); min-height: 1.2em; }
  .dart-box.miss .dval { color: var(--red); }
  .dart-box.bust { border-color: var(--red); box-shadow: 0 8px 20px -10px color-mix(in srgb, var(--red) 50%, transparent); }
  .turn-total { display: flex; flex-direction: column; align-items: flex-end; gap: 0.15vw; white-space: nowrap; }
  .round-line { font-size: clamp(0.7rem, 1.1vw, 1.2rem); font-weight: 600; color: var(--muted); }
  .total-line { display: flex; align-items: baseline; justify-content: flex-end; gap: 0.5vw; }
  .turn-total .tlabel { font-size: clamp(0.7rem, 1.1vw, 1.2rem); color: var(--muted); }
  .turn-total .tval {
    font-size: clamp(1.6rem, 3.4vw, 4rem); font-weight: 800; color: var(--yellow);
    text-shadow: 0 0 28px color-mix(in srgb, var(--yellow) 35%, transparent);
  }
  .bust-badge { background: var(--red); color: #fff; border-radius: 999px; padding: 0.1em 0.6em; font-size: clamp(0.7rem, 1.2vw, 1.3rem); font-weight: 700; }
  /* Absolutely placed, so the table never makes the card taller: it fills what the player card and the
     board leave and scrolls when there are more players. */
  .list-fill { position: relative; flex: 1; min-height: 0; }
  .list-scroll { position: absolute; inset: 0; overflow-y: auto; }
  table { width: 100%; border-collapse: collapse; }
  .format { display: flex; flex-wrap: wrap; gap: 0.5vw; margin-bottom: 0.6vw; }
  .format-chip { font-size: clamp(0.8rem, 1.3vw, 1.5rem); font-weight: 700; padding: 0.25em 0.9em; border-radius: 999px; background: color-mix(in srgb, var(--accent) 16%, transparent); border: 1px solid color-mix(in srgb, var(--accent) 55%, transparent); color: var(--text); }
  /* The player who threw first in the leg: a bar at the left edge of the row, the same with and without the rounded
     highlight of the player who is up. */
  td.starter { position: relative; }
  td.starter::before { content: ''; position: absolute; left: 0; top: 18%; bottom: 18%; width: 0.3vw; min-width: 3px; border-radius: 999px; background: var(--accent); }
  th { font-size: clamp(0.65rem, 1.1vw, 1.2rem); color: var(--muted); font-weight: 500; text-align: left; padding: 0.4vw 0.6vw; }
  td { font-size: clamp(0.85rem, 1.5vw, 1.9rem); padding: 0.68vw 0.6vw; transition: background 0.2s; }
  /* The lines between the rows stop short of both edges, so they do not run into the rounded corners of the row of
     the player who is up. */
  tr { background: linear-gradient(var(--glass-border), var(--glass-border)) no-repeat center bottom / calc(100% - 16px) 1px; }
  tr.current-row td { color: var(--text); background: color-mix(in srgb, var(--green) 10%, transparent); }
  tr.current-row td:first-child { color: var(--green); font-weight: 700; border-radius: 8px 0 0 8px; }
  tr.current-row td:last-child { border-radius: 0 8px 8px 0; }
  .num-cell, th.num-cell { text-align: right; }
  .muted { color: var(--muted); }
  .control-bar { display: flex; flex-wrap: wrap; gap: 1vw; }
  .btn-ctrl {
    flex: 1; min-width: 120px;
    background: var(--glass); border: 1px solid var(--glass-border); box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.2);
    color: var(--text); border-radius: 999px;
    padding: 0.75rem 0.5rem; font-size: clamp(1rem, 1.5vw, 1.6rem); font-weight: 600;
    cursor: pointer; text-align: center; display: inline-flex; align-items: center; justify-content: center; gap: 0.5em;
    transition: border-color 0.15s, color 0.15s, transform 0.15s;
  }
  .btn-ctrl:hover { border-color: var(--accent); color: var(--accent); transform: translateY(-1px); }
  .btn-ctrl:disabled { opacity: 0.35; cursor: default; transform: none; }
  .btn-ctrl.danger:hover { border-color: var(--red); color: var(--red); }
  .btn-ctrl.start { border-color: var(--green); color: var(--green); }
  .abandoned-warning {
    display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap;
    background: rgba(248, 113, 113, 0.1); border: 1px solid var(--red);
    border-radius: 16px; padding: 0.75rem 1rem; margin: 0;
    color: var(--red); font-size: 0.85rem;
  }
  .abandoned-warning .btn-ctrl { flex: none; min-width: 0; }

</style>
