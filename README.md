# ROO7 Meme Launcher (Algorand)

A fair-launch memecoin launchpad on Algorand. Anyone can mint a memecoin in one
transaction and it is instantly tradable against a **deep-liquidity quote asset** of
their choice.

## Pairing assets (mainnet)

| Symbol | ASA id | Why |
|---|---|---|
| ALGO  | native (0) | Native gas token; deepest pairs on every Algorand DEX |
| USDC  | 31566704   | Circle's native USDC on Algorand |
| USDt  | 312769     | Tether's native USDt on Algorand |
| goBTC | 386192725  | Algomint-wrapped BTC |
| goETH | 386195940  | Algomint-wrapped ETH |
| xALGO | 1134696561 | Folks Finance liquid-staked ALGO |

The whitelist lives in [`config/quotes.json`](config/quotes.json) and on-chain in the
app's boxes; the admin can add or disable quote assets at any time with `add_quote` /
`configure_quote`. **Check every ID on an explorer such as [Lora](https://lora.algokit.io)
before a mainnet deploy.**

## How it works

```
creator ──launch(pay 1 ALGO + MBR)──▶ MemeLauncher app ──inner txn──▶ new ASA (100% supply to the pool)
trader  ──pay ALGO / send USDC…  ──▶ buy_with_algo / buy_with_asset ──▶ tokens out (x·y=k)
trader  ──send tokens            ──▶ sell                           ──▶ quote asset out
```

* **Bonding curve with virtual reserves.** Each pool is a constant-product curve
  `token_reserve · (virtual_quote + real_quote) = k`. The virtual reserve (per quote asset,
  ~US$5k by default) sets the opening price, so a launch needs no seed liquidity.
* **Rug-proof by construction.**
  * The ASA has no manager, reserve, freeze or clawback address.
  * The whole supply sits in the pool: there is no team allocation. Creators who want a bag
    buy on the curve like everyone else.
  * Quote assets paid in can only leave through `sell`. The admin can withdraw only the
    fees the contract tracks, never pool liquidity.
  * Trading can't be paused (only new launches can), and the app can't be updated or deleted.
* **Fees.** Trade fee of 1% by default (hard-capped at 5%), taken in the quote asset.
  Launch fee of 1 ALGO by default, plus ~0.13 ALGO storage deposit (ASA holding + pool box).
* **Pool IDs.** Pools are keyed by a sequential pool id (`total_launches + 1`) rather than the
  new asset id, because Algorand requires box references up front and the asset id isn't
  known until the launch runs.

### Contract methods

| Method | Who | Notes |
|---|---|---|
| `launch(pay, name, unit, url, total, decimals, quote_id) → asset_id` | anyone | outer fee must cover 1 inner txn (2× min fee) |
| `buy_with_algo(pay, pool_id, token, min_out) → tokens` | anyone | buyer must be opted in to `token` |
| `buy_with_asset(axfer, pool_id, token, min_out) → tokens` | anyone | for USDC/USDt/goBTC/goETH/xALGO pools |
| `sell(axfer, pool_id, min_out) → quote` | anyone | quote ASA must be in foreign assets |
| `get_pool`, `get_quote`, `quote_buy`, `quote_sell` | read-only | |
| `add_quote`, `configure_quote`, `set_fees`, `set_paused`, `set_admin`, `withdraw_fees` | admin | |

## Layout

```
contracts/meme_launcher/contract.py   Algorand Python (Puya) smart contract
artifacts/                            compiled TEAL + ARC-56 app spec
tests/                                offline unit tests (algorand-python-testing)
scripts/deploy.py                     deploy the app and whitelist the quote assets
config/quotes.json                    pairing assets per network
web/                                  React + Vite dApp (Pera, Defly, Lute wallets)
```

## Develop

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# compile + test the contract
puyapy contracts/meme_launcher --out-dir ../../artifacts --output-arc56 --no-output-arc32
pytest -q

# deploy (testnet first!)
export DEPLOYER_MNEMONIC="..."      # funded account; becomes admin
python scripts/deploy.py --network testnet
# prints VITE_NETWORK / VITE_APP_ID: put them in web/.env

# web app
cd web && npm install && npm run dev     # npm test runs the curve-math tests
```

## Status and caveats

* Contract logic is covered by 21 offline unit tests, and the curve maths in the UI by
  vitest tests mirroring the contract. It has **not** been run on LocalNet/TestNet from
  this repo yet, and it has **not been audited**. Deploy to TestNet and exercise
  launch/buy/sell before using it on mainnet with real funds.
* Possible next steps: "graduation" (move liquidity to a Tinyman v2 pool once a pool
  raises a target amount), token images via ARC-3/ARC-19 metadata, and an indexer-backed
  price chart from the `Launched`/`Traded` ARC-28 events.
