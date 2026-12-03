import { useWallet } from '@txnlab/use-wallet-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { fromBase, quoteBuy, quoteSell, spotPrice, toBase, withSlippage } from './curve'
import {
  APP_ID,
  NETWORK,
  QUOTES,
  balanceOf,
  buyToken,
  launchToken,
  listTokens,
  quoteById,
  readGlobals,
  readToken,
  sellToken,
  type GlobalConfig,
  type TokenInfo,
  type Wallet,
} from './launcher'

const short = (a: string) => `${a.slice(0, 4)}…${a.slice(-4)}`
const errMsg = (e: unknown) => (e instanceof Error ? e.message : String(e))

export default function App() {
  const { wallets, activeAddress, transactionSigner, algodClient } = useWallet()
  const [globals, setGlobals] = useState<GlobalConfig | null>(null)
  const [tokens, setTokens] = useState<TokenInfo[]>([])
  const [selected, setSelected] = useState<TokenInfo | null>(null)
  const [error, setError] = useState('')

  const wallet: Wallet | null = useMemo(
    () => (activeAddress ? { address: activeAddress, signer: transactionSigner } : null),
    [activeAddress, transactionSigner],
  )

  const refresh = useCallback(async () => {
    if (APP_ID === 0n) return
    try {
      const [g, t] = await Promise.all([readGlobals(algodClient), listTokens(algodClient)])
      setGlobals(g)
      setTokens(t)
      setSelected((s) => (s ? (t.find((x) => x.pool.poolId === s.pool.poolId) ?? s) : s))
    } catch (e) {
      setError(errMsg(e))
    }
  }, [algodClient])

  useEffect(() => {
    void refresh()
  }, [refresh])

  return (
    <div className="page">
      <header>
        <div>
          <h1>ROO7 <span>Meme Launcher</span></h1>
          <p className="muted">
            Fair-launch memecoins on Algorand · {NETWORK} · app {APP_ID.toString()}
          </p>
        </div>
        <div className="wallets">
          {activeAddress ? (
            <>
              <code>{short(activeAddress)}</code>
              <button onClick={() => wallets.find((w) => w.isActive)?.disconnect()}>Disconnect</button>
            </>
          ) : (
            wallets.map((w) => (
              <button key={w.id} onClick={() => w.connect()}>
                {w.metadata.name}
              </button>
            ))
          )}
        </div>
      </header>

      {APP_ID === 0n && <div className="error">Set VITE_APP_ID in web/.env (run scripts/deploy.py first).</div>}
      {error && <div className="error" onClick={() => setError('')}>{error}</div>}

      <section className="pairs">
        <h3>Pair your token with a deep-liquidity asset</h3>
        <div className="chips">
          {QUOTES.map((q) => (
            <span key={q.id} className="chip" title={`${q.name} · ASA ${q.id}`}>
              {q.symbol}
            </span>
          ))}
        </div>
      </section>

      <div className="grid">
        <LaunchForm wallet={wallet} globals={globals} onLaunched={refresh} onError={setError} />
        {selected ? (
          <TradePanel
            key={selected.pool.poolId.toString()}
            token={selected}
            wallet={wallet}
            feeBps={globals?.feeBps ?? 100n}
            onTraded={async () => {
              setSelected(await readToken(algodClient, selected.pool.poolId))
              void refresh()
            }}
            onError={setError}
            onClose={() => setSelected(null)}
          />
        ) : (
          <TokenList tokens={tokens} onSelect={setSelected} />
        )}
      </div>
    </div>
  )
}

