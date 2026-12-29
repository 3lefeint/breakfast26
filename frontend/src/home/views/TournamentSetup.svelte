<script>
  import { openTv } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // Tournament setup: the rules (base score, in and out mode, who throws first, legs to win per round), the
  // players, and the bracket itself. The players are drawn into the bracket as soon as there are two; a draw
  // is random, byes included. Two seats are swapped by clicking one and then the other, a bye is a seat
  // like any. Optional prize money: a pot, a currency (free text) and the split in percent over 1 to 3 paying places;
  // three places add a third-place match, which needs at least four players. Local state until Start is pressed.
  // Format "Groups + knockout": the players are drawn into a number of groups (3 to 6 players each), everyone plays
  // everyone in their group over the group legs, and 1 or 2 per group move on into the bracket, whose seats are
  // drawn as group places. Two players are swapped between the groups like two seats.
  import { players } from '../../lib/stores/players.js';
  import { apiJson } from '../../lib/api.js';
  import Toggle from '../../lib/components/Toggle.svelte';
  import NewPlayer from '../../lib/components/NewPlayer.svelte';
  import BotAdder from '../../lib/components/BotAdder.svelte';
  import { shownName } from '../../lib/util.js';
  import { START_SCORES, MODES, MAX_LEGS, MAX_ROUNDS_CHOICES, botStageName } from '../../lib/x01.js';
  import { roundName, roundsFor, previewSnap, drawSeats, startTournament, SPLIT_SUGGESTIONS, MIN_PLAYERS_THIRD,
    groupCounts, drawGroups, previewGroups } from '../../lib/tournament.js';
  import TournamentBracket from '../../lib/components/TournamentBracket.svelte';
  import TournamentGroups from '../../lib/components/TournamentGroups.svelte';

  let gamePlayers = $state([]);
  let bots = $state({});
  let startScore = $state(501);
  let inMode = $state('straight');
  let outMode = $state('double');
  let bullOff = $state(true);
  let autoNext = $state(true);
  let practice = $state(true);
  let maxRounds = $state(null);
  let legsByRound = $state([1]);
  let seats = $state(null);
  let picked = $state(null);
  let prizeOn = $state(false);
  let pot = $state(null);
  let currency = $state('CHF');
  let places = $state(2);
  let split = $state([...SPLIT_SUGGESTIONS[2]]);
  let thirdDropped = $state(false);
  let format = $state('knockout');       // 'knockout' or 'groups'
  let groupCount = $state(null);
  let advance = $state(2);
  let groupLegs = $state(1);
  let groups = $state(null);             // the names per group, as drawn and swapped
  let seeds = $state(null);              // the bracket seats as group places
  let pickedPlayer = $state(null);       // {group, index}

  let counts = $derived(groupCounts(gamePlayers.length));
  let grouped = $derived(format === 'groups');
  // The players who play the bracket: all of them, or those who move on from the groups.
  let bracketPlayers = $derived(grouped ? (groupCount || 0) * advance : gamePlayers.length);

  const PLACE = [() => t('1st'), () => t('2nd'), () => t('3rd')];
  const PLACES_LABEL = { 1: () => t('Winner only'), 2: () => t('1st and 2nd'), 3: () => t('1st to 3rd') };

  function setPlaces(n) {
    places = n;
    split = [...SPLIT_SUGGESTIONS[n]];
    thirdDropped = false;
  }
  // Too few players for a third-place match: only 1st and 2nd pay, and the split has to be set again.
  $effect(() => {
    if (places === 3 && bracketPlayers < MIN_PLAYERS_THIRD) {
      setPlaces(2);
      thirdDropped = true;
    }
  });
  function setPot(e) {
    const n = parseInt(e.target.value, 10);
    pot = Number.isFinite(n) && n >= 1 ? n : null;
  }
  function setShare(k, e) {
    const n = parseInt(e.target.value, 10);
    split[k] = Number.isFinite(n) ? Math.max(0, Math.min(100, n)) : 0;
  }
  let splitSum = $derived(split.reduce((a, b) => a + b, 0));
  let prizeValid = $derived(!prizeOn || (pot >= 1 && split.every((p) => p >= 1) && splitSum === 100));
  let prize = $derived(prizeOn && prizeValid ? { pot, currency: currency.trim(), split: [...split] } : null);

  const MODE_LABEL = { straight: () => t('Straight'), double: () => t('Double'), master: () => t('Master') };

  let rounds = $derived(roundsFor(Math.max(2, bracketPlayers)));
  $effect(() => {
    if (legsByRound.length !== rounds) {
      legsByRound = Array.from({ length: rounds }, (_, i) => legsByRound[i] ?? 1);
    }
  });

  // The suggested number of groups: about four players each.
  function suggestedCount() {
    if (!counts.length) return null;
    return counts.reduce((best, g) => (Math.abs(gamePlayers.length / g - 4) < Math.abs(gamePlayers.length / best - 4) ? g : best));
  }

  // Every change of the players (or of the groups) draws the bracket again.
  async function redraw() {
    picked = null;
    pickedPlayer = null;
    if (grouped) {
      if (!counts.includes(groupCount)) groupCount = suggestedCount();
      if (groupCount === 1) advance = 2;
      if (!groupCount) { groups = null; seeds = null; return; }
      const result = await drawGroups(gamePlayers, groupCount, advance);
      if (result) { groups = result.groups; seeds = result.seeds; }
      return;
    }
    if (gamePlayers.length < 2) { seats = null; return; }
    const result = await drawSeats(gamePlayers);
    if (result) seats = result;
  }

  function setFormat(f) { format = f; redraw(); }
  function setGroupCount(g) { groupCount = g; redraw(); }
  function setAdvance(n) { advance = n; redraw(); }

  // Click a player, then another one: they swap places, also between groups.
  function pickPlayer(g, k) {
    if (!pickedPlayer) { pickedPlayer = { group: g, index: k }; return; }
    const p = pickedPlayer;
    if (p.group !== g || p.index !== k) [groups[p.group][p.index], groups[g][k]] = [groups[g][k], groups[p.group][p.index]];
    pickedPlayer = null;
  }

  function toggle(name) {
    const idx = gamePlayers.indexOf(name);
    if (idx >= 0) gamePlayers.splice(idx, 1);
    else gamePlayers.push(name);
    redraw();
  }
  function removeFromGame(i) {
    delete bots[gamePlayers[i]];
    gamePlayers.splice(i, 1);
    redraw();
  }

  function added(name) { if (!gamePlayers.includes(name)) { gamePlayers.push(name); redraw(); } }

  function setScore(e) {
    const n = parseInt(e.target.value, 10);
    if (Number.isFinite(n)) startScore = Math.max(2, Math.min(1501, n));
  }

  // Click a seat, then another one: they swap places.
  function pick(i) {
    if (picked == null) { picked = i; return; }
    if (picked !== i) [seats[picked], seats[i]] = [seats[i], seats[picked]];
    picked = null;
  }

  let preview = $derived(grouped
    ? (groups && seeds ? previewGroups(groups, seeds, legsByRound, groupLegs, prize) : null)
    : (seats ? previewSnap(seats, legsByRound, prize) : null));
  let valid = $derived(grouped
    ? !!groups && !!seeds && counts.includes(groupCount)
      && groups.reduce((n, g) => n + g.length, 0) === gamePlayers.length
    : !!seats && seats.every((_, i) => i % 2 || seats[i] || seats[i + 1]));

  async function start() {
    if (!valid || !prizeValid) return;
    const common = { start: startScore, in_mode: inMode, out_mode: outMode, bull_off: bullOff, max_rounds: maxRounds,
                     legs_by_round: legsByRound, bots, auto_next: autoNext, practice, prize };
    const ok = await startTournament(grouped ? { ...common, groups, seeds, advance, group_legs: groupLegs }
      : { ...common, seats });
    if (ok) openTv();
  }
