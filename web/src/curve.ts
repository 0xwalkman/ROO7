// Bonding-curve math, mirroring contracts/meme_launcher/contract.py exactly (floor rounding).
export const BPS = 10_000n

export interface Pool {
  poolId: bigint
  tokenId: bigint
  creator: string
  quoteId: bigint
  tokenReserve: bigint
  virtualQuote: bigint
  realQuote: bigint
}

export function amountOut(amountIn: bigint, reserveIn: bigint, reserveOut: bigint): bigint {
  return (amountIn * reserveOut) / (reserveIn + amountIn)
}

/** Tokens received when paying `quoteIn` (fee taken from the input). */
export function quoteBuy(pool: Pool, quoteIn: bigint, feeBps: bigint): bigint {
  const fee = (quoteIn * feeBps) / BPS
  return amountOut(quoteIn - fee, pool.virtualQuote + pool.realQuote, pool.tokenReserve)
}

/** Quote received when selling `tokensIn` (fee taken from the output). 0 if not enough liquidity. */
export function quoteSell(pool: Pool, tokensIn: bigint, feeBps: bigint): bigint {
  const gross = amountOut(tokensIn, pool.tokenReserve, pool.virtualQuote + pool.realQuote)
  if (gross > pool.realQuote) return 0n
  return gross - (gross * feeBps) / BPS
}

/** Spot price: quote base units per 1 token base unit, as a float. */
export function spotPrice(pool: Pool): number {
  return Number(pool.virtualQuote + pool.realQuote) / Number(pool.tokenReserve)
}

/** Apply slippage tolerance (in bps) to an expected output. */
export function withSlippage(expected: bigint, slippageBps: bigint): bigint {
  return (expected * (BPS - slippageBps)) / BPS
}

export function toBase(amount: string, decimals: number): bigint {
  const [whole, frac = ''] = amount.trim().split('.')
  if (!/^\d*$/.test(whole) || !/^\d*$/.test(frac)) throw new Error('invalid amount')
  return BigInt((whole || '0') + frac.padEnd(decimals, '0').slice(0, decimals))
}

export function fromBase(amount: bigint, decimals: number, maxFrac = 6): string {
  const s = amount.toString().padStart(decimals + 1, '0')
  const whole = s.slice(0, s.length - decimals)
  const frac = decimals ? s.slice(s.length - decimals).slice(0, maxFrac).replace(/0+$/, '') : ''
  return BigInt(whole).toLocaleString('en-US') + (frac ? '.' + frac : '')
}
