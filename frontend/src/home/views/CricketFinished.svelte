<script>
  import { confirmDialog } from '../../lib/confirm.js';
  import { openTv } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // The result of a finished Cricket match on Home: the winner, the table of the last leg, a rematch with the same
  // sides and options, a new setup, correcting a dart of the last turn or undoing it.
  import { cricket } from '../../lib/stores/cricket.js';
  import { api } from '../../lib/api.js';
  import { shownName } from '../../lib/util.js';
  import { dartLabel } from '../../lib/killer.js';
  import { rematch, stopGame, ruleChips } from '../../lib/cricket.js';
  import ConfettiBurst from '../../lib/components/ConfettiBurst.svelte';
  import DartCorrectModal from '../../tv/views/DartCorrectModal.svelte';
  import MatchAchievements from '../../lib/components/MatchAchievements.svelte';
  import CricketTable from '../../lib/components/CricketTable.svelte';

  let c = $derived($cricket);
  let lastDarts = $derived(c?.last_turn?.darts || []);
  let correctingIndex = $state(null);

  async function again() {
    if (await rematch(c)) openTv();
  }

  async function undoWin() {
    if (!await confirmDialog(t('Undo the last turn and resume the game?'))) return;
    await api('POST', '/api/cricket/undo');
  }
</script>

{#if c}
  <ConfettiBurst />
  <div class="section finished">
    <div class="heading">{t('{name} wins', { name: (c.sides?.[c.winner_side]?.players || []).map(shownName).join(' & ') })}</div>
    <div class="meta">{ruleChips(c).join(' · ')}</div>
    <div class="table"><CricketTable {c} /></div>
    {#if lastDarts.length}
      <div class="last">
        <span class="last-label">{t('Last turn, {name}', { name: shownName(c.last_turn.player) })}</span>
        {#each lastDarts as d, i}
          <button type="button" class="dart-chip" onclick={() => (correctingIndex = i)}>{dartLabel(d)}</button>
        {/each}
        <span class="hint">{t('tap a dart to correct it')}</span>
      </div>
    {/if}
    <MatchAchievements matchId={c.match_id} />
    <div class="actions">
      <button class="btn btn-start" onclick={again}>{t('↻ Rematch')}</button>
      <button class="btn ghost" onclick={stopGame}>{t('New game')}</button>
      <button class="btn ghost" onclick={undoWin}>{t('↩ Undo last turn')}</button>
    </div>
  </div>
{/if}

{#if correctingIndex != null}
  <DartCorrectModal dartIndex={correctingIndex} darts={lastDarts} onClose={() => (correctingIndex = null)} endpoint="/api/cricket/correct-last-dart" />
{/if}

<style>
  .section { background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); border-radius: 16px; padding: 1.5rem; margin-bottom: 1rem; }
  .heading { font-size: 1.6rem; font-weight: 800; color: var(--green); }
  .meta { color: var(--muted); font-size: 0.85rem; margin: 0.25rem 0 1rem; }
  .table { margin-bottom: 1.25rem; max-width: 40rem; }
  .last { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; margin-bottom: 1.25rem; }
  .last-label { color: var(--muted); font-size: 0.85rem; }
  .hint { color: var(--muted); font-size: 0.75rem; }
  .dart-chip { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 10px; padding: 0.3rem 0.8rem; font-family: inherit; font-weight: 700; color: var(--text); cursor: pointer; }
  .dart-chip:hover { border-color: var(--accent); }
  .actions { display: flex; gap: 0.6rem; flex-wrap: wrap; }
  .btn { border: none; border-radius: 8px; padding: 0.65rem 1.4rem; font-size: 0.95rem; font-weight: 600; cursor: pointer; }
  .btn-start { background: #166534; color: #fff; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border: 1px solid var(--glass-border); }
  .btn.ghost:hover { border-color: var(--accent); color: var(--text); }
</style>
