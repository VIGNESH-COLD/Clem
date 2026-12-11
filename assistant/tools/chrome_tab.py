"""Control a single tab in a temporary Chrome profile through its local debugging port."""
import atexit
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

from assistant.security.policy import PolicyError
from assistant.tools.pathutil import unique_path
from assistant.tools.web import validate_url
from assistant.tools.browser_relevance import relevant_url


class ChromeTab:
    def __init__(self):
        import websocket
        candidates = [Path(os.environ.get(key, "")) / "Google/Chrome/Application/chrome.exe"
                      for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        chrome = next((path for path in candidates if path.is_absolute() and path.is_file()), None)
        if chrome is None:
            raise FileNotFoundError("Chrome installation unavailable")
        self.profile = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.process = subprocess.Popen([str(chrome), "--user-data-dir=" + self.profile.name,
            "--remote-debugging-port=0", "--remote-debugging-address=127.0.0.1",
            "--no-first-run", "--no-default-browser-check", "about:blank"])
        self.socket = None
        self.sequence = 0
        try:
            port_file = Path(self.profile.name) / "DevToolsActivePort"
            deadline = time.monotonic() + 10
            opener = build_opener(ProxyHandler({}))
            while time.monotonic() < deadline and self.process.poll() is None:
                if port_file.exists():
                    lines = port_file.read_text().splitlines()
                    if lines and lines[0].isdigit():
                        port = int(lines[0])
                        with opener.open(f"http://127.0.0.1:{port}/json/list", timeout=2) as response:
                            tabs = json.load(response)
                        tab = next((t for t in tabs if t["type"] == "page" and t["url"] == "about:blank"), None)
                        if tab:
                            self.socket = websocket.create_connection(
                                f"ws://127.0.0.1:{port}/devtools/page/{tab['id']}",
                                timeout=5, suppress_origin=True, http_no_proxy=["127.0.0.1"])
                            break
                time.sleep(.15)
            if self.socket is None:
                raise RuntimeError(f"Chrome debugging tab unavailable; exit={self.process.poll()}, port_file={port_file.exists()}")
            atexit.register(self.close)
        except Exception:
            self.close()
            raise

    def close(self):
        if self.socket:
            self.socket.close()
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)
        self.profile.cleanup()

    def command(self, method, **params):
        self.sequence += 1
        self.socket.send(json.dumps(dict(id=self.sequence, method=method, params=params)))
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            reply = json.loads(self.socket.recv())
            if reply.get("id") == self.sequence:
                if "error" in reply:
                    raise RuntimeError(reply["error"]["message"])
                return reply["result"]
        raise TimeoutError(method)

    def evaluate(self, expression):
        reply = self.command("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in reply:
            raise RuntimeError("Page inspection failed")
        return reply["result"].get("value")

    def interact(self, action, target, value=""):
        if action == "search":
            target = "https://www.google.com/search?" + urlencode({"q": target})
        if action == "result":
            if not target.isdecimal() or not 1 <= int(target) <= 20:
                return "Error: Invalid result number."
            target = self.evaluate(f"Array.from(document.querySelectorAll('a')).filter(a=>a.querySelector('h3'))[{int(target)-1}]?.href")
        if action == "relevant":
            candidates = self.evaluate("Array.from(document.querySelectorAll('a')).filter(a=>a.querySelector('h3')).map(a=>({title:a.innerText,url:a.href}))")
            target = relevant_url(target, candidates)
            if not target:
                return "Error: No sufficiently relevant search result."
        if action in {"link", "result", "visit", "search", "relevant"}:
            if action == "link":
                target = self.evaluate("Array.from(document.links).find(a=>a.innerText.trim()===" + json.dumps(target) + ")?.href")
            validate_url(target or "")
            nav = self.command("Page.navigate", url=target)
            if nav.get("errorText") or not nav.get("loaderId"):
                return "Error: Navigation could not be verified."
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                frame = self.command("Page.getFrameTree")["frameTree"]["frame"]
                if frame.get("loaderId") == nav["loaderId"] and self.evaluate("document.readyState") == "complete":
                    if frame.get("unreachableUrl"):
                        return "Error: Chrome displayed a navigation error."
                    validate_url(frame["url"])
                    return json.dumps(dict(url=frame["url"], title=self.evaluate("document.title")))
                time.sleep(.15)
            return "Error: Navigation did not complete."
        if action == "fill":
            script = """([label, value]) => {
                const fields = Array.from(document.querySelectorAll("input,textarea")).filter(el =>
                    el.getClientRects().length && !el.disabled && !el.readOnly &&
                    ["text","search","email","url","tel","textarea"].includes(el.type) &&
                    (el.getAttribute("aria-label") === label ||
                     Array.from(el.labels || []).some(l => l.innerText.trim() === label)));
                if (fields.length !== 1) return false;
                const field = fields[0];
                field.focus();
                field.value = value;
                field.dispatchEvent(new Event("input", {bubbles:true}));
                return field.isConnected && field.value === value;
            }"""
            matched = self.evaluate("(" + script + ")(" + json.dumps([target, value]) + ")")
            return "Verified field value." if matched else "Error: Could not verify a unique editable field."
        if action == "read":
            return self.evaluate("document.body.innerText.slice(0,12000)")
        if action == "screenshot":
            target_path = Path(target)
            if not target_path.parent.is_dir():
                raise PolicyError("Choose a screenshot filename inside an existing allowed folder.")
            save_path = unique_path(target_path)
            data = self.command("Page.captureScreenshot", format="png")
            with save_path.open("xb") as stream:
                stream.write(base64.b64decode(data["data"], validate=True))
            return f"Saved browser screenshot: {save_path}"
        return "Error: This Chrome controller does not support that control action."
