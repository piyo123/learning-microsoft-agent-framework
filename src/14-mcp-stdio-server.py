import logging

from mcp.server import MCPServer


# stdio の stdout は MCP 通信専用。
# ログは stderr に出力する。
logging.basicConfig(
    level=logging.INFO,
    format="[MCP SERVER] %(message)s",
)

logger = logging.getLogger(__name__)

mcp = MCPServer("InventoryServer")


STOCK = {
    "A001": {"name": "ノートPC", "quantity": 12},
    "B002": {"name": "モニター", "quantity": 5},
}


@mcp.tool()
def get_stock(product_id: str) -> dict:
    """Get the current stock quantity for a product ID.

    Args:
        product_id: Product ID such as A001 or B002.
    """
    logger.info("get_stock called: %s", product_id)

    product = STOCK.get(product_id)

    if product is None:
        return {
            "product_id": product_id,
            "found": False,
            "message": "商品が見つかりません。",
        }

    return {
        "product_id": product_id,
        "found": True,
        "name": product["name"],
        "quantity": product["quantity"],
    }


if __name__ == "__main__":
    mcp.run()
