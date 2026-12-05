<script>
  import { confirmDialog } from '../../lib/confirm.js';
  import { navigate } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // Live Cricket. The board marks the numbers the side that is up still has open. Beside it: who is up with the darts
  // of the turn (tap one to correct it), each with what it did, and the table of marks and points of every side.
  import { shownName } from '../../lib/util.js';
  import { api } from '../../lib/api.js';
  import { dartLabel } from '../../lib/killer.js';
  import { dartEffect, boardZones, inBullOff, shortText } from '../../lib/cricket.js';
  import Icon from '../../lib/components/Icon.svelte';
  import { gameState } from '../../lib/stores/gameState.js';
  import DartBoard from '../../lib/components/DartBoard.svelte';
  import DartCorrectModal from './DartCorrectModal.svelte';
  import LiveLayout from '../components/LiveLayout.svelte';
  import BotPausedBanner from '../../lib/components/BotPausedBanner.svelte';
  import CricketTable from '../../lib/components/CricketTable.svelte';

  let { cricket } = $props();

  let darts = $derived(cricket.darts || []);
  let bullOff = $derived(inBullOff(cricket));
  // Until the darts of a bull-off visit are pulled, the one who threw stays on the card with the distance.
  let thrown = $derived(cricket.pull_darts ? cricket.last_turn?.events?.[0] || null : null);
  let sideUp = $derived(thrown ? thrown.side : cricket.current_side);
  let side = $derived(cricket.sides?.[sideUp] || null);
  let short = $derived(shortText(side, cricket));
  // Every dart of the bull-off stays on the board with the avatar of its player until the bull-off is over.
  let markers = $derived(bullOff
    ? (cricket.bull_off_darts || []).map((d) => ({ n: d.player, x: d.x, y: d.y, avatar: { name: d.player, color: $gameState.player_colors?.[d.player] || null } }))
    : darts.map((d, i) => ({ n: i + 1, label: i + 1, x: d.x, y: d.y })));
  let correctingIndex = $state(null);
  let enteringDart = $state(false);

  function openCorrect(index) {
    if (cricket.state === 'playing') correctingIndex = index;
  }

  async function stop() {
    if (!await confirmDialog(t('Cancel the current game?'))) return;
    await api('POST', '/api/cricket/stop');
    navigate('home');
  }
</script>

