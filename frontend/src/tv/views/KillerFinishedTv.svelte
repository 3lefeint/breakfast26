<script>
  import { confirmDialog } from '../../lib/confirm.js';
  import { navigate } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  import Avatar from '../../lib/components/Avatar.svelte';
  // The result of a finished Killer game on the TV: the placements with their numbers, the winner
  // marked with the crown, and the darts of the last turn. A dart tapped here is corrected and the
  // game resumes when that turn did not decide it after all.
  import { shownName } from '../../lib/util.js';
  import { api } from '../../lib/api.js';
  import { rematch, stopGame, ruleChips, dartLabel } from '../../lib/killer.js';
  import Crown from '../../lib/components/Crown.svelte';
  import ConfettiBurst from '../../lib/components/ConfettiBurst.svelte';
  import DartCorrectModal from './DartCorrectModal.svelte';
  import MatchAchievements from '../../lib/components/MatchAchievements.svelte';

  let { killer } = $props();

  let rows = $derived([...(killer.players || [])].sort((a, b) => a.placement - b.placement));
  let lastDarts = $derived(killer.last_turn?.darts || []);
  let correctingIndex = $state(null);

  async function undo() {
    if (!await confirmDialog(t('Undo the last turn and resume the game?'))) return;
    await api('POST', '/api/killer/undo');
  }

  async function done() {
    await stopGame();
    navigate('killer');
  }
</script>

<ConfettiBurst />

<div class="finished">
  <div class="heading">{t('{name} wins', { name: shownName(killer.winner || '') })}</div>
  <div class="meta">{ruleChips(killer).join(' · ')}</div>
  <ul class="results">
    {#each rows as p (p.name)}
      <li class:winner={p.name === killer.winner}>
        <span class="place">{p.placement}</span>
        <span class="who">
          <span class="swatch" style="{p.ring ? `outline: 3px ${p.ring.dash ? 'dashed' : 'solid'} ${p.ring.color}; outline-offset: 1px;` : ''}"><Avatar name={p.name || ''} color={p.color} size={100} /></span>
          <span class="name-crown">{#if p.name === killer.winner}<Crown />{/if}{shownName(p.name)}</span>
          <span class="number">#{p.number}</span>
        </span>
        <span class="lives">{p.lives > 0 ? '❤️'.repeat(p.lives) : '☠️'}</span>
      </li>
    {/each}
  </ul>
  {#if lastDarts.length}
    <div class="last">
      <span class="last-label">{t('Last turn, {name}', { name: shownName(killer.last_turn.player) })}</span>
      {#each lastDarts as d, i}
        <button type="button" class="dart-chip" onclick={() => (correctingIndex = i)}>{dartLabel(d)}</button>
      {/each}
    </div>
  {/if}
  <MatchAchievements matchId={killer.match_id} large />
  <div class="actions">
    <button class="btn" onclick={() => rematch(killer)}>{t('↻ Rematch')}</button>
    <button class="btn ghost" onclick={undo}>{t('↩ Undo')}</button>
    <button class="btn ghost" onclick={done}>{t('✓ Done')}</button>
  </div>
</div>

{#if correctingIndex != null}
  <DartCorrectModal dartIndex={correctingIndex} darts={lastDarts} onClose={() => (correctingIndex = null)}
                    endpoint="/api/killer/correct-last-dart" />
{/if}

<style>
  .finished { flex: 1; min-height: 0; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 1.4rem; padding: 1.5rem 2rem; }
  .heading { font-size: clamp(2rem, 5vw, 4.2rem); font-weight: 800; color: var(--green); text-align: center; }
  .meta { color: var(--muted); font-size: clamp(0.8rem, 1.3vw, 1.2rem); margin-top: -1rem; }
  .results { list-style: none; padding: 0; width: min(36rem, 90vw); max-height: 42vh; overflow-y: auto; }
  .results li {
    display: grid; grid-template-columns: 2.5rem 1fr auto; align-items: center; gap: 1rem;
    padding: 0.6rem 1.2rem; margin-top: 0.6rem; border-radius: 16px;
    background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); font-size: clamp(1.1rem, 2.2vw, 1.9rem);
  }
  .results li.winner { border-color: color-mix(in srgb, var(--green) 55%, transparent); }
  .place { color: var(--muted); font-weight: 700; }
  .who { display: flex; align-items: center; gap: 0.7em; }
  .name-crown { position: relative; display: inline-block; }
  .swatch { width: 1.5em; height: 1.5em; border-radius: 50%; flex-shrink: 0; align-self: center;  overflow: visible; }
  .number { color: var(--muted); font-size: 0.7em; }
  .last { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; justify-content: center; }
  .last-label { color: var(--muted); font-size: clamp(0.85rem, 1.4vw, 1.3rem); }
  .dart-chip { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 10px; padding: 0.4rem 1rem; font-family: inherit; font-size: clamp(1rem, 1.8vw, 1.6rem); font-weight: 700; color: var(--text); cursor: pointer; }
  .dart-chip:hover { border-color: var(--accent); }
  .actions { display: flex; gap: 1vw; flex-wrap: wrap; justify-content: center; }
  .btn { background: #166534; color: #fff; border: none; border-radius: 999px; padding: 0.75rem 2rem; font-size: clamp(1rem, 1.5vw, 1.6rem); font-weight: 600; cursor: pointer; transition: border-color 0.15s, color 0.15s, background 0.15s; }
  .btn:hover { background: #15803d; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border: 1px solid var(--glass-border); box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.2); }
  .btn.ghost:hover { background: var(--glass); border-color: var(--accent); color: var(--text); }
  .swatch :global(svg) { width: 100%; height: 100%; }
</style>
