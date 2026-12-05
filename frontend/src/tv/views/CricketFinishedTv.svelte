<script>
  import { confirmDialog } from '../../lib/confirm.js';
  import { navigate } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // The result of a finished Cricket match on the TV: the winner, the table of the last leg, and the darts of the last
  // turn. A dart tapped here is corrected and the match goes on when that turn did not decide it after all.
  import { shownName } from '../../lib/util.js';
  import { api } from '../../lib/api.js';
  import { dartLabel } from '../../lib/killer.js';
  import { rematch, stopGame, ruleChips } from '../../lib/cricket.js';
  import ConfettiBurst from '../../lib/components/ConfettiBurst.svelte';
  import DartCorrectModal from './DartCorrectModal.svelte';
  import MatchAchievements from '../../lib/components/MatchAchievements.svelte';
  import CricketTable from '../../lib/components/CricketTable.svelte';

  let { cricket } = $props();

  let lastDarts = $derived(cricket.last_turn?.darts || []);
  let correctingIndex = $state(null);

  async function undo() {
    if (!await confirmDialog(t('Undo the last turn and resume the game?'))) return;
    await api('POST', '/api/cricket/undo');
  }

  async function done() {
    await stopGame();
    navigate('cricket');
  }
</script>

<ConfettiBurst />

<div class="finished">
  <div class="heading">{t('{name} wins', { name: (cricket.sides?.[cricket.winner_side]?.players || []).map(shownName).join(' & ') })}</div>
  <div class="meta">{ruleChips(cricket).join(' · ')}</div>
  <div class="table"><CricketTable c={cricket} /></div>
  {#if lastDarts.length}
    <div class="last">
      <span class="last-label">{t('Last turn, {name}', { name: shownName(cricket.last_turn.player) })}</span>
      {#each lastDarts as d, i}
        <button type="button" class="dart-chip" onclick={() => (correctingIndex = i)}>{dartLabel(d)}</button>
      {/each}
    </div>
  {/if}
  <MatchAchievements matchId={cricket.match_id} large />
  <div class="actions">
    <button class="btn" onclick={() => rematch(cricket)}>{t('↻ Rematch')}</button>
    <button class="btn ghost" onclick={undo}>{t('↩ Undo')}</button>
    <button class="btn ghost" onclick={done}>{t('✓ Done')}</button>
  </div>
</div>

{#if correctingIndex != null}
  <DartCorrectModal dartIndex={correctingIndex} darts={lastDarts} onClose={() => (correctingIndex = null)} endpoint="/api/cricket/correct-last-dart" />
{/if}

<style>
  .finished { flex: 1; min-height: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1.2rem; padding: 1.5rem 2rem; }
  .heading { font-size: clamp(2rem, 5vw, 4.2rem); font-weight: 800; color: var(--green); text-align: center; }
  .meta { color: var(--muted); font-size: clamp(0.8rem, 1.3vw, 1.2rem); margin-top: -0.8rem; }
  .table { width: min(46rem, 90vw); max-height: 46vh; overflow-y: auto; font-size: clamp(0.9rem, 1.5vw, 1.5rem); }
  .last { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; justify-content: center; }
  .last-label { color: var(--muted); font-size: clamp(0.85rem, 1.4vw, 1.3rem); }
  .dart-chip { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 10px; padding: 0.4rem 1rem; font-family: inherit; font-size: clamp(1rem, 1.8vw, 1.6rem); font-weight: 700; color: var(--text); cursor: pointer; }
  .dart-chip:hover { border-color: var(--accent); }
  .actions { display: flex; gap: 1vw; flex-wrap: wrap; justify-content: center; }
  .btn { background: #166534; color: #fff; border: none; border-radius: 999px; padding: 0.75rem 2rem; font-size: clamp(1rem, 1.5vw, 1.6rem); font-weight: 600; cursor: pointer; }
  .btn:hover { background: #15803d; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border: 1px solid var(--glass-border); }
  .btn.ghost:hover { border-color: var(--accent); color: var(--text); }
</style>
