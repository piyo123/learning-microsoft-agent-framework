---
name: purchase-report
description: Creates a customer-facing purchase report from given product, inventory, unit price and requested quantity. Use this skill for purchase feasibility and purchase amount reporting.
---

# 購入確認レポート

提供された商品情報から購入確認レポートを作成する。

1. 商品ID、商品名、在庫数、税込単価、希望購入数を確認する。
2. 在庫数が希望購入数以上か確認する。
3. 希望購入数と税込単価を乗算し、合計金額を算出する。
4. 情報が不足している場合は推測せず、不明と記載する。
5. 以下の形式で日本語のレポートを作成する。

最初の行は必ず「【購入確認レポート】」とする。

- 商品ID・商品名
- 在庫数
- 希望購入数
- 税込単価
- 合計金額
- 在庫上の購入可否

最後の行に「確認区分：購入前確認」と記載する。
購入、発注、在庫確保、外部システムの変更は実行しない。
