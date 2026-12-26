<script>
  import { onDestroy, onMount } from 'svelte';
  import { confirmDialog, pinDialog } from '../../lib/confirm.js';
  import { apiJson } from '../../lib/api.js';
  import { t } from '../../lib/i18n.js';
  // Settings → Connections → Breakfast Cloud: everything that connects this board with the server. Connect registers it (address, name,
  // PIN) and pairs it with an account in one go: the server gives a code, shown as text and QR code, the user confirms it in the portal,
  // and this section sees it on its next question. The name of the board and the boards it is linked with are managed in the portal and
  // only shown here. A board at a relay without accounts can move to a Breakfast Cloud server: its identity stays, only the address
  // changes. With an account the scenes made in the portal are loaded, and the own scenes can be brought into the account; right after
  // the pairing it asks whether to do so.

  let { address = $bindable(''), paired = $bindable(null), onmoved = null } = $props();

  let location = $state(null);
  let cloud = $state(null);
  let links = $state([]);
  let matches = $state(null);        // { sent, pending, error }
  let scenes = $state(null);         // { loaded, own, own_shared, error } of a paired installation
  let pairing = $state(null);        // the open code: { code, url, qr, until, pin }
  let name = $state('');
  let newPin = $state('');
  let target = $state('');           // the address of the server to move to
  let error = $state('');
  let message = $state('');
  let busy = $state(false);
  let changing = $state(null);       // the open form for another PIN: { old, fresh, again }
  let timer = null;

  let portal = $derived(cloud?.available ? (location.relay || '').replace(/\/api\/v1$/, '') : '');

  async function load() {
    try {
      location = await apiJson('GET', '/api/locations');
      cloud = location.registered ? await apiJson('GET', '/api/cloud') : null;
      if (cloud?.available) location = await apiJson('GET', '/api/locations');        // the name may have changed in the portal
      paired = !!cloud?.paired;
      links = location.registered ? (await apiJson('GET', '/api/locations/links')).links ?? [] : [];
      const players = cloud?.available ? await apiJson('GET', '/api/cloud/players') : null;
      matches = players?.available ? players : null;
      await loadScenes();
    } catch (e) {
      console.error('load failed:', e);
    }
  }

  async function loadScenes() {
    const res = cloud?.paired ? await apiJson('GET', '/api/cloud/scenes') : null;
    scenes = res?.available ? res : null;
  }

  async function syncScenes() {
    const res = await call('/api/cloud/scenes/sync');
    if (!res) return;
    scenes = res;
    if (!res.error) message = t('Scenes loaded.');
  }

  async function bringScenes(knownPin = '') {
    if (!await confirmDialog(t('Bring {n} scenes of this installation with their sounds into the account {email}? They keep playing here and are edited in the portal from then on.', { n: scenes.own, email: cloud.email }))) return;
    const pin = knownPin || await pinDialog(t('Enter your PIN'));
    if (!pin) return;
    const res = await call('/api/cloud/scenes/import', { pin });
    await loadScenes();
    if (!res) return;
    message = t('{n} scenes are in the account now.', { n: res.imported });
    if (res.left_out.length) message += ' ' + t('Sounds that stay here only, because they are missing or larger than 2 MB: {files}.', { files: res.left_out.join(', ') });
  }

  async function call(url, body) {
    busy = true; error = ''; message = '';
    try {
      const res = await apiJson('POST', url, body);
      if (res.error) { error = res.error; return null; }
      if (res.ok !== true) { error = t('Unexpected answer from Breakfast. Restart it and reload this page.'); return null; }
      return res;
    } catch (e) {
      error = String(e);
      return null;
    } finally {
      busy = false;
    }
  }

  function stopWaiting() {
    clearInterval(timer);
    timer = null;
    pairing = null;
  }

  // Asks the server whether the code was confirmed, until it was or the code ran out.
  async function check() {
    if (!pairing) return;
    if (Date.now() > pairing.until) {
      stopWaiting();
      error = t('The code ran out. Create a new one.');
      return;
    }
    try {
      const now = await apiJson('GET', '/api/cloud');
      if (now.paired) {
        const { pin } = pairing;            // typed for the pairing a moment ago
        cloud = now;
        stopWaiting();
        message = t('Paired with {email}.', { email: now.email });
        await loadScenes();
        if (scenes?.own && scenes.sound_directory) await bringScenes(pin);
      }
    } catch (e) { /* asked again in a moment */ }
  }

  async function connect() {
    const pin = newPin;
    const res = await call('/api/locations/register', { address, name, pin });
    if (!res) return;
    newPin = '';
    onmoved?.({ relay_url: res.relay_url });
    await load();
    if (cloud?.available) await pair(pin);
    else message = t('Connected.');
  }

  async function setPin() {
    if (!await call('/api/locations/pin', { pin: newPin })) return;
    newPin = '';
    message = t('PIN set.');
    await load();
  }

  async function pair(knownPin = '') {
    const pin = knownPin || await pinDialog(t('Enter your PIN'));
    if (!pin) return;
    const res = await call('/api/cloud/pair', { pin });
    if (!res) return;
    stopWaiting();
    pairing = { code: res.code, url: res.url, qr: res.qr || '', until: Date.now() + res.expires_in_s * 1000, pin };
    timer = setInterval(check, Math.max(2, res.interval_s) * 1000);
  }

  async function changePin() {
    if (changing.fresh !== changing.again) { error = t('The new PINs do not match.'); return; }
    if (!await call('/api/locations/change-pin', { pin: changing.old, new_pin: changing.fresh })) return;
    changing = null;
    message = t('PIN changed.');
  }

  async function disconnect() {
    if (!await confirmDialog(t('Disconnect this board from {email}? Players stay connected with their accounts.', { email: cloud.email }))) return;
    const pin = await pinDialog(t('Enter your PIN'));
    if (!pin) return;
    if (await call('/api/cloud/unpair', { pin })) {
      await load();
      message = t('Disconnected.');
    }
  }

  async function signOff() {
    if (!await confirmDialog(t('Remove this board from the server? Its links to other boards end, everything stored here stays.'))) return;
    const pin = await pinDialog(t('Enter your PIN'));
    if (!pin) return;
    if (await call('/api/locations/unregister', { pin })) {
      stopWaiting();
      await load();
      message = t('Removed.');
    }
  }

  async function switchServer() {
    if (!await confirmDialog(t('Move this location to {address}? Online play, the circle and the voice chats use that server from then on.', { address: target.trim() }))) return;
    const pin = await pinDialog(t('Enter your PIN'));
    if (!pin) return;
    const res = await call('/api/cloud/switch', { address: target.trim(), pin });
    if (res) {
      onmoved?.(res);
      target = '';
      await load();
      message = t('Moved. This location now uses the new server.');
    }
  }

  const noEnter = (e) => { if (e.key === 'Enter') e.preventDefault(); };

  onMount(load);
  onDestroy(() => clearInterval(timer));
