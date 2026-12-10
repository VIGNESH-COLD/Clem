"""One interactive browser context, owned by a single Playwright thread."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
from urllib.parse import urlencode, urljoin

from assistant.security.policy import PolicyError
from assistant.tools.registry import ToolErrorResult
from assistant.tools.web import validate_url
from assistant.tools.browser_relevance import relevant_url


def register_browser_tools(registry):
    worker = ThreadPoolExecutor(max_workers=1)
    engine = browser = page = chrome = None

    def interact(action, target, value=""):
        nonlocal engine, browser, page, chrome
        try:
            from playwright.sync_api import sync_playwright
        except ModuleNotFoundError as error:
            if error.name not in {"playwright", "playwright.sync_api"}:
                raise
            from assistant.tools.chrome_tab import ChromeTab
            if chrome is not None and chrome.process.poll() is not None:
                chrome.close()
                chrome = None
            if chrome is None:
                if action not in {"visit", "search"}:
                    return ToolErrorResult("Error: No active browser page.", "application_state")
                chrome = ChromeTab()
            return chrome.interact(action, target, value)
        if page is None or page.is_closed():
            if action not in {"visit", "search"}:
                return ToolErrorResult("Error: No active browser page.", "application_state")
            if engine is None:
                engine = sync_playwright().start()
            if browser is None or not browser.is_connected():
                try:
                    browser = engine.chromium.launch(channel="chrome", headless=False)
                except Exception:
                    browser = engine.chromium.launch(headless=False)
            page = browser.new_page(accept_downloads=False)
            page.set_default_timeout(10000)
        if action in {"visit", "search"}:
            url = target if action == "visit" else "https://www.google.com/search?" + urlencode({"q": target})
            validate_url(url)
            response = page.goto(url, wait_until="domcontentloaded")
            if response is None or not response.ok:
                return "Error: Browser navigation failed."
        elif action == "screenshot":
            validate_url(page.url)
            data = page.screenshot(type="png")
            with Path(target).open("xb") as stream:
                stream.write(data)
            return f"Saved browser screenshot: {target}"
        elif action == "relevant":
            candidates = page.locator("a:has(h3)").evaluate_all(
                "links => links.map(a => ({title:a.innerText,url:a.href}))")
            url = relevant_url(target, candidates)
            if not url:
                return "Error: No sufficiently relevant search result."
            response = page.goto(url, wait_until="domcontentloaded")
            if response is None or not response.ok:
                return "Error: Result navigation failed."
            validate_url(page.url)
        elif action == "result":
            if not target.isdecimal() or not 1 <= int(target) <= 20:
                return "Error: Specify a result number between 1 and 20."
            link = page.locator("a:has(h3)").nth(int(target) - 1)
            url = link.get_attribute("href")
            validate_url(url or "")
            response = page.goto(url, wait_until="domcontentloaded")
            if response is None or not response.ok:
                return "Error: Result navigation failed."
        elif action == "read":
            validate_url(page.url)
            return page.locator("body").inner_text()[:12000]
        elif action == "fill":
            validate_url(page.url)
            field = page.get_by_label(target, exact=True)
            if field.get_attribute("type") == "password":
                return "Error: Enter passwords directly in the browser."
            field.fill(value)
            if field.input_value() != value:
                return "Error: Field value did not match."
        elif action in {"link", "button", "submit"}:
            role = "link" if action == "link" else "button"
            validate_url(page.url)
            control = page.get_by_role(role, name=target, exact=True)
            if role == "link":
                validate_url(urljoin(page.url, control.get_attribute("href") or ""))
            else:
                destination = control.evaluate(
                    "el => el.form && (el.hasAttribute('formaction') ? el.formAction : el.form.action)"
                )
                if destination:
                    validate_url(destination)
            control.click()
        else:
            return "Error: Unknown browser action."
        validate_url(page.url)
        return json.dumps({"action": action, "url": page.url, "title": page.title()})

    def dispatch(action, target, value=""):
        try:
            return worker.submit(interact, action, target, value).result()
        except PolicyError:
            raise
        except (ImportError, FileNotFoundError) as error:
            return ToolErrorResult("Error: Browser dependency unavailable.", "missing_resource", error)
        except Exception as error:
            category = "timeout" if type(error).__name__ == "TimeoutError" else "execution"
            if isinstance(error, ConnectionError):
                category = "network"
            return ToolErrorResult(f"Error: Browser action failed ({type(error).__name__}).", category, error)

    @registry.tool(explicit_only=True)
    def browse_page(action: str, target: str) -> str:
        """Navigate, search, or read a visible browser page."""
        if action not in {"visit", "search", "read", "result", "relevant"}:
            return "Error: Unknown navigation action."
        return dispatch(action, target)

    @registry.tool(explicit_only=True, risk="confirm")
    def interact_with_page(action: str, target: str, value: str = "") -> str:
        """Interact with a named control on the current page after approval."""
        if action not in {"fill", "link", "button", "submit"}:
            return "Error: Unknown control action."
        return dispatch(action, target, value)

    @registry.tool(explicit_only=True, path_args=("path",), desktop_args=("path",))
    def browser_screenshot(path: str) -> str:
        """Save the current browser view as a new PNG."""
        if Path(path).suffix.lower() != ".png":
            return "Error: Specify a new PNG filename."
        return dispatch("screenshot", path)
