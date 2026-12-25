<script>
  import { onMount } from 'svelte';
  import { t } from '../../lib/i18n.js';
  // The voice pack of the caller (Settings → Audio & Voice → Caller): the packs of the account at Breakfast Cloud, the standard
  // packs and the folders of this installation. A choice counts at once, without Save and without a restart: a pack of the
  // account is loaded first and plays without the internet from then on, a standard pack generates the files it lacks.
  import { confirmDialog } from '../../lib/confirm.js';
  import { apiJson } from '../../lib/api.js';
  import { gameState } from '../../lib/stores/gameState.js';

  let packs = $state(null);          // the answer of /api/voice-packs
  let picked = $state('');
  let force = $state(false);
  let busy = $state(false);
  let error = $state('');

  let loading = $derived($gameState.cloud_pack?.loading || null);
  let generation = $derived($gameState.voicepack_generation);
  let account = $derived(packs?.account?.packs || []);
  let standard = $derived(packs?.standard.some((p) => p.name === picked));
  let gone = $derived(account.find((p) => 'cloud-' + p.id === picked)?.gone);
  let problem = $derived(error || t($gameState.cloud_pack?.error || packs?.account?.error || ''));
  const LANGUAGES = { de: t('German voice'), en: t('English voice') };

  async function load() {
    try {
      packs = await apiJson('GET', '/api/voice-packs');
      if (!busy && !$gameState.cloud_pack?.loading) picked = packs.chosen;
    } catch (e) {
      console.error('load failed:', e);
    }
  }
  onMount(load);

  // A download that ended, well or not: show what is in use now.
  let wasLoading = false;
  $effect(() => {
    const now = !!loading;
    if (wasLoading && !now) load();
    wasLoading = now;
  });

  async function choose() {
    busy = true; error = '';
    try {
      const res = await apiJson('POST', '/api/voice-packs/choose', { pack: picked });
      if (res.error) error = t(res.error);
    } catch (e) {
      error = String(e);
    } finally {
      busy = false;
    }
    if (error || !picked.startsWith('cloud-')) await load();
  }

  async function regenerate() {
    if (force && !await confirmDialog(t('Regenerate the ENTIRE voice pack? This can take several minutes.'))) return;
    const res = await apiJson('POST', '/api/voicepack/generate', { force, pack: picked }).catch((e) => ({ error: String(e) }));
    error = res.error ? t(res.error) : '';
  }

  const label = (p) => [p.name || t('Voice pack'), LANGUAGES[p.language], p.mine === false && p.by ? t('by {name}', { name: p.by }) : '',
    p.calls && packs.account.total && p.calls < packs.account.total ? t('{n} of {total} calls', { n: p.calls, total: packs.account.total }) : ''].filter(Boolean).join(' · ');

  let progress = $derived.by(() => {
    if (loading) return loading.total ? t('Loading… {done} / {total}', { done: loading.done, total: loading.total }) : t('Loading…');
    const s = generation;
    if (!s || !standard) return '';
    if (s.running) return t('Generating… {done} / {total} ({skipped} skipped)', { done: s.done + s.skipped, total: s.total, skipped: s.skipped });
    if (s.error) return t('Failed: {error}', { error: s.error });
    return s.total ? t('Done — {done} generated, {skipped} skipped.', { done: s.done, skipped: s.skipped }) : '';
  });
</script>

{#if packs?.available}
  <div class="settings-row">
    <label for="sVoicePack">{t('Pack')}</label>
    <select id="sVoicePack" bind:value={picked} onchange={choose} disabled={busy || !!loading}>
      {#if account.length}
        <optgroup label={t('From Breakfast Cloud')}>
          {#each account as p (p.id)}<option value={'cloud-' + p.id}>{label(p)}</option>{/each}
        </optgroup>
      {/if}
      <optgroup label={t('Standard')}>
        {#each packs.standard as p (p.name)}<option value={p.name}>{p.name} ({p.voice})</option>{/each}
      </optgroup>
      {#if packs.profiles.length}
        <optgroup label={t('Folders of this installation')}>
          {#each packs.profiles as p (p)}<option value={p}>{p}</option>{/each}
        </optgroup>
      {/if}
      <option value="">{t('(own sounds only)')}</option>
    </select>
  </div>
  {#if progress}<p class="note">{progress}</p>{/if}
  {#if problem}<p class="note error">{problem}</p>{/if}
  {#if gone}<p class="note">{t('This voice pack is no longer offered. It keeps playing here until you choose another one.')}</p>{/if}
  <p class="note">
    {packs.account?.available || packs.account?.error
      ? t('Voice packs are made and shared in the Breakfast Cloud portal. The chosen one is loaded here, stays up to date and plays without the internet.')
      : t('With an account at Breakfast Cloud you can make your own voice packs. Pair this installation under Connections.')}
  </p>
  {#if standard}
    <div class="settings-row"><label for="sVoicepackForce">{t('Force full regeneration')}</label><input type="checkbox" id="sVoicepackForce" bind:checked={force}></div>
    <button type="button" class="regenerate" onclick={regenerate} disabled={generation?.running}>{t('Regenerate voice pack')}</button>
    <p class="note">{t('Generates any missing sound files for the voice-pack')}</p>
  {/if}
{:else if packs}
  <p class="note">{t('Set the sounds directory below and restart Breakfast to choose a voice pack.')}</p>
{/if}

<style>
  .settings-row { display: grid; grid-template-columns: 8rem 1fr; align-items: center; gap: 0.5rem; margin-bottom: 0.65rem; }
  .settings-row label { font-size: 0.9rem; color: color-mix(in srgb, var(--text) 72%, transparent); }
  .settings-row input { justify-self: end; width: 1.2rem; height: 1.2rem; accent-color: var(--accent); cursor: pointer; }
  .settings-row select {
    min-width: 0; background: rgba(0, 0, 0, 0.25); border: 1px solid var(--glass-border);
    border-radius: 10px; color: var(--text); padding: 0.45rem 0.75rem; font-size: 0.9rem; font-family: inherit;
  }
  .settings-row select:disabled { opacity: 0.6; }
  .regenerate {
    width: 100%; margin-bottom: 0.5rem; padding: 0.5rem 1rem; border: 1px solid var(--glass-border); border-radius: 12px; background: var(--glass);
    color: var(--text); font: inherit; font-size: 0.95rem; font-weight: 600; cursor: pointer; transition: opacity 0.15s;
  }
  .regenerate:hover { opacity: 0.85; }
  .regenerate:disabled { opacity: 0.4; cursor: default; }
  .note { font-size: 0.75rem; color: var(--muted); margin: 0 0 0.5rem; }
  .note:last-child { margin-bottom: 0; }
  .note.error { color: var(--red); }
</style>
