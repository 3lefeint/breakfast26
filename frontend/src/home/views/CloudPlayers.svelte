<script>
  import { onDestroy, onMount } from 'svelte';
  import { confirmDialog, pinDialog } from '../../lib/confirm.js';
  import { apiJson } from '../../lib/api.js';
  import { t } from '../../lib/i18n.js';
  import { shownName, storedName } from '../../lib/util.js';
  import Toggle from '../../lib/components/Toggle.svelte';
  // Settings → Connections → Breakfast Cloud: who of the players here has an account. A player is chosen or a new name typed, the
  // code (and QR code) is confirmed by the person in the portal, and his matches go to his statistics from then on.

  let info = $state(null);           // { linked, players, sent, pending, error, names: { enabled, players } }
  let chosen = $state('');           // a player of this installation, '' for a new name
  let typed = $state('');
  let code = $state(null);           // the open code: { player, code, url, qr, until }
  let error = $state('');
  let message = $state('');
  let busy = $state(false);
  let timer = null;

  let name = $derived(chosen || storedName(typed));

  async function load() {
    const res = await apiJson('GET', '/api/cloud/players');
    info = res?.available ? res : null;
  }

  function stopWaiting() {
    clearInterval(timer);
    timer = null;
    code = null;
  }

  async function check() {
    if (!code) return;
    if (Date.now() > code.until) {
      stopWaiting();
      error = t('The code ran out. Create a new one.');
      return;
    }
    await load();
    if (code && info?.linked.some((p) => p.name === code.player)) {
      message = t('{player} has an account now. The matches are sent in the background.', { player: shownName(code.player) });
      stopWaiting();
      chosen = ''; typed = '';
      apiJson('POST', '/api/cloud/matches/sync').then(load);
    }
  }

  async function call(url, body) {
    busy = true; error = ''; message = '';
    try {
      const res = await apiJson('POST', url, body);
      if (res.error) { error = res.error; return null; }
      return res;
    } finally {
      busy = false;
    }
  }

  async function link() {
    const player = name;
    let pin = null;
    if (info.players.includes(player)) {
      pin = await pinDialog(t('Enter your PIN'));
      if (!pin) return;
    }
    stopWaiting();
    const res = await call('/api/cloud/players/link', { player, pin });
    if (!res) return;
    code = { player, code: res.code, url: res.url, qr: res.qr || '', until: Date.now() + res.expires_in_s * 1000 };
    timer = setInterval(check, Math.max(2, res.interval_s) * 1000);
  }

  async function unlink(player) {
    if (!await confirmDialog(t('Unlink {player} from the account? The matches stay here and leave the statistics there.', { player: shownName(player) }))) return;
    const pin = await pinDialog(t('Enter your PIN'));
    if (!pin) return;
    if (await call('/api/cloud/players/unlink', { player, pin })) await load();
  }

  async function useNames(enabled) {
    if (await call('/api/cloud/names', { enabled })) await load();
  }

  onMount(load);
  onDestroy(() => clearInterval(timer));
</script>

{#if info}
  <div class="players">
    <div class="sub">{t('Players with an account')}</div>
    <p class="note">{t('Whoever links a player here gets the matches played at this location in his statistics in the portal.')}</p>
    {#if info.linked.length}
      <ul>
        {#each info.linked as p (p.name)}
          <li><span>{shownName(p.name)}</span><button type="button" class="btn small" disabled={busy} onclick={() => unlink(p.name)}>{t('Unlink')}</button></li>
        {/each}
      </ul>
    {/if}
    <div class="row">
      <select aria-label={t('Player')} bind:value={chosen}>
        <option value="">{t('New player')}</option>
        {#each info.players as p (p)}<option value={p}>{shownName(p)}</option>{/each}
      </select>
      {#if !chosen}<input type="text" autocomplete="off" maxlength="40" placeholder={t('Name')} aria-label={t('Name')} bind:value={typed}>{/if}
      <button type="button" class="btn" disabled={busy || !name} onclick={link}>{t('Show code')}</button>
    </div>
    {#if code}
      <div class="pairing">
        {#if code.qr}<div class="qr" role="img" aria-label={t('QR code of the pairing page')}>{@html code.qr}</div>{/if}
        <div>
          <p class="name">{shownName(code.player)}</p>
          <p class="code">{code.code}</p>
          <p class="note">{t('Scan the QR code or open the portal, log in and type the code. It is valid for 10 minutes.')}</p>
          <p class="note"><a href={code.url} target="_blank" rel="noopener noreferrer">{code.url}</a></p>
          <p class="note">{t('Waiting for the confirmation…')}</p>
        </div>
      </div>
    {/if}
    {#if info.names}
      <Toggle wide checked={info.names.enabled} label={t('Say the names spoken in the accounts')} onchange={useNames} />
      {#if info.names.players.length}<p class="note">{t('Spoken names loaded: {names}', { names: info.names.players.map(shownName).join(', ') })}</p>{/if}
    {/if}
    {#if info.sent || info.pending}<p class="note">{t('Matches sent: {sent}, waiting: {pending}', { sent: info.sent, pending: info.pending })}</p>{/if}
    {#if error || info.error}<p class="note error">{error || info.error}</p>{/if}
    {#if message}<p class="note">{message}</p>{/if}
  </div>
{/if}

<style>
  .players { border-top: 1px solid var(--glass-border); margin-top: 1rem; padding-top: 1rem; }
  .sub { font-size: 0.78rem; color: var(--muted); font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; margin-bottom: 0.6rem; }
  ul { list-style: none; padding: 0; margin: 0 0 0.75rem; }
  li { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; padding: 0.35rem 0; font-size: 0.95rem; }
  .row { display: flex; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 0.65rem; }
  .row select, .row input {
    flex: 1 1 10rem; min-width: 0; background: rgba(0, 0, 0, 0.25); border: 1px solid var(--glass-border);
    border-radius: 10px; color: var(--text); padding: 0.45rem 0.75rem; font-size: 0.9rem; font-family: inherit;
  }
  .row select option { background: var(--surface); }
  .pairing { display: flex; flex-wrap: wrap; gap: 1.25rem; align-items: flex-start; margin: 1rem 0; }
  .qr { width: 200px; max-width: 100%; background: #fff; border-radius: 4px; }
  .qr :global(svg) { display: block; width: 100%; height: auto; }
  .name { margin: 0 0 0.3rem; font-weight: 700; color: var(--text); }
  .code { font-family: monospace; font-size: 1.8rem; font-weight: 700; letter-spacing: 0.08em; color: var(--text); margin: 0 0 0.6rem; }
  .note { font-size: 0.75rem; color: var(--muted); margin: 0 0 0.5rem; }
  .note a { color: var(--accent); word-break: break-all; }
  .note.error { color: var(--red); }
  .btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 8px; padding: 0.5rem 1rem; font-size: 0.9rem; font-weight: 600; font-family: inherit; cursor: pointer; transition: opacity 0.15s; }
  .btn.small { padding: 0.25rem 0.7rem; font-size: 0.8rem; }
  .btn:hover { opacity: 0.85; }
  .btn:disabled { opacity: 0.4; cursor: default; }
</style>
