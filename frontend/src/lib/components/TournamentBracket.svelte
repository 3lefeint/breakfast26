<script>
  import { t } from '../i18n.js';
  // The bracket of a tournament: one column per round, a card per match with both players. The winner of
  // a match is marked, the match in play and the pairing that is next are outlined. A seat without a
  // player is a bye; a player who was absent gave a walkover. Lines lead from each match to the one its winner plays
  // next. The third-place match (the second match of the last round) sits below the final; dashed lines lead to it
  // from the semi-finals, whose losers play it. After a semi-final walkover there is no such match: the loser of the
  // other semi-final takes 3rd, shown as a plain 3rd-place box without lines. With prize money the amounts at stake stand
  // below the final and the third-place match, and after the tournament next to the players who won them. During a group
  // stage the seats of the first round are still empty and named by the group place that will sit there (`snap.seeds`).
  import { onDestroy, tick } from 'svelte';
  import { shownName } from '../util.js';
  import { roundName, legsLabel, legsToWin, isPickable, money, seedLabel } from '../tournament.js';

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
  let prizes = $derived(snap?.prizes || null);
  let currency = $derived(snap?.config?.prize?.currency || '');
  let finished = $derived(snap?.status === 'finished');
  let seeds = $derived(snap?.stage === 'groups' ? snap?.seeds || null : null);
  const PLACE = [() => t('1st'), () => t('2nd'), () => t('3rd')];

  let lastRound = $derived(rounds.length - 1);
  let third = $derived(rounds.length >= 2 && rounds[lastRound].length === 2 ? rounds[lastRound][1] : null);
  let thirdDirect = $derived(!!third && rounds[lastRound - 1].some((m) => m.walkover));

  // The lines between the matches, measured from the cards: from the right edge of a match to the left edge of the
  // match its winner plays next. A dashed line branches off where the semi-finals meet before the final and leads
  // down to the third-place match. `extra`: room below the rounds for the third-place match, which hangs below the
  // final without moving it off the middle.
  let root = $state(null);
  const cards = new Map();
  let lines = $state([]);
  let area = $state({ w: 0, h: 0 });
  let extra = $state(0);
  let thirdBox = $state(null);
  const observer = typeof ResizeObserver !== 'undefined' ? new ResizeObserver(() => measure()) : null;

  function card(node, key) {
    cards.set(key, node);
    observer?.observe(node);
    return {
      destroy() {
        observer?.unobserve(node);
        if (cards.get(key) === node) cards.delete(key);
      },
    };
  }

  function measure() {
    if (!root) return;
    const base = root.getBoundingClientRect();
    const box = (r, i) => {
      const el = cards.get(`${r}:${i}`);
      if (!el) return null;
      const b = el.getBoundingClientRect();
      return { l: b.left - base.left + root.scrollLeft, r: b.right - base.left + root.scrollLeft,
               y: b.top - base.top + root.scrollTop + b.height / 2 };
    };
    const found = [];
    const link = (from, to, dashed, share) => {
      if (!from || !to) return;
      const x = from.r + (to.l - from.r) * share;
      found.push({ d: `M${from.r} ${from.y}H${x}V${to.y}H${to.l}`, dashed });
    };
    rounds.forEach((matches, r) => {
      if (r === lastRound) return;
      matches.forEach((_, i) => link(box(r, i), box(r + 1, Math.floor(i / 2)), false, 0.5));
    });
    const semi = box(lastRound - 1, 0), final = box(lastRound, 0), place3 = box(lastRound, 1);
    if (third && !thirdDirect && semi && final && place3) {
      const x = semi.r + (final.l - semi.r) * 0.5;
      found.push({ d: `M${x} ${final.y}V${place3.y}H${place3.l}`, dashed: true });
    }
    lines = found;
    // The drawing covers the cards, measured from them: the scroll size would include the drawing itself and keep it
    // (and a scroll bar) at an old, larger size after the window got smaller.
    let w = 0, h = 0;
    for (const el of cards.values()) {
      const b = el.getBoundingClientRect();
      w = Math.max(w, b.right - base.left + root.scrollLeft);
      h = Math.max(h, b.bottom - base.top + root.scrollTop);
    }
    const first = root.querySelector('.round');
    extra = third && thirdBox && first
      ? Math.max(0, Math.ceil(thirdBox.getBoundingClientRect().bottom - first.getBoundingClientRect().bottom)) : 0;
    area = { w: Math.ceil(w), h: Math.ceil(h) };
  }

  $effect(() => {
    void snap; void editable;
    tick().then(measure);
  });
  $effect(() => {
    if (root) observer?.observe(root);
  });
  onDestroy(() => observer?.disconnect());

  function prizeLine(i) {
    return paidPlaces(lastRound, i).map((p) => `${PLACE[p]()} ${money(prizes[p], currency)}`).join(' · ');
  }

  // The places a match pays: the final 1st and 2nd, the third-place match 3rd.
  function paidPlaces(r, i) {
    if (!prizes || r !== rounds.length - 1) return [];
    return (i === 0 ? [0, 1] : [2]).filter((p) => prizes[p] != null);
  }

  // The amount a player won in this match, after the tournament: the winner of the final 1st, its loser 2nd, the
  // winner of the third-place match 3rd.
  function wonAmount(r, i, m, name) {
    if (!finished || !name || !m.winner) return null;
    const place = paidPlaces(r, i).find((p) => (p === 1 ? name !== m.winner : name === m.winner));
    return place == null ? null : prizes[place];
  }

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

