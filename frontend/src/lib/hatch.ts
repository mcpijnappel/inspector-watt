// Diagonal lines over a rectangle of a canvas: something is missing there (a stretch the analyzer missed, a lost piece of
// a log).
export function hatch(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, color: string, scale = 1, alpha = 0.7) {
  ctx.save();
  ctx.beginPath();
  ctx.rect(x, y, w, h);
  ctx.clip();
  ctx.strokeStyle = color;
  ctx.globalAlpha = alpha;
  ctx.lineWidth = scale;
  ctx.setLineDash([]);
  for (let p = x - h; p < x + w; p += 5 * scale) {
    ctx.beginPath();
    ctx.moveTo(p, y + h);
    ctx.lineTo(p + h, y);
    ctx.stroke();
  }
  ctx.restore();
}
