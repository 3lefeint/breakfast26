<script>
  // The Play page: the games and the training drills as glass cards, in two sections. The
  // navigation to Players, Stats, Board and Settings and the link to the TV live in the shell.
  import { fly } from 'svelte/transition';
  import Icon from '../../lib/components/Icon.svelte';
  import { t } from '../../lib/i18n.js';
  import { tournament } from '../../lib/stores/tournament.js';

  // A paused tournament gets its own card to go back to it.
  let resumeCard = $derived($tournament?.paused?.length && !$tournament?.active
    ? [{ href: '#tournament', icon: 'trophy', label: t('Resume tournament') }] : []);

  const SECTIONS = [
    { title: t('Multiplayer'), columns: 3, cards: [
      { href: '#x01', icon: 'x01', label: t('X01') },
      { href: '#tournament', icon: 'trophy', label: t('Tournament') },
      { href: '#elimination', icon: 'elimination', label: t('Elimination') },
      { href: '#target-battle', icon: 'target-battle', label: t('Target Battle') },
      { href: '#killer', icon: 'killer', label: t('Killer') },
      { href: '#cricket', icon: 'cricket', label: t('Cricket') },
      { href: '#voice', icon: 'headset', label: t('Voice chat') },
    ] },
    { title: t('Singleplayer'), columns: 3, cards: [
      { href: '#field-training', icon: 'field-training', label: t('Field Training') },
      { href: '#warm-up', icon: 'warm-up', label: t('Warm-up') },
      { href: '#black-belt', icon: 'black-belt', label: t('Black Belt') },
      { href: '#checkout-trainer', icon: 'checkout', label: t('Checkout Trainer') },
    ] },
  ];
</script>

{#each SECTIONS as section, s (section.title)}
  <h2>{section.title}</h2>
  <div class="grid" style="--columns: {section.columns}">
    {#each s === 0 ? [...resumeCard, ...section.cards] : section.cards as card, i (card.label)}
      <a class="card" href={card.href} in:fly={{ y: 14, duration: 320, delay: (s * 3 + i) * 55 }}>
        <span class="icon-tile"><Icon name={card.icon} size={52} stroke={1.5} /></span>
        <span class="label">{card.label}</span>
      </a>
    {/each}
  </div>
{/each}

<style>
  h2 { font-size: 2.1rem; font-weight: 800; letter-spacing: -0.01em; margin: 0 0 1rem; }
  h2:not(:first-of-type) { margin-top: 2rem; }

  .grid { display: grid; grid-template-columns: repeat(var(--columns), 1fr); gap: 1.25rem; }
  .grid[style*="--columns: 2"] .card, .grid[style*="--columns: 3"] .card { min-height: 12.5rem; }
  .card {
    position: relative; display: flex; flex-direction: column; min-height: 14rem;
    padding: 1.25rem 1.4rem; border-radius: 16px; text-decoration: none; color: var(--text);
    background: var(--glass); border: 1px solid var(--glass-border);
    backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
    box-shadow: var(--glass-shadow);
    transition: border-color 0.2s, background 0.2s, transform 0.2s, box-shadow 0.2s;
  }
  .card:hover, .card:focus-visible {
    border-color: var(--accent); background: var(--glass-strong); transform: translateY(-3px); outline: none;
    box-shadow: var(--glass-shadow), 0 0 0 1px var(--accent), 0 18px 40px -14px color-mix(in srgb, var(--accent) 55%, transparent);
  }
  .icon-tile {
    display: flex; align-items: center; justify-content: center; width: 6.4rem; height: 6.4rem; margin-bottom: 1.1rem;
    border-radius: 12px; color: var(--accent);
    background: color-mix(in srgb, var(--accent) 16%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent) 25%, transparent);
  }
  .label { font-size: 1.9rem; font-weight: 700; letter-spacing: -0.01em; }

  @media (max-width: 900px) {
    .grid { grid-template-columns: repeat(2, 1fr); }
  }
  @media (max-width: 560px) {
    .grid { grid-template-columns: 1fr; }
    .card, .grid[style*="--columns: 2"] .card { min-height: 9rem; }
    .icon-tile { width: 4.5rem; height: 4.5rem; }
  }
</style>
