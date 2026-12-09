// Where a click on a camera picture lies in the picture's own pixels. The picture may be shown scaled and, with `object-fit: contain`,
// with bars beside or above it; both are taken out. Returns { x, y }.
export function pictureClick(ev) {
  const img = ev.currentTarget;
  const box = img.getBoundingClientRect();
  const fit = getComputedStyle(img).objectFit;
  const sx = box.width / img.naturalWidth, sy = box.height / img.naturalHeight;
  const scale = fit === 'cover' ? Math.max(sx, sy) : fit === 'contain' ? Math.min(sx, sy) : null;
  if (scale == null) return { x: (ev.clientX - box.left) / sx, y: (ev.clientY - box.top) / sy };
  return {
    x: (ev.clientX - box.left - (box.width - img.naturalWidth * scale) / 2) / scale,
    y: (ev.clientY - box.top - (box.height - img.naturalHeight * scale) / 2) / scale,
  };
}