</script>

{#snippet pinRow(label, key)}
  <div class="row"><label for="pin-{key}">{label}</label><input type="password" id="pin-{key}" inputmode="numeric" autocomplete="off" maxlength="8" bind:value={changing[key]} onkeydown={noEnter}></div>
{/snippet}

{#if location?.available}
  <div class="section">
    <div class="title">{t('Breakfast Cloud')} {#if location.registered}<button type="button" class="btn small" onclick={load}>{t('Refresh')}</button>{/if}</div>
    {#if !location.registered}
      {#if location.removed}<p class="note warn">{t('The connection of this board was removed in Breakfast Cloud. Connect it again.')}</p>{/if}
      <p class="note">{t('Connect this board with your account: online matches, scenes, voice packs and your statistics. Playing works without it.')}</p>
      <div class="row"><label for="cloudAddress">{t('Address')}</label><input type="text" id="cloudAddress" autocomplete="off" placeholder="cloud.example.org" bind:value={address} onkeydown={noEnter}></div>
      <div class="row"><label for="cloudName">{t('Name of the board')}</label><input type="text" id="cloudName" autocomplete="off" maxlength="24" placeholder={t('e.g. Home')} bind:value={name} onkeydown={noEnter}></div>
      <div class="row"><label for="cloudPin">{t('New PIN')}</label><input type="password" id="cloudPin" inputmode="numeric" autocomplete="off" maxlength="8" placeholder={t('4 to 8 digits')} bind:value={newPin} onkeydown={noEnter}></div>
      <div class="buttons"><button type="button" class="btn" disabled={busy || !address?.trim() || !name.trim() || !newPin} onclick={connect}>{t('Connect')}</button></div>
    {:else}
      <div class="facts">
        <span>{t('Name of the board')}</span><strong>{location.name}</strong>
        {#if cloud?.available}<span>{t('Account')}</span><strong>{cloud.paired ? cloud.email : t('not connected')}</strong>{/if}
        <span>{t('Linked boards')}</span><strong>{links.length ? links.map((l) => l.peer.name).join(', ') : t('none')}</strong>
        {#if matches && (matches.sent || matches.pending)}<span>{t('Matches')}</span><strong>{t('{sent} sent, {pending} waiting', { sent: matches.sent, pending: matches.pending })}</strong>{/if}
      </div>
      {#if matches?.error}<p class="note error">{matches.error}</p>{/if}
      {#if cloud?.paired}<p class="note">{t('You change the name and link boards in the portal:')} <a href="{portal}/#/installations" target="_blank" rel="noopener noreferrer">{portal}</a></p>{/if}
      {#if !location.pin_set}
        <p class="note warn">{t('No PIN is set. Choose a PIN of 4 to 8 digits.')}</p>
        <div class="row wide"><input type="password" inputmode="numeric" autocomplete="off" maxlength="8" placeholder={t('New PIN')} aria-label={t('New PIN')} bind:value={newPin} onkeydown={noEnter}><button type="button" class="btn" disabled={busy || !newPin} onclick={setPin}>{t('Set PIN')}</button></div>
      {:else if cloud?.error}
        <p class="note warn">{cloud.error}</p>
      {:else if cloud && !cloud.available}
        <p class="note">{t('This location is at a relay without accounts. Once its data has been moved to a Breakfast Cloud server, enter the address of that server: the location keeps its name, its links and its circle.')}</p>
        <div class="row wide"><input type="text" autocomplete="off" placeholder="cloud.example.org" aria-label={t('Server address')} bind:value={target} onkeydown={noEnter}><button type="button" class="btn" disabled={busy || !target.trim()} onclick={switchServer}>{t('Move')}</button></div>
      {:else if cloud && !cloud.paired && pairing}
        <div class="pairing">
          {#if pairing.qr}<div class="qr" role="img" aria-label={t('QR code of the pairing page')}>{@html pairing.qr}</div>{/if}
          <div>
            <p class="code">{pairing.code}</p>
            <p class="note">{t('Scan the QR code or open the portal, log in and type the code. It is valid for 10 minutes.')}</p>
            <p class="note"><a href={pairing.url} target="_blank" rel="noopener noreferrer">{pairing.url}</a></p>
            <p class="note">{t('Waiting for the confirmation…')}</p>
          </div>
        </div>
      {/if}

      {#if scenes}
        <p class="note">{t('Scenes from the account: {n}. They are edited in the portal, loaded every few minutes and play without the internet.', { n: scenes.loaded })}</p>
        {#if !scenes.sound_directory}<p class="note warn">{t('Scenes of the account are loaded once a sound directory is set.')}</p>{/if}
        {#if scenes.error}<p class="note warn">{scenes.error}</p>{/if}
        {#if scenes.own_shared}<p class="note">{t('{n} scenes are shared with the circle and stay here.', { n: scenes.own_shared })}</p>{/if}
      {/if}
      {#if changing}
        {@render pinRow(t('Old PIN'), 'old')}
        {@render pinRow(t('New PIN'), 'fresh')}
        {@render pinRow(t('Repeat new PIN'), 'again')}
        <div class="buttons">
          <button type="button" class="btn" disabled={busy || !changing.old || !changing.fresh || !changing.again} onclick={changePin}>{t('Change PIN')}</button>
          <button type="button" class="btn" onclick={() => { changing = null; error = ''; }}>{t('Cancel')}</button>
        </div>
      {:else if location.pin_set}
        <div class="buttons">
          {#if cloud?.available && !cloud.paired}<button type="button" class="btn" disabled={busy} onclick={() => pair()}>{pairing ? t('New code') : t('Connect')}</button>{/if}
          {#if scenes}
            <button type="button" class="btn" disabled={busy || !scenes.sound_directory} onclick={syncScenes}>{t('Load scenes now')}</button>
            {#if scenes.own}<button type="button" class="btn" disabled={busy || !scenes.sound_directory} onclick={() => bringScenes()}>{t('Bring own scenes into the account')}</button>{/if}
          {/if}
          <button type="button" class="btn" disabled={busy} onclick={() => { changing = { old: '', fresh: '', again: '' }; error = ''; message = ''; }}>{t('Change PIN')}</button>
          {#if cloud?.paired}<button type="button" class="btn" disabled={busy} onclick={disconnect}>{t('Disconnect')}</button>
          {:else}<button type="button" class="btn" disabled={busy} onclick={signOff}>{t('Remove from the server')}</button>{/if}
        </div>
      {/if}
    {/if}
    {#if error}<p class="note error">{error}</p>{/if}
    {#if message}<p class="note">{message}</p>{/if}
  </div>
{/if}

<style>
  .section {
    background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow); backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
    border-radius: 16px; padding: 1.25rem 1.4rem; margin-bottom: 1.25rem;
  }
  .title {
    font-size: 0.78rem; color: var(--muted); font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em;
    margin-bottom: 1rem; display: flex; align-items: center; gap: 0.5rem;
  }
  .facts { display: grid; grid-template-columns: 9rem 1fr; gap: 0.35rem 0.75rem; margin-bottom: 0.9rem; font-size: 0.95rem; }
  .facts span { color: var(--muted); }
  .facts strong { min-width: 0; overflow-wrap: anywhere; }
  .buttons { display: flex; flex-wrap: wrap; gap: 0.5rem; margin: 0.75rem 0; }
  .pairing { display: flex; flex-wrap: wrap; gap: 1.25rem; align-items: flex-start; margin: 1rem 0; }
  .qr { width: 200px; max-width: 100%; background: #fff; border-radius: 4px; }
  .qr :global(svg) { display: block; width: 100%; height: auto; }
  .code { font-family: monospace; font-size: 1.8rem; font-weight: 700; letter-spacing: 0.08em; color: var(--text); margin: 0 0 0.6rem; }
  .row { display: grid; grid-template-columns: 9rem 1fr; align-items: center; gap: 0.5rem; margin-bottom: 0.65rem; }
  .row.wide { grid-template-columns: 1fr auto; }
  .row label { font-size: 0.9rem; color: color-mix(in srgb, var(--text) 72%, transparent); }
  .row input {
    width: 100%; background: rgba(0, 0, 0, 0.25); border: 1px solid var(--glass-border);
    border-radius: 10px; color: var(--text); padding: 0.45rem 0.75rem; font-size: 0.9rem; font-family: inherit;
  }
  .row input:focus { outline: none; border-color: var(--accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--accent) 25%, transparent); }
  .note { font-size: 0.75rem; color: var(--muted); margin: 0 0 0.5rem; }
  .note a { color: var(--accent); word-break: break-all; }
  .note.warn { color: var(--yellow); }
  .note.error { color: var(--red); margin-top: 0.75rem; }
  .btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 8px; padding: 0.5rem 1rem; font-size: 0.9rem; font-weight: 600; font-family: inherit; cursor: pointer; transition: opacity 0.15s; }
  .btn.small { padding: 0.25rem 0.7rem; font-size: 0.8rem; text-transform: none; letter-spacing: 0; }
  .btn:hover { opacity: 0.85; }
  .btn:disabled { opacity: 0.4; cursor: default; }
  @media (max-width: 520px) {
    .row, .row.wide { grid-template-columns: 1fr; }
  }
</style>
