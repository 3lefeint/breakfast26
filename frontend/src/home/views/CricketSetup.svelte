<script>
  import { untrack } from 'svelte';
  import { alertDialog } from '../../lib/confirm.js';
  import { openTv } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // Cricket setup: the variant, max rounds, legs, teams, bull-off or random order, and the players. With teams every
  // player gets a team (A, B, ...) on the right; the teams must be of equal size and have no computer players. Local
  // state until Start is pressed.
  import { players } from '../../lib/stores/players.js';
  import { apiJson } from '../../lib/api.js';
  import Toggle from '../../lib/components/Toggle.svelte';
  import NewPlayer from '../../lib/components/NewPlayer.svelte';
  import { shownName } from '../../lib/util.js';
  import BotAdder from '../../lib/components/BotAdder.svelte';
  import MatchOrderOptions from '../../lib/components/MatchOrderOptions.svelte';
  import TeamPlayers from '../../lib/components/TeamPlayers.svelte';
  import { botStageName } from '../../lib/x01.js';
  import { VARIANTS, MAX_SIDES } from '../../lib/cricket.js';
  import { placePlayers, buildTeams, shuffled, MAX_TEAMS } from '../../lib/teams.js';

  const MAX_ROUNDS_CHOICES = [null, 15, 20, 25];

  let gamePlayers = $state([]);
  let bots = $state({});
  let variant = $state('standard');
  let maxRounds = $state(null);
  let legs = $state(1);
  let bullOff = $state(true);
  let randomOrder = $state(false);
  let teamCount = $state(0);
  let teamOf = $state({});
  let rev = $state(0);

  // With teams every player has a team; a new player goes to the smallest one. No computer players in teams.
  $effect(() => {
    const names = [...gamePlayers];
    if (!teamCount) return;
    untrack(() => {
      for (const name of Object.keys(bots)) { delete bots[name]; gamePlayers.splice(gamePlayers.indexOf(name), 1); }
      teamOf = placePlayers(names.filter((n) => gamePlayers.includes(n)), teamOf, teamCount);
    });
  });

  let maxPlayers = $derived(teamCount ? MAX_TEAMS * 4 : MAX_SIDES);

  function toggle(name) {
    const idx = gamePlayers.indexOf(name);
    if (idx >= 0) gamePlayers.splice(idx, 1);
    else if (gamePlayers.length < maxPlayers) gamePlayers.push(name);
  }
  function added(name) { if (!gamePlayers.includes(name) && gamePlayers.length < maxPlayers) gamePlayers.push(name); }

  async function start() {
    let body = { variant, legs, bull_off: bullOff, max_rounds: maxRounds };
    if (teamCount) {
      const teams = buildTeams(gamePlayers, teamOf, teamCount);
      if (!teams) { alertDialog(t('The teams need the same number of players.')); return; }
      body.teams = randomOrder ? shuffled(teams.map(shuffled)) : teams;
    } else {
      if (!gamePlayers.length) { alertDialog(t('Select at least 1 player.')); return; }
      body.players = randomOrder ? shuffled(gamePlayers) : gamePlayers;
      body.bots = bots;
    }
    const res = await apiJson('POST', '/api/cricket/start', body);
    if (res.error) { alertDialog(t(res.error)); return; }
    openTv();
  }
</script>

<div class="section">
  <div class="top">
    <div class="left">
      <div class="section-title group-title">{t('Variant')}</div>
      <div class="group">
        {#key rev}
          {#each VARIANTS as [key, text] (key)}
            <Toggle wide checked={variant === key} label={text()} onchange={(on) => (on ? (variant = key) : rev++)} />
          {/each}
        {/key}
      </div>

      <div class="option-row">
        <span class="label">{t('Max Rounds')}</span>
        <div class="seg">
          {#each MAX_ROUNDS_CHOICES as n (n)}
            <button type="button" class="seg-btn" class:active={maxRounds === n} onclick={() => (maxRounds = n)}>{n ?? t('No limit')}</button>
          {/each}
        </div>
      </div>

      <MatchOrderOptions bind:legs bind:bullOff bind:randomOrder bind:teamCount />

      <div class="section-title">{t('Choose Players')}</div>
      <div class="known-chips">
        {#each $players.known as name (name)}
          <button type="button" class="chip" class:in-game={gamePlayers.includes(name)} onclick={() => toggle(name)}>{shownName(name)}</button>
        {/each}
      </div>
      <NewPlayer onadded={added} />
      {#if !teamCount}
        <BotAdder bind:gamePlayers bind:bots max={MAX_SIDES} stageName={botStageName} />
      {/if}
    </div>

    <!-- The same word in both languages; t('Players') is taken by the navigation. -->
    <div class="right">
      <div class="section-title">Players</div>
      <TeamPlayers bind:gamePlayers bind:bots bind:teamOf {teamCount} stageName={botStageName} />
    </div>
  </div>

  <button class="btn btn-start" onclick={start}>{t('▶ Start')}</button>
</div>

<style>
  .section { background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); border-radius: 16px; padding: 1.25rem; margin-bottom: 1rem; }
  .section-title { font-size: 0.8rem; color: var(--muted); font-weight: 600; letter-spacing: 0.06em; text-transform: uppercase; margin-bottom: 1rem; }
  .group-title { font-size: 1rem; margin-bottom: 0.6rem; }
  .group { padding-left: 1.25rem; margin-bottom: 0.8rem; }
  .option-row { display: flex; align-items: center; gap: 0.75rem; margin-bottom: 1rem; flex-wrap: wrap; }
  .option-row .label { font-size: 0.9rem; color: var(--muted); min-width: 8rem; }
  .seg { display: flex; gap: 0.4rem; }
  .seg-btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--muted); border-radius: 20px; padding: 0.3rem 0.9rem; font-family: inherit; font-size: 0.85rem; cursor: pointer; }
  .seg-btn:hover { border-color: var(--accent); color: var(--text); }
  .seg-btn.active { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); font-weight: 700; }
  .top { display: grid; grid-template-columns: minmax(0, 3fr) minmax(0, 2fr); gap: 1.5rem; align-items: stretch; margin-bottom: 1.2rem; }
  .right { display: flex; flex-direction: column; min-height: 0; }
  .right .section-title { margin-bottom: 0.5rem; }
  @media (max-width: 900px) { .top { grid-template-columns: 1fr; } }
  .known-chips { display: flex; flex-wrap: wrap; gap: 0.4rem; align-content: flex-start; height: 8.5rem; overflow-y: auto; }
  .chip { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 20px; padding: 0.3rem 0.7rem; font-family: inherit; font-size: 0.85rem; cursor: pointer; transition: border-color 0.15s, color 0.15s; }
  .chip:hover { border-color: var(--accent); color: var(--accent); }
  .chip.in-game { border-color: var(--accent); color: var(--accent); background: var(--accent-soft); }
  .btn { border: none; border-radius: 8px; padding: 0.65rem 1.5rem; font-size: 0.95rem; font-weight: 600; cursor: pointer; transition: opacity 0.15s; }
  .btn:hover { opacity: 0.85; }
  .btn-start { background: #166534; color: #fff; }
</style>
