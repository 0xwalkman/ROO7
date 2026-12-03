"""ROO7 Meme Launcher: a memecoin launchpad for Algorand.

Every token launched here:
  * is a standard ASA with NO manager / reserve / freeze / clawback address, so it is
    immutable and nobody can freeze or claw back holders' balances,
  * has its ENTIRE supply placed into an on-chain bonding-curve pool held by this app,
  * is paired with ONE whitelisted, high-liquidity quote asset chosen at launch
    (ALGO, USDC, USDt, goBTC, goETH, xALGO, ... — admin-managed whitelist).

The pool is a constant-product (x * y = k) curve with a *virtual* quote reserve, so a
launch needs no seed liquidity. Quote assets paid in by buyers stay locked in the
contract and can only leave through sells, so neither the creator nor the admin can
pull liquidity. The app itself is not updatable or deletable.
"""

from algopy import (
    Account,
    ARC4Contract,
    Asset,
    BoxMap,
    Global,
    GlobalState,
    String,
    Txn,
    UInt64,
    arc4,
    gtxn,
    itxn,
    op,
    subroutine,
)

BPS = 10_000
MAX_FEE_BPS = 500  # trade fee can never exceed 5%
ALGO_ID = 0

# Minimum-balance requirement (µALGO) the launcher takes on per launch:
#   100_000 for holding the new ASA + box MBR for the pool record
#   (2_500 + 400 * (key bytes + value bytes)).
POOL_BOX_MBR = 2_500 + 400 * (9 + 72)  # key = b"p" + pool id, value = Pool (72 bytes)
LAUNCH_MBR = 100_000 + POOL_BOX_MBR
# Box MBR for a quote config + 100_000 for opting the app into the quote ASA.
QUOTE_BOX_MBR = 2_500 + 400 * (9 + 25)  # key = b"q" + uint64, value = QuoteConfig


class QuoteConfig(arc4.Struct):
    # Virtual quote reserve each new pool starts with, in the quote's base units.
    # It sets the opening price and the depth of the curve.
    virtual_reserve: arc4.UInt64
    # Protocol trade fees accrued in this quote asset (base units).
    accrued_fees: arc4.UInt64
    # Tokens launched against this quote asset.
    launches: arc4.UInt64
    enabled: arc4.Bool


class Pool(arc4.Struct):
    token_id: arc4.UInt64
    creator: arc4.Address
    quote_id: arc4.UInt64
    token_reserve: arc4.UInt64  # launched tokens still in the pool
    virtual_quote: arc4.UInt64  # fixed at launch
    real_quote: arc4.UInt64  # quote actually held for this pool


class Launched(arc4.Struct):
    pool_id: arc4.UInt64
    token_id: arc4.UInt64
    quote_id: arc4.UInt64
    creator: arc4.Address
    supply: arc4.UInt64


class Traded(arc4.Struct):
    pool_id: arc4.UInt64
    token_id: arc4.UInt64
    trader: arc4.Address
    is_buy: arc4.Bool
    quote_amount: arc4.UInt64
    token_amount: arc4.UInt64
    fee: arc4.UInt64


@subroutine
def mul_div(a: UInt64, b: UInt64, c: UInt64) -> UInt64:
    """floor(a * b / c) with a 128-bit intermediate product."""
    hi, lo = op.mulw(a, b)
    return op.divw(hi, lo, c)


@subroutine
def amount_out(amount_in: UInt64, reserve_in: UInt64, reserve_out: UInt64) -> UInt64:
    """Constant-product output, rounded down (in the pool's favour)."""
    return mul_div(amount_in, reserve_out, reserve_in + amount_in)


