<script>
  import { t } from '../i18n.js';
  // What can be done with the match chosen in the bracket of a running tournament: start it (between matches),
  // give a walkover for an absent player, or take a walkover back. `onclose` is called when it is done.
  import { shownName } from '../util.js';
  import { roundName, nextMatch, giveWalkover, undoWalkover } from '../tournament.js';

  let { snap, pick, onclose = () => {}, tv = false } = $props();

  let match = $derived(snap?.rounds?.[pick.round]?.[pick.index] || null);
  let rounds = $derived(snap?.rounds?.length || 0);
  let canStart = $derived(snap && (snap.phase === 'idle' || snap.phase === 'pending')
    && (snap.open || []).some((m) => m.round === pick.round && m.index === pick.index));
  let isOpen = $derived(match && match.a && match.b && !match.winner);

  async function start() {
    if (await nextMatch(pick)) onclose();
  }
  async function walkover(absent) {
    if (await giveWalkover(pick.round, pick.index, absent)) onclose();
  }
  async function undo() {
    if (await undoWalkover(pick.round, pick.index)) onclose();
  }
</script>

{#if match}
  <div class="panel" class:tv>
    <span class="title">{roundName(pick.round, rounds, pick.index)}: {shownName(match.a || '')} – {shownName(match.b || '')}</span>
    {#if isOpen}
      {#if canStart}
        <button class="btn" onclick={start}>{t('Start this match')}</button>
      {/if}
      <button class="btn ghost" onclick={() => walkover(match.a)}>{t('{name} is absent', { name: shownName(match.a) })}</button>
      <button class="btn ghost" onclick={() => walkover(match.b)}>{t('{name} is absent', { name: shownName(match.b) })}</button>
    {:else if match.walkover}
      <button class="btn ghost" onclick={undo}>{t('Undo walkover')}</button>
    {/if}
    <button class="btn ghost" onclick={onclose}>{t('Close')}</button>
  </div>
{/if}

<style>
  .panel { display: flex; align-items: center; gap: 0.6rem; flex-wrap: wrap; justify-content: center; padding: 0.6rem 0.8rem; border-radius: 14px; background: var(--glass); border: 1px solid var(--yellow); }
  .title { font-weight: 700; margin-right: 0.4rem; }
  .panel.tv .title { font-size: clamp(1rem, 1.6vw, 1.5rem); }
  .btn { background: #166534; color: #fff; border: none; border-radius: 999px; padding: 0.6rem 1.3rem; font-size: 0.95rem; font-weight: 600; cursor: pointer; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border: 1px solid var(--glass-border); }
  .btn.ghost:hover { border-color: var(--accent); color: var(--text); }
</style>
