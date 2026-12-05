<script>
  // The options a turn game shares (breakfast/turn_match.py): legs to win, the bull-off or a random order, and teams.
  // Teams off is 0; on, 2 to MAX_TEAMS teams of equal size.
  import { t } from '../i18n.js';
  import Toggle from './Toggle.svelte';
  import { MAX_TEAMS } from '../teams.js';

  let { legs = $bindable(1), bullOff = $bindable(true), randomOrder = $bindable(false), teamCount = $bindable(0),
        maxLegs = 25, teams = true } = $props();

  $effect(() => { if (bullOff) randomOrder = false; });
  $effect(() => { if (randomOrder) bullOff = false; });
</script>

<div class="option-row">
  <span class="label">{t('Legs to win')}</span>
  <div class="counter">
    <button class="btn-counter" onclick={() => (legs = Math.max(1, legs - 1))}>−</button>
    <span class="counter-val">{legs}</span>
    <button class="btn-counter" onclick={() => (legs = Math.min(maxLegs, legs + 1))}>+</button>
  </div>
</div>

{#if teams}
  <div class="option-row">
    <span class="label">{t('Teams')}</span>
    <div class="seg">
      {#each [0, 2, 3, 4].filter((n) => n <= MAX_TEAMS) as n (n)}
        <button type="button" class="seg-btn" class:active={teamCount === n} onclick={() => (teamCount = n)}>{n === 0 ? t('Off') : n}</button>
      {/each}
    </div>
  </div>
{/if}

<Toggle bind:checked={bullOff} label={t('Bull-Off')} />
<Toggle bind:checked={randomOrder} label={t('Random order')} />

<style>
  .option-row { display: flex; align-items: center; gap: 0.75rem; margin-bottom: 1rem; flex-wrap: wrap; }
  .option-row .label { font-size: 0.9rem; color: var(--muted); min-width: 8rem; }
  .counter { display: flex; align-items: center; gap: 0.5rem; }
  .counter-val { font-size: 1.15rem; font-weight: 700; min-width: 1.4rem; text-align: center; }
  .btn-counter { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 8px; min-width: 1.5rem; height: 1.5rem; padding: 0 0.3rem; cursor: pointer; font-size: 0.95rem; line-height: 1; display: flex; align-items: center; justify-content: center; }
  .btn-counter:hover { border-color: var(--accent); }
  .seg { display: flex; gap: 0.4rem; }
  .seg-btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--muted); border-radius: 20px; padding: 0.3rem 0.9rem; font-family: inherit; font-size: 0.85rem; cursor: pointer; }
  .seg-btn:hover { border-color: var(--accent); color: var(--text); }
  .seg-btn.active { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); font-weight: 700; }
</style>
