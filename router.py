#!/usr/bin/env python3
"""Route one task to an explicitly configured local chat-completions worker."""

import argparse
import http.client
import json
import math
import os
import re
import sys
from itertools import pairwise
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "config" / "router_config.json"
ENV_PATH = ROOT / "config" / ".env"
ROLES = ("coding", "research", "long_context")
PROMPTS = {role: ROOT / "prompts" / f"{role}_worker.txt" for role in ROLES}
MAX_RESPONSE = 4 * 1024 * 1024

CODING_WORDS = {
    "build",
    "builds",
    "building",
    "built",
    "rebuild",
    "rebuilds",
    "rebuilding",
    "rebuilt",
    "test",
    "tests",
    "tested",
    "testing",
    "pytest",
    "unittest",
    "unittests",
    "testcase",
    "testcases",
    "fix",
    "fixes",
    "fixed",
    "fixing",
    "refactor",
    "refactors",
    "refactored",
    "refactoring",
    "code",
    "codes",
    "coded",
    "coding",
    "codebase",
    "codebases",
    "vhdl",
    "bug",
    "bugs",
    "debug",
    "debugs",
    "debugged",
    "debugging",
}
RESEARCH_WORDS = {
    "research",
    "researches",
    "researched",
    "researching",
    "compare",
    "compares",
    "compared",
    "comparing",
    "analyze",
    "analyzes",
    "analyzed",
    "analyzing",
    "thesis",
    "intelligence",
    "market",
    "markets",
}
CONTEXT_WORDS = {
    "summarize",
    "summarizes",
    "summarized",
    "summarizing",
    "notes",
    "history",
    "compress",
    "compresses",
    "compressed",
    "compressing",
}


class WorkerError(Exception):
    """A short, public error category with no server-provided text."""


