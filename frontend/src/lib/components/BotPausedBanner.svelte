<script>
  import { t } from '../i18n.js';
  import { api } from '../api.js';
  // After an undo or a correction the bot that is up waits until the player releases it: here, or with Next player.
  let { paused = false, game } = $props();

  const release = () => api('POST', `/api/${game}/continue-bot`);
</script>

{#if paused}
  <div class="banner">
    <span>{t('Bot paused')}</span>
    <button class="btn-b" onclick={release}>{t('Continue bot')}</button>
  </div>
{/if}

<style>
  .banner { display: flex; align-items: center; justify-content: space-between; gap: 1vw; border-radius: 10px; padding: 0.6vw 1vw; margin-bottom: 1vw;
            font-size: clamp(0.8rem, 1.4vw, 1.4rem); border: 1px solid var(--accent); color: var(--accent); background: var(--surface); }
  .btn-b { background: var(--bg); border: 1px solid var(--border); color: var(--text); border-radius: 8px; padding: 0.3vw 1vw; font: inherit; cursor: pointer; }
  .btn-b:hover { border-color: var(--accent); }
</style>
