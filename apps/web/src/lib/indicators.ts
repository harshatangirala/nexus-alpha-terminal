// Mirrors services/api/nexus/indicators.py (same conventions; see docs/QUANT_METHODS.md).

export type Series = (number | null)[];

export function sma(values: number[], n: number): Series {
  if (n <= 0) throw new Error("n must be positive");
  const out: Series = new Array(values.length).fill(null);
  let acc = 0;
  for (let i = 0; i < values.length; i++) {
    acc += values[i];
    if (i >= n) acc -= values[i - n];
    if (i >= n - 1) out[i] = acc / n;
  }
  return out;
}

/** EMA with alpha = 2/(n+1), seeded with the SMA of the first n values. */
export function ema(values: number[], n: number): Series {
  if (n <= 0) throw new Error("n must be positive");
  const out: Series = new Array(values.length).fill(null);
  if (values.length < n) return out;
  const alpha = 2 / (n + 1);
  let prev = values.slice(0, n).reduce((a, b) => a + b, 0) / n;
  out[n - 1] = prev;
  for (let i = n; i < values.length; i++) {
    prev = alpha * values[i] + (1 - alpha) * prev;
    out[i] = prev;
  }
  return out;
}
