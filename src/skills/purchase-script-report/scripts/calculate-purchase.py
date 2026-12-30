"""学習用の購入金額計算。外部通信・データ変更は行わない。"""

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("unit_price", type=int)
    parser.add_argument("quantity", type=int)
    args = parser.parse_args()

    if not 0 <= args.unit_price <= 10_000_000:
        parser.error("unit_price out of range")
    if not 1 <= args.quantity <= 1_000:
        parser.error("quantity out of range")

    # LLMが選んだ割引率を受け取らず、固定の規定ファイルから決定する。
    policy_file = (
        Path(__file__).resolve().parent.parent
        / "references"
        / "purchase-policy.json"
    )
    policy = json.loads(policy_file.read_text(encoding="utf-8"))
    tier = max(
        (
            tier for tier in policy["discount_tiers"]
            if tier["min_quantity"] <= args.quantity
        ),
        key=lambda tier: tier["min_quantity"],
    )
    rate = tier["discount_percent"]

    subtotal = args.unit_price * args.quantity
    # 整数演算で1円未満の割引額を切り捨てる。
    discount = subtotal * rate // 100
    total = subtotal - discount + policy["shipping_fee_jpy"]

    # 標準出力をJSONに限定し、呼び出し元が機械的に解析できるようにする。
    print(json.dumps({
        "policy_id": policy["policy_id"],
        "currency": policy["currency"],
        "unit_price": args.unit_price,
        "quantity": args.quantity,
        "discount_percent": rate,
        "subtotal": subtotal,
        "discount": discount,
        "total": total,
    }))


if __name__ == "__main__":
    main()