{#snippet matchCard(r, i, m)}
  {@const win = winnerOf(r, i, m)}
  {@const pickable = !!onMatch && isPickable(snap, { round: r, index: i })}
  <!-- svelte-ignore a11y_no_noninteractive_tabindex: the card is a button whenever it takes the focus -->
  <div class="match {kind(r, i)}" class:bye={m.bye} class:pickable use:card={`${r}:${i}`}
       class:selected={selected && selected.group == null && selected.round === r && selected.index === i}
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
          <span class="name">{#if name}{shownName(name)}{:else if r === 0 && seeds?.[2 * i + side]}{seedLabel(seeds[2 * i + side])}{:else if m.bye || r === 0}{t('Bye')}{:else}…{/if}</span>
          {#if name && m.walkover === name}
            <span class="absent">{t('absent')}</span>
          {:else if name && m.walkover}
            <span class="absent">{t('Walkover')}</span>
          {:else}
            <span class="score">
              {#if wonAmount(r, i, m, name) != null}<span class="won">{money(wonAmount(r, i, m, name), currency)}</span>{/if}
              {name ? legsOf(m, name) : ''}
            </span>
          {/if}
        </div>
      {/if}
    {/each}
  </div>
  <!-- once the match is decided after the tournament, the amounts stand next to the names instead -->
  {#if r === lastRound && prizeLine(i) && !(finished && m.winner)}<div class="prize">{prizeLine(i)}</div>{/if}
{/snippet}

<div class="bracket" bind:this={root} style:padding-bottom={extra ? `calc(3rem + ${extra}px)` : null}>
  <svg class="lines" width={area.w} height={area.h} aria-hidden="true">
    {#each lines as line, k (k)}
      <path d={line.d} class:dashed={line.dashed} />
    {/each}
  </svg>
  {#each rounds as matches, r (r)}
    <div class="round">
      <div class="round-title">{roundName(r, rounds.length)}<span class="legs">{legsLabel(legs[r] || 1)}</span></div>
      <div class="matches">
        {#if r === lastRound}
          <div class="final-slot">
            {@render matchCard(r, 0, matches[0])}
            {#if third}
              <div class="third" bind:this={thirdBox}>
                {#if thirdDirect}
                  <div class="round-title third-title">{t('3rd place')}<span class="legs">{t('Walkover in a semi-final')}</span></div>
                  <div class="match bye" use:card={`${r}:1`}>
                    <div class="seat" class:winner={third.winner} class:empty={!third.winner}>
                      <span class="name">{third.winner ? shownName(third.winner) : '…'}</span>
                      {#if finished && third.winner && prizes?.[2] != null}<span class="score"><span class="won">{money(prizes[2], currency)}</span></span>{/if}
                    </div>
                  </div>
                  {#if prizeLine(1) && !(finished && third.winner)}<div class="prize">{prizeLine(1)}</div>{/if}
                {:else}
                  <div class="round-title third-title">{roundName(r, rounds.length, 1)}<span class="legs">{legsLabel(legsToWin(legs, r, 1, rounds.length))}</span></div>
                  {@render matchCard(r, 1, third)}
                {/if}
              </div>
            {/if}
          </div>
        {:else}
          {#each matches as m, i (i)}
            <div class="slot">{@render matchCard(r, i, m)}</div>
          {/each}
        {/if}
      </div>
    </div>
  {/each}
</div>

<style>
  /* The padding gives the shadows of the cards room inside the scroll box (it clips them otherwise); the negative
     margin keeps the cards where they were. */
  .bracket { position: relative; display: flex; gap: clamp(1.4rem, 3vw, 3.5rem); align-items: stretch; overflow-x: auto; padding: 0.9rem 1rem 3rem; margin: -0.6rem -0.9rem -2.4rem; }
  .lines { position: absolute; left: 0; top: 0; pointer-events: none; overflow: visible; }
  .lines path { fill: none; stroke: color-mix(in srgb, var(--text) 30%, transparent); stroke-width: 1.5; }
  .lines path.dashed { stroke-dasharray: 5 5; }
  .slot, .final-slot { position: relative; z-index: 1; }
  .third { position: absolute; left: 0; right: 0; top: calc(100% + 1.2rem); }
  .third-title { margin-bottom: 0.4rem; }
  .prize { font-size: 0.8rem; font-weight: 700; color: var(--yellow); margin-top: 0.35rem; text-align: center; }
  .round { display: flex; flex-direction: column; min-width: clamp(9rem, 16vw, 15rem); flex: 1 1 0; }
  .round-title { font-size: 0.8rem; color: var(--muted); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 0.6rem; display: flex; flex-direction: column; gap: 0.1rem; }
  .won { font-weight: 700; color: var(--yellow); margin-right: 0.6rem; white-space: nowrap; }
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