</script>

<div class="section">
  <div class="top">
    <div class="left">
      <div class="option-row">
        <span class="label">{t('Base Score')}</span>
        <div class="seg">
          {#each START_SCORES as s (s)}
            <button type="button" class="seg-btn" class:active={startScore === s} onclick={() => (startScore = s)}>{s}</button>
          {/each}
          <input class="score-input" type="number" min="2" max="1501" value={startScore} onchange={setScore}>
        </div>
      </div>

      <div class="option-row">
        <span class="label">{t('In Mode')}</span>
        <div class="seg">
          {#each MODES as m (m)}
            <button type="button" class="seg-btn" class:active={inMode === m} onclick={() => (inMode = m)}>{MODE_LABEL[m]()}</button>
          {/each}
        </div>
      </div>

      <div class="option-row">
        <span class="label">{t('Out Mode')}</span>
        <div class="seg">
          {#each MODES as m (m)}
            <button type="button" class="seg-btn" class:active={outMode === m} onclick={() => (outMode = m)}>{MODE_LABEL[m]()}</button>
          {/each}
        </div>
      </div>

      <div class="option-row">
        <span class="label">{t('Max Rounds')}</span>
        <div class="seg">
          {#each MAX_ROUNDS_CHOICES as n (n)}
            <button type="button" class="seg-btn" class:active={maxRounds === n} onclick={() => (maxRounds = n)}>{n ?? t('No limit')}</button>
          {/each}
        </div>
      </div>

      <div class="option-row">
        <span class="label">{t('Format')}</span>
        <div class="seg">
          <button type="button" class="seg-btn" class:active={!grouped} onclick={() => setFormat('knockout')}>{t('Knockout')}</button>
          <button type="button" class="seg-btn" class:active={grouped} onclick={() => setFormat('groups')}>{t('Groups + knockout')}</button>
        </div>
      </div>

      {#if grouped}
        <div class="option-row">
          <span class="label">{t('Groups')}</span>
          <div class="seg">
            {#each counts as g (g)}
              <button type="button" class="seg-btn" class:active={groupCount === g} onclick={() => setGroupCount(g)}>{g}</button>
            {:else}
              <span class="hint">{t('At least three players are needed for a group.')}</span>
            {/each}
          </div>
        </div>
        <div class="option-row">
          <span class="label">{t('Move on per group')}</span>
          <div class="seg">
            {#each [1, 2] as n (n)}
              <button type="button" class="seg-btn" class:active={advance === n} disabled={n === 1 && groupCount === 1}
                      onclick={() => setAdvance(n)}>{n}</button>
            {/each}
          </div>
        </div>
      {/if}

      <Toggle bind:checked={bullOff} label={t('Bull-Off')} />
      <Toggle bind:checked={autoNext} label={t('Start next match automatically')} />
      <Toggle bind:checked={practice} label={t('Practice throws')} />

      <div class="section-title">{t('Choose Players')}</div>
      <div class="known-chips">
        {#each $players.known as name (name)}
          <button type="button" class="chip" class:in-game={gamePlayers.includes(name)} onclick={() => toggle(name)}>{shownName(name)}</button>
        {/each}
      </div>
      <NewPlayer onadded={added} />
      <BotAdder bind:gamePlayers bind:bots onadded={redraw} stageName={botStageName} />
    </div>

    <!-- The same word in both languages; t('Players') is taken by the navigation. -->
    <div class="right">
      <div class="section-title">Players</div>
      <ul class="game-players">
        {#each gamePlayers as name, i (name)}
          <li>
            <span class="player-name-text">{shownName(name)}{#if bots[name]} <span class="bot-tag">{t('Computer')} {botStageName(bots[name])}</span>{/if}</span>
            <button class="btn-icon remove" onclick={() => removeFromGame(i)}>×</button>
          </li>
        {/each}
      </ul>
    </div>
  </div>

  <div class="section-title legs-title">{t('Legs per round')}</div>
  <div class="legs">
    {#if grouped}
      <div class="leg-item">
        <span class="label">{t('Group stage')}</span>
        <div class="counter">
          <button class="btn-counter" onclick={() => (groupLegs = Math.max(1, groupLegs - 1))}>−</button>
          <span class="counter-val">{groupLegs}</span>
          <button class="btn-counter" onclick={() => (groupLegs = Math.min(MAX_LEGS, groupLegs + 1))}>+</button>
        </div>
      </div>
    {/if}
    {#each legsByRound as n, r (r)}
      <div class="leg-item">
        <span class="label">{roundName(r, rounds)}</span>
        <div class="counter">
          <button class="btn-counter" onclick={() => (legsByRound[r] = Math.max(1, n - 1))}>−</button>
          <span class="counter-val">{n}</span>
          <button class="btn-counter" onclick={() => (legsByRound[r] = Math.min(MAX_LEGS, n + 1))}>+</button>
        </div>
      </div>
    {/each}
  </div>

  <div class="prize-block">
    <Toggle bind:checked={prizeOn} label={t('Prize money')} />
    {#if prizeOn}
      <div class="option-row">
        <span class="label">{t('Prize pot')}</span>
        <input class="score-input" type="number" min="1" step="1" value={pot ?? ''} oninput={setPot}>
        <input class="currency-input" type="text" maxlength="12" bind:value={currency} aria-label={t('Currency')}>
      </div>
      <div class="option-row">
        <span class="label">{t('Paying places')}</span>
        <div class="seg">
          {#each [1, 2, 3] as n (n)}
            <button type="button" class="seg-btn" class:active={places === n} onclick={() => setPlaces(n)}
                    disabled={n === 3 && bracketPlayers < MIN_PLAYERS_THIRD}>{PLACES_LABEL[n]()}</button>
          {/each}
        </div>
      </div>
      <div class="option-row">
        <span class="label">{t('Split')}</span>
        <div class="seg">
          {#each split as share, k (k)}
            <label class="share">{PLACE[k]()}
              <input class="score-input share-input" type="number" min="1" max="100" value={share} oninput={(e) => setShare(k, e)}> %
            </label>
          {/each}
        </div>
      </div>
      {#if thirdDropped}<p class="warn">{t('A third-place match needs at least four players: only 1st and 2nd pay. Set the split again.')}</p>{/if}
      {#if pot == null}<p class="warn">{t('Enter the prize pot.')}</p>
      {:else if splitSum !== 100 || split.some((p) => p < 1)}<p class="warn">{t('The split has to add up to 100 %.')}</p>{/if}
    {/if}
  </div>

  {#if preview && grouped}
    <div class="section-title">{t('Click two players to swap them')}</div>
    <TournamentGroups snap={preview} editable picked={pickedPlayer} onPlayer={pickPlayer} />
    <div class="section-title bracket-title">{t('Knockout round')}</div>
    <TournamentBracket snap={preview} />
  {:else if preview}
    <div class="section-title">{t('Click two seats to swap them')}</div>
    <TournamentBracket snap={preview} editable {picked} onSeat={pick} />
    {#if !valid}<p class="warn">{t('A bye cannot face a bye.')}</p>{/if}
  {/if}

  <div class="actions">
    <button class="btn ghost" disabled={grouped ? !groupCount : gamePlayers.length < 2} onclick={redraw}>{t('Redraw')}</button>
    <button class="btn btn-start" disabled={!valid || !prizeValid} onclick={start}>{t('▶ Start')}</button>
  </div>
</div>

<style>
  .section { background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); border-radius: 16px; padding: 1.25rem; margin-bottom: 1rem; }
  .section-title { font-size: 0.8rem; color: var(--muted); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 1rem; }
  .legs-title { margin-top: 1.2rem; }
  .bracket-title { margin-top: 1.2rem; }
  .hint { color: var(--muted); font-size: 0.75rem; text-transform: none; letter-spacing: normal; }
  /* The left column has a fixed height, the list of players on the right fills it and scrolls: nothing moves
     when players are added. */
  .top { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 1.5rem; align-items: stretch; margin-bottom: 1.2rem; }
  .right { display: flex; flex-direction: column; min-height: 0; }
  .right .section-title { margin-bottom: 0.5rem; }
  @media (max-width: 900px) { .top { grid-template-columns: 1fr; } .game-players { max-height: 14rem; flex: none; } }
  .bot-tag { color: var(--muted); font-size: 0.75rem; margin-left: 0.4rem; }
  .option-row { display: flex; align-items: center; gap: 0.75rem; margin-bottom: 0.8rem; flex-wrap: wrap; }
  .option-row .label { font-size: 0.9rem; color: var(--muted); min-width: 8rem; }
  .legs { display: flex; flex-wrap: wrap; gap: 0.6rem 1.8rem; margin-bottom: 1.2rem; }
  .leg-item { display: flex; align-items: center; gap: 0.6rem; }
  .leg-item .label { font-size: 0.9rem; color: var(--muted); }
  .counter { display: flex; align-items: center; gap: 0.5rem; }
  .counter-val { font-size: 1.15rem; font-weight: 700; min-width: 1.4rem; text-align: center; }
  .btn-counter { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 8px; width: 1.5rem; height: 1.5rem; cursor: pointer; font-size: 0.95rem; line-height: 1; display: flex; align-items: center; justify-content: center; }
  .btn-counter:hover { border-color: var(--accent); }
  .seg { display: flex; gap: 0.4rem; flex-wrap: wrap; align-items: center; }
  .seg-btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--muted); border-radius: 20px; padding: 0.3rem 0.9rem; font-family: inherit; font-size: 0.85rem; cursor: pointer; }
  .seg-btn:hover { border-color: var(--accent); color: var(--text); }
  .seg-btn.active { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); font-weight: 700; }
  .score-input { background: rgba(0, 0, 0, 0.25); border: 1px solid var(--glass-border); border-radius: 12px; color: var(--text); padding: 0.3rem 0.6rem; font-family: inherit; }
  .score-input { width: 5rem; text-align: center; }
  @media (max-width: 640px) { .option-row .label { min-width: 0; width: 100%; } }
  .known-chips { display: flex; flex-wrap: wrap; gap: 0.4rem; align-content: flex-start; height: 8.5rem; overflow-y: auto; margin-bottom: 0.8rem; }
  .chip { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 20px; padding: 0.3rem 0.7rem; font-family: inherit; font-size: 0.85rem; cursor: pointer; transition: border-color 0.15s, color 0.15s; }
  .chip:hover { border-color: var(--accent); color: var(--accent); }
  .chip.in-game { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .game-players { list-style: none; margin: 0; padding: 0; flex: 1 1 0; min-height: 0; overflow-y: auto; }
  .game-players li { display: flex; align-items: center; gap: 0.5rem; padding: 0.4rem 0; border-bottom: 1px solid var(--glass-border); }
  .game-players li:last-child { border: none; }
  .player-name-text { flex: 1; font-size: 0.95rem; }
  .btn-icon { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 6px; color: var(--muted); cursor: pointer; padding: 0.2rem 0.45rem; font-size: 0.8rem; }
  .btn-icon.remove:hover { border-color: var(--red); color: var(--red); }
  .warn { color: var(--red); font-size: 0.85rem; margin: 0.5rem 0 0; }
  .prize-block { margin-bottom: 1.2rem; }
  .prize-block .warn { margin: 0 0 0.5rem; }
  .currency-input { background: rgba(0, 0, 0, 0.25); border: 1px solid var(--glass-border); border-radius: 12px; color: var(--text); padding: 0.3rem 0.6rem; font-family: inherit; width: 5rem; }
  .share { display: flex; align-items: center; gap: 0.35rem; font-size: 0.85rem; color: var(--muted); margin-right: 0.6rem; }
  .share-input { width: 4rem; }
  .seg-btn:disabled { opacity: 0.4; cursor: default; }
  .actions { display: flex; gap: 0.6rem; flex-wrap: wrap; margin-top: 1rem; }
  .btn { border: none; border-radius: 8px; padding: 0.65rem 1.5rem; font-size: 0.95rem; font-weight: 600; cursor: pointer; transition: opacity 0.15s; }
  .btn:hover:not(:disabled) { opacity: 0.85; }
  .btn:disabled { opacity: 0.4; cursor: default; }
  .btn-start { background: #166534; color: #fff; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border: 1px solid var(--glass-border); }
</style>
