<script module>
  // The win whose overlay plays and when it started. Kept outside the component: the view can be mounted anew
  // during the overlay (a win by a corrected dart does that), and it goes on where it was; a win shows once.
  let intro = { win: '', since: 0 };
</script>

<script>
  import { navigate } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // The tournament on the TV between the matches: the whole bracket with the match that is next outlined,
  // and below it what happens now: a result that waits (the next match starts by itself, or at once; an
  // undo is still possible), the pairing that is next after a restart, or the winner of the tournament. A
  // paused tournament is shown with its bracket while nothing else is played. Any open pairing can be clicked
  // to start it or to give a walkover. Right after a win a large overlay names the winner, then the bracket shows
  // the winner moving into the next round (the backend holds the countdown for that time, `pending.intro`). After the
  // final the bracket stays with the winner; a button switches between it and the summary of the tournament. During a
  // group stage the groups are shown instead of the bracket; a button switches between them.
  import { shownName } from '../../lib/util.js';
  import { api } from '../../lib/api.js';
  import { nextMatch, abortTournament, closeTournament, roundName, matchName, matchPlayers, groupName, sameMatch, pauseTournament,
    resumeTournament } from '../../lib/tournament.js';
  import TournamentBracket from '../../lib/components/TournamentBracket.svelte';
  import TournamentGroups from '../../lib/components/TournamentGroups.svelte';
  import TournamentMatchPanel from '../../lib/components/TournamentMatchPanel.svelte';
  import TournamentSummary from '../../lib/components/TournamentSummary.svelte';
  import Crown from '../../lib/components/Crown.svelte';
  import ConfettiBurst from '../../lib/components/ConfettiBurst.svelte';
  import Avatar from '../../lib/components/Avatar.svelte';
  import { gameState } from '../../lib/stores/gameState.js';
  import { onDestroy, untrack } from 'svelte';

  const OVERLAY_MS = 3000;
  const MOVE_MS = 1800;

  let { snap } = $props();

  let paused = $derived(snap.phase === 'paused');
  let showSummary = $state(false);      // after the final: the bracket, or the summary
  // The groups during the group stage, the bracket after it; `flipped` shows the other one, until the stage changes.
  let flipped = $state(false);
  let stageNow = $derived(snap.stage);
  $effect(() => { void stageNow; flipped = false; });
  let showGroups = $derived(!!snap.groups && ((snap.stage === 'groups') !== flipped));
  let pick = $state(null);
  // A choice that is no longer possible (the match started, the bracket moved on) closes the panel.
  $effect(() => {
    if (pick && !(snap.status === 'running' && [...(snap.open || []), ...(snap.undoable || [])]
      .some((m) => sameMatch(m, pick)))) pick = null;
  });

  let pending = $derived(snap.pending);
  let next = $derived(snap.next);
  let rounds = $derived(snap.rounds?.length || 0);
  let inGroup = $derived(pending?.group != null);       // a group match: nobody moves on by it
  let isFinal = $derived(pending && !inGroup && pending.round === rounds - 1 && pending.index === 0);
  let isThird = $derived(pending && !inGroup && pending.round === rounds - 1 && pending.index === 1);
  let isLast = $derived(!!pending?.last);      // its result ends the tournament
  let result = $derived.by(() => {
    if (!pending?.legs) return '';
    return Object.entries(pending.legs).map(([name, n]) => `${shownName(name)} ${n}`).join(' : ');
  });

  // 'overlay' (the winner), 'move' (the bracket moves on), or null. `offset`: ms of the overlay already played.
  let stage = $state(null);
  let offset = $state(0);
  let timers = [];
  function clearTimers() {
    timers.forEach(clearTimeout);
    timers = [];
  }
  let win = $derived(pending?.at ? `${snap.id}:${pending.at}` : '');
  let fresh = $derived((pending?.intro || 0) > 0);
  $effect(() => {
    const w = win, isFresh = fresh;
    untrack(() => {
      clearTimers();
      if (w && intro.win !== w && isFresh) intro = { win: w, since: Date.now() };
      const played = w && intro.win === w ? Date.now() - intro.since : Infinity;
      offset = played;
      stage = played < OVERLAY_MS ? 'overlay' : played < OVERLAY_MS + MOVE_MS ? 'move' : null;
      if (played < OVERLAY_MS) timers.push(setTimeout(() => (stage = 'move'), OVERLAY_MS - played));
      if (played < OVERLAY_MS + MOVE_MS) timers.push(setTimeout(() => (stage = null), OVERLAY_MS + MOVE_MS - played));
    });
  });
  onDestroy(clearTimers);
  let advance = $derived(pending && !inGroup && !paused && stage !== 'overlay' ? { animate: stage === 'move' } : null);
  let nextRound = $derived(inGroup ? matchName(pending, rounds, snap)
    : pending && pending.round < rounds - 1 ? roundName(pending.round + 1, rounds) : '');

  async function undo() {
    await api('POST', '/api/x01/undo');
  }

  async function abort() {
    if (await abortTournament(paused ? snap.id : null)) navigate('tournament');
  }

  async function done() {
    await closeTournament();
    navigate('tournament');
  }
</script>