class MemeLauncher(ARC4Contract):
    def __init__(self) -> None:
        self.admin = GlobalState(Txn.sender)
        self.fee_bps = GlobalState(UInt64(100))  # 1% trade fee
        self.launch_fee = GlobalState(UInt64(1_000_000))  # 1 ALGO
        self.launch_fees = GlobalState(UInt64(0))  # accrued launch fees, µALGO
        self.total_launches = GlobalState(UInt64(0))  # also the id of the newest pool
        self.paused = GlobalState(False)
        self.quotes = BoxMap(UInt64, QuoteConfig, key_prefix=b"q")
        self.pools = BoxMap(UInt64, Pool, key_prefix=b"p")

    # ================================================================= admin

    @subroutine
    def _only_admin(self) -> None:
        assert Txn.sender == self.admin.value, "admin only"

    @arc4.abimethod
    def add_quote(self, mbr_pay: gtxn.PaymentTransaction, quote_id: UInt64, virtual_reserve: UInt64) -> None:
        """Whitelist a quote asset (0 = ALGO). Pays the box MBR (+ ASA opt-in MBR)."""
        self._only_admin()
        assert quote_id not in self.quotes, "quote exists"
        assert virtual_reserve > 0, "virtual reserve must be > 0"
        mbr = UInt64(QUOTE_BOX_MBR)
        if quote_id != ALGO_ID:
            mbr += Global.asset_opt_in_min_balance
            itxn.AssetTransfer(
                xfer_asset=Asset(quote_id),
                asset_receiver=Global.current_application_address,
                asset_amount=0,
                fee=0,
            ).submit()
        assert mbr_pay.receiver == Global.current_application_address, "pay the app"
        assert mbr_pay.amount >= mbr, "insufficient MBR payment"
        self.quotes[quote_id] = QuoteConfig(
            virtual_reserve=arc4.UInt64(virtual_reserve),
            accrued_fees=arc4.UInt64(0),
            launches=arc4.UInt64(0),
            enabled=arc4.Bool(True),  # noqa: FBT003
        )

    @arc4.abimethod
    def configure_quote(self, quote_id: UInt64, virtual_reserve: UInt64, enabled: bool) -> None:
        """Change a quote's virtual reserve (affects FUTURE launches only) or (dis)able it."""
        self._only_admin()
        assert virtual_reserve > 0, "virtual reserve must be > 0"
        cfg = self.quotes[quote_id].copy()
        cfg.virtual_reserve = arc4.UInt64(virtual_reserve)
        cfg.enabled = arc4.Bool(enabled)
        self.quotes[quote_id] = cfg.copy()

    @arc4.abimethod
    def set_fees(self, fee_bps: UInt64, launch_fee: UInt64) -> None:
        self._only_admin()
        assert fee_bps <= MAX_FEE_BPS, "fee too high"
        self.fee_bps.value = fee_bps
        self.launch_fee.value = launch_fee

    @arc4.abimethod
    def set_paused(self, paused: bool) -> None:
        """Pause new launches. Trading can never be paused, so holders can always exit."""
        self._only_admin()
        self.paused.value = paused

    @arc4.abimethod
    def set_admin(self, new_admin: arc4.Address) -> None:
        self._only_admin()
        self.admin.value = new_admin.native

    @arc4.abimethod
    def withdraw_fees(self, quote_id: UInt64, receiver: arc4.Address) -> UInt64:
        """Withdraw accrued trade fees for one quote (and, for ALGO, launch fees too).

        Only fee balances tracked by the contract are withdrawable; pool liquidity is not.
        """
        self._only_admin()
        cfg = self.quotes[quote_id].copy()
        amount = cfg.accrued_fees.as_uint64()
        cfg.accrued_fees = arc4.UInt64(0)
        self.quotes[quote_id] = cfg.copy()
        if quote_id == ALGO_ID:
            amount += self.launch_fees.value
            self.launch_fees.value = UInt64(0)
        if amount > 0:
            self._send_quote(quote_id, receiver.native, amount)
        return amount

    # ================================================================ launch

    @arc4.abimethod
    def launch(
        self,
        pay: gtxn.PaymentTransaction,
        name: String,
        unit_name: String,
        url: String,
        total: UInt64,
        decimals: UInt64,
        quote_id: UInt64,
    ) -> UInt64:
        """Mint a new memecoin and open its bonding-curve pool against `quote_id`.

        `pay` must send the app launch_fee + LAUNCH_MBR µALGO. The outer transaction
        must cover 1 extra min fee for the inner asset-creation transaction.
        Pools are keyed by a sequential pool id (total_launches + 1) rather than the new
        asset id, so the caller can reference the pool box before the asset exists.
        Returns the new token's asset id.
        """
        assert not self.paused.value, "launches paused"
        assert quote_id in self.quotes, "quote not whitelisted"
        cfg = self.quotes[quote_id].copy()
        assert cfg.enabled.native, "quote disabled"
        assert pay.receiver == Global.current_application_address, "pay the app"
        assert pay.amount >= self.launch_fee.value + LAUNCH_MBR, "insufficient payment"
        assert total > 0, "supply must be > 0"
        assert decimals <= 19, "decimals must be <= 19"
        assert name.bytes.length > 0, "name required"
        assert unit_name.bytes.length > 0, "unit name required"

        # Immutable ASA: manager/reserve/freeze/clawback all left as the zero address.
        token = (
            itxn.AssetConfig(
                total=total,
                decimals=decimals,
                default_frozen=False,
                asset_name=name,
                unit_name=unit_name,
                url=url,
                fee=0,
            )
            .submit()
            .created_asset
        )

        pool_id = self.total_launches.value + 1
        self.pools[pool_id] = Pool(
            token_id=arc4.UInt64(token.id),
            creator=arc4.Address(Txn.sender),
            quote_id=arc4.UInt64(quote_id),
            token_reserve=arc4.UInt64(total),
            virtual_quote=cfg.virtual_reserve,
            real_quote=arc4.UInt64(0),
        )
        cfg.launches = arc4.UInt64(cfg.launches.as_uint64() + 1)
        self.quotes[quote_id] = cfg.copy()
        self.launch_fees.value += pay.amount - LAUNCH_MBR
        self.total_launches.value = pool_id

        arc4.emit(
            Launched(
                pool_id=arc4.UInt64(pool_id),
                token_id=arc4.UInt64(token.id),
                quote_id=arc4.UInt64(quote_id),
                creator=arc4.Address(Txn.sender),
                supply=arc4.UInt64(total),
            )
        )
        return token.id

    # =============================================================== trading

    @arc4.abimethod
    def buy_with_algo(
        self, pay: gtxn.PaymentTransaction, pool_id: UInt64, token: Asset, min_tokens_out: UInt64
    ) -> UInt64:
        """Buy `token` from a pool whose quote is ALGO. Caller must be opted into `token`."""
        assert pay.receiver == Global.current_application_address, "pay the app"
        return self._buy(pool_id, token, UInt64(ALGO_ID), pay.amount, min_tokens_out)

    @arc4.abimethod
    def buy_with_asset(
        self, axfer: gtxn.AssetTransferTransaction, pool_id: UInt64, token: Asset, min_tokens_out: UInt64
    ) -> UInt64:
        """Buy `token` from a pool whose quote is an ASA (USDC, goBTC, ...)."""
        assert axfer.asset_receiver == Global.current_application_address, "send to the app"
        return self._buy(pool_id, token, axfer.xfer_asset.id, axfer.asset_amount, min_tokens_out)

    @arc4.abimethod
    def sell(self, axfer: gtxn.AssetTransferTransaction, pool_id: UInt64, min_quote_out: UInt64) -> UInt64:
        """Sell launched tokens back to their pool; the quote asset is sent to the caller.

        The pool's quote asset must be available to the call (foreign assets / group
        resource sharing) when it is an ASA. Outer fee must cover 1 inner transaction.
        """
        assert axfer.asset_receiver == Global.current_application_address, "send to the app"
        assert axfer.sender == Txn.sender, "sender mismatch"
        tokens_in = axfer.asset_amount
        assert pool_id in self.pools, "unknown pool"
        assert tokens_in > 0, "nothing to sell"

        pool = self.pools[pool_id].copy()
        assert pool.token_id.as_uint64() == axfer.xfer_asset.id, "token does not match pool"
        quote_id = pool.quote_id.as_uint64()
        token_reserve = pool.token_reserve.as_uint64()
        real_quote = pool.real_quote.as_uint64()

        gross = amount_out(tokens_in, token_reserve, pool.virtual_quote.as_uint64() + real_quote)
        assert gross <= real_quote, "insufficient pool liquidity"
        fee = mul_div(gross, self.fee_bps.value, UInt64(BPS))
        net = gross - fee
        assert net > 0, "output too small"
        assert net >= min_quote_out, "slippage"

        pool.token_reserve = arc4.UInt64(token_reserve + tokens_in)
        pool.real_quote = arc4.UInt64(real_quote - gross)
        self.pools[pool_id] = pool.copy()
        self._accrue_fee(quote_id, fee)
        self._send_quote(quote_id, Txn.sender, net)

        arc4.emit(
            Traded(
                pool_id=arc4.UInt64(pool_id),
                token_id=pool.token_id,
                trader=arc4.Address(Txn.sender),
                is_buy=arc4.Bool(False),  # noqa: FBT003
                quote_amount=arc4.UInt64(net),
                token_amount=arc4.UInt64(tokens_in),
                fee=arc4.UInt64(fee),
            )
        )
        return net

    # ============================================================= read-only

    @arc4.abimethod(readonly=True)
    def get_pool(self, pool_id: UInt64) -> Pool:
        return self.pools[pool_id]

    @arc4.abimethod(readonly=True)
    def get_quote(self, quote_id: UInt64) -> QuoteConfig:
        return self.quotes[quote_id]

    @arc4.abimethod(readonly=True)
    def quote_buy(self, pool_id: UInt64, quote_in: UInt64) -> UInt64:
        """Tokens received for `quote_in` (after fee)."""
        pool = self.pools[pool_id].copy()
        fee = mul_div(quote_in, self.fee_bps.value, UInt64(BPS))
        return amount_out(
            quote_in - fee,
            pool.virtual_quote.as_uint64() + pool.real_quote.as_uint64(),
            pool.token_reserve.as_uint64(),
        )

    @arc4.abimethod(readonly=True)
    def quote_sell(self, pool_id: UInt64, tokens_in: UInt64) -> UInt64:
        """Quote received for selling `tokens_in` (after fee)."""
        pool = self.pools[pool_id].copy()
        gross = amount_out(
            tokens_in,
            pool.token_reserve.as_uint64(),
            pool.virtual_quote.as_uint64() + pool.real_quote.as_uint64(),
        )
        if gross > pool.real_quote.as_uint64():
            return UInt64(0)
        return gross - mul_div(gross, self.fee_bps.value, UInt64(BPS))

    # ============================================================= internals

    @subroutine
    def _buy(self, pool_id: UInt64, token: Asset, quote_id: UInt64, quote_in: UInt64, min_tokens_out: UInt64) -> UInt64:
        assert pool_id in self.pools, "unknown pool"
        pool = self.pools[pool_id].copy()
        assert pool.token_id.as_uint64() == token.id, "token does not match pool"
        assert pool.quote_id.as_uint64() == quote_id, "wrong quote asset for this pool"
        assert quote_in > 0, "nothing paid"

        fee = mul_div(quote_in, self.fee_bps.value, UInt64(BPS))
        net = quote_in - fee
        token_reserve = pool.token_reserve.as_uint64()
        real_quote = pool.real_quote.as_uint64()
        out = amount_out(net, pool.virtual_quote.as_uint64() + real_quote, token_reserve)
        assert out > 0, "output too small"
        assert out < token_reserve, "exceeds pool reserve"
        assert out >= min_tokens_out, "slippage"

        pool.token_reserve = arc4.UInt64(token_reserve - out)
        pool.real_quote = arc4.UInt64(real_quote + net)
        self.pools[pool_id] = pool.copy()
        self._accrue_fee(quote_id, fee)

        itxn.AssetTransfer(
            xfer_asset=token,
            asset_receiver=Txn.sender,
            asset_amount=out,
            fee=0,
        ).submit()

        arc4.emit(
            Traded(
                pool_id=arc4.UInt64(pool_id),
                token_id=arc4.UInt64(token.id),
                trader=arc4.Address(Txn.sender),
                is_buy=arc4.Bool(True),  # noqa: FBT003
                quote_amount=arc4.UInt64(quote_in),
                token_amount=arc4.UInt64(out),
                fee=arc4.UInt64(fee),
            )
        )
        return out

    @subroutine
    def _accrue_fee(self, quote_id: UInt64, fee: UInt64) -> None:
        if fee > 0:
            cfg = self.quotes[quote_id].copy()
            cfg.accrued_fees = arc4.UInt64(cfg.accrued_fees.as_uint64() + fee)
            self.quotes[quote_id] = cfg.copy()

    @subroutine
    def _send_quote(self, quote_id: UInt64, receiver: Account, amount: UInt64) -> None:
        if quote_id == ALGO_ID:
            itxn.Payment(receiver=receiver, amount=amount, fee=0).submit()
        else:
            itxn.AssetTransfer(
                xfer_asset=Asset(quote_id),
                asset_receiver=receiver,
                asset_amount=amount,
                fee=0,
            ).submit()
