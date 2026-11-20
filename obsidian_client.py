"""Small client for the Obsidian Local REST API plugin (5.5.x)."""

import json
import os
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen


class ObsidianError(Exception):
    """An API or connection failure. HTTP failures expose status and response."""

    def __init__(self, message, *, status=None, response=None):
        super().__init__(message)
        self.status = status
        self.response = response


class ObsidianClient:
    def __init__(self, api_key=None, base_url="http://127.0.0.1:27123", *, timeout=10, ssl_context=None):
        self.api_key = api_key or os.environ.get("OBSIDIAN_API_KEY")
        if not self.api_key:
            raise ValueError("Provide api_key or set OBSIDIAN_API_KEY")
        parsed = urlsplit(base_url)
        if (parsed.scheme not in ("http", "https") or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
                or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment):
            raise ValueError("base_url must be an HTTP(S) loopback origin")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.ssl_context = ssl_context

    @staticmethod
    def _path(path, *, directory=False):
        if not isinstance(path, str) or "\\" in path or path.startswith("/"):
            raise ValueError("path must be a vault-relative POSIX path")
        parts = path.split("/") if path else []
        if any(part in ("", ".", "..") for part in parts):
            raise ValueError("invalid vault path")
        if not directory and not parts:
            raise ValueError("note path is required")
        result = "/vault/" + "/".join(quote(part, safe="") for part in parts)
        return result + ("/" if directory and parts else "")

    def _request(self, method, path, *, body=None, content_type=None, json_response=False):
        headers = {"Authorization": "Bearer " + self.api_key}
        if content_type:
            headers["Content-Type"] = content_type
        request = Request(self.base_url + path, data=body, headers=headers, method=method)
        try:
            with urlopen(request, timeout=self.timeout, context=self.ssl_context) as response:
                raw = response.read()
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise ObsidianError(f"Obsidian API returned HTTP {exc.code}", status=exc.code, response=detail) from exc
        except (URLError, OSError, ssl.SSLError) as exc:
            raise ObsidianError(f"Obsidian API connection failed: {exc.reason if isinstance(exc, URLError) else exc}") from exc
        text = raw.decode("utf-8")
        return json.loads(text) if json_response and text else (None if not text else text)

    def health(self):
        return self._request("GET", "/", json_response=True)

    def list_files(self, directory=""):
        return self._request("GET", self._path(directory, directory=True), json_response=True)

    def read_note(self, path):
        return self._request("GET", self._path(path)) or ""

    def put_note(self, path, content):
        """Create or replace a note. Existing content is overwritten."""
        return self._request("PUT", self._path(path), body=content.encode("utf-8"), content_type="text/markdown; charset=utf-8")

    def append_to_heading(self, path, heading, content):
        """Append content to an existing heading.

        `heading` must be the FULL heading path from the document root,
        e.g. ["总结"] for a level-1 heading, ["总结", "细节"] for a
        level-2 heading nested under "总结". Partial paths return HTTP 404.
        """
        if not isinstance(heading, (list, tuple)) or not heading or any(not isinstance(x, str) or not x for x in heading):
            raise ValueError("heading must be a nonempty sequence of heading names")
        body = json.dumps({"targetType": "heading", "target": list(heading), "operation": "append", "content": content}, ensure_ascii=False).encode("utf-8")
        return self._request("PATCH", self._path(path), body=body, content_type="application/json")

    def search(self, query, *, context_length=100):
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must not be empty")
        if not isinstance(context_length, int) or isinstance(context_length, bool) or context_length < 0:
            raise ValueError("context_length must be a nonnegative integer")
        params = urlencode({"query": query, "contextLength": context_length})
        return self._request("POST", "/search/simple/?" + params, body=b"", json_response=True)

    def delete_note(self, path):
        return self._request("DELETE", self._path(path))
