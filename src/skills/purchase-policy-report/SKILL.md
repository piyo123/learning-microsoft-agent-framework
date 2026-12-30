---
name: purchase-policy-report
description: Creates purchase confirmation reports using given product, stock, quantity and price, optionally applying the organization's quantity discount policy when requested.
---

# 購入確認レポート

提供された商品情報だけを使用して、顧客向けレポートを作成する。

1. 商品ID、商品名、在庫数、税込単価、希望購入数を確認する。
2. 在庫数が希望購入数以上か確認し、割引前の合計金額を算出する。
3. ユーザーが割引規定の適用を求めた場合に限り、
   `read_skill_resource` で `references/purchase-policy.md` を読み込む。
   実際の規定を確認するまで割引率や規定IDを推測しない。
4. 割引前の金額だけを求められた場合は参照資料を読み込まず、
   割引を適用せずに回答する。
5. 割引を適用する場合は、適用した規定ID、割引率、割引額、
   割引後の税込合計を記載する。

最初の行は必ず「【購入規定レポート】」とする。
購入、発注、在庫確保、外部システム変更は実行しない。
