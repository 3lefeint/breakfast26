<script>
  import { t } from '../i18n.js';
  // The summary of a finished tournament: the places with their prize money, a table with the figures of every
  // player over the matches played, the best of each kind, the final tables of the groups (with a group stage), and
  // the walkovers (which count in none of the figures). The summary and the bracket (with the group tables below it)
  // can be saved as pictures. Used on the TV and on Home's Tournament page.
  import { shownName, formatDateTime } from '../util.js';
  import { roundName, matchName, groupName, legsLabel, legsToWin, money } from '../tournament.js';
  import { alertDialog } from '../confirm.js';
  import { saveTournamentSummaryImage, saveBracketImage } from '../tournamentImage.js';
  import Crown from './Crown.svelte';

  let { tournamentId, tv = false } = $props();

  let s = $state(null);
  let failed = $state(false);
  // The live state is replaced on every message; the derived id only changes with the tournament.
  let currentId = $derived(tournamentId);
  $effect(() => {
    const id = currentId;
    s = null;
    failed = false;
    fetch(`/api/tournament/${encodeURIComponent(id)}/summary`)
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((data) => { if (id === tournamentId) s = data; })
      .catch(() => (failed = true));
  });

  const PLACE = [() => t('1st'), () => t('2nd'), () => t('3rd')];
  const fmt = (v, d = 1) => (v == null ? '—' : Number(v).toFixed(d));
  let currency = $derived(s?.config?.prize?.currency || '');
  let rounds = $derived(s?.rounds?.length || 0);

  // The places that are decided, with their prize money.
  let podium = $derived((s?.places || []).map((name, i) => ({
    label: PLACE[i](), name, prize: s.prizes?.[i] != null ? money(s.prizes[i], currency) : '',
  })).filter((p) => p.name));

  // The players: places first, then by matches won and average.
  let rows = $derived([...(s?.players || [])].sort((a, b) =>
    (a.place || 99) - (b.place || 99) || b.won - a.won || (b.figures?.avg3 ?? -1) - (a.figures?.avg3 ?? -1)));

  const f = (key) => (p) => p.figures?.[key] ?? null;
  let columns = $derived([
    { label: t('Matches won'), get: (p) => p.won, show: (p) => `${p.won}/${p.played}` },
    { label: t('Average'), get: f('avg3'), show: (p) => fmt(f('avg3')(p)), best: 'max' },
    { label: t('Highest turn'), get: f('highest_turn'), show: (p) => f('highest_turn')(p) || '—', best: 'max' },
    { label: t('Highest checkout'), get: f('highest_finish'), show: (p) => f('highest_finish')(p) ?? '—', best: 'max' },
    { label: '180', get: f('s180'), show: (p) => f('s180')(p) ?? '—', best: 'max' },
    { label: t('Best leg'), get: f('best_leg_darts'), show: (p) => f('best_leg_darts')(p) ?? '—', best: 'min' },
  ]);

  function isBest(col, p) {
    if (!col.best) return false;
    const values = rows.map(col.get).filter((v) => v != null && v > 0);
    if (values.length < 2 || new Set(values).size < 2) return false;
    return col.get(p) === (col.best === 'max' ? Math.max(...values) : Math.min(...values));
  }

  // The best of each kind over all players.
  let highlights = $derived.by(() => {
    const best = (key, pick) => {
      const have = rows.filter((p) => p.figures?.[key] != null && p.figures[key] > 0);
      if (!have.length) return null;
      const top = pick(...have.map((p) => p.figures[key]));
      return { value: top, names: have.filter((p) => p.figures[key] === top).map((p) => p.name) };
    };
    return [
      { label: t('Best average'), ...best('avg3', Math.max) },
      { label: t('Highest turn'), ...best('highest_turn', Math.max) },
      { label: t('Highest checkout'), ...best('highest_finish', Math.max) },
      { label: t('Most 180s'), ...best('s180', Math.max) },
      { label: t('Fastest leg'), ...best('best_leg_darts', Math.min), unit: t('darts') },
    ].filter((h) => h.names);
  });

  // A walkover in the group stage is a win, one in the bracket moves the other player on.
  let walkovers = $derived((s?.walkovers || []).map((w) => `${matchName(w, rounds)}: ${w.group != null
    ? t('{absent} absent, {winner} wins', { absent: shownName(w.absent), winner: shownName(w.winner) })
    : t('{absent} absent, {winner} advances', { absent: shownName(w.absent), winner: shownName(w.winner) })}`));

  // The final tables of the groups; the places that moved on are marked.
  let groups = $derived(s?.groups || []);
  let advance = $derived(s?.config?.advance || 1);
  const diffText = (d) => (d > 0 ? `+${d}` : String(d));
  const groupColumns = () => [
    { label: t('M'), show: (r) => r.played }, { label: t('W'), show: (r) => r.won }, { label: t('L'), show: (r) => r.lost },
    { label: t('Legs'), show: (r) => `${r.legs_for}:${r.legs_against}` }, { label: '+/−', show: (r) => diffText(r.diff) },
    { label: t('Avg'), show: (r) => (r.avg3 ? r.avg3.toFixed(1) : '—') },
  ];

  let title = $derived(s?.winner ? t('{name} wins the tournament', { name: shownName(s.winner) }) : t('Tournament'));
  let sub = $derived(s ? `${s.created_at ? formatDateTime(s.created_at) : ''} · ${s.players.length} ${t('players')}` : '');
  let chips = $derived(s ? ['X01', String(s.config.start)] : []);
  let fileDate = $derived((s?.created_at || '').slice(0, 10) || 'tournament');

  async function saveSummary() {
    try {
      await saveTournamentSummaryImage({ title, sub, chips, podium, columns, rows, isBest, highlights, walkovers,
        walkoverTitle: t('Walkovers'), playerLabel: t('Player') }, `tournament-${fileDate}.png`);
    } catch (e) {
      alertDialog(t('The image could not be created.'));
    }
  }

  // What the bracket picture needs, worded like the bracket on the screen.
  function paidPlaces(r, i) {
    if (!s.prizes || r !== rounds - 1) return [];
    return (i === 0 ? [0, 1] : [2]).filter((p) => s.prizes[p] != null);
  }

  async function saveBracket() {
    try {
      await saveBracketImage({
        title, sub, chips, rounds: s.rounds,
        groups: groups.map((g, k) => ({ title: groupName(k), table: g.table })), advance,
        groupColumns: groupColumns(), groupStageTitle: t('Group stage'),
        roundTitle: (r, i) => roundName(r, rounds, i),
        thirdTitle: t('3rd place'), thirdNote: t('Walkover in a semi-final'),
        legsTitle: (r, i = 0) => legsLabel(legsToWin(s.config.legs_by_round, r, i, rounds)),
        seatText: (m, name, r) => (name ? shownName(name) : m.bye || r === 0 ? t('Bye') : '…'),
        markOf: (m, name) => (!name || !m.walkover ? '' : m.walkover === name ? t('absent') : t('Walkover')),
        // once a match is decided after the tournament, its amounts stand next to the names instead
        prizeLine: (r, i) => (s.status === 'finished' && s.rounds[r][i].winner ? '' : paidPlaces(r, i).map((p) => `${PLACE[p]()} ${money(s.prizes[p], currency)}`).join(' · ')),
        wonOf: (r, i, m, name) => {
          if (s.status !== 'finished' || !name || !m.winner) return '';
          const place = paidPlaces(r, i).find((p) => (p === 1 ? name !== m.winner : name === m.winner));
          return place == null ? '' : money(s.prizes[place], currency);
        },
      }, `tournament-bracket-${fileDate}.png`);
    } catch (e) {
      alertDialog(t('The image could not be created.'));
    }
  }
