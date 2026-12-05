<script>
  import { t } from '../../../lib/i18n.js';
  // Cricket half of the Stats tab: per player the marks per round (solo practice included), the matches and legs won
  // against an opponent, team wins apart, the best turn and the counts of 5- to 9-mark turns; below the recent matches.
  import { onMount } from 'svelte';
  import { shownName } from '../../../lib/util.js';
  import RecentMatches from './RecentMatches.svelte';
  import Panel from '../../../lib/components/Panel.svelte';

  let data = $state(null);
  let loadFailed = $state(false);

  onMount(async () => {
    try {
      data = await fetch('/api/stats/cricket/overview').then((r) => r.json());
    } catch (e) {
      loadFailed = true;
    }
  });

  let players = $derived(data?.players || []);
  let best = $derived(players.filter((p) => p.best_turn).sort((a, b) => b.best_turn.marks - a.best_turn.marks)[0] || null);
  let bestMpr = $derived(players.find((p) => p.mpr != null) || null);
  function dateOf(d) { return new Date(d).toLocaleDateString(undefined, { day: 'numeric', month: 'short', year: 'numeric' }); }
</script>

{#if loadFailed}
  <div class="empty">{t('Could not load stats.')}</div>
{:else if data}
  <div class="records">
    <div class="record">
      <div class="stat-tile-label">{t('Best marks per round')}</div>
      <div class="stat-tile-value">{bestMpr ? bestMpr.mpr.toFixed(2) : '—'}</div>
      <div class="record-sub">{#if bestMpr}{shownName(bestMpr.player)}{/if}</div>
    </div>
    <div class="record">
      <div class="stat-tile-label">{t('Most marks in a turn')}</div>
      <div class="stat-tile-value">{best ? best.best_turn.marks : '—'}</div>
      <div class="record-sub">{#if best}{shownName(best.player)} · {dateOf(best.best_turn.date)}{/if}</div>
    </div>
  </div>

  <div class="section-title top">{t('Players')}</div>
  <Panel>
    {#if players.length}
      <div class="table-scroll">
        <table class="players-table stats-table">
          <thead>
            <tr>
              <th>{t('Player')}</th><th class="num-cell">MPR</th><th class="num-cell">{t('Turns')}</th>
              <th class="num-cell">{t('Wins')}</th><th class="num-cell">{t('Team wins')}</th><th class="num-cell">{t('Legs won')}</th>
              <th class="num-cell">{t('Best turn')}</th>
              {#each ['5', '6', '7', '8', '9'] as k}<th class="num-cell">{t('{n} marks', { n: k })}</th>{/each}
            </tr>
          </thead>
          <tbody>
            {#each players as p (p.player)}
              <tr>
                <td>{shownName(p.player)}</td>
                <td class="num-cell">{p.mpr != null ? p.mpr.toFixed(2) : '—'}</td>
                <td class="num-cell">{p.turns}</td>
                <td class="num-cell">{p.wins} / {p.matches}</td>
                <td class="num-cell">{p.team_wins} / {p.team_matches}</td>
                <td class="num-cell">{p.legs_won}</td>
                <td class="num-cell">{p.best_turn?.marks ?? '—'}</td>
                {#each ['5', '6', '7', '8', '9'] as k}<td class="num-cell">{p.mark_turns[k]}</td>{/each}
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    {:else}
      <div class="empty">{t('No Cricket games yet.')}</div>
    {/if}
  </Panel>
{/if}

<RecentMatches mode="cricket" />

<style>
  .section-title { font-size: 0.8rem; color: var(--muted); margin: 0 0 0.6rem; letter-spacing: 0.06em; text-transform: uppercase; }
  .section-title.top { margin-top: 1.75rem; }
  .empty { color: var(--muted); text-align: center; padding: 1.5rem 0; }
  .records { display: grid; grid-template-columns: repeat(2, 1fr); gap: 0.75rem; }
  .record { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 12px; box-shadow: var(--glass-shadow); padding: 0.75rem 0.9rem; text-align: center; }
  .record-sub { font-size: 0.75rem; color: var(--muted); margin-top: 0.2rem; min-height: 1.1em; }
  @media (max-width: 600px) { .records { grid-template-columns: 1fr; } }
  .stat-tile-label { font-size: 0.7rem; color: var(--muted); margin-bottom: 0.3rem; }
  .stat-tile-value { font-size: 1.4rem; font-weight: 600; }
  .table-scroll { overflow-x: auto; }
</style>
