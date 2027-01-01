<script>
  import { t } from '../../lib/i18n.js';
  // The sessions with saved pictures of the dart detection: each can be left out, the rest is downloaded as one zip.
  let { sessions, size, ondelete = null } = $props();

  let left = $state({});                // session id -> left out of the export
  const chosen = $derived(sessions.filter((s) => !left[s.id]));
  const bytes = $derived(chosen.reduce((sum, s) => sum + s.bytes, 0));
  const url = $derived(`/api/detection/recordings/export?${chosen.map((s) => `session=${s.id}`).join('&')}`);
  const chooseAll = (on) => (left = on ? {} : Object.fromEntries(sessions.map((s) => [s.id, true])));
  const when = (iso) => new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
</script>

<p class="note">{t('The pictures show the area in front of the board, including hands and arms.')} {t('The zip is only downloaded; nothing is uploaded.')}</p>
<div class="list">
  <table>
    <thead><tr><td><input type="checkbox" aria-label={t('Select all')} title={t('Select all')} checked={chosen.length === sessions.length}
      indeterminate={chosen.length > 0 && chosen.length < sessions.length} onchange={(e) => chooseAll(e.currentTarget.checked)}></td><td>{t('Session')}</td><td>{t('Darts')}</td><td>{t('Size')}</td></tr></thead>
    <tbody>
      {#each sessions as s (s.id)}
        <tr>
          <td><input type="checkbox" id={s.id} checked={!left[s.id]} onchange={(e) => (left[s.id] = !e.currentTarget.checked)}></td>
          <td><label for={s.id}>{when(s.start)}</label></td><td>{s.darts}</td><td>{size(s.bytes)}</td>
        </tr>
      {/each}
    </tbody>
  </table>
</div>
<div class="buttons">
  {#if chosen.length}
    <a class="btn" href={url} download>{t('Export')} ({size(bytes)})</a>
  {:else}
    <button class="btn" disabled>{t('Export')}</button>
  {/if}
  {#if ondelete}<button class="btn" onclick={ondelete}>{t('Delete pictures')}</button>{/if}
</div>

<style>
  .note { font-size: 0.85rem; color: var(--muted); margin: 0 0 0.7rem; }
  .list { max-height: 20rem; overflow-y: auto; }
  table { border-collapse: collapse; font-size: 0.9rem; }
  td { padding: 0.25rem 1.2rem 0.25rem 0; }
  thead td { color: var(--muted); font-size: 0.8rem; }
  label { cursor: pointer; }
  .buttons { display: flex; gap: 0.6rem; align-items: center; margin-top: 0.8rem; }
  .btn { background: var(--glass); border: 1px solid var(--glass-border); color: var(--text); border-radius: 10px; padding: 0.45rem 1rem; font: inherit; cursor: pointer; text-decoration: none; }
  .btn:hover:not(:disabled) { border-color: var(--accent); color: var(--accent); }
  .btn:disabled { opacity: 0.5; cursor: default; }
</style>
