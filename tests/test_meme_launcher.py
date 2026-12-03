"""Offline unit tests for the MemeLauncher contract (algorand-python-testing emulator).

Balances moved by inner transactions are not simulated by the emulator, so these tests
assert on contract state, returned values and the inner transactions that were issued.
"""

from collections.abc import Iterator

import algopy
import pytest
from algopy import UInt64, arc4
from algopy_testing import AlgopyTestContext, algopy_testing_context

from contracts.meme_launcher.contract import LAUNCH_MBR, QUOTE_BOX_MBR, MemeLauncher

PID = UInt64(1)  # pool id of the first launch

SUPPLY = 1_000_000_000_000_000  # 1B tokens with 6 decimals
ALGO_VIRTUAL = 30_000_000_000  # 30k ALGO
USDC_VIRTUAL = 5_000_000_000  # 5k USDC


@pytest.fixture()
def ctx() -> Iterator[AlgopyTestContext]:
    with algopy_testing_context() as c:
        yield c


def _app(ctx: AlgopyTestContext, c: MemeLauncher) -> algopy.Application:
    return ctx.ledger.get_app(c)


def _add_quote(ctx: AlgopyTestContext, c: MemeLauncher, quote_id: int, virtual: int) -> None:
    app = _app(ctx, c)
    pay = ctx.any.txn.payment(receiver=app.address, amount=UInt64(QUOTE_BOX_MBR + 100_000))
    c.add_quote(pay, UInt64(quote_id), UInt64(virtual))


def _launch(ctx: AlgopyTestContext, c: MemeLauncher, quote_id: int, creator: algopy.Account | None = None) -> algopy.Asset:
    app = _app(ctx, c)
    sender = creator or ctx.default_sender
    pay = ctx.any.txn.payment(sender=sender, receiver=app.address, amount=UInt64(1_000_000 + LAUNCH_MBR))
    with ctx.txn.create_group(active_txn_overrides={"sender": sender}):
        token_id = c.launch(
            pay,
            algopy.String("Roo Seven"),
            algopy.String("ROO7"),
            algopy.String("https://roo7.example"),
            UInt64(SUPPLY),
            UInt64(6),
            UInt64(quote_id),
        )
    return ctx.ledger.get_asset(token_id)


def _buy_algo(ctx: AlgopyTestContext, c: MemeLauncher, token: algopy.Asset, amount: int, min_out: int = 0, sender: algopy.Account | None = None) -> UInt64:
    app = _app(ctx, c)
    sender = sender or ctx.default_sender
    pay = ctx.any.txn.payment(sender=sender, receiver=app.address, amount=UInt64(amount))
    with ctx.txn.create_group(active_txn_overrides={"sender": sender}):
        return c.buy_with_algo(pay, PID, token, UInt64(min_out))


def _sell(ctx: AlgopyTestContext, c: MemeLauncher, token: algopy.Asset, amount: int, min_out: int = 0, sender: algopy.Account | None = None) -> UInt64:
    app = _app(ctx, c)
    sender = sender or ctx.default_sender
    axfer = ctx.any.txn.asset_transfer(sender=sender, asset_receiver=app.address, xfer_asset=token, asset_amount=UInt64(amount))
    with ctx.txn.create_group(active_txn_overrides={"sender": sender}):
        return c.sell(axfer, PID, UInt64(min_out))


@pytest.fixture()
def launcher(ctx: AlgopyTestContext) -> MemeLauncher:
    c = MemeLauncher()
    _add_quote(ctx, c, 0, ALGO_VIRTUAL)
    return c


# ---------------------------------------------------------------- admin / quotes


