"""Open a confirmed public HTTP(S) URL in the user's browser."""

import ipaddress
import json
import logging
import re
import socket
import ssl
import webbrowser
from html import escape
from urllib.parse import urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

import urllib3

from assistant.security.policy import PolicyError
from assistant.tools.registry import ToolRegistry

logger = logging.getLogger("clem")


def validate_url(url: str) -> None:
    if any(char.isspace() or ord(char) < 32 for char in url) or "\\" in url:
        raise PolicyError("Invalid website URL.")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if parsed.scheme not in ("http", "https") or not host or parsed.username or parsed.password or parsed.port not in (None, 80, 443):
            raise PolicyError("Only public HTTP/HTTPS website addresses are supported.")
        host = host.rstrip(".").casefold()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if "." not in host or host.endswith((".local", ".localhost", ".internal", ".home", ".lan")) or all(part.isdigit() for part in host.split(".")):
                raise PolicyError("Local or ambiguous hosts are not permitted.")
        else:
            if not address.is_global:
                raise PolicyError("Private or local addresses are not permitted.")
    except ValueError as error:
        if isinstance(error, PolicyError):
            raise
        raise PolicyError("Invalid website URL.") from None


def web_content(value: str) -> str:
    return "<untrusted_web_content>\n" + escape(value, quote=False) + "\n</untrusted_web_content>"


def google_news_search(query: str, max_results: int) -> list[dict]:
    """Read Google News' public RSS feed; no key or Google HTML scraping."""
    params = urlencode({"q": query, "hl": "en-IN", "gl": "IN", "ceid": "IN:en"})
    with urllib3.HTTPSConnectionPool("news.google.com", ssl_context=ssl.create_default_context()) as pool:
        with pool.urlopen("GET", "/rss/search?" + params, redirect=False, retries=False,
                          timeout=8, preload_content=False, headers={"Accept-Encoding": "identity"}) as response:
            if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                raise PolicyError("Google News feed unavailable.")
            body = response.read(1_000_001, decode_content=False)
    if len(body) > 1_000_000:
        raise PolicyError("Google News feed exceeds the size limit.")
    xml = body.decode("utf-8")
    if "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        raise PolicyError("Unsupported Google News XML.")
    root = ElementTree.fromstring(xml)
    results = []
    for item in root.findall("./channel/item"):
        title = item.findtext("title", "").strip()
        url = item.findtext("link", "").strip()
        try:
            validate_url(url)
        except PolicyError:
            continue
        if not title:
            continue
        source = item.findtext("source", "")
        date = item.findtext("pubDate", "")
        results.append({"title": title[:240], "snippet": f"Publisher: {source}. Published: {date}."[:800], "url": url[:2048]})
        if len(results) == max_results:
            break
    return results


def web_search(query: str, max_results: int = 5) -> str:
    """Search public web sources for current facts. Returns titles, snippets and URLs."""
    from ddgs import DDGS
    if not query.strip() or len(query) > 500 or not 1 <= max_results <= 10:
        raise PolicyError("Supply a short query and request 1 to 10 results.")
    latest = bool(re.search(r"\b(latest|current|recent|today)\b", query, re.I))
    if re.search(r"\b(news|headlines)\b", query, re.I):
        try:
            results = google_news_search(query, max_results)
            if results:
                logger.info("Web search succeeded through Google News")
                return web_content(json.dumps(results, ensure_ascii=False))
        except Exception as error:
            logger.warning("Google News failed (%s); trying web providers", type(error).__name__)
    search = DDGS(timeout=8)
    results = []
    failures = []
    for backend in ("duckduckgo", "brave,mojeek", "startpage,yahoo"):
        try:
            options = {"timelimit": "m"} if latest else {}
            rows = search.text(query, backend=backend, max_results=max_results, **options)
        except Exception as error:
            reason = str(error).casefold()
            if "dns" in reason or "resolving" in reason or "getaddrinfo" in reason:
                category = "DNS resolution failed"
            elif "certificate" in reason or "tls" in reason:
                category = "TLS certificate error"
            elif "timeout" in reason or "timed out" in reason:
                category = "connection timed out"
            else:
                category = type(error).__name__
            failures.append(category)
            logger.warning("Search provider %s failed (%s)", backend, category)
            continue
        for row in rows[:max_results]:
            url = row.get("href", "")
            try:
                validate_url(url)
            except PolicyError:
                continue
            results.append(dict(title=row.get("title", "")[:240], snippet=row.get("body", "")[:800], url=url[:2048]))
        if results:
            logger.info("Web search succeeded through %s", backend)
            break
    if not results:
        if failures and all(reason == "DNS resolution failed" for reason in failures):
            raise ConnectionError("Web search failed because DNS could not resolve search provider addresses.")
        raise ConnectionError("Web search providers returned no usable results. Check your internet connection, DNS, or try again later.")
    return web_content(json.dumps(results, ensure_ascii=False))


