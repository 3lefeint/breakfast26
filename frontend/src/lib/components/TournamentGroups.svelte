<script>
  import { t } from '../i18n.js';
  // The groups of a tournament: per group its table (matches, wins, losses, legs, leg difference, average) with the
  // places that move on marked, and below it the matches of the group with their results. The match in play and the
  // one that is next are outlined. A deciding leg between players who are level on everything is listed after the
  // matches with all its players (those who were absent struck through). While the tournament runs, an open match or a walkover that can still be taken back
  // can be clicked (`onMatch({group, index})`, `selected` is the one chosen). `editable` (setup page): the players are
  // listed without a table and two of them are swapped by clicking one and then the other (`onPlayer(group, index)`,
  // `picked` is the one selected as {group, index}).
  import { shownName } from '../util.js';
  import { groupName, legsLabel, isPickable, sameMatch } from '../tournament.js';

  let { snap, onMatch = null, selected = null, editable = false, picked = null, onPlayer = () => {}, tv = false } = $props();

  let groups = $derived(snap?.groups || []);
  let advance = $derived(snap?.config?.advance || 1);
  let decided = $derived(snap?.stage === 'knockout');
  let current = $derived(snap?.current || null);
  let next = $derived(snap?.next || null);
  let pending = $derived(snap?.pending || null);

  function kind(key) {
    if (sameMatch(current, key)) return 'live';
    if (!current && sameMatch(next, key)) return 'next';
    return '';
  }

  // The winner as far as the table knows: a recorded one, or the one whose match is won and waits.
  function winnerOf(key, m) {
    return m.winner || (pending && sameMatch(pending, key) ? pending.winner : null);
  }

  function result(m) {
    if (!m.legs) return '';
    return `${m.legs[m.a] ?? 0}:${m.legs[m.b] ?? 0}`;
  }
</script>

