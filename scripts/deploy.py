"""Deploy the MemeLauncher app and whitelist the quote assets from config/quotes.json.

Usage:
    export DEPLOYER_MNEMONIC="25 words ..."
    python scripts/deploy.py --network testnet            # or mainnet / localnet
    python scripts/deploy.py --network mainnet --app-id 123  # only (re)sync the whitelist

Decimals are read from chain, so virtual reserves in quotes.json are in whole units.
"""

from __future__ import annotations

import argparse
import json
import os
from decimal import Decimal
from pathlib import Path

from algokit_utils import (
    AlgoAmount,
    AlgorandClient,
    AppClient,
    AppClientMethodCallParams,
    AppClientParams,
    AppFactoryCreateParams,
    PaymentParams,
)
from algokit_utils.applications.app_spec.arc56 import Arc56Contract

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "artifacts" / "MemeLauncher.arc56.json"
QUOTES = ROOT / "config" / "quotes.json"
QUOTE_BOX_MBR = 2_500 + 400 * (9 + 25)
APP_BASE_MBR = 100_000


def client_for(network: str) -> AlgorandClient:
    if network == "mainnet":
        return AlgorandClient.mainnet()
    if network == "testnet":
        return AlgorandClient.testnet()
    return AlgorandClient.default_localnet()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--network", choices=["localnet", "testnet", "mainnet"], default="testnet")
    ap.add_argument("--app-id", type=int, help="existing app: skip creation, just sync quotes")
    args = ap.parse_args()

    algorand = client_for(args.network)
    deployer = algorand.account.from_mnemonic(mnemonic=os.environ["DEPLOYER_MNEMONIC"])
    algorand.set_default_signer(deployer.signer)
    spec = Arc56Contract.from_json(SPEC.read_text())

    if args.app_id:
        app = AppClient(AppClientParams(app_spec=spec, algorand=algorand, app_id=args.app_id, default_sender=deployer.address))
    else:
        factory = algorand.client.get_app_factory(app_spec=spec, default_sender=deployer.address)
        app, _ = factory.send.bare.create(AppFactoryCreateParams())
        algorand.send.payment(
            PaymentParams(sender=deployer.address, receiver=app.app_address, amount=AlgoAmount(micro_algo=APP_BASE_MBR))
        )
        print(f"Created MemeLauncher app {app.app_id} at {app.app_address}")

    for q in json.loads(QUOTES.read_text())[args.network if args.network != "localnet" else "testnet"]:
        qid = int(q["id"])
        if args.network == "localnet" and qid != 0:
            continue
        decimals = 6 if qid == 0 else algorand.asset.get_by_id(qid).decimals
        virtual = int(Decimal(str(q["virtual_reserve"])) * (10**decimals))
        box = b"q" + qid.to_bytes(8, "big")
        if box in {b.name_raw for b in app.get_box_names()}:
            print(f"  {q['symbol']:6} already whitelisted")
            continue
        mbr = QUOTE_BOX_MBR + (0 if qid == 0 else 100_000)
        pay = algorand.create_transaction.payment(
            PaymentParams(sender=deployer.address, receiver=app.app_address, amount=AlgoAmount(micro_algo=mbr))
        )
        app.send.call(
            AppClientMethodCallParams(
                method="add_quote",
                args=[pay, qid, virtual],
                asset_references=[qid] if qid else None,
                box_references=[box],
                static_fee=AlgoAmount(micro_algo=2_000),
            )
        )
        print(f"  {q['symbol']:6} whitelisted (id {qid}, virtual reserve {virtual} base units)")

    print(f"\nDone. Put this in web/.env:\nVITE_NETWORK={args.network}\nVITE_APP_ID={app.app_id}")


if __name__ == "__main__":
    main()
