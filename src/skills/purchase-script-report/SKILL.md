---
name: purchase-script-report
description: Creates purchase reports using the quantity discount policy and its deterministic Python calculation script. Use for purchase amount calculations with quantity discounts.
---

# 購入金額計算

1. 商品、在庫、税込単価、希望購入数を確認する。
2. `read_skill_resource` で `references/purchase-policy.json` を読み、割引規定を確認する。
3. Resourceの結果を受け取った後、`run_skill_script` で
   `scripts/calculate-purchase.py` を1回だけ実行する。
   `args` は2要素の文字列配列とする。第1要素は税込単価（円）、第2要素は希望購入数（台）。
   例: ["150000", "10"]
4. スクリプトが返したJSONに基づき、規定ID、割引率、割引前合計、
   割引額、割引後合計、在庫上の購入可否を日本語で報告する。
5. スクリプト実行が失敗した場合、再試行やLLM自身による金額計算は行わず、
   計算結果は未取得であると報告する。

購入、発注、在庫確保、外部システム変更は実行しない。