function LaunchForm(props: {
  wallet: Wallet | null
  globals: GlobalConfig | null
  onLaunched: () => void
  onError: (e: string) => void
}) {
  const { algodClient } = useWallet()
  const [name, setName] = useState('')
  const [unit, setUnit] = useState('')
  const [url, setUrl] = useState('')
  const [supply, setSupply] = useState('1000000000')
  const [decimals, setDecimals] = useState(6)
  const [quoteId, setQuoteId] = useState(QUOTES[0]?.id ?? 0)
  const [busy, setBusy] = useState(false)
  const [done, setDone] = useState('')
  const quote = quoteById(quoteId)

  const submit = async () => {
    if (!props.wallet || !props.globals) return
    setBusy(true)
    setDone('')
    try {
      const { tokenId } = await launchToken(algodClient, props.wallet, {
        name: name.trim(),
        unitName: unit.trim().toUpperCase(),
        url: url.trim(),
        total: toBase(supply, decimals),
        decimals,
        quoteId: BigInt(quoteId),
        launchFee: props.globals.launchFee,
      })
      setDone(`Launched ${unit.toUpperCase()} — ASA ${tokenId}`)
      props.onLaunched()
    } catch (e) {
      props.onError(errMsg(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card">
      <h2>Launch a memecoin</h2>
      <label>Name<input maxLength={32} value={name} onChange={(e) => setName(e.target.value)} placeholder="Roo Seven" /></label>
      <label>Ticker<input maxLength={8} value={unit} onChange={(e) => setUnit(e.target.value)} placeholder="ROO7" /></label>
      <label>Website / image URL<input maxLength={96} value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://…" /></label>
      <div className="row">
        <label>Supply<input value={supply} onChange={(e) => setSupply(e.target.value)} /></label>
        <label>Decimals<input type="number" min={0} max={19} value={decimals} onChange={(e) => setDecimals(Number(e.target.value))} /></label>
      </div>
      <label>
        Pair with
        <select value={quoteId} onChange={(e) => setQuoteId(Number(e.target.value))}>
          {QUOTES.map((q) => (
            <option key={q.id} value={q.id}>{q.symbol} — {q.name}</option>
          ))}
        </select>
      </label>
      <ul className="muted small">
        <li>100% of supply goes into a locked bonding-curve pool — no team allocation, no rug.</li>
        <li>Token is immutable: no freeze, no clawback, no manager.</li>
        <li>Opening market cap ≈ {quote?.virtual_reserve.toLocaleString()} {quote?.symbol}.</li>
        <li>Launch fee: {props.globals ? fromBase(props.globals.launchFee, 6) : '…'} ALGO + ~0.13 ALGO storage deposit.</li>
      </ul>
      <button className="primary" disabled={!props.wallet || busy || !name || !unit || props.globals?.paused} onClick={submit}>
        {!props.wallet ? 'Connect a wallet' : busy ? 'Launching…' : props.globals?.paused ? 'Launches paused' : 'Launch'}
      </button>
      {done && <p className="ok">{done}</p>}
    </div>
  )
}

function TokenList(props: { tokens: TokenInfo[]; onSelect: (t: TokenInfo) => void }) {
  return (
    <div className="card">
      <h2>Launched tokens</h2>
      {props.tokens.length === 0 && <p className="muted">No tokens yet — be the first.</p>}
      <table>
        <thead>
          <tr><th>Token</th><th>Pair</th><th>Liquidity</th><th>Sold</th></tr>
        </thead>
        <tbody>
          {props.tokens.map((t) => {
            const q = quoteById(t.pool.quoteId)
            return (
              <tr key={t.pool.poolId.toString()} onClick={() => props.onSelect(t)}>
                <td><b>{t.unitName}</b> <span className="muted">{t.name}</span></td>
                <td>{q?.symbol ?? t.pool.quoteId.toString()}</td>
                <td>{fromBase(t.pool.realQuote, q?.decimals ?? 6, 2)} {q?.symbol}</td>
                <td><SoldBar token={t} /></td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function SoldBar({ token }: { token: TokenInfo }) {
  const k = Number(token.pool.virtualQuote) // supply = reserve * (V + R) / V
  const supply = (Number(token.pool.tokenReserve) * (k + Number(token.pool.realQuote))) / k
  const pct = Math.max(0, Math.min(100, 100 * (1 - Number(token.pool.tokenReserve) / supply)))
  return (
    <div className="bar" title={`${pct.toFixed(2)}% of supply bought`}>
      <div style={{ width: `${pct}%` }} />
    </div>
  )
}

function TradePanel(props: {
  token: TokenInfo
  wallet: Wallet | null
  feeBps: bigint
  onTraded: () => void
  onError: (e: string) => void
  onClose: () => void
}) {
  const { algodClient } = useWallet()
  const { pool, decimals, unitName } = props.token
  const q = quoteById(pool.quoteId)
  const qDec = q?.decimals ?? 6
  const qSym = q?.symbol ?? `ASA ${pool.quoteId}`
  const [side, setSide] = useState<'buy' | 'sell'>('buy')
  const [amount, setAmount] = useState('')
  const [slippage, setSlippage] = useState(100n) // 1%
  const [busy, setBusy] = useState(false)
  const [bal, setBal] = useState<{ quote: bigint; token: bigint } | null>(null)

  useEffect(() => {
    if (!props.wallet) return
    void Promise.all([
      balanceOf(algodClient, props.wallet.address, pool.quoteId),
      balanceOf(algodClient, props.wallet.address, pool.tokenId),
    ]).then(([quote, token]) => setBal({ quote, token }))
  }, [algodClient, props.wallet, pool])

  let parsed = 0n
  try {
    parsed = amount ? toBase(amount, side === 'buy' ? qDec : decimals) : 0n
  } catch {
    parsed = 0n
  }
  const expected = parsed > 0n ? (side === 'buy' ? quoteBuy(pool, parsed, props.feeBps) : quoteSell(pool, parsed, props.feeBps)) : 0n
  const priceInQuote = (spotPrice(pool) * 10 ** decimals) / 10 ** qDec

  const trade = async () => {
    if (!props.wallet || parsed === 0n) return
    setBusy(true)
    try {
      const minOut = withSlippage(expected, slippage)
      if (side === 'buy') await buyToken(algodClient, props.wallet, pool, parsed, minOut)
      else await sellToken(algodClient, props.wallet, pool, parsed, minOut)
      setAmount('')
      props.onTraded()
    } catch (e) {
      props.onError(errMsg(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="card">
      <div className="row between">
        <h2>{unitName} <span className="muted">/ {qSym}</span></h2>
        <button onClick={props.onClose}>← All tokens</button>
      </div>
      <p className="muted small">
        {props.token.name} · ASA {pool.tokenId.toString()} · creator {short(pool.creator)}
        {props.token.url && <> · <a href={props.token.url} target="_blank" rel="noreferrer">link</a></>}
      </p>
      <div className="stats">
        <div><span>Price</span><b>{priceInQuote.toPrecision(4)} {qSym}</b></div>
        <div><span>Liquidity</span><b>{fromBase(pool.realQuote, qDec, 4)} {qSym}</b></div>
        <div><span>In pool</span><b>{fromBase(pool.tokenReserve, decimals, 0)}</b></div>
      </div>
      <div className="tabs">
        <button className={side === 'buy' ? 'active' : ''} onClick={() => { setSide('buy'); setAmount('') }}>Buy</button>
        <button className={side === 'sell' ? 'active' : ''} onClick={() => { setSide('sell'); setAmount('') }}>Sell</button>
      </div>
      <label>
        {side === 'buy' ? `Pay (${qSym})` : `Sell (${unitName})`}
        <input value={amount} onChange={(e) => setAmount(e.target.value)} placeholder="0.0" inputMode="decimal" />
      </label>
      {bal && (
        <p className="muted small">
          Balance: {side === 'buy' ? `${fromBase(bal.quote, qDec)} ${qSym}` : `${fromBase(bal.token, decimals)} ${unitName}`}
        </p>
      )}
      <p>
        You receive ≈ <b>{side === 'buy' ? `${fromBase(expected, decimals)} ${unitName}` : `${fromBase(expected, qDec)} ${qSym}`}</b>
      </p>
      <label className="small">
        Slippage
        <select value={slippage.toString()} onChange={(e) => setSlippage(BigInt(e.target.value))}>
          <option value="50">0.5%</option>
          <option value="100">1%</option>
          <option value="300">3%</option>
          <option value="1000">10%</option>
        </select>
      </label>
      <button className="primary" disabled={!props.wallet || busy || expected === 0n} onClick={trade}>
        {!props.wallet ? 'Connect a wallet' : busy ? 'Confirming…' : side === 'buy' ? `Buy ${unitName}` : `Sell ${unitName}`}
      </button>
      <p className="muted small">Fee {Number(props.feeBps) / 100}% per trade. Opt-ins are added automatically.</p>
    </div>
  )
}
