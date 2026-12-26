<script>
  import { onDestroy, onMount } from 'svelte';
  import { apiJson } from '../api.js';
  import { t } from '../i18n.js';
  import { shownName } from '../util.js';
  // The QR code of one player: the person scans it with the phone, logs in (or makes an account there) and is this player from then on. The
  // dialog closes by itself once the server says so.

  let { player, onconnected, onclose } = $props();

  const EVERY_MS = 4000;

  let code = $state(null);           // { url, qr }
  let error = $state('');
  let renewAt = 0;
  let timer = null;
  let gone = false;

  async function look() {
    if (Date.now() >= renewAt) {
      const res = await apiJson('POST', '/api/cloud/players/connect', { player }).catch((e) => ({ error: String(e) }));
      if (gone) return;
      if (res.error) { error = t(res.error); return; }
      code = res;
      renewAt = Date.now() + res.renew_in_s * 1000;
    } else {
      const res = await apiJson('GET', '/api/cloud/players').catch(() => null);
      if (gone) return;
      if (res?.linked?.some((p) => p.name === player)) { onconnected(res); return; }
    }
    timer = setTimeout(look, EVERY_MS);
  }

  onMount(look);
  onDestroy(() => { gone = true; clearTimeout(timer); });
</script>

<svelte:window onkeydown={(e) => e.key === 'Escape' && onclose()} />

<div class="overlay">
  <button type="button" class="backdrop" aria-label={t('Close')} onclick={onclose}></button>
  <div class="box" role="dialog" aria-modal="true" aria-label={t('Connect {player}', { player: shownName(player) })}>
    <h2>{t('Connect {player}', { player: shownName(player) })}</h2>
    <div class="qr" role="img" aria-label={t('QR code to connect {player}', { player: shownName(player) })}>{#if code}{@html code.qr}{/if}</div>
    {#if error}<p class="error">{error}</p>
    {:else}<p>{t('Are you {player}? Scan the code with your phone and log in, or create your account there. Your matches come along, the old ones too.', { player: shownName(player) })}</p>{/if}
    <button type="button" class="btn" onclick={onclose}>{t('Cancel')}</button>
  </div>
</div>

<style>
  .overlay { position: fixed; inset: 0; z-index: 300; display: flex; align-items: center; justify-content: center; padding: 1.5rem 1rem; }
  .backdrop { position: absolute; inset: 0; background: rgba(3, 8, 20, 0.6); backdrop-filter: blur(6px); -webkit-backdrop-filter: blur(6px); border: none; padding: 0; cursor: default; }
  .box {
    position: relative; width: 100%; max-width: 400px; max-height: 100%; overflow-y: auto; padding: 1.5rem; border-radius: 20px; text-align: center;
    background: var(--surface); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
  }
  h2 { margin: 0 0 1rem; font-size: 1.15rem; }
  .qr { width: 260px; max-width: 100%; aspect-ratio: 1; margin: 0 auto 1rem; background: #fff; border-radius: 10px; overflow: hidden; }
  .qr :global(svg) { display: block; width: 100%; height: 100%; }
  p { margin: 0 0 1.1rem; color: var(--muted); font-size: 0.9rem; line-height: 1.45; }
  .error { color: var(--red); }
  .btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 10px; padding: 0.5rem 1.2rem; font-size: 0.9rem; font-weight: 600; font-family: inherit; cursor: pointer; }
  .btn:hover { border-color: var(--accent); }
</style>
