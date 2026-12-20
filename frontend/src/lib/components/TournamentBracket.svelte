<script>
  import { t } from '../i18n.js';
  // The bracket of a tournament: one column per round, a card per match with both players. The winner of
  // a match is marked, the match in play and the pairing that is next are outlined. A seat without a
  // player is a bye; a player who was absent gave a walkover.
  import { shownName } from '../util.js';
  import { roundName, legsLabel, isPickable } from '../tournament.js';

  // `editable`: the seats of the first round can be clicked (`onSeat(seat)`, `picked` is the one that is selected),
  // for the setup page. `onMatch({round, index})`: open pairings and walkovers that can be taken back can be
  // clicked; `selected` is the one that is chosen. `advance` (TV only): the winner of the result that waits already
  // sits in the next round; with `advance.animate` the winner's row lights up and the name moves into that seat.
  let { snap, editable = false, picked = null, onSeat = () => {}, onMatch = null, selected = null, advance = null } = $props();

  let rounds = $derived(snap?.rounds || []);
  let legs = $derived(snap?.config?.legs_by_round || []);
  let current = $derived(snap?.current || null);
  let next = $derived(snap?.next || null);
  let pending = $derived(snap?.pending || null);

  function kind(r, i) {
    if (current && current.round === r && current.index === i) return 'live';
    if (!current && next && next.round === r && next.index === i) return 'next';
    return '';
  }

  // The winner as far as the bracket knows: a recorded one, or the one whose match is won and waits.
  function winnerOf(r, i, m) {
    if (m.winner) return m.winner;
    return pending && pending.round === r && pending.index === i ? pending.winner : null;
  }

  // The seat in the next round the pending winner moves to: match i of round r feeds side i % 2 of match i / 2.
  function arrives(r, i, side) {
    return !!(advance && pending && pending.round === r - 1 && Math.floor(pending.index / 2) === i
      && pending.index % 2 === side);
  }

  function legsOf(m, name) {
    return m.legs && m.legs[name] != null ? m.legs[name] : '';
  }
</script>

<div class="bracket">
  {#each rounds as matches, r (r)}
    <div class="round">
      <div class="round-title">{roundName(r, rounds.length)}<span class="legs">{legsLabel(legs[r] || 1)}</span></div>
      <div class="matches">
        {#each matches as m, i (i)}
          {@const win = winnerOf(r, i, m)}
          {@const pickable = !!onMatch && isPickable(snap, r, i)}
          <div class="match {kind(r, i)}" class:bye={m.bye} class:pickable
               class:selected={selected && selected.round === r && selected.index === i}
               role={pickable ? 'button' : undefined} tabindex={pickable ? 0 : undefined}
               onclick={() => pickable && onMatch({ round: r, index: i })}
               onkeydown={(e) => pickable && (e.key === 'Enter' || e.key === ' ') && onMatch({ round: r, index: i })}>
            {#each [m.a, m.b] as seated, side}
              {@const moved = !seated && arrives(r, i, side)}
              {@const name = moved ? pending.winner : seated}
              {#if editable && r === 0}
                <button type="button" class="seat clickable" class:picked={picked === 2 * i + side} class:empty={!name}
                        onclick={() => onSeat(2 * i + side)}>
                  <span class="name">{name ? shownName(name) : t('Bye')}</span>
                </button>
              {:else}
                <div class="seat" class:winner={win && name === win} class:lost={win && name && name !== win} class:empty={!name}
                     class:glow={advance?.animate && win && name === win && pending?.round === r && pending?.index === i}
                     class:arrived={moved} class:fly={moved && advance?.animate}>
                  <span class="name">{#if name}{shownName(name)}{:else if m.bye || r === 0}{t('Bye')}{:else}…{/if}</span>
                  {#if name && m.walkover === name}
                    <span class="absent">{t('absent')}</span>
                  {:else if name && m.walkover}
                    <span class="absent">{t('Walkover')}</span>
                  {:else}
                    <span class="score">{name ? legsOf(m, name) : ''}</span>
                  {/if}
                </div>
              {/if}
            {/each}
          </div>
        {/each}
      </div>
    </div>
  {/each}
</div>

<style>
  .bracket { display: flex; gap: clamp(0.8rem, 2vw, 2.5rem); align-items: stretch; overflow-x: auto; padding: 0.3rem 0.1rem 0.6rem; }
  .round { display: flex; flex-direction: column; min-width: clamp(9rem, 16vw, 15rem); flex: 1 1 0; }
  .round-title { font-size: 0.8rem; color: var(--muted); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.6rem; display: flex; flex-direction: column; gap: 0.1rem; }
  .legs { font-size: 0.72rem; letter-spacing: normal; text-transform: none; font-weight: 400; }
  .matches { flex: 1; display: flex; flex-direction: column; justify-content: space-around; gap: 0.6rem; }
  .match {
    border-radius: 12px; overflow: hidden; background: var(--glass); border: 1px solid var(--glass-border);
    box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  }
  .match.live { border-color: var(--green); box-shadow: 0 0 0 1px var(--green), var(--glass-shadow); }
  .match.next { border-color: var(--accent); box-shadow: 0 0 0 1px var(--accent), var(--glass-shadow); }
  .match.bye { opacity: 0.6; }
  .match.pickable { cursor: pointer; }
  .match.pickable:hover { border-color: var(--accent); }
  .match.selected { border-color: var(--yellow); box-shadow: 0 0 0 1px var(--yellow), var(--glass-shadow); }
  .seat { display: flex; justify-content: space-between; gap: 0.8rem; padding: 0.45rem 0.8rem; font-size: clamp(0.85rem, 1.3vw, 1.3rem); width: 100%; box-sizing: border-box; background: none; border: none; color: inherit; font-family: inherit; text-align: left; }
  .seat.clickable { cursor: pointer; }
  .seat.clickable:hover { background: color-mix(in srgb, var(--accent) 12%, transparent); }
  .seat.picked { color: var(--yellow); background: color-mix(in srgb, var(--yellow) 14%, transparent); }
  .seat + .seat { border-top: 1px solid var(--glass-border); }
  .seat.winner { color: var(--green); font-weight: 700; background: color-mix(in srgb, var(--green) 10%, transparent); }
  .seat.lost { color: var(--muted); }
  .seat.empty { color: var(--muted); font-style: italic; }
  .seat.lost { transition: color 0.6s, opacity 0.6s; }
  .seat.glow { animation: glow 1.2s ease-out; }
  .seat.arrived { color: var(--green); font-weight: 700; }
  .seat.fly .name { display: inline-block; animation: fly 1s 0.4s ease-out backwards; }
  @keyframes glow {
    0% { background: color-mix(in srgb, var(--green) 10%, transparent); }
    35% { background: color-mix(in srgb, var(--green) 45%, transparent); }
    100% { background: color-mix(in srgb, var(--green) 10%, transparent); }
  }
  @keyframes fly {
    from { transform: translateX(-120%); opacity: 0; }
    to { transform: none; opacity: 1; }
  }
  .name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .score { font-weight: 700; min-width: 1ch; text-align: right; }
  .absent { font-size: 0.75em; color: var(--muted); font-style: italic; white-space: nowrap; align-self: center; }
</style>
