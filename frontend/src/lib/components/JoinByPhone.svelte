<script>
  import { onDestroy, onMount } from 'svelte';
  import { apiJson } from '../api.js';
  import { t } from '../i18n.js';
  import { shownName } from '../util.js';
  // The QR code beside the player selection: a person opens it with the phone, picks a name in the own account and is a player here. Only an
  // installation that belongs to an account has one. Who joins while the page is open goes into the game that is set up.

  let { onadded } = $props();

  const EVERY_MS = 5000;
  const KEY = 'joinByPhone';         // whether there was a code the last time: the place is kept free then, so nothing moves

  let shown = $state(remembered());
  let qr = $state('');
  let joined = $state('');
  let linked = null;                 // the names seen so far, null before the first answer
  let timer = null;
  let gone = false;

  function remembered() {
    try { return localStorage.getItem(KEY) === '1'; } catch (e) { return false; }
  }

  function remember(on) {
    shown = on;
    try { localStorage.setItem(KEY, on ? '1' : '0'); } catch (e) { /* the page moves a little then */ }
  }

  async function look() {
    if (!document.hidden) {
      const res = await apiJson('GET', '/api/cloud/join').catch(() => null);
      if (gone) return;
      if (res?.available) {
        remember(true);
        qr = res.qr;
        const fresh = linked ? res.linked.filter((name) => !linked.includes(name)) : [];
        linked = res.linked;
        for (const name of fresh) onadded(name);
        if (fresh.length) {
          joined = fresh.map(shownName).join(', ');
          apiJson('POST', '/api/cloud/matches/sync').catch(() => null);        // loads the spoken name
        }
      } else if (res && !res.error) {
        remember(false);
        return;
      } else if (!linked) {
        shown = false;               // the server cannot be reached; the next look may find it
      }
    }
    timer = setTimeout(look, EVERY_MS);
  }

  onMount(look);
  onDestroy(() => { gone = true; clearTimeout(timer); });
</script>

{#if shown}
  <div class="join">
    <div class="qr" role="img" aria-label={t('QR code to play along')}>{@html qr}</div>
    <div aria-live="polite">
      <strong>{joined ? t('{player} is in.', { player: joined }) : t('Play along with your phone')}</strong>
      <p>{t('Scan the code. With an account your matches from every board come together.')}</p>
    </div>
  </div>
{/if}

<style>
  .join { display: flex; align-items: center; gap: 0.9rem; max-width: 34rem; margin-top: 0.8rem; }
  .qr { flex: none; width: 8.5rem; height: 8.5rem; background: #fff; border-radius: 10px; overflow: hidden; }
  .qr :global(svg) { display: block; width: 100%; height: 100%; }
  strong { font-size: 0.95rem; }
  p { margin: 0.25rem 0 0; color: var(--muted); font-size: 0.8rem; line-height: 1.4; }
</style>
