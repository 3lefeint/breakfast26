<script>
  // The "Players" list of a turn game's setup page. With teams every player has a team button (A, B, ...) that moves
  // them to the next team; the list is grouped by team. Without teams the order can be changed with the arrows.
  import { t } from '../i18n.js';
  import { shownName } from '../util.js';
  import { TEAM_LETTERS } from '../teams.js';

  let { gamePlayers = $bindable([]), bots = $bindable({}), teamOf = $bindable({}), teamCount = 0,
        stageName = (s) => s } = $props();

  const rows = $derived(teamCount
    ? gamePlayers.map((name, i) => ({ name, i })).sort((a, b) => (teamOf[a.name] ?? 0) - (teamOf[b.name] ?? 0) || a.i - b.i)
    : gamePlayers.map((name, i) => ({ name, i })));

  function remove(name) {
    delete bots[name];
    delete teamOf[name];
    gamePlayers.splice(gamePlayers.indexOf(name), 1);
  }
  function move(i, dir) {
    const j = i + dir;
    if (j < 0 || j >= gamePlayers.length) return;
    [gamePlayers[i], gamePlayers[j]] = [gamePlayers[j], gamePlayers[i]];
  }
  function nextTeam(name) { teamOf[name] = ((teamOf[name] ?? 0) + 1) % teamCount; }
</script>

<ul class="game-players">
  {#each rows as { name, i } (name)}
    <li>
      {#if teamCount}
        <button class="team-btn" title={t('Move to the next team')} onclick={() => nextTeam(name)}>{TEAM_LETTERS[teamOf[name] ?? 0]}</button>
      {/if}
      <span class="player-name-text">{shownName(name)}{#if bots[name]} <span class="bot-tag">{t('Computer')} {stageName(bots[name])}</span>{/if}</span>
      {#if !teamCount}
        <button class="btn-icon" onclick={() => move(i, -1)} disabled={i === 0}>↑</button>
        <button class="btn-icon" onclick={() => move(i, +1)} disabled={i === gamePlayers.length - 1}>↓</button>
      {/if}
      <button class="btn-icon remove" onclick={() => remove(name)}>×</button>
    </li>
  {/each}
</ul>

<style>
  .game-players { list-style: none; margin: 0; padding: 0; flex: 1 1 0; min-height: 0; overflow-y: auto; }
  .game-players li { display: flex; align-items: center; gap: 0.5rem; padding: 0.4rem 0; border-bottom: 1px solid var(--glass-border); }
  .game-players li:last-child { border: none; }
  .player-name-text { flex: 1; font-size: 0.95rem; }
  .bot-tag { color: var(--muted); font-size: 0.75rem; margin-left: 0.4rem; }
  .team-btn { background: var(--accent-soft); border: 1px solid var(--accent); color: var(--accent); border-radius: 6px; font-weight: 700; min-width: 1.7rem; padding: 0.15rem 0.4rem; cursor: pointer; font-family: inherit; }
  .btn-icon { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 6px; color: var(--muted); cursor: pointer; padding: 0.2rem 0.45rem; font-size: 0.8rem; }
  .btn-icon:hover { border-color: var(--accent); color: var(--text); }
  .btn-icon.remove:hover { border-color: var(--red); color: var(--red); }
  @media (max-width: 900px) { .game-players { max-height: 14rem; flex: none; } }
</style>