def fetch_page(url: str, max_chars: int = 5000) -> str:
    """Read a public web page. Supply the final URL if the site redirects."""
    from trafilatura import extract
    validate_url(url)
    if not 1 <= max_chars <= 12000:
        raise PolicyError("Request between 1 and 12000 characters.")
    parts = urlsplit(url)
    host = parts.hostname.encode("idna").decode()
    port = parts.port or (443 if parts.scheme == "https" else 80)
    endpoints = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = [ipaddress.ip_address(item[4][0]) for item in endpoints]
    if not addresses or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in addresses):
        raise PolicyError("Page resolves to a restricted address.")
    # Pin the validated address while preserving TLS verification against the original hostname.
    address = str(addresses[0])
    pool = (urllib3.HTTPSConnectionPool(address, port, server_hostname=host, assert_hostname=host,
                                        ssl_context=ssl.create_default_context()) if parts.scheme == "https"
            else urllib3.HTTPConnectionPool(address, port))
    with pool as connection:
        target = urlunsplit(("", "", parts.path or "/", parts.query, ""))
        with connection.urlopen("GET", target, headers={"Host": parts.netloc, "Accept-Encoding": "identity"},
                          redirect=False, retries=False, timeout=10, preload_content=False) as response:
            if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                raise PolicyError("Page unavailable. Supply a direct URL to a readable page.")
            mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if mime not in {"text/plain", "text/html", "application/xhtml+xml"}:
                raise PolicyError("Unsupported web content type.")
            body = response.read(1_000_001, decode_content=False)
    if len(body) > 1_000_000:
        raise PolicyError("Page exceeds the download limit.")
    content = body.decode("utf-8", "replace") if mime == "text/plain" else extract(body)
    if not content:
        raise PolicyError("No readable text found.")
    return web_content(f"Source: {host}\n{content[:max_chars]}")


def register_web_tools(registry: ToolRegistry) -> None:
    registry.tool(risk="safe")(web_search)
    registry.tool(risk="confirm")(fetch_page)

    @registry.tool(explicit_only=True)
    def open_google_search(query: str) -> str:
        """Open Google search for a directly requested query, with no extra confirmation."""
        if not query.strip() or len(query) > 500:
            raise PolicyError("Supply a short search query.")
        url = "https://www.google.com/search?" + urlencode({"q": query})
        if not webbrowser.open(url):
            raise PolicyError("Could not open the default browser.")
        return "Opened Google Search."

    @registry.tool(risk="confirm")
    def open_website(url: str) -> str:
        """Open a public HTTP or HTTPS website in the browser after user confirmation. Does not fetch or inspect any page."""
        validate_url(url)
        if not webbrowser.open(url):
            raise PolicyError("Could not open the default browser.")
        return "Opened the website."

    @registry.tool(explicit_only=True)
    def open_requested_website(url: str) -> str:
        """Open a directly requested public website without a redundant confirmation."""
        return open_website(url)
