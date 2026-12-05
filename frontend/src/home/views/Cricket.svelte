<script>
  import { openTv } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // Home's Cricket page only handles the setup and the finished screen. The live view is the TV view's job; starting a
  // match navigates there, and landing here while a match is running redirects.
  import { cricket } from '../../lib/stores/cricket.js';
  import CricketSetup from './CricketSetup.svelte';
  import CricketFinished from './CricketFinished.svelte';
  import PageHeader from '../../lib/components/PageHeader.svelte';

  $effect(() => {
    if ($cricket && $cricket.active && $cricket.state !== 'finished') openTv();
  });
</script>

<PageHeader title={t('Cricket')}>
  {#snippet info()}
    <p>{t('Close 15 to 20 and the bull with three marks each: a single is one mark, a double two, a treble three; the single bull one, the bullseye two. Marks beyond the third score the number as long as an opponent still has it open. Whoever has closed everything and is not behind on points wins the leg.')}</p>
    <p><strong>{t('Game settings:')}</strong></p>
    <ul>
      <li><strong>{t('Standard')}:</strong> {t('The points go to the thrower.')}</li>
      <li><strong>{t('Cut-Throat')}:</strong> {t('The points go to every opponent who still has the number open; the fewest points win.')}</li>
      <li><strong>{t('No Score')}:</strong> {t('No points: whoever closes everything first wins.')}</li>
      <li><strong>{t('Tactics')}:</strong> {t('Like Standard, with the numbers 10 to 20 and the bull.')}</li>
      <li><strong>{t('Max Rounds')}:</strong> {t('After that many rounds the best score wins the leg. Equal scores play one more round, until one side leads.')}</li>
      <li><strong>{t('Legs to win')}:</strong> {t('The first side to win that many legs wins the match. The start alternates from leg to leg.')}</li>
      <li><strong>{t('Teams')}:</strong> {t('Teams of equal size share the marks and points; their players take turns. No computer players in teams.')}</li>
      <li><strong>{t('Bull-Off')}:</strong> {t('One player of every side throws one dart at the bull, the closest starts and the others follow by distance.')}</li>
      <li><strong>{t('Computer opponent')}:</strong> {t('Adds a computer player at one of five stages, from beginner to pro, so one person can play a full match.')}</li>
    </ul>
  {/snippet}
</PageHeader>

{#if $cricket && $cricket.state === 'finished'}
  <CricketFinished />
{:else if !($cricket && $cricket.active)}
  <CricketSetup />
{/if}