<div class="groups" class:tv>
  {#each groups as group, g (g)}
    <div class="group">
      <div class="group-title">{groupName(g)}{#if snap?.config?.group_legs}<span class="legs">{legsLabel(snap.config.group_legs)}</span>{/if}</div>
      {#if editable}
        <ul class="players">
          {#each group.players as name, k (name)}
            <li>
              <button type="button" class="seat" class:picked={picked && picked.group === g && picked.index === k}
                      onclick={() => onPlayer(g, k)}>{shownName(name)}</button>
            </li>
          {/each}
        </ul>
      {:else}
        <table>
          <thead>
            <tr>
              <th class="pos"></th><th class="who"></th>
              <th title={t('Matches')}>{t('M')}</th><th title={t('Won')}>{t('W')}</th><th title={t('Lost')}>{t('L')}</th>
              <th>{t('Legs')}</th><th>+/−</th><th>{t('Avg')}</th>
            </tr>
          </thead>
          <tbody>
            {#each group.table as row, k (row.name)}
              <tr class:through={k < advance} class:qualified={decided && k < advance}>
                <td class="pos">{k + 1}</td>
                <td class="who">{shownName(row.name)}</td>
                <td>{row.played}</td><td>{row.won}</td><td>{row.lost}</td>
                <td>{row.legs_for}:{row.legs_against}</td>
                <td>{row.diff > 0 ? `+${row.diff}` : row.diff}</td>
                <td>{row.avg3 ? row.avg3.toFixed(1) : '—'}</td>
              </tr>
            {/each}
          </tbody>
        </table>
        {#if group.matches.length}
          <div class="matches">
            {#each group.matches as m, i (i)}
              {@const key = { group: g, index: i }}
              {@const win = winnerOf(key, m)}
              {@const pickable = !!onMatch && isPickable(snap, key)}
              <!-- svelte-ignore a11y_no_noninteractive_tabindex: the row is a button whenever it takes the focus -->
              <div class="match {kind(key)}" class:decider={m.decider} class:pickable class:selected={sameMatch(selected, key)}
                   role={pickable ? 'button' : undefined} tabindex={pickable ? 0 : undefined}
                   onclick={() => pickable && onMatch(key)}
                   onkeydown={(e) => pickable && (e.key === 'Enter' || e.key === ' ') && onMatch(key)}>
                {#if m.decider}
                  <span class="res">{t('Deciding leg')}</span>
                  <span class="names">
                    {#each m.players as name, k (name)}{#if k} · {/if}<span class:winner={win === name} class:lost={win && win !== name}>{shownName(name)}</span>{/each}
                    {#each m.out || [] as name (name)} · <s class="lost">{shownName(name)}</s>{/each}
                  </span>
                {:else}
                  <span class="side" class:winner={win === m.a} class:lost={win && win !== m.a}>{shownName(m.a)}</span>
                  <span class="res">{#if m.walkover}{t('Walkover')}{:else}{result(m) || '–'}{/if}</span>
                  <span class="side right" class:winner={win === m.b} class:lost={win && win !== m.b}>{shownName(m.b)}</span>
                {/if}
              </div>
            {/each}
          </div>
        {/if}
      {/if}
    </div>
  {/each}
</div>

<style>
  .groups { display: grid; grid-template-columns: repeat(auto-fill, minmax(16rem, 1fr)); gap: 1rem; }
  .groups.tv { grid-template-columns: repeat(auto-fit, minmax(clamp(16rem, 24vw, 30rem), 1fr)); gap: 1.2vw; }
  .group { border-radius: 12px; background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); padding: 0.7rem 0.8rem; min-width: 0; }
  .group-title { font-size: 0.8rem; color: var(--muted); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.5rem; display: flex; justify-content: space-between; gap: 0.6rem; }
  .legs { font-size: 0.72rem; letter-spacing: normal; text-transform: none; font-weight: 400; }
  table { width: 100%; border-collapse: collapse; font-size: 0.85rem; }
  .tv table { font-size: clamp(0.85rem, 1.2vw, 1.25rem); }
  th { color: var(--muted); font-weight: 600; font-size: 0.75em; text-align: right; padding: 0.2rem 0.3rem; }
  td { text-align: right; padding: 0.3rem; border-top: 1px solid var(--glass-border); font-variant-numeric: tabular-nums; }
  .pos { text-align: left; color: var(--muted); width: 1.4rem; }
  .who { text-align: left; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 9rem; }
  tr.through .pos { color: var(--accent); font-weight: 700; }
  tr.qualified td { color: var(--green); font-weight: 700; }
  tr.qualified .pos { color: var(--green); }
  .matches { display: flex; flex-direction: column; gap: 0.25rem; margin-top: 0.6rem; }
  .match { display: grid; grid-template-columns: 1fr auto 1fr; gap: 0.5rem; align-items: center; padding: 0.25rem 0.45rem; border-radius: 8px; border: 1px solid transparent; font-size: 0.8rem; }
  .tv .match { font-size: clamp(0.8rem, 1vw, 1.1rem); }
  .match.live { border-color: var(--green); }
  .match.next { border-color: var(--accent); }
  .match.pickable { cursor: pointer; }
  .match.pickable:hover { border-color: var(--accent); }
  .match.selected { border-color: var(--yellow); }
  .side { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .side.right { text-align: right; }
  .side.winner, .names .winner { color: var(--green); font-weight: 700; }
  .side.lost, .names .lost { color: var(--muted); }
  .match.decider { grid-template-columns: auto 1fr; border-top: 1px dashed var(--glass-border); }
  .names { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .res { color: var(--muted); font-variant-numeric: tabular-nums; font-size: 0.9em; }
  .players { list-style: none; margin: 0; padding: 0; }
  .players li + li { border-top: 1px solid var(--glass-border); }
  .seat { width: 100%; background: none; border: none; color: inherit; font-family: inherit; font-size: 0.9rem; text-align: left; padding: 0.4rem 0.3rem; cursor: pointer; }
  .seat:hover { background: color-mix(in srgb, var(--accent) 12%, transparent); }
  .seat.picked { color: var(--yellow); background: color-mix(in srgb, var(--yellow) 14%, transparent); }
</style>