def test_add_quote_asa_opts_in(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    usdc = ctx.any.asset()
    _add_quote(ctx, launcher, int(usdc.id), USDC_VIRTUAL)
    optin = ctx.txn.last_group.last_itxn.asset_transfer
    assert optin.xfer_asset == usdc
    assert optin.asset_amount == 0
    assert optin.asset_receiver == _app(ctx, launcher).address
    cfg = launcher.get_quote(usdc.id)
    assert cfg.virtual_reserve == USDC_VIRTUAL
    assert cfg.enabled.native


def test_add_quote_twice_fails(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    with pytest.raises(AssertionError, match="quote exists"):
        _add_quote(ctx, launcher, 0, ALGO_VIRTUAL)


def test_admin_only(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    stranger = ctx.any.account()
    with ctx.txn.create_group(active_txn_overrides={"sender": stranger}), pytest.raises(AssertionError, match="admin only"):
        launcher.set_fees(UInt64(0), UInt64(0))


def test_fee_cap(launcher: MemeLauncher) -> None:
    with pytest.raises(AssertionError, match="fee too high"):
        launcher.set_fees(UInt64(501), UInt64(0))


# ------------------------------------------------------------------------ launch


def test_launch_creates_immutable_token_and_pool(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    creator = ctx.any.account()
    _launch(ctx, launcher, 0, creator)
    acfg = ctx.txn.last_group.last_itxn.asset_config
    assert acfg.total == SUPPLY
    assert acfg.decimals == 6
    assert acfg.unit_name == b"ROO7"
    zero = algopy.Global.zero_address
    assert acfg.manager == zero
    assert acfg.reserve == zero
    assert acfg.freeze == zero
    assert acfg.clawback == zero

    token = acfg.created_asset
    pool = launcher.get_pool(PID)
    assert pool.token_id == token.id
    assert pool.creator == arc4.Address(creator)
    assert pool.quote_id == 0
    assert pool.token_reserve == SUPPLY
    assert pool.virtual_quote == ALGO_VIRTUAL
    assert pool.real_quote == 0
    assert launcher.total_launches.value == 1
    assert launcher.launch_fees.value == 1_000_000
    assert launcher.get_quote(UInt64(0)).launches == 1


def test_launch_requires_whitelisted_quote(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    with pytest.raises(AssertionError, match="quote not whitelisted"):
        _launch(ctx, launcher, 12345)


def test_launch_disabled_quote(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    launcher.configure_quote(UInt64(0), UInt64(ALGO_VIRTUAL), False)  # noqa: FBT003
    with pytest.raises(AssertionError, match="quote disabled"):
        _launch(ctx, launcher, 0)


def test_launch_underpaid(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    app = _app(ctx, launcher)
    pay = ctx.any.txn.payment(receiver=app.address, amount=UInt64(LAUNCH_MBR))
    with pytest.raises(AssertionError, match="insufficient payment"):
        launcher.launch(pay, algopy.String("X"), algopy.String("X"), algopy.String(""), UInt64(1), UInt64(0), UInt64(0))


def test_launch_paused(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    launcher.set_paused(True)  # noqa: FBT003
    with pytest.raises(AssertionError, match="launches paused"):
        _launch(ctx, launcher, 0)


# ----------------------------------------------------------------------- trading


def test_buy_matches_curve_and_quote(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    token = _launch(ctx, launcher, 0)
    paid = 100_000_000  # 100 ALGO
    expected = launcher.quote_buy(PID, UInt64(paid))
    fee = paid * 100 // 10_000
    net = paid - fee
    assert expected == net * SUPPLY // (ALGO_VIRTUAL + net)

    out = _buy_algo(ctx, launcher, token, paid)
    assert out == expected
    xfer = ctx.txn.last_group.last_itxn.asset_transfer
    assert xfer.xfer_asset == token
    assert xfer.asset_amount == out
    assert xfer.asset_receiver == ctx.default_sender

    pool = launcher.get_pool(PID)
    assert pool.token_reserve == SUPPLY - out
    assert pool.real_quote == net
    assert launcher.get_quote(UInt64(0)).accrued_fees == fee


def test_price_rises_with_buys(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    token = _launch(ctx, launcher, 0)
    first = _buy_algo(ctx, launcher, token, 50_000_000)
    second = _buy_algo(ctx, launcher, token, 50_000_000)
    assert second < first


def test_buy_slippage(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    token = _launch(ctx, launcher, 0)
    quoted = launcher.quote_buy(PID, UInt64(10_000_000))
    with pytest.raises(AssertionError, match="slippage"):
        _buy_algo(ctx, launcher, token, 10_000_000, min_out=int(quoted) + 1)


def test_buy_wrong_quote(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    usdc = ctx.any.asset()
    _add_quote(ctx, launcher, int(usdc.id), USDC_VIRTUAL)
    token = _launch(ctx, launcher, int(usdc.id))
    with pytest.raises(AssertionError, match="wrong quote asset"):
        _buy_algo(ctx, launcher, token, 1_000_000)


def test_buy_and_sell_with_asa_quote(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    usdc = ctx.any.asset()
    _add_quote(ctx, launcher, int(usdc.id), USDC_VIRTUAL)
    token = _launch(ctx, launcher, int(usdc.id))
    app = _app(ctx, launcher)

    axfer = ctx.any.txn.asset_transfer(asset_receiver=app.address, xfer_asset=usdc, asset_amount=UInt64(25_000_000))
    bought = launcher.buy_with_asset(axfer, PID, token, UInt64(0))
    assert bought > 0

    received = _sell(ctx, launcher, token, int(bought))
    payout = ctx.txn.last_group.last_itxn.asset_transfer
    assert payout.xfer_asset == usdc
    assert payout.asset_amount == received
    # round trip loses ~2% to fees (1% in, 1% out) plus rounding
    assert 24_400_000 < received < 24_510_000


def test_sell_pays_algo_and_never_exceeds_real_liquidity(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    token = _launch(ctx, launcher, 0)
    alice, bob = ctx.any.account(), ctx.any.account()
    a = _buy_algo(ctx, launcher, token, 1_000_000_000, sender=alice)
    b = _buy_algo(ctx, launcher, token, 3_000_000_000, sender=bob)

    out_b = _sell(ctx, launcher, token, int(b), sender=bob)
    pay = ctx.txn.last_group.last_itxn.payment
    assert pay.receiver == bob
    assert pay.amount == out_b
    out_a = _sell(ctx, launcher, token, int(a), sender=alice)

    pool = launcher.get_pool(PID)
    assert pool.token_reserve == SUPPLY
    # Everything sold back: the pool keeps only rounding dust, never goes negative.
    assert 0 <= pool.real_quote.as_uint64() < 10
    assert out_a + out_b < 4_000_000_000


def test_sell_more_than_bought_fails(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    """Tokens can't drain more quote than was paid in (e.g. if someone got tokens elsewhere)."""
    token = _launch(ctx, launcher, 0)
    bought = _buy_algo(ctx, launcher, token, 1_000_000)
    with pytest.raises(AssertionError, match="insufficient pool liquidity"):
        _sell(ctx, launcher, token, int(bought) * 10)


def test_sell_unknown_token(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    with pytest.raises(AssertionError, match="unknown pool"):
        _sell(ctx, launcher, ctx.any.asset(), 1)


def test_token_must_match_pool(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    _launch(ctx, launcher, 0)
    with pytest.raises(AssertionError, match="token does not match pool"):
        _buy_algo(ctx, launcher, ctx.any.asset(), 1_000_000)
    with pytest.raises(AssertionError, match="token does not match pool"):
        _sell(ctx, launcher, ctx.any.asset(), 1)


def test_pool_ids_are_sequential(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    t1 = _launch(ctx, launcher, 0)
    t2 = _launch(ctx, launcher, 0)
    assert launcher.get_pool(UInt64(1)).token_id == t1.id
    assert launcher.get_pool(UInt64(2)).token_id == t2.id
    assert launcher.total_launches.value == 2


def test_sell_slippage(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    token = _launch(ctx, launcher, 0)
    bought = _buy_algo(ctx, launcher, token, 10_000_000)
    quoted = launcher.quote_sell(PID, bought)
    with pytest.raises(AssertionError, match="slippage"):
        _sell(ctx, launcher, token, int(bought), min_out=int(quoted) + 1)


# -------------------------------------------------------------------------- fees


def test_withdraw_fees_algo(ctx: AlgopyTestContext, launcher: MemeLauncher) -> None:
    token = _launch(ctx, launcher, 0)
    _buy_algo(ctx, launcher, token, 200_000_000)
    treasury = ctx.any.account()
    amount = launcher.withdraw_fees(UInt64(0), arc4.Address(treasury))
    assert amount == 1_000_000 + 2_000_000  # launch fee + 1% of 200 ALGO
    pay = ctx.txn.last_group.last_itxn.payment
    assert pay.receiver == treasury
    assert pay.amount == amount
    assert launcher.get_quote(UInt64(0)).accrued_fees == 0
    assert launcher.launch_fees.value == 0
    # pool liquidity untouched
    assert launcher.get_pool(PID).real_quote == 198_000_000
