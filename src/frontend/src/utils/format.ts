export function formatUsd(value: number | undefined | null, compact = false): string {
  if (value === undefined || value === null || Number.isNaN(value)) {
    return "--";
  }
  if (compact && Math.abs(value) >= 1_000_000) {
    return `$${(value / 1_000_000).toFixed(2)}M`;
  }
  if (compact && Math.abs(value) >= 1_000) {
    return `$${(value / 1_000).toFixed(1)}K`;
  }
  return new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 2,
  }).format(value);
}

export function formatPct(ratio: number | undefined | null, decimals = 2): string {
  if (ratio === undefined || ratio === null || Number.isNaN(ratio)) {
    return "--";
  }
  return `${(ratio * 100).toFixed(decimals)}%`;
}

export function formatRawPct(pctValue: number | undefined | null, decimals = 2): string {
  if (pctValue === undefined || pctValue === null || Number.isNaN(pctValue)) {
    return "--";
  }
  return `${pctValue.toFixed(decimals)}%`;
}

export function formatNumber(value: unknown, decimals = 4): string {
  if (typeof value !== "number" || Number.isNaN(value)) {
    return "--";
  }
  return value.toFixed(decimals);
}

export function shortDigest(hex: string | undefined | null, keep = 10): string {
  if (!hex) {
    return "--";
  }
  if (hex.length <= keep * 2) {
    return hex;
  }
  return `${hex.slice(0, keep)}...${hex.slice(-6)}`;
}
