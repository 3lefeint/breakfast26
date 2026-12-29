<script>
  import { openTv } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // Home's Tournament page: the setup, the paused tournaments and the ones played so far (a finished one opens its
  // summary below its line), or, while one is on,
  // its bracket with the controls (after the final also its summary) (an open pairing can be clicked to start it or to give a walkover). The
  // matches themselves are played in the TV view.
  import { onMount } from 'svelte';
  import { tournament } from '../../lib/stores/tournament.js';
  import { shownName } from '../../lib/util.js';
  import { apiJson } from '../../lib/api.js';
  import { nextMatch, beginMatch, leavePractice, abortTournament, closeTournament, pauseTournament, resumeTournament, sameMatch } from '../../lib/tournament.js';
  import TournamentSetup from './TournamentSetup.svelte';
  import TournamentBracket from '../../lib/components/TournamentBracket.svelte';
  import TournamentGroups from '../../lib/components/TournamentGroups.svelte';
  import TournamentMatchPanel from '../../lib/components/TournamentMatchPanel.svelte';
  import TournamentSummary from '../../lib/components/TournamentSummary.svelte';
  import PageHeader from '../../lib/components/PageHeader.svelte';

  let history = $state([]);
  async function loadHistory() {
    try { history = await apiJson('GET', '/api/tournament/history'); } catch (_) { history = []; }
  }
  onMount(loadHistory);
  let active = $derived(!!$tournament?.active);     // the store is replaced on every message, this only changes with it
  $effect(() => { if (!active) loadHistory(); });

  let snap = $derived($tournament);
  let paused = $derived($tournament?.paused || []);
  let played = $derived(history.filter((h) => h.status !== 'paused' && h.status !== 'running'));
  let pick = $state(null);
  let opened = $state(null);          // the finished tournament in the list whose summary is open
  $effect(() => {
    if (pick && !(snap?.status === 'running' && [...(snap.open || []), ...(snap.undoable || [])]
      .some((m) => sameMatch(m, pick)))) pick = null;
  });
  let lastPending = $derived(!!snap?.pending?.last);       // the result that waits ends the tournament
  const STATUS = { finished: () => t('Finished'), aborted: () => t('Aborted') };

  function dateOf(iso) {
    return iso ? new Date(iso).toLocaleDateString() : '';
  }
</script>