<LiveLayout cancelLabel={t('✕ Cancel')} onCancel={stop}>
  {#snippet card()}
    <BotPausedBanner paused={cricket.bot_paused} game="cricket" />
    <div class="name-row">
      <span class="turn-name">{shownName(thrown?.player || cricket.current_player || '—')}</span>
      {#if bullOff}
        <span class="turn-hint">{cricket.pull_darts ? t('Pull the darts') : t('Bull-Off')}</span>
      {:else if short}
        <span class="turn-hint short">{short}</span>
      {:else if side && cricket.teams}
        <span class="turn-hint muted">{side.players.map(shownName).join(' & ')}</span>
      {/if}
    </div>

    {#if bullOff}
      <div class="darts-row single">
        <button type="button" class="dart-box" disabled={cricket.state !== 'playing'} onclick={() => (enteringDart = true)}>
          <span class="dlabel">{thrown ? t('Last throw') : t('Enter a dart')}</span>
          <span class="dval">{thrown ? `${thrown.distance} mm` : '—'}</span>
        </button>
      </div>
    {:else}
      <div class="darts-row">
        {#each [0, 1, 2] as i}
          <button type="button" class="dart-box" class:miss={darts[i] && dartLabel(darts[i]) === 'Miss'}
                  disabled={cricket.state !== 'playing'} onclick={() => openCorrect(i)}>
            <span class="dlabel">D{i + 1}</span>
            <span class="dval">{darts[i] ? dartLabel(darts[i]) : '—'}</span>
            <span class="deffect">{dartEffect(cricket, i + 1)}</span>
          </button>
        {/each}
      </div>
    {/if}

    <div class="endgame-row">
      <button class="btn-end-game" onclick={() => api('POST', '/api/cricket/undo')}>{t('↩ Undo')}</button>
      {#if !bullOff || cricket.pull_darts}<button class="btn-end-game" onclick={() => api('POST', '/api/cricket/next')}>{t('⏭ Next')}</button>{/if}
      <button class="btn-end-game danger" disabled={!$gameState.detection?.enabled} onclick={() => api('POST', '/api/control/reset-board')}><Icon name="board" size={20} />{t('Reset')}</button>
    </div>
  {/snippet}

  {#snippet list()}
    <div class="list-fill"><div class="list-scroll table-wrap">
      <CricketTable c={cricket} highlight={sideUp} fit />
    </div></div>
  {/snippet}

  {#snippet board()}
    <DartBoard readonly darts={markers} zones={boardZones(cricket)} />
  {/snippet}
</LiveLayout>

{#if correctingIndex != null}
  <DartCorrectModal dartIndex={correctingIndex} {darts} onClose={() => (correctingIndex = null)} endpoint="/api/cricket/correct-dart" />
{/if}
{#if enteringDart}
  <DartCorrectModal dartIndex={0} darts={markers} current={null} title={t('Enter a dart')} onClose={() => (enteringDart = false)} endpoint="/api/cricket/throw-dart" />
{/if}

<style>
  .name-row { display: flex; align-items: center; justify-content: space-between; gap: 1.5vw; }
  .turn-name { font-size: clamp(1.5rem, 3.5vw, 4rem); font-weight: 700; color: var(--muted); text-transform: uppercase; letter-spacing: 0.1em; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .turn-hint { font-size: clamp(0.9rem, 1.8vw, 2rem); color: var(--yellow); font-weight: 700; text-align: right; }
  .turn-hint.muted { color: var(--muted); }
  .turn-hint.short { flex: 0 1 50%; font-size: clamp(0.85rem, 1.5vw, 1.7rem); line-height: 1.2; }
  .darts-row { display: grid; grid-template-columns: 1fr 1fr 1fr; gap: 1vw; align-items: stretch; min-height: 6.7vw; }
  .darts-row.single { grid-template-columns: 1fr; }
  .dart-box { position: relative; display: flex; flex-direction: column; align-items: center; justify-content: center; background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); border-radius: 16px; padding: 0.6vw 0.8vw; font-family: inherit; color: inherit; cursor: pointer; transition: border-color 0.15s, transform 0.15s; }
  .dart-box:disabled { cursor: default; color: var(--muted); }
  .dart-box:not(:disabled):hover { border-color: var(--accent); transform: translateY(-2px); }
  .dlabel { font-size: clamp(0.6rem, 0.9vw, 1rem); color: var(--muted); margin-bottom: 2px; }
  .dval { font-size: clamp(1.2rem, 2.5vw, 3rem); font-weight: 800; }
  /* Lies over the free strip at the bottom of the box, so a box never changes its size. */
  .deffect { position: absolute; left: 0.3vw; right: 0.3vw; bottom: 0.25vw; font-size: clamp(0.6rem, 0.95vw, 1.15rem); line-height: 1.1; font-weight: 600; color: var(--green); text-align: center; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  @media (max-width: 800px) {
    /* No free strip on a phone: what the dart did takes the place of the label. */
    .deffect { top: 4px; bottom: auto; }
    .dart-box:has(.deffect:not(:empty)) .dlabel { visibility: hidden; }
  }
  .dart-box.miss .dval { color: var(--red); }
  .endgame-row { display: flex; gap: 1vw; }
  .btn-end-game { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 999px; flex: 1; padding: 0.75rem 0.5rem; display: inline-flex; align-items: center; justify-content: center; gap: 0.5em; font-size: clamp(1rem, 1.5vw, 1.6rem); font-weight: 600; cursor: pointer; transition: border-color 0.15s, color 0.15s; }
  .btn-end-game:disabled { opacity: 0.35; cursor: default; }
  .btn-end-game:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .btn-end-game.danger:hover:not(:disabled) { border-color: var(--red); color: var(--red); }
  .table-wrap { container-type: size; }
  @media (max-width: 800px) { .table-wrap { container-type: normal; } }
</style>
