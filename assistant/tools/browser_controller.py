"""One interactive browser context, owned by a single Playwright thread."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
from urllib.parse import urlencode, urljoin, urlsplit

from assistant.security.policy import PolicyError
from assistant.tools.pathutil import unique_path
from assistant.tools.registry import ToolErrorResult
from assistant.tools.web import validate_url
from assistant.tools.browser_relevance import relevant_url


def register_browser_tools(registry):
    worker = ThreadPoolExecutor(max_workers=1)
    engine = browser = page = chrome = None

    def _is_closed_error(error: Exception) -> bool:
        text = str(error).casefold()
        return "TargetClosed" in type(error).__name__ or "has been closed" in text or "target closed" in text

    def _is_captcha_page(current_page) -> bool:
        url = str(getattr(current_page, "url", "") or "")
        path = urlsplit(url).path.casefold()
        if path == "/sorry" or path.startswith("/sorry/"):
            return True
        title = current_page.title() if hasattr(current_page, "title") else ""
        return isinstance(title, str) and any(marker in title.casefold() for marker in ("unusual traffic", "sorry...", "recaptcha"))

    def _reset_browser(reset_engine: bool = False) -> None:
        nonlocal engine, browser, page
        for obj in (page, browser):
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    pass
        page = None
        browser = None
        if reset_engine and engine is not None:
            try:
                engine.stop()
            except Exception:
                pass
            engine = None

    def _open_page(sync_playwright):
        nonlocal engine, browser, page
        if engine is None:
            engine = sync_playwright().start()
        if browser is None or not browser.is_connected():
            try:
                browser = engine.chromium.launch(channel="chrome", headless=False)
            except Exception:
                try:
                    browser = engine.chromium.launch(headless=False)
                except Exception as error:
                    if not _is_closed_error(error):
                        raise
                    _reset_browser(reset_engine=True)
                    engine = sync_playwright().start()
                    browser = engine.chromium.launch(headless=False)
        page = browser.new_page(accept_downloads=False)
        page.set_default_timeout(10000)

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
        try:
            needs_page = page is None or page.is_closed() or browser is None or not browser.is_connected()
        except Exception:
            needs_page = True
        if needs_page:
            if action not in {"visit", "search"}:
                _reset_browser()
                return ToolErrorResult("Error: No active browser page.", "application_state")
            _reset_browser()
            _open_page(sync_playwright)
        def _goto(url: str, fail_message: str, *, retry_closed: bool = False):
            try:
                response = page.goto(url, wait_until="domcontentloaded")
            except Exception as error:
                if not (retry_closed and _is_closed_error(error)):
                    raise
                _reset_browser()
                _open_page(sync_playwright)
                response = page.goto(url, wait_until="domcontentloaded")
            if response is None or not response.ok:
                return fail_message
            if _is_captcha_page(page):
                return ToolErrorResult("Error: Search page blocked by CAPTCHA verification.", "network")
            return None

        if action in {"visit", "search"}:
            url = target if action == "visit" else "https://www.google.com/search?" + urlencode({"q": target})
            validate_url(url)
            nav_error = _goto(url, "Error: Browser navigation failed.", retry_closed=True)
            if nav_error is not None:
                return nav_error
        elif action == "screenshot":
            validate_url(page.url)
            target_path = Path(target)
            if not target_path.parent.is_dir():
                raise PolicyError("Choose a screenshot filename inside an existing allowed folder.")
            save_path = unique_path(target_path)
            data = page.screenshot(type="png")
            with save_path.open("xb") as stream:
                stream.write(data)
            return f"Saved browser screenshot: {save_path}"
        elif action == "relevant":
            candidates = page.locator("a:has(h3)").evaluate_all(
                "links => links.map(a => ({title:a.innerText,url:a.href}))")
            url = relevant_url(target, candidates)
            if not url:
                return "Error: No sufficiently relevant search result."
            nav_error = _goto(url, "Error: Result navigation failed.")
            if nav_error is not None:
                return nav_error
            validate_url(page.url)
        elif action == "result":
            if not target.isdecimal() or not 1 <= int(target) <= 20:
                return "Error: Specify a result number between 1 and 20."
            link = page.locator("a:has(h3)").nth(int(target) - 1)
            url = link.get_attribute("href")
            validate_url(url or "")
            nav_error = _goto(url, "Error: Result navigation failed.")
            if nav_error is not None:
                return nav_error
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

    @registry.tool()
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
        target = Path(path)
        if target.suffix.lower() != ".png":
            return "Error: Specify a new PNG filename."
        if not target.parent.is_dir():
            raise PolicyError("Choose a screenshot filename inside an existing allowed folder.")
        if registry.cancellation.get()():
            raise PolicyError("Request cancelled.")
        return dispatch("screenshot", str(target))
