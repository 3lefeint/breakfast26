<script>
  import { openTv } from '../../lib/router.js';
  import { t } from '../../lib/i18n.js';
  // Home's Killer page only handles the setup and the finished screen. The live view is the TV view's job;
  // starting a game navigates there, and landing here while a game is already running (back
  // button, another device started it) redirects.
  import { killer } from '../../lib/stores/killer.js';
  import KillerSetup from './KillerSetup.svelte';
  import KillerFinished from './KillerFinished.svelte';
  import PageHeader from '../../lib/components/PageHeader.svelte';

  $effect(() => {
    if ($killer && $killer.active && $killer.state !== 'finished') {
      openTv();
    }
  });
</script>

<PageHeader title={t('Killer')}>
  {#snippet info()}
    <p>{t('Everyone gets a number and three lives. A double on your own number makes you a killer, from then on you take one life from an opponent with every double on their number. Last one standing wins.')}</p>
    <p><strong>{t('Game settings:')}</strong></p>
    <ul>
      <li><strong>{t('Order')}:</strong> {t('Bull-off: everybody throws one dart at the bull, the closest one starts and the others follow by distance. Random: the order is drawn.')}</li>
      <li><strong>{t('Number')}:</strong> {t('Weak hand: everybody throws one dart with the other hand, in the order of the game, and gets the number it hits; a double makes a killer at once. Random: the numbers are drawn.')}</li>
      <li><strong>{t('Becoming a killer')}:</strong> {t('A double on your own number always makes you a killer. With 2 singles in one round or 3 singles across rounds, singles on your own number count too (inner and outer; triples and the bull do not).')}</li>
      <li><strong>{t('Singles')}:</strong> {t('Singles take lives too, not only doubles (triples never do).')}</li>
      <li><strong>{t('Own goal')}:</strong> {t('A killer who hits their own number loses a life.')}</li>
      <li><strong>{t('Triple: killer status')}:</strong> {t("A triple on another player's number takes that player's killer status, or gives it to a player who has none. No life is taken.")}</li>
      <li><strong>{t('Triple: life')}:</strong> {t("A triple on another player's number gives that player a life, also above three. A player who is out stays out.")}</li>
      <li><strong>{t('Computer opponent')}:</strong> {t('Adds a computer player at one of five stages, from beginner to pro, so one person can play a full match.')}</li>
    </ul>
  {/snippet}
</PageHeader>

{#if $killer && $killer.state === 'finished'}
  <KillerFinished />
{:else if !($killer && $killer.active)}
  <KillerSetup />
{/if}
