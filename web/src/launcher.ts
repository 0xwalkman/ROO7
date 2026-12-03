// On-chain client for the MemeLauncher app (algosdk v3 + ARC-56 spec).
import algosdk from 'algosdk'
import spec from '../../artifacts/MemeLauncher.arc56.json'
import quotesConfig from '../../config/quotes.json'
import type { Pool } from './curve'

export type NetworkName = 'mainnet' | 'testnet' | 'localnet'

export const NETWORK = (import.meta.env.VITE_NETWORK ?? 'testnet') as NetworkName
export const APP_ID = BigInt(import.meta.env.VITE_APP_ID ?? 0)
export const APP_ADDRESS = algosdk.getApplicationAddress(APP_ID).toString()

// Keep in sync with LAUNCH_MBR in the contract.
export const LAUNCH_MBR = 100_000n + 2_500n + 400n * (9n + 72n)

export interface QuoteAsset {
  id: number
  symbol: string
  name: string
  decimals: number
  virtual_reserve: number
}

export const QUOTES: QuoteAsset[] =
  (quotesConfig as unknown as Record<string, QuoteAsset[]>)[NETWORK === 'localnet' ? 'testnet' : NETWORK] ?? []

export const quoteById = (id: bigint | number) => QUOTES.find((q) => BigInt(q.id) === BigInt(id))

const contract = new algosdk.ABIContract({
  name: spec.name,
  methods: spec.methods.map((m) => ({
    name: m.name,
    args: m.args.map((a) => ({ type: a.type, name: a.name })),
    returns: { type: m.returns.type },
  })),
})
const method = (name: string) => contract.getMethodByName(name)

const POOL_TYPE = algosdk.ABIType.from('(uint64,address,uint64,uint64,uint64,uint64)')
const enc = new TextEncoder()
const u64 = (n: bigint) => algosdk.bigIntToBytes(n, 8)
const poolBox = (poolId: bigint) => ({ appIndex: 0, name: new Uint8Array([...enc.encode('p'), ...u64(poolId)]) })
const quoteBox = (quoteId: bigint) => ({ appIndex: 0, name: new Uint8Array([...enc.encode('q'), ...u64(quoteId)]) })

export interface TokenInfo {
  pool: Pool
  name: string
  unitName: string
  decimals: number
  url: string
}

export interface GlobalConfig {
  feeBps: bigint
  launchFee: bigint
  totalLaunches: bigint
  paused: boolean
}

export async function readGlobals(algod: algosdk.Algodv2): Promise<GlobalConfig> {
  const app = await algod.getApplicationByID(APP_ID).do()
  const gs = new Map<string, bigint>()
  for (const kv of app.params?.globalState ?? []) {
    gs.set(new TextDecoder().decode(kv.key), BigInt(kv.value.uint ?? 0))
  }
  return {
    feeBps: gs.get('fee_bps') ?? 100n,
    launchFee: gs.get('launch_fee') ?? 1_000_000n,
    totalLaunches: gs.get('total_launches') ?? 0n,
    paused: (gs.get('paused') ?? 0n) === 1n,
  }
}

export async function readPool(algod: algosdk.Algodv2, poolId: bigint): Promise<Pool> {
  const box = await algod.getApplicationBoxByName(APP_ID, poolBox(poolId).name).do()
  const [tokenId, creator, quoteId, tokenReserve, virtualQuote, realQuote] = POOL_TYPE.decode(box.value) as [
    bigint,
    string,
    bigint,
    bigint,
    bigint,
    bigint,
  ]
  return { poolId, tokenId, creator, quoteId, tokenReserve, virtualQuote, realQuote }
}

/** All launched tokens, newest first. */
export async function listTokens(algod: algosdk.Algodv2): Promise<TokenInfo[]> {
  const { boxes } = await algod.getApplicationBoxes(APP_ID).do()
  const ids = boxes
    .map((b) => b.name)
    .filter((n) => n.length === 9 && n[0] === 'p'.charCodeAt(0))
    .map((n) => algosdk.bytesToBigInt(n.slice(1)))
    .sort((a, b) => (a > b ? -1 : 1))
  return Promise.all(ids.map((id) => readToken(algod, id)))
}

export async function readToken(algod: algosdk.Algodv2, poolId: bigint): Promise<TokenInfo> {
  const pool = await readPool(algod, poolId)
  const asset = await algod.getAssetByID(pool.tokenId).do()
  return {
    pool,
    name: asset.params!.name ?? '',
    unitName: asset.params!.unitName ?? '',
    decimals: asset.params!.decimals,
    url: asset.params!.url ?? '',
  }
}

export async function isOptedIn(algod: algosdk.Algodv2, address: string, assetId: bigint): Promise<boolean> {
  if (assetId === 0n) return true
  try {
    await algod.accountAssetInformation(address, assetId).do()
    return true
  } catch {
    return false
  }
}

async function params(algod: algosdk.Algodv2, innerTxns = 0) {
  const sp = await algod.getTransactionParams().do()
  if (innerTxns > 0) {
    sp.flatFee = true
    sp.fee = BigInt(sp.minFee) * BigInt(1 + innerTxns)
  }
  return sp
}

export interface Wallet {
  address: string
  signer: algosdk.TransactionSigner
}

