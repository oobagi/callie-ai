"""Acceptance scenario 11 driver: an MCP client signs in to Callie and calls tools.

Local only, no tunnel. Uses the MCP SDK's own OAuth client (registration, PKCE, `resource`) and
drives the Log in and Connect agent pages with Playwright, as a person would.

    .venv/bin/python -m ai.mcp.scenario --base-url http://localhost:18765 \\
        --email cook@example.com --password ... --scope "read write" \\
        --call read_usage_left '{}' --token-file /tmp/callie-mcp-token

`--token-file` saves the access token so a later run with `--reuse` can show a revoked agent's
next call failing.
"""

import argparse
import asyncio
import json
import sys
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from mcp import ClientSession
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata, OAuthToken

CALLBACK = "http://127.0.0.1:6274/oauth/callback"


class MemoryStorage:
    def __init__(self):
        self.tokens = None
        self.client = None

    async def get_tokens(self):
        return self.tokens

    async def set_tokens(self, tokens):
        self.tokens = tokens

    async def get_client_info(self):
        return self.client

    async def set_client_info(self, client_info):
        self.client = client_info


class Browser:
    """Logs in and presses Allow (or Read only, then Allow) on the Connect agent page."""

    def __init__(self, email, password, read_only):
        self.email, self.password, self.read_only = email, password, read_only
        self.result = None

    async def redirect(self, url: str) -> None:
        from playwright.async_api import async_playwright

        async with async_playwright() as p:
            browser = await p.chromium.launch()
            page = await browser.new_page()
            await page.goto(url)
            await page.fill("#id_login", self.email)
            await page.fill("#id_password", self.password)
            await page.click("button[type=submit]")
            await page.wait_for_selector("#connect-agent")
            print("consent page:", await page.locator(".callie-prompt__title").inner_text())
            if self.read_only:
                await page.check("input[name=access][value=read]", force=True)
            # Playwright routes skip redirects, so watch for the request instead. Nothing listens
            # on the callback port; the code is read from the URL.
            async with page.expect_request(lambda r: r.url.startswith(CALLBACK)) as request:
                await page.click("button[name=allow]")
            landed = (await request.value).url
            query = parse_qs(urlsplit(landed).query)
            await browser.close()
        self.result = AuthorizationCodeResult(
            code=query["code"][0], state=query.get("state", [None])[0]
        )

    async def callback(self) -> AuthorizationCodeResult:
        return self.result


async def run(args) -> int:
    storage = MemoryStorage()
    url = f"{args.base_url.rstrip('/')}/mcp"
    if args.reuse:
        auth = None
        headers = {"Authorization": f"Bearer {Path(args.token_file).read_text().strip()}"}
    else:
        browser = Browser(args.email, args.password, args.scope == "read")
        auth = OAuthClientProvider(
            server_url=url,
            client_metadata=OAuthClientMetadata(
                client_name=args.client_name,
                redirect_uris=[CALLBACK],
                grant_types=["authorization_code", "refresh_token"],
                response_types=["code"],
                token_endpoint_auth_method="none",
                scope="read write",
            ),
            storage=storage,
            redirect_handler=browser.redirect,
            callback_handler=browser.callback,
        )
        headers = None
    failed = False
    try:
        async with create_mcp_http_client(headers=headers, auth=auth) as http:
            async with streamable_http_client(url, http_client=http) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    for tool in tools:
                        hints = tool.annotations
                        print(
                            f"tool {tool.name}: read_only={hints and hints.read_only_hint} "
                            f"destructive={hints and hints.destructive_hint}"
                        )
                    for name, arguments in args.call or []:
                        result = await session.call_tool(name, json.loads(arguments))
                        text = " ".join(getattr(c, "text", "") for c in result.content)
                        print(f"call {name}: error={result.is_error} {text}")
    except Exception as error:
        failed = True
        for leaf in _leaves(error):
            status = getattr(getattr(leaf, "response", None), "status_code", None)
            print("failed:", type(leaf).__name__, f"HTTP {status}" if status else leaf)
    if failed:
        return 1
    if args.token_file and storage.tokens:
        token: OAuthToken = storage.tokens
        Path(args.token_file).write_text(token.access_token)
        print("granted scope:", token.scope)
    return 0


def _leaves(error):
    if isinstance(error, BaseExceptionGroup):
        for inner in error.exceptions:
            yield from _leaves(inner)
    else:
        yield error


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--email")
    parser.add_argument("--password")
    parser.add_argument("--client-name", default="Scenario agent")
    parser.add_argument("--scope", choices=["read", "read write"], default="read write")
    parser.add_argument("--call", nargs=2, action="append", metavar=("TOOL", "JSON"))
    parser.add_argument("--token-file")
    parser.add_argument("--reuse", action="store_true", help="call with the saved token")
    sys.exit(asyncio.run(run(parser.parse_args())))


if __name__ == "__main__":
    main()
