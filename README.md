# Local LLM Router

A Python command-line tool for sending a task to one of three local workers. It chooses a role from the task text, tries that worker and follows a configured fallback order if the request fails. You can also select the role yourself.

The launcher and tests need Bash and Python 3.10 or newer. The Python code uses the standard library. You can check which worker a task would go to before setting up a server.

## Try it without a model

Run this from the project root. It only calls the [classifier](router.py#L126-L140) and needs no settings file or network access.

~~~sh
python3 - <<'PY'
from router import classify_task
for task in ("Summarize my notes", "Summarize the latest notes"):
    print(task, "=>", classify_task(task))
PY
~~~

~~~text
Summarize my notes => long_context
Summarize the latest notes => coding
~~~

The word `latest` contains `test`. The router checks for coding terms first, even inside another word. Pass `long_context` as the second argument to `./run.sh` to choose that role yourself.

For a full run with fake workers, use the [CLI tests](tests/test_router.py).

~~~sh
python3 -m unittest -v
~~~

The tests create fresh settings and a temporary loopback HTTP server. They never use your configured endpoints.

## Connect your workers

Supply your own local HTTP server with an OpenAI-compatible chat completions API. This repository contains no model weights.

1. Run `./run.sh setup` to copy [the example](config/router_config.example.json) into `config/router_config.json`. Setup preserves an existing file and makes no network requests.
2. Edit that copy. Replace every sample model name and port with the values for your own workers. Multiple roles can use the same server. Use `http://127.0.0.1:PORT/v1` or `http://[::1]:PORT/v1` with a numeric port. Include the API prefix only. The router appends `/models` or `/chat/completions`.
3. Run `./run.sh health` to request the local model lists. A successful check reports the number of entries each endpoint returned. Send a task to verify that your selected model accepts chat requests.

~~~sh
./run.sh "Fix a test that fails on empty input"
./run.sh "Compare two sorting algorithms" research
./run.sh "Summarize the following notes" long_context
./run.sh help
~~~

Use `./run.sh - long_context < notes.txt` to read a task from standard input. This keeps the task text out of the command line. The response goes to standard output and routing status goes to standard error.

## Routing

Automatic selection checks English keywords in priority order. Coding terms such as *fix*, *code* and *test* take priority. Research terms such as *compare* come next. Terms such as *summarize* and *notes* select **long_context**. The default is **research**.

Choosing a role sets the first worker. Its `fallbacks` list still applies. The [retry test](tests/test_router.py#L185-L195) uses the example retry limit and simulates two failures followed by a successful reply. These lines go to standard error.

~~~text
[coding] attempt 1 failed (HTTP 503)
[coding] attempt 2 failed (HTTP 429)
[worker=research]
~~~

Each worker gets its own retry allowance. With one retry and two roles, [`execute`](router.py#L230-L252) can make four attempts. The router sends the task and criteria to each worker it tries. A timeout can occur after a worker has started processing a request.

For [one attempt on coding tasks](tests/test_router.py#L261-L268), set `coding` inside `fallbacks` to `["coding"]` and `max_retries_per_task` to `0`. That retry setting applies to all roles.

## Configuration and privacy

The optional **./run.sh env** command creates a commented template at **config/.env**. Settings use plain **NAME=value** lines. Environment variables take precedence over this file, which takes precedence over JSON. For example, **ROUTER_MODEL_CODING** selects a model and **ROUTER_API_KEY_CODING** supplies an optional bearer token for that role. Keep credentials out of the example file and command line.

The router accepts literal loopback addresses, bypasses HTTP proxies and declines redirects. Setup does not scan the network. The router writes no task logs and omits error bodies, credentials and endpoint details from diagnostics. Local workers and programs that capture your terminal output have their own data-handling policies. Only send a task to workers you trust.

Exit status **0** indicates success. A health check returns **1** if any endpoint fails. Invalid settings, bad arguments and exhausted fallback lists return **2**.

If setup says it kept your settings, edit the existing file. If the router asks you to check the configuration, check all three roles and any overrides. It validates them before sending a task. If health succeeds but a chat fails, check the model name and API prefix. Health counts entries in the model list without matching your chosen name.