export interface LaunchArgs {
  name: string
  unitName: string
  url: string
  total: bigint
  decimals: number
  quoteId: bigint
  launchFee: bigint
}

/** Launch a token. Returns { poolId, tokenId }. Retries if another launch lands first. */
export async function launchToken(
  algod: algosdk.Algodv2,
  w: Wallet,
  a: LaunchArgs,
): Promise<{ poolId: bigint; tokenId: bigint }> {
  for (let attempt = 0; ; attempt++) {
    const poolId = (await readGlobals(algod)).totalLaunches + 1n
    try {
      const tokenId = await launchOnce(algod, w, a, poolId)
      return { poolId, tokenId }
    } catch (e) {
      // Another launch took this pool id between our read and submit: the box ref is stale.
      if (attempt < 2 && /box/i.test(String(e))) continue
      throw e
    }
  }
}

async function launchOnce(algod: algosdk.Algodv2, w: Wallet, a: LaunchArgs, poolId: bigint): Promise<bigint> {
  const atc = new algosdk.AtomicTransactionComposer()
  const pay = algosdk.makePaymentTxnWithSuggestedParamsFromObject({
    sender: w.address,
    receiver: APP_ADDRESS,
    amount: a.launchFee + LAUNCH_MBR,
    suggestedParams: await params(algod),
  })
  atc.addMethodCall({
    appID: APP_ID,
    method: method('launch'),
    methodArgs: [{ txn: pay, signer: w.signer }, a.name, a.unitName, a.url, a.total, a.decimals, a.quoteId],
    boxes: [quoteBox(a.quoteId), poolBox(poolId)],
    sender: w.address,
    signer: w.signer,
    suggestedParams: await params(algod, 1),
  })
  const res = await atc.execute(algod, 4)
  return res.methodResults[0].returnValue as bigint
}

function optInTxn(w: Wallet, assetId: bigint, sp: algosdk.SuggestedParams) {
  return algosdk.makeAssetTransferTxnWithSuggestedParamsFromObject({
    sender: w.address,
    receiver: w.address,
    amount: 0,
    assetIndex: assetId,
    suggestedParams: sp,
  })
}

export async function buyToken(
  algod: algosdk.Algodv2,
  w: Wallet,
  pool: Pool,
  quoteIn: bigint,
  minOut: bigint,
): Promise<bigint> {
  const atc = new algosdk.AtomicTransactionComposer()
  const sp = await params(algod)
  if (!(await isOptedIn(algod, w.address, pool.tokenId))) {
    atc.addTransaction({ txn: optInTxn(w, pool.tokenId, sp), signer: w.signer })
  }
  const payment =
    pool.quoteId === 0n
      ? algosdk.makePaymentTxnWithSuggestedParamsFromObject({ sender: w.address, receiver: APP_ADDRESS, amount: quoteIn, suggestedParams: sp })
      : algosdk.makeAssetTransferTxnWithSuggestedParamsFromObject({
          sender: w.address,
          receiver: APP_ADDRESS,
          amount: quoteIn,
          assetIndex: pool.quoteId,
          suggestedParams: sp,
        })
  atc.addMethodCall({
    appID: APP_ID,
    method: method(pool.quoteId === 0n ? 'buy_with_algo' : 'buy_with_asset'),
    methodArgs: [{ txn: payment, signer: w.signer }, pool.poolId, pool.tokenId, minOut],
    boxes: [poolBox(pool.poolId), quoteBox(pool.quoteId)],
    sender: w.address,
    signer: w.signer,
    suggestedParams: await params(algod, 1),
  })
  const res = await atc.execute(algod, 4)
  return res.methodResults[0].returnValue as bigint
}

export async function sellToken(
  algod: algosdk.Algodv2,
  w: Wallet,
  pool: Pool,
  tokensIn: bigint,
  minOut: bigint,
): Promise<bigint> {
  const atc = new algosdk.AtomicTransactionComposer()
  const sp = await params(algod)
  if (!(await isOptedIn(algod, w.address, pool.quoteId))) {
    atc.addTransaction({ txn: optInTxn(w, pool.quoteId, sp), signer: w.signer })
  }
  const axfer = algosdk.makeAssetTransferTxnWithSuggestedParamsFromObject({
    sender: w.address,
    receiver: APP_ADDRESS,
    amount: tokensIn,
    assetIndex: pool.tokenId,
    suggestedParams: sp,
  })
  atc.addMethodCall({
    appID: APP_ID,
    method: method('sell'),
    methodArgs: [{ txn: axfer, signer: w.signer }, pool.poolId, minOut],
    appForeignAssets: pool.quoteId === 0n ? [] : [pool.quoteId],
    boxes: [poolBox(pool.poolId), quoteBox(pool.quoteId)],
    sender: w.address,
    signer: w.signer,
    suggestedParams: await params(algod, 1),
  })
  const res = await atc.execute(algod, 4)
  return res.methodResults[0].returnValue as bigint
}

export async function balanceOf(algod: algosdk.Algodv2, address: string, assetId: bigint): Promise<bigint> {
  if (assetId === 0n) {
    const info = await algod.accountInformation(address).do()
    return BigInt(info.amount) - BigInt(info.minBalance)
  }
  try {
    const h = await algod.accountAssetInformation(address, assetId).do()
    return BigInt(h.assetHolding?.amount ?? 0)
  } catch {
    return 0n
  }
}
