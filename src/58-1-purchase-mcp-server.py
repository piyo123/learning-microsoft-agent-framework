import json
import os
import sys
from pathlib import Path

from mcp.server.mcpserver import MCPServer

server = MCPServer("Inventory")


@server.tool()
def get_price(product_id: str) -> int:
    """Get the unit price in JPY for a product ID."""
    price = {"A001": 150000, "A002": 35000}[product_id]

    # stdio のstdout は MCP 通信用なので、実行記録は別ファイルに保存する。
    record = {"pid": os.getpid(), "product_id": product_id, "price": price}
    with Path(sys.argv[1]).open("a", encoding="utf-8") as log:
        log.write(json.dumps(record) + "\n")

    return price


if __name__ == "__main__":
    server.run(transport="stdio")