{#if snap.phase === 'finished'}<ConfettiBurst />{/if}

{#if stage === 'overlay' && pending}
  <div class="advance" style="animation-delay: -{offset}ms">
    <div class="card">
      <Avatar name={pending.winner} color={$gameState.player_colors?.[pending.winner] || null} size={160} />
      <div class="who">{shownName(pending.winner)}</div>
      <div class="what">{isFinal ? t('wins the final') : isThird ? t('takes third place') : inGroup ? t('wins') : t('advances')}</div>
      {#if nextRound}<div class="where">{nextRound}</div>{/if}
      {#if result}<div class="legs-result">{result}</div>{/if}
    </div>
  </div>
{/if}

<div class="stage">
  <div class="top">
    {#if paused}
      <div class="winner small">{t('Tournament paused')}</div>
    {:else if snap.phase === 'finished'}
      <div class="winner"><Crown />{t('{name} wins the tournament', { name: shownName(snap.winner || '') })}</div>
    {:else if pending}
      <div class="winner">{t('{name} wins', { name: shownName(pending.winner) })}<span class="result">{result}</span></div>
    {:else if next}
      <div class="winner small">{matchName(next, rounds, snap)}: {matchPlayers(next).map((n) => shownName(n || '')).join(' – ')}</div>
    {/if}
  </div>

  {#if snap.phase === 'finished' && showSummary}
    <div class="bracket-area"><TournamentSummary tournamentId={snap.id} tv /></div>
  {:else if showGroups}
    <div class="bracket-area"><TournamentGroups {snap} onMatch={(m) => (pick = m)} selected={pick} tv /></div>
  {:else}
    <div class="bracket-area"><TournamentBracket {snap} onMatch={(m) => (pick = m)} selected={pick} {advance} /></div>
  {/if}

  {#if pick}
    <TournamentMatchPanel {snap} {pick} tv onclose={() => (pick = null)} />
  {/if}

  <div class="bar">
    {#if paused}
      <button class="btn" onclick={() => resumeTournament(snap.id)}>{t('Resume tournament')}</button>
    {:else if pending}
      {#if pending.next_in != null}
        <span class="info">{t('Next match in {n} s', { n: pending.next_in })}</span>
        <button class="btn" onclick={() => nextMatch()}>{t('Start now')}</button>
      {:else}
        <button class="btn" onclick={() => nextMatch()}>{isLast ? t('Finish the tournament') : t('Start now')}</button>
      {/if}
      <button class="btn ghost" onclick={undo}>{t('↩ Undo last turn')}</button>
    {:else if snap.phase === 'idle'}
      <button class="btn" onclick={() => nextMatch()}>{t('Start next match')}</button>
    {/if}
    {#if snap.phase === 'idle' || (pending && !isLast)}
      <button class="btn ghost" onclick={pauseTournament}>{t('Pause tournament')}</button>
    {/if}
    {#if snap.groups && !(snap.phase === 'finished' && showSummary)}
      <button class="btn ghost" onclick={() => (flipped = !flipped)}>{showGroups ? t('Bracket') : t('Groups')}</button>
    {/if}
    {#if snap.phase === 'finished'}
      <button class="btn ghost" onclick={() => (showSummary = !showSummary)}>{showSummary ? t('Bracket') : t('Summary')}</button>
      <button class="btn" onclick={done}>{t('Done')}</button>
    {:else}
      <button class="btn ghost danger" onclick={abort}>{t('Abort tournament')}</button>
    {/if}
  </div>
</div>

<style>
  .stage { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; gap: 1.4vw; }
  .top { min-height: 3.2rem; display: flex; align-items: center; justify-content: center; }
  .winner { font-size: clamp(1.6rem, 4vw, 3.6rem); font-weight: 800; color: var(--green); display: flex; align-items: baseline; gap: 1.2rem; flex-wrap: wrap; justify-content: center; position: relative; }
  .winner.small { font-size: clamp(1.1rem, 2.4vw, 2.2rem); color: var(--text); font-weight: 700; }
  .result { color: var(--muted); font-size: 0.55em; font-weight: 600; }
  .bracket-area { flex: 1; min-height: 0; overflow: auto; padding: 1vw 1.4vw; border-radius: 24px; background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); }
  .bar { display: flex; align-items: center; gap: 0.8rem; flex-wrap: wrap; justify-content: center; }
  .info { color: var(--muted); font-size: clamp(0.9rem, 1.5vw, 1.4rem); }
  .advance { position: fixed; inset: 0; z-index: 150; display: flex; align-items: center; justify-content: center; background: color-mix(in srgb, #000 55%, transparent); animation: advance-fade 3s ease-in-out both; }
  .card { display: flex; flex-direction: column; align-items: center; gap: 0.6rem; padding: 2.5vw 5vw; border-radius: 32px; background: var(--glass); border: 1px solid color-mix(in srgb, var(--green) 45%, transparent); box-shadow: 0 0 60px color-mix(in srgb, var(--green) 30%, transparent), var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); animation: advance-pop 0.5s ease-out both; }
  .who { font-size: clamp(2.2rem, 6vw, 5.5rem); font-weight: 800; color: var(--green); line-height: 1.1; margin-top: 0.4rem; }
  .what { font-size: clamp(1.3rem, 3vw, 2.8rem); font-weight: 700; color: var(--text); }
  .where { font-size: clamp(1rem, 2vw, 1.8rem); color: var(--muted); font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; }
  .legs-result { font-size: clamp(1rem, 2vw, 1.8rem); color: var(--muted); font-weight: 600; }
  @keyframes advance-fade { 0% { opacity: 0; } 10%, 88% { opacity: 1; } 100% { opacity: 0; } }
  @keyframes advance-pop { from { transform: scale(0.7); } to { transform: none; } }
  .btn { background: #166534; color: #fff; border: none; border-radius: 999px; padding: 0.7rem 1.6rem; font-size: 1rem; font-weight: 600; cursor: pointer; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border: 1px solid var(--glass-border); }
  .btn.ghost:hover { border-color: var(--accent); color: var(--text); }
  .btn.danger:hover { border-color: var(--red); color: var(--red); }
</style>
