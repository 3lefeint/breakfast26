<script>
  import { t } from '../../lib/i18n.js';
  // The practice throws before a tournament match: the players throw freely and in any order, the darts on the
  // board are shown and nothing counts. Start match begins the match, Back goes to the bracket with the pairing still open.
  import { shownName } from '../../lib/util.js';
  import { navigate } from '../../lib/router.js';
  import { gameState } from '../../lib/stores/gameState.js';
  import { abortTournament, beginMatch, leavePractice, matchAt, matchName, matchPlayers } from '../../lib/tournament.js';
  import Avatar from '../../lib/components/Avatar.svelte';
  import DartBoard from '../../lib/components/DartBoard.svelte';
  import LiveLayout from '../components/LiveLayout.svelte';

  let { snap, darts = [] } = $props();

  let names = $derived(matchPlayers(matchAt(snap, snap.current)));

  async function abort() {
    if (await abortTournament()) navigate('tournament');
  }
</script>

<LiveLayout cancelLabel={t('Abort tournament')} onCancel={abort}>
  {#snippet card()}
    <div class="head">
      <div class="title">{t('Practice throws')}</div>
      <span class="chip">{matchName(snap.current, snap.rounds.length, snap)}</span>
    </div>
    <div class="hint">{t('Throw freely, nothing counts yet.')}</div>
    <div class="buttons">
      <button class="btn" onclick={beginMatch}>{t('Start match')}</button>
      <button class="btn ghost" onclick={leavePractice}>{t('Back')}</button>
    </div>
  {/snippet}

  {#snippet list()}
    <div class="list-fill"><div class="list-scroll">
      <div class="players">
        {#each names as name (name)}
          <div class="player">
            <Avatar {name} color={$gameState.player_colors?.[name] || null} size={56} />
            <span class="name">{shownName(name)}</span>
          </div>
        {/each}
      </div>
      <div class="darts">
        {#each [0, 1, 2] as i}
          {@const d = darts[i]}
          <div class="dart-box" class:miss={d && d.points === 0}>
            <div class="dlabel">D{i + 1}</div>
            <div class="dval">{d ? (d.points === 0 ? 'Miss' : String(d.field ?? '—').toUpperCase()) : '—'}</div>
          </div>
        {/each}
      </div>
    </div></div>
  {/snippet}

  {#snippet board()}
    <DartBoard readonly {darts} />
  {/snippet}
</LiveLayout>

<style>
  .head { display: flex; align-items: center; justify-content: space-between; gap: 1vw; flex-wrap: wrap; }
  .title { font-size: clamp(1.6rem, 3.6vw, 3.6rem); font-weight: 900; }
  .chip { font-size: clamp(0.8rem, 1.2vw, 1.2rem); color: var(--muted); border: 1px solid var(--glass-border); border-radius: 999px; padding: 0.2em 0.9em; }
  .hint { font-size: clamp(0.9rem, 1.6vw, 1.6rem); color: var(--muted); font-weight: 600; }
  .buttons { display: flex; gap: 0.8rem; flex-wrap: wrap; }
  .btn { background: #166534; color: #fff; border: 1px solid transparent; border-radius: 999px; padding: 0.7rem 1.8rem; font-family: inherit; font-size: clamp(1rem, 1.5vw, 1.5rem); font-weight: 700; cursor: pointer; }
  .btn.ghost { background: var(--glass); color: color-mix(in srgb, var(--text) 82%, transparent); border-color: var(--glass-border); }
  .btn.ghost:hover { border-color: var(--accent); color: var(--text); }
  .list-scroll { display: flex; flex-direction: column; gap: 1.4vw; }
  .players { display: flex; flex-direction: column; gap: 0.8vw; }
  .player { display: flex; align-items: center; gap: 1vw; min-width: 0; }
  .name { font-size: clamp(1.2rem, 2.4vw, 2.6rem); font-weight: 800; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .darts { display: grid; grid-template-columns: repeat(3, 1fr); gap: 0.8vw; }
  .dart-box { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 12px; padding: 0.5vw 0.8vw; text-align: center; }
  .dlabel { font-size: clamp(0.6rem, 0.9vw, 1rem); color: var(--muted); }
  .dval { font-size: clamp(1.1rem, 2.2vw, 2.6rem); font-weight: 800; }
  .miss .dval { color: var(--red); }
</style>
