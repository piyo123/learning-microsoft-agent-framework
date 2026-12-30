from mcp.server.mcpserver import MCPServer

server = MCPServer("ITKnowledge")

# 学習用の架空の社内FAQ
FAQS = [
    {
        "id": "FAQ-001",
        "category": "password",
        "content": "社内パスワードは90日ごとに変更してください。",
    },
    {
        "id": "FAQ-003",
        "category": "pc_replacement",
        "content": "PC交換はITヘルプデスクに申請してください。標準対応期間は5営業日です。",
    },
]


@server.tool()
def search_knowledge(category: str) -> dict[str, list[dict[str, str]]]:
    """Search internal FAQ documents by category."""

    # LLM を使用せず、分類結果と一致する FAQ だけを返す。
    return {
        "documents": [
            faq for faq in FAQS
            if faq["category"] == category
        ]
    }


if __name__ == "__main__":
    # 標準入出力を通じて MCP Client と通信する。
    server.run(transport="stdio")