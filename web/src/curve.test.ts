import { describe, expect, it } from 'vitest'
import { fromBase, quoteBuy, quoteSell, toBase, type Pool } from './curve'

const SUPPLY = 1_000_000_000_000_000n
const fresh = (): Pool => ({ poolId: 1n, tokenId: 1n, creator: '', quoteId: 0n, tokenReserve: SUPPLY, virtualQuote: 30_000_000_000n, realQuote: 0n })

describe('curve', () => {
  it('matches the contract formula for a buy', () => {
    const paid = 100_000_000n
    const net = paid - paid / 100n
    expect(quoteBuy(fresh(), paid, 100n)).toBe((net * SUPPLY) / (30_000_000_000n + net))
  })

  it('round trip loses only fees + rounding', () => {
    const pool = fresh()
    const paid = 1_000_000_000n
    const out = quoteBuy(pool, paid, 100n)
    pool.tokenReserve -= out
    pool.realQuote += paid - paid / 100n
    const back = quoteSell(pool, out, 100n)
    expect(back).toBeLessThan(paid)
    expect(back).toBeGreaterThan((paid * 979n) / 1000n)
  })

  it('refuses sells beyond real liquidity', () => {
    expect(quoteSell(fresh(), 1000n, 100n)).toBe(0n)
  })

  it('converts units', () => {
    expect(toBase('1.5', 6)).toBe(1_500_000n)
    expect(toBase('0.00000001', 8)).toBe(1n)
    expect(fromBase(1_500_000n, 6)).toBe('1.5')
    expect(fromBase(123n, 0)).toBe('123')
  })
})