def load_text(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ValueError("Missing or invalid file.")
    return path.read_text(encoding="utf-8")


def read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for raw in load_text(path).splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError("Invalid override.")
        key, value = line.split("=", 1)
        out[key.strip()] = value.strip()
    return out


def apply_env_overrides(cfg: dict):
    file_env = read_env_file(ENV_PATH)
    for role, endpoint in cfg["endpoints"].items():
        if not isinstance(endpoint, dict):
            raise TypeError("Invalid endpoint.")
        for field, dest, key, convert in (
            ("ENDPOINT", endpoint, "base_url", str),
            ("MODEL", endpoint, "model", str),
            ("API_KEY", endpoint, "api_key", str),
            ("TIMEOUT", cfg["request_timeout_seconds"], role, float),
            ("TEMP", cfg["temperatures"], role, float),
        ):
            variable = f"ROUTER_{field}_{role.upper()}"
            value = os.environ.get(variable, file_env.get(variable))
            if value or (field == "API_KEY" and value is not None):
                dest[key] = convert(value)


def parse_endpoint(base_url: str) -> tuple[str, int, str]:
    """Accept literal loopback endpoints only, without redirects, DNS or proxies."""
    if not isinstance(base_url, str) or re.search(r"[\s\\?#\x00-\x1f\x7f]", base_url):
        raise ValueError("Invalid endpoint URL.")
    url = urlsplit(base_url)
    if (
        url.scheme != "http"
        or url.hostname not in {"127.0.0.1", "::1"}
        or url.username is not None
        or url.password is not None
        or not url.port
        or not re.fullmatch(r"(?:/[a-zA-Z0-9_-]+)*/?", url.path)
    ):
        raise ValueError("Expected a numeric loopback HTTP endpoint with a port.")
    return url.hostname, url.port, url.path.rstrip("/")


def bounded_number(value, low: float, high: float) -> bool:
    return type(value) in (float, int) and math.isfinite(value) and low <= value <= high


def load_config() -> dict:
    if CONFIG_PATH.parent.is_symlink():
        raise ValueError("Invalid config directory.")
    cfg = json.loads(load_text(CONFIG_PATH))
    if not isinstance(cfg, dict) or not isinstance(cfg.get("endpoints"), dict):
        raise TypeError("Missing endpoint mapping.")
    if set(cfg["endpoints"]) != set(ROLES):
        raise ValueError("Expected a worker for each task mode.")
    for key in ("request_timeout_seconds", "temperatures", "fallbacks"):
        if not isinstance(cfg.setdefault(key, {}), dict):
            raise TypeError("Invalid role mapping.")
    apply_env_overrides(cfg)
    retries = cfg.get("max_retries_per_task", 2)
    if type(retries) is not int or not 0 <= retries <= 3:
        raise ValueError("Invalid retry limit.")
    for role in ROLES:
        ep = cfg["endpoints"][role]
        parse_endpoint(ep["base_url"])
        if not isinstance(ep.get("model"), str) or not ep["model"].strip():
            raise ValueError("Invalid model identifier.")
        if not isinstance(ep.get("api_key", ""), str) or not re.fullmatch(
            r"[!-~]*", ep.get("api_key", "")
        ):
            raise ValueError("Invalid worker authorization.")
        if not bounded_number(cfg["request_timeout_seconds"].get(role, 60), 0.05, 600):
            raise ValueError("Invalid timeout.")
        if not bounded_number(cfg["temperatures"].get(role, 0.2), 0, 2):
            raise ValueError("Invalid temperature.")
        order = cfg["fallbacks"].get(role, [role])
        if (
            not isinstance(order, list)
            or not order
            or order[0] != role
            or any(worker not in ROLES for worker in order)
            or len(order) != len(set(order))
        ):
            raise ValueError("Invalid fallback order.")
    return cfg


def classify_task(task: str) -> str:
    """Match whole words in role priority order, regardless of task word order."""
    # Split on punctuation and underscores so test_parser.py still matches test.
    tokens = re.findall(r"[^\W_]+", task.casefold())
    words = set(tokens)
    if words & CODING_WORDS:
        return "coding"
    if words & RESEARCH_WORDS:
        return "research"
    if words & CONTEXT_WORDS or ("long", "context") in pairwise(tokens):
        return "long_context"
    return "research"


def endpoint_timeout(role: str, cfg: dict) -> float:
    return float(cfg["request_timeout_seconds"].get(role, 60))


def request_json(endpoint_cfg: dict, route: str, timeout: float, payload=None) -> dict:
    host, port, prefix = parse_endpoint(endpoint_cfg["base_url"])
    headers = {"Accept": "application/json"}
    if endpoint_cfg.get("api_key"):
        headers["Authorization"] = "Bearer " + endpoint_cfg["api_key"]
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(
            "POST" if payload is not None else "GET", prefix + route, body, headers
        )
        response = conn.getresponse()
        if response.status != 200:
            raise WorkerError(f"HTTP {response.status}")
        data = response.read(MAX_RESPONSE + 1)
        if len(data) > MAX_RESPONSE:
            raise WorkerError("response too large")
        obj = json.loads(data.decode("utf-8"))
        if not isinstance(obj, dict):
            raise WorkerError("invalid response")
        return obj
    except TimeoutError:
        raise WorkerError("request timed out") from None
    except (OSError, http.client.HTTPException):
        raise WorkerError("connection failed") from None
    except (ValueError, RecursionError):
        raise WorkerError("invalid response") from None
    finally:
        conn.close()


def call_chat(
    endpoint_cfg: dict, model: str, temperature: float, messages: list, timeout: float
) -> str:
    payload = {"model": model, "temperature": temperature, "messages": messages}
    obj = request_json(endpoint_cfg, "/chat/completions", timeout, payload)
    try:
        content = obj["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise WorkerError("missing message") from None
    if not isinstance(content, str) or not content.strip():
        raise WorkerError("empty message")
    return content


def call_models(endpoint_cfg: dict, timeout: float) -> dict:
    models = request_json(endpoint_cfg, "/models", timeout)
    if not isinstance(models.get("data"), list):
        raise WorkerError("missing model list")
    return models


def fill_worker_prompt(
    template: str, task: str, constraints: str, criteria: list[str]
) -> str:
    values = {
        "task": task,
        "constraints": constraints or "None",
        "criteria": "; ".join(criteria) if criteria else "Complete the task",
    }
    return re.sub(
        r"\{\{(task|constraints|criteria)\}\}", lambda m: values[m.group(1)], template
    )


def run_worker(
    role: str, task: str, constraints: str, criteria: list[str], cfg: dict
) -> str:
    endpoint_cfg = cfg["endpoints"][role]
    model = endpoint_cfg["model"]
    temperature = float(cfg["temperatures"].get(role, 0.2))
    timeout = endpoint_timeout(role, cfg)
    template = load_text(PROMPTS[role])
    user_prompt = fill_worker_prompt(template, task, constraints, criteria)
    messages = [
        {"role": "system", "content": f"You are the {role} worker."},
        {"role": "user", "content": user_prompt},
    ]
    return call_chat(endpoint_cfg, model, temperature, messages, timeout)


def execute(
    task: str, mode: str, constraints: str, criteria: list[str], cfg: dict
) -> int:
    primary = classify_task(task) if mode == "auto" else mode
    order = cfg["fallbacks"].get(primary, [primary])
    max_retries = int(cfg.get("max_retries_per_task", 2))
    for role in order:
        for attempt in range(1, max_retries + 2):
            try:
                content = run_worker(role, task, constraints, criteria, cfg)
            except WorkerError as error:
                print(f"[{role}] attempt {attempt} failed ({error})", file=sys.stderr)
                continue
            for endpoint in cfg["endpoints"].values():
                if key := endpoint.get("api_key"):
                    content = content.replace(key, "[redacted]")
            print(f"[worker={role}]", file=sys.stderr)
            print(content)
            return 0
    return 2


def health(cfg: dict) -> int:
    failed = 0
    for role, ep in cfg["endpoints"].items():
        try:
            models = call_models(ep, endpoint_timeout(role, cfg))
            count = len(models["data"])
            print(f"[ok] {role} models={count}")
        except WorkerError as error:
            failed += 1
            print(f"[fail] {role} ({error})", file=sys.stderr)
    return 1 if failed else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", help="Task text or - to read from standard input")
    parser.add_argument("--mode", choices=["auto", *ROLES], default="auto")
    parser.add_argument("--constraints", default="")
    parser.add_argument("--criteria", nargs="*", default=[])
    parser.add_argument("--health", action="store_true")
    args = parser.parse_args()
    try:
        cfg = load_config()
        if args.health:
            return health(cfg)
        task = sys.stdin.read() if args.task == "-" else args.task
        if not task or not task.strip():
            print("Provide a task or select the health check.", file=sys.stderr)
            return 2
        return execute(task, args.mode, args.constraints, args.criteria, cfg)
    except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
        print(
            "Check the local configuration and prompt files. Run ./run.sh setup for a new copy.",
            file=sys.stderr,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
