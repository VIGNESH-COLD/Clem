"""Open a confirmed public HTTP(S) URL in the user's browser."""

import ipaddress
import webbrowser
from urllib.parse import urlsplit

from assistant.security.policy import PolicyError
from assistant.tools.registry import ToolRegistry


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


def register_web_tools(registry: ToolRegistry) -> None:
    @registry.tool(risk="confirm")
    def open_website(url: str) -> str:
        """Open a public HTTP or HTTPS website in the browser after user confirmation. Does not fetch or inspect any page."""
        validate_url(url)
        if not webbrowser.open(url):
            raise PolicyError("Could not open the default browser.")
        return "Opened the website."
