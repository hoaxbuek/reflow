from lol_agent.protocols.mcp.server import server


def main():
    server().run(transport="stdio")


if __name__ == "__main__":
    main()
