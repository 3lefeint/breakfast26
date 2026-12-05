<script>
  // The marks of a number in Cricket, drawn the classic way: one mark a slash, two an X, three (closed) a circle with
  // the X in it. No marks draws nothing.
  let { marks = 0 } = $props();
</script>

<svg class="mark" viewBox="0 0 24 24" aria-label={String(marks)}>
  {#if marks >= 1}<path d="M6 18 18 6" />{/if}
  {#if marks >= 2}<path d="M6 6l12 12" />{/if}
  {#if marks >= 3}<circle cx="12" cy="12" r="10" />{/if}
</svg>

<style>
  .mark { width: 1.6em; height: 1.6em; fill: none; stroke: currentColor; stroke-width: 2.6; stroke-linecap: round; display: block; }
</style>
