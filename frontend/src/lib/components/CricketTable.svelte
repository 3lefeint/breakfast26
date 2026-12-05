<script>
  // The Cricket table: the numbers as rows, a column per player or team with its marks, the points below. With two
  // sides the number column sits in the middle, the sides left and right of it; with more, the numbers come first. A
  // number every side has closed is greyed out. `highlight`: the index of the side that is up. `fit`: the
  // rows get as high as the box around the table allows (a size container), so nothing has to be scrolled.
  import { t } from '../i18n.js';
  import { shownName } from '../util.js';
  import { numberLabel } from '../cricket.js';
  import CricketMark from './CricketMark.svelte';

  let { c, highlight = null, scores = true, fit = false } = $props();

  let sides = $derived(c?.sides || []);
  let two = $derived(sides.length === 2);
  let closed = $derived(new Set(c?.closed_by_all || []));
  let columns = $derived(two ? [0, 'n', 1] : ['n', ...sides.map((_, i) => i)]);

  // The height of the table in em, from the row heights of `.fit` below.
  let heightEm = $derived(1.65 + (c?.legs > 1 ? 1 : 0) + (c?.numbers?.length || 0) * 1.4 + (scores && c?.variant !== 'no_score' ? 1.9 : 0));

  function sideName(s) {
    return s.players.map(shownName).join(' & ');
  }
</script>

<table class="ct" class:two class:fit style:--height-em={heightEm}>
  <thead>
    <tr>
      {#each columns as col}
        {#if col === 'n'}
          <th class="num-col"></th>
        {:else}
          <th class:up={col === highlight} class:won={sides[col].winner}>
            <span class="side-name">{sideName(sides[col])}</span>
            {#if c.legs > 1}<span class="legs">{t('{n} legs', { n: sides[col].legs_won })}</span>{/if}
          </th>
        {/if}
      {/each}
    </tr>
  </thead>
  <tbody>
    {#each c.numbers as n (n)}
      <tr class:closed={closed.has(n)}>
        {#each columns as col}
          {#if col === 'n'}
            <td class="num-col">{numberLabel(n)}</td>
          {:else}
            <td class="marks" class:up={col === highlight}><CricketMark marks={Math.min(3, sides[col].marks[String(n)] || 0)} /></td>
          {/if}
        {/each}
      </tr>
    {/each}
    {#if scores && c.variant !== 'no_score'}
      <tr class="points">
        {#each columns as col}
          {#if col === 'n'}
            <td class="num-col">{t('Pts')}</td>
          {:else}
            <td class:up={col === highlight}>{sides[col].points}</td>
          {/if}
        {/each}
      </tr>
    {/if}
  </tbody>
</table>

<style>
  .ct { width: 100%; border-collapse: separate; border-spacing: 0.3em 0.15em; table-layout: fixed; }
  th { font-weight: 700; color: var(--muted); text-align: center; padding: 0.2em 0.3em; overflow: hidden; }
  th.up { color: var(--green); }
  th.won { color: var(--yellow); }
  .side-name { display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .legs { display: block; font-size: 0.7em; font-weight: 600; }
  td { text-align: center; padding: 0.1em; border-radius: 8px; }
  td.marks { color: var(--text); }
  td.marks :global(.mark) { margin: 0 auto; }
  td.up { background: color-mix(in srgb, var(--green) 10%, transparent); }
  .num-col { width: 3.2em; font-weight: 900; color: var(--muted); }
  tr.closed td { opacity: 0.3; }
  .fit { font-size: min(clamp(0.85rem, 1.5vw, 1.9rem), calc(100cqh / var(--height-em))); line-height: 1.2; border-spacing: 0.3em 0.05em; }
  .fit th, .fit td { padding: 0.05em 0.3em; }
  .fit td.marks :global(.mark) { width: 1.25em; height: 1.25em; }
  tr.points td { font-weight: 800; font-size: 1.15em; padding-top: 0.3em; border-top: 1px solid var(--glass-border); border-radius: 0; }
</style>