<PageHeader title={t('Tournament')}>
  {#snippet info()}
    <p>{t('A tournament is a knockout competition in X01: the players are drawn into a bracket, every match is played to a number of legs and the loser is out. The winner of the final wins the tournament. If the number of players does not fit the bracket, some players get a bye and go straight to the next round.')}</p>
    <p><strong>{t('Game settings:')}</strong></p>
    <ul>
      <li>{t('Base Score, In Mode, Out Mode, Max Rounds and Bull-Off work as in X01 and apply to every match.')}</li>
      <li><strong>{t('Legs per round')}:</strong> {t('Number of legs required to win a match in that round, e.g. more legs in the semi-finals and the final.')}</li>
      <li><strong>{t('Prize money')}:</strong> {t('A prize pot split in percent over the winner only, 1st and 2nd, or 1st to 3rd. The amounts are rounded down to whole units, the rest goes to 1st. With three places the losers of the semi-finals play a third-place match over the legs of the semi-finals; after a walkover in a semi-final the loser of the other semi-final takes 3rd without a match. The bracket shows what the final and the third-place match are worth.')}</li>
      <li><strong>{t('Bracket')}:</strong> {t('The bracket is drawn at random as soon as two players are chosen. Click two seats to swap them, or draw again.')}</li>
    </ul>
    <p>{t('With the format Groups + knockout the players are first drawn into groups of three to six. Everyone plays everyone in their group, over the legs set for the group stage, and the best one or two of each group move on into the bracket. The table ranks by wins, then leg difference, then the matches among the players who are level, then the average; players still level play one deciding leg together when it decides who moves on or who is 1st and 2nd. A walkover counts as a win by the legs to win to nil. Group winners get the byes, and with two moving on the places cross over (1st A against 2nd B, 1st B against 2nd A), so players of the same group meet as late as possible in the bracket.')}</p>
    <p>{t('The first match, and the first one of the knockout round after a group stage, wait until you start them; you can choose another open match. After that the next match starts by itself half a minute after a result, unless this is switched off in the setup.')}</p>
    <p>{t('With Practice throws the players throw freely before every match, nothing counts, until Start match is pressed. A match between bots starts without them.')}</p>
    <p>{t('Click an open match in the bracket to start it next, or to mark an absent player: the other player moves on without a match (a walkover). Between matches the tournament can be paused; the board is then free for other games until the tournament is resumed.')}</p>
  {/snippet}
</PageHeader>

{#if snap && snap.active}
  <div class="section">
    {#if snap.phase === 'finished'}
      <div class="heading">{t('{name} wins the tournament', { name: shownName(snap.winner || '') })}</div>
    {/if}
    {#if snap.groups}
      <TournamentGroups {snap} onMatch={(m) => (pick = m)} selected={pick} />
      <div class="section-title bracket-title">{t('Knockout round')}</div>
    {/if}
    <TournamentBracket {snap} onMatch={(m) => (pick = m)} selected={pick} />
    {#if pick}
      <div class="panel-wrap"><TournamentMatchPanel {snap} {pick} onclose={() => (pick = null)} /></div>
    {/if}
    <div class="actions">
      <a class="btn btn-start" href="#tv" onclick={openTv}>{t('Open TV')}</a>
      {#if snap.phase === 'practice'}
        <button class="btn ghost" onclick={beginMatch}>{t('Start match')}</button>
        <button class="btn ghost" onclick={leavePractice}>{t('Back')}</button>
      {/if}
      {#if snap.phase === 'idle'}
        <button class="btn ghost" onclick={() => nextMatch()}>{t('Start next match')}</button>
      {/if}
      {#if snap.phase === 'idle' || (snap.phase === 'pending' && !lastPending)}
        <button class="btn ghost" onclick={pauseTournament}>{t('Pause tournament')}</button>
      {/if}
      {#if snap.phase === 'finished'}
        <button class="btn ghost" onclick={closeTournament}>{t('Done')}</button>
      {:else}
        <button class="btn ghost" onclick={() => abortTournament()}>{t('Abort tournament')}</button>
      {/if}
    </div>
  </div>
  {#if snap.phase === 'finished'}
    <div class="section">
      <div class="section-title">{t('Summary')}</div>
      <TournamentSummary tournamentId={snap.id} />
    </div>
  {/if}
{/if}

{#each paused as p (p.id)}
  <div class="section">
    <div class="section-title">{t('Tournament paused')} · {dateOf(p.created_at)} · {p.config.players.length} {t('players')}</div>
    {#if p.groups && p.stage === 'groups'}<TournamentGroups snap={p} />{:else}<TournamentBracket snap={p} />{/if}
    <div class="actions">
      {#if !(snap && snap.active && snap.status === 'running')}
        <button class="btn btn-start" onclick={() => resumeTournament(p.id)}>{t('Resume tournament')}</button>
      {/if}
      <button class="btn ghost" onclick={() => abortTournament(p.id)}>{t('Abort tournament')}</button>
    </div>
  </div>
{/each}

{#if !(snap && snap.active)}
  <TournamentSetup />

  <div class="section">
    <div class="section-title">{t('Tournaments played')}</div>
    {#if played.length === 0}
      <p class="muted">{t('No tournaments yet.')}</p>
    {:else}
      <ul class="history">
        {#each played as h (h.id)}
          <li>
            <button type="button" class="row" class:open={opened === h.id} disabled={h.status !== 'finished'}
                    title={h.status === 'finished' ? t('Summary') : undefined}
                    onclick={() => (opened = opened === h.id ? null : h.id)}>
              <span class="when">{dateOf(h.created_at)}</span>
              <span class="who">{h.winner ? t('{name} wins', { name: shownName(h.winner) }) : (STATUS[h.status] ? STATUS[h.status]() : h.status)}</span>
              <span class="meta">{h.players.length} {t('players')} · {h.config.start}</span>
              <span class="status" class:aborted={h.status === 'aborted'}>{STATUS[h.status] ? STATUS[h.status]() : ''}</span>
            </button>
            {#if opened === h.id}
              <div class="detail"><TournamentSummary tournamentId={h.id} /></div>
            {/if}
          </li>
        {/each}
      </ul>
    {/if}
  </div>
{/if}

<style>
  .section { background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); border-radius: 16px; padding: 1.25rem; margin-bottom: 1rem; }
  .section-title { font-size: 0.8rem; color: var(--muted); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 1rem; }
  .heading { font-size: 1.6rem; font-weight: 800; color: var(--green); margin-bottom: 1rem; }
  .muted { color: var(--muted); margin: 0; }
  .panel-wrap { margin-top: 0.8rem; }
  .bracket-title { margin-top: 1.2rem; }
  .actions { display: flex; gap: 0.6rem; flex-wrap: wrap; margin-top: 1rem; }
  .btn { border: none; border-radius: 8px; padding: 0.65rem 1.5rem; font-size: 0.95rem; font-weight: 600; cursor: pointer; text-decoration: none; display: inline-block; }
  .btn-start { background: #166534; color: #fff; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border: 1px solid var(--glass-border); }
  .btn.ghost:hover { border-color: var(--accent); color: var(--text); }
  .history { list-style: none; margin: 0; padding: 0; }
  .history li { border-bottom: 1px solid var(--glass-border); }
  .row { display: grid; grid-template-columns: 6rem 1fr auto auto; gap: 1rem; padding: 0.5rem 0.4rem; align-items: center; width: 100%; background: none; border: none; color: inherit; font: inherit; text-align: left; border-radius: 8px; cursor: pointer; }
  .row:disabled { cursor: default; }
  .row:not(:disabled):hover, .row.open { background: color-mix(in srgb, var(--accent) 10%, transparent); }
  .detail { padding: 0.8rem 0 1rem; }
  .history li:last-child { border: none; }
  .when, .meta { color: var(--muted); font-size: 0.85rem; }
  .status { font-size: 0.75rem; color: var(--muted); }
  .status.aborted { color: var(--red); }
</style>
