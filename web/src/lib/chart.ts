// Pure geometry for the hourly charts, kept out of React so it can be unit tested.

export type Box = { width: number; height: number; top: number; right: number; bottom: number; left: number }

// Round a value range outward to a step, so the axis ticks land on whole numbers.
// Always at least one step tall, so a flat forecast still draws inside the plot.
export function niceDomain(values: number[], step = 5): [number, number] {
  if (!values.length) return [0, step]
  let lo = Math.floor(Math.min(...values) / step) * step
  let hi = Math.ceil(Math.max(...values) / step) * step
  if (hi === lo) {
    lo -= step
    hi += step
  }
  return [lo, hi]
}

export function ticks([lo, hi]: [number, number], step: number): number[] {
  const out: number[] = []
  for (let v = lo; v <= hi + 1e-9; v += step) out.push(v)
  return out
}

// Pick the smallest tick step that splits the domain into at most `max` intervals.
export function tickStep([lo, hi]: [number, number], max = 5): number {
  for (const s of [1, 2, 5, 10, 20, 25, 50]) if ((hi - lo) / s <= max) return s
  return 100
}

export function linear(domain: [number, number], range: [number, number]) {
  const [d0, d1] = domain
  const [r0, r1] = range
  const k = d1 === d0 ? 0 : (r1 - r0) / (d1 - d0)
  return (v: number) => r0 + (v - d0) * k
}

// X position of hour i: centered in its slot, so bars and the line share one axis.
export function slotX(i: number, n: number, box: Box): number {
  const w = box.width - box.left - box.right
  return box.left + (w / n) * (i + 0.5)
}

export function slotWidth(n: number, box: Box): number {
  return (box.width - box.left - box.right) / n
}

// SVG path through the points; a missing value breaks the line instead of drawing to zero.
export function linePath(values: (number | null)[], x: (i: number) => number, y: (v: number) => number): string {
  let d = ''
  let pen = false
  values.forEach((v, i) => {
    if (v === null) {
      pen = false
      return
    }
    d += `${pen ? 'L' : 'M'}${x(i).toFixed(1)},${y(v).toFixed(1)}`
    pen = true
  })
  return d
}

// Center x for a label `w` wide that wants to sit at `cx`, kept inside [lo, hi] and clear of the
// taken spans (other labels on the same row). It slides to the nearer free side of a span it
// would overlap, so a direct label never prints on top of a day name.
export function dodge(cx: number, w: number, taken: [number, number][], lo: number, hi: number, gap = 4): number {
  const fit = (c: number) => Math.max(lo + w / 2, Math.min(hi - w / 2, c))
  const clear = (c: number) => taken.every(([a, b]) => c + w / 2 + gap <= a || c - w / 2 - gap >= b)
  const c = fit(cx)
  if (clear(c)) return c
  const options = taken
    .flatMap(([a, b]) => [a - gap - w / 2, b + gap + w / 2])
    .map(fit)
    .filter(clear)
    .sort((p, q) => Math.abs(p - cx) - Math.abs(q - cx))
  return options[0] ?? c
}

// Nearest hour index to a pointer x, clamped to the data.
export function nearestIndex(px: number, n: number, box: Box): number {
  const w = slotWidth(n, box)
  return Math.max(0, Math.min(n - 1, Math.floor((px - box.left) / w)))
}
