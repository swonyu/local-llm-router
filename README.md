# Local LLM Router

A Python command-line tool for sending a task to one of three local workers. It chooses a role from the task text, tries that worker and follows a configured fallback order if the request fails. You can also select the role yourself.

The launcher and tests need Bash and Python 3.10 or newer. The Python code uses the standard library. You can check which worker a task would go to before setting up a server.

## Try it without a model

Run this from the project root. It only calls the [classifier](router.py#L198-L209) and needs no settings file or network access.

~~~sh
python3 - <<'PY'
from router import classify_task

for task in (
    "Summarize the latest notes",
    "Compare the latest notes",
    "Summarize the latest tests",
):
    print(task, "=>", classify_task(task))
PY
~~~

~~~text
Summarize the latest notes => long_context
Compare the latest notes => research
Summarize the latest tests => coding
~~~

The router matches whole words. The letters `test` inside `latest` have no effect. In the last example, `tests` takes priority over `summarize`.

Run the [classification tests](tests/test_classifier.py) and [CLI tests](tests/test_router.py) from the same directory.

~~~sh
python3 -m unittest -v
~~~

The CLI tests use fresh settings and a temporary loopback HTTP server. They check [automatic and manual routing](tests/test_router.py#L144-L163) without contacting your configured workers.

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

Automatic selection checks a [list of English words](router.py#L22-L91) in priority order. **coding** comes first, then **research**, then **long_context**. If nothing matches, the router uses **research**.

Matching ignores case and splits words at whitespace, punctuation and underscores. The filename `test_parser.py` matches `test`. The phrase `long context` also works as `long-context` or `long_context`.

The list includes `pytest`, `unittest` and `testcases`. That last entry matches `testCases` but skips `testCaseCount`. The router checks the entire task, so even a quoted word like `fix` can select **coding**. Pass a role as the second argument to `./run.sh` when you know which worker should go first.

## Retries and fallbacks

The selected role’s `fallbacks` list applies even when you choose it manually. The [retry test](tests/test_router.py#L187-L196) uses the example retry limit and simulates two failures followed by a successful reply. These lines go to standard error.

~~~text
[coding] attempt 1 failed (HTTP 503)
[coding] attempt 2 failed (HTTP 429)
[worker=research]
~~~

Each worker gets its own retry allowance. With one retry and two roles, [`execute`](router.py#L300-L319) can make four attempts. The router sends the task, constraints and criteria to each worker it tries. A timeout can occur after a worker has started processing a request.

For [one attempt on coding tasks](tests/test_router.py#L263-L269), set `coding` inside `fallbacks` to `["coding"]` and `max_retries_per_task` to `0`. That retry setting applies to all roles.

## Configuration and privacy

The optional **./run.sh env** command creates a commented template at **config/.env**. Settings use plain **NAME=value** lines. Environment variables take precedence over this file, which takes precedence over JSON. For example, **ROUTER_MODEL_CODING** selects a model and **ROUTER_API_KEY_CODING** supplies an optional bearer token for that role. Keep credentials out of the example file and command line.

The router accepts literal loopback addresses, bypasses HTTP proxies and declines redirects. Setup does not scan the network. The router writes no task logs and omits error bodies, credentials and endpoint details from diagnostics. Local workers and programs that capture your terminal output have their own data-handling policies. Only send a task to workers you trust.

Exit status **0** indicates success. A health check returns **1** if any endpoint fails. Invalid settings, bad arguments and exhausted fallback lists return **2**.

If setup says it kept your settings, edit the existing file. If the router asks you to check the configuration, check all three roles and any overrides. It validates them before sending a task. If health succeeds but a chat fails, check the model name and API prefix. Health counts entries in the model list without matching your chosen name.
