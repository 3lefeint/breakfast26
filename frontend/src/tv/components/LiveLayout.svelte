<script>
  // The layout of the nine live game views: the player card above the list on the left, the board on the right,
  // Cancel in the bottom right corner of the board box. On a phone everything stacks and the page scrolls (the
  // list keeps its own scroll box), the board takes the full width and Cancel stands in the flow below it.
  // The boxes are here once, so the views only bring their content (#168).
  let { head = null, card, list, board, cancelLabel = null, onCancel = null } = $props();
</script>

<div class="live">
  <div class="live-main">
    {#if head}{@render head()}{/if}
    <div class="live-card">{@render card()}</div>
    <div class="live-list">{@render list()}</div>
  </div>
  <div class="live-board">
    {@render board()}
    {#if cancelLabel}
      <button type="button" class="live-cancel" onclick={onCancel}>{cancelLabel}</button>
    {/if}
  </div>
</div>

<style>
  .live { flex: 1; display: flex; gap: 1.5vw; padding: 1.3vw 2vw; min-height: 0; min-width: 0; }
  .live-main { flex: 3 1 0; min-width: 0; display: flex; flex-direction: column; gap: 1.2vw; min-height: 0; }
  .live-card {
    flex: 0 0 21vw; display: flex; flex-direction: column; justify-content: space-between; gap: 1vw; padding: 2vw 2.2vw 1.5vw;
    border-radius: 24px; background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
    backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  }
  .live-list {
    flex: 1 1 0; overflow: hidden; display: flex; flex-direction: column; min-height: 0; padding: 1.2vw 1.6vw;
    border-radius: 24px; background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
    backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur);
  }
  .live-board {
    position: relative; pointer-events: none; flex: 2 1 0; min-width: 0; display: flex; align-items: center; justify-content: center; padding: 1.5vw;
    border-radius: 24px; background: var(--glass); border: 1px solid var(--glass-border); box-shadow: var(--glass-shadow);
    backdrop-filter: var(--glass-blur); -webkit-backdrop-filter: var(--glass-blur); --board-max: min(100%, 78vh);
  }
  .live-cancel {
    position: absolute; bottom: 1.2vw; right: 1.4vw; pointer-events: auto; z-index: 3;
    background: var(--glass); border: 1px solid var(--glass-border); box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.2);
    border-radius: 999px; padding: 0.6rem 1.4rem; color: var(--muted); font-family: inherit; font-weight: 600;
    font-size: clamp(0.9rem, 1.2vw, 1.3rem); cursor: pointer; transition: border-color 0.15s, color 0.15s, background 0.15s;
  }
  .live-cancel:hover { border-color: var(--red); color: var(--red); background: rgba(248, 113, 113, 0.08); }
  /* The number list of a view: a fill that takes what the player card leaves, and the box that scrolls inside it.
     Both are snippet content of the views, so they are styled from here with :global. */
  .live-list :global(.list-fill) { position: relative; flex: 1 1 0; min-height: 0; }
  .live-list :global(.list-scroll) { position: absolute; inset: 0; overflow-y: auto; }

  @media (max-width: 800px) {
    .live { flex-direction: column; gap: 3vw; padding: 3vw; }
    .live-main { flex: 0 0 auto; gap: 3vw; }
    .live-card { flex: 0 0 auto; padding: 4vw; }
    /* As high as its rows, up to 45vh: a short list leaves the room to the board, a long one scrolls. */
    .live-list { flex: 0 1 auto; height: auto; max-height: 45vh; overflow-y: auto; padding: 3vw; }
    .live-list :global(.list-fill) { position: static; flex: 0 0 auto; }
    .live-list :global(.list-scroll) { position: static; inset: auto; overflow-y: visible; }
    /* Cancel stands under the board: the board box stacks its content on a phone. */
    .live-board { flex: 0 0 auto; flex-direction: column; padding: 3vw; }
    .live-cancel { position: static; align-self: flex-end; margin-top: 3vw; }
  }
</style>
