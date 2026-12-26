"""Sends each check's requests to the app and prints the answers as JSON. Runs inside its own container.

One check per line on stdin: {"base": "http://app:8000", "steps": [{"method", "path", "body", "save"}]}
"""

import json
import re
import sys
import urllib.error
import urllib.request

saved = {}
LIMIT = 2_000_000


class Missing(Exception):
    pass


def fill(value):
    if isinstance(value, dict):
        return {k: fill(v) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v) for v in value]
    if not isinstance(value, str):
        return value
    whole = re.fullmatch(r"\{\{(\w+)\}\}", value)
    if whole:  # keep the type: "{{room}}" becomes 7, not "7"
        return look_up(whole[1])
    return re.sub(r"\{\{(\w+)\}\}", lambda m: str(look_up(m[1])), value)


def look_up(name):
    if name not in saved:
        raise Missing(name)
    return saved[name]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect)
for line in sys.stdin:
    job, out = json.loads(line), []
    saved.clear()
    for step in job["steps"]:
        try:
            body = step.get("body")
            data = None if body is None else json.dumps(fill(body)).encode()
            request = urllib.request.Request(
                job["base"] + fill(step["path"]), data=data, method=step["method"]
            )
            if data is not None:
                request.add_header("Content-Type", "application/json")
            try:
                answer = opener.open(request, timeout=20)
            except urllib.error.HTTPError as error:
                answer = error
            raw = answer.read(LIMIT).decode("utf-8", "replace")
            kind = (answer.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            try:
                content = json.loads(raw) if raw else None
            except ValueError:
                content = raw
            for name, path in (step.get("save") or {}).items():
                value = content
                try:
                    for part in path.split("."):
                        value = value[int(part)] if isinstance(value, list) else value[part]
                    saved[name] = value
                except (KeyError, IndexError, TypeError, ValueError):
                    pass
            out.append({"status": answer.status, "kind": kind, "body": content})
        except Missing as error:
            out.append({"status": 0, "kind": "", "body": f"no saved value called {error}"})
        except Exception as error:  # noqa: BLE001  # a bad path or a dropped connection is an answer too
            out.append({"status": 0, "kind": "", "body": type(error).__name__})
    print(json.dumps(out), flush=True)