</script>

{#if failed}
  <div class="empty">{t('The summary could not be loaded.')}</div>
{:else if !s}
  <div class="empty">{t('Loading…')}</div>
{:else}
  <div class="summary" class:tv>
    <div class="meta">
      <span class="chip">X01</span><span class="chip">{s.config.start}</span>
      <span class="when">{sub}</span>
      <span class="saves">
        <button type="button" class="save" onclick={saveSummary}>{t('Export image')}</button>
        <button type="button" class="save" onclick={saveBracket}>{t('Export bracket')}</button>
      </span>
    </div>

    {#if podium.length}
      <div class="podium">
        {#each podium as p, i (i)}
          <div class="place" class:first={i === 0}>
            <div class="label">{p.label}</div>
            <div class="who"><span class="name-crown">{#if i === 0}<Crown />{/if}{shownName(p.name)}</span></div>
            {#if p.prize}<div class="prize">{p.prize}</div>{/if}
          </div>
        {/each}
      </div>
    {/if}

    <div class="table-wrap">
      <table>
        <thead>
          <tr><th>{t('Player')}</th>{#each columns as col (col.label)}<th>{col.label}</th>{/each}</tr>
        </thead>
        <tbody>
          {#each rows as p (p.name)}
            <tr class:first={p.place === 1} class:none={!p.figures}>
              <td class="name">{shownName(p.name)}</td>
              {#each columns as col (col.label)}<td class:best={isBest(col, p)}>{col.show(p)}</td>{/each}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>

    {#if groups.length}
      <div class="groups">
        <div class="wo-title">{t('Group stage')}</div>
        <div class="group-grid">
          {#each groups as g, k (k)}
            <div class="group">
              <div class="group-name">{groupName(k)}</div>
              <table class="gt">
                <thead>
                  <tr><th></th><th></th>{#each groupColumns() as col (col.label)}<th>{col.label}</th>{/each}</tr>
                </thead>
                <tbody>
                  {#each g.table as row, n (row.name)}
                    <tr class:through={n < advance}>
                      <td class="pos">{n + 1}</td><td class="name">{shownName(row.name)}</td>
                      {#each groupColumns() as col (col.label)}<td>{col.show(row)}</td>{/each}
                    </tr>
                  {/each}
                </tbody>
              </table>
            </div>
          {/each}
        </div>
      </div>
    {/if}

    {#if highlights.length}
      <div class="highlights">
        {#each highlights as h (h.label)}
          <div class="hl">
            <span class="hl-label">{h.label}</span>
            <b>{h.value}{h.unit ? ` ${h.unit}` : ''}</b>
            <span class="hl-who">{h.names.map(shownName).join(', ')}</span>
          </div>
        {/each}
      </div>
    {/if}

    {#if walkovers.length}
      <div class="walkovers">
        <div class="wo-title">{t('Walkovers')}</div>
        {#each walkovers as line, k (k)}<div>{line}</div>{/each}
      </div>
    {/if}
  </div>
{/if}

<style>
  .empty { color: var(--muted); padding: 1rem 0; }
  .summary { display: flex; flex-direction: column; gap: 1rem; text-align: left; }
  .meta { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
  .chip { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 999px; padding: 0.15rem 0.8rem; font-weight: 700; font-size: 0.9rem; }
  .when { color: var(--muted); font-size: 0.9rem; margin-left: 0.3rem; }
  .saves { margin-left: auto; display: flex; gap: 0.5rem; flex-wrap: wrap; }
  .save { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 999px; padding: 0.4rem 1.1rem; font-family: inherit; font-size: 0.95rem; font-weight: 600; color: var(--text); cursor: pointer; }
  .save:hover { border-color: var(--accent); }
  .podium { display: grid; grid-template-columns: repeat(auto-fit, minmax(9rem, 1fr)); gap: 0.8rem; }
  .place { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 16px; padding: 0.8rem 1rem; text-align: center; display: flex; flex-direction: column; gap: 0.2rem; }
  .place.first { border: 2px solid var(--green); background: color-mix(in srgb, var(--green) 10%, var(--glass)); }
  .label { color: var(--muted); font-size: 0.85rem; font-weight: 600; }
  .who { font-size: 1.5rem; font-weight: 800; padding-top: 0.4rem; }
  .first .who { color: var(--green); }
  .name-crown { position: relative; display: inline-block; }
  .prize { color: var(--yellow); font-weight: 700; }
  .table-wrap { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 14px; padding: 0.4rem 1rem; overflow-x: auto; }
  table { width: 100%; border-collapse: collapse; }
  th { color: var(--muted); font-size: 0.8rem; font-weight: 600; text-align: left; padding: 0.5rem 0.6rem 0.5rem 0; white-space: nowrap; }
  td { padding: 0.5rem 0.6rem 0.5rem 0; border-top: 1px solid var(--glass-border); font-weight: 700; font-size: 1.05rem; white-space: nowrap; }
  td.name { font-weight: 600; }
  tr.first td.name { color: var(--green); font-weight: 800; }
  tr.none td:not(.name) { color: var(--muted); }
  td.best { color: var(--accent); }
  .highlights { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: 0.6rem; }
  .hl { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 14px; padding: 0.7rem 1rem; display: flex; flex-direction: column; gap: 0.1rem; }
  .hl-label, .hl-who { color: var(--muted); font-size: 0.85rem; }
  .hl b { font-size: 1.6rem; }
  .walkovers { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 14px; padding: 0.7rem 1rem; display: flex; flex-direction: column; gap: 0.25rem; }
  .wo-title { color: var(--muted); font-size: 0.8rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; }
  .groups { display: flex; flex-direction: column; gap: 0.5rem; }
  .group-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 24rem), 1fr)); gap: 0.8rem; }
  .group { background: var(--glass); border: 1px solid var(--glass-border); border-radius: 14px; padding: 0.6rem 0.9rem; min-width: 0; overflow: hidden; }
  .group-name { color: var(--muted); font-size: 0.8rem; font-weight: 600; text-transform: uppercase; letter-spacing: 0.06em; }
  .gt th, .gt td { text-align: right; font-size: 0.9rem; padding: 0.35rem 0 0.35rem 0.5rem; }
  .gt td.pos, .gt td.name { text-align: left; }
  .gt td.pos { color: var(--muted); padding-left: 0; width: 1.2rem; }
  .gt td.name { font-weight: 600; width: 100%; max-width: 0; overflow: hidden; text-overflow: ellipsis; }
  .gt tr.through td { color: var(--green); }
  .tv .group-grid { grid-template-columns: repeat(auto-fill, minmax(min(100%, 38rem), 1fr)); }
  .tv td { font-size: clamp(1rem, 1.5vw, 1.5rem); }
  .tv th { font-size: clamp(0.8rem, 1.1vw, 1.1rem); }
</style>
