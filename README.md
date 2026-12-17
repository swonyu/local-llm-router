# Local LLM Router

A Python command-line tool for sending a task to one of three local workers. It chooses a role from the task text, tries that worker and follows a configured fallback order if the request fails. You can also select the role yourself.

The Python code uses the standard library. The launcher and tests require Bash and Python 3.10 or newer. Supply your own local HTTP server with an OpenAI-compatible chat completions API. This repository contains no model weights.

## Try it without a model

Run the test suite from the project root.

~~~sh
python3 -m unittest -v
~~~

The tests create fresh settings and a temporary loopback HTTP server. They exercise the shell launcher, role selection, retries, failed requests and fallbacks. They never use your configured endpoints.

## Connect your workers

1. Run **./run.sh setup** to copy [the example](config/router_config.example.json) into **config/router_config.json**. Setup preserves an existing file and makes no network requests.
2. Edit that copy. Replace every sample model name and port with the values for your own workers. Multiple roles can use the same server. Use **http://127.0.0.1:PORT/v1** or **http://[::1]:PORT/v1** with a numeric port. Include the API prefix only. The router appends **/models** or **/chat/completions**.
3. Run **./run.sh health** to request the local model lists. A successful check reports the number of entries each endpoint returned. Send a task to verify that your selected model accepts chat requests.

~~~sh
./run.sh "Fix a test that fails on empty input"
./run.sh "Compare two sorting algorithms" research
./run.sh "Summarize the following notes" long_context
./run.sh help
~~~

Use **./run.sh - long_context < notes.txt** to read a task from standard input. This keeps the task text out of the command line. The response goes to standard output and routing status goes to standard error.

## Routing

Automatic selection checks English keywords in priority order. Coding terms such as *fix*, *code* and *test* take priority. Research terms such as *compare* come next. Terms such as *summarize* and *notes* select **long_context**. The default is **research**. This is a substring heuristic, so choose an explicit role when wording is ambiguous.

Each **fallbacks** list begins with its primary role. In the example, a coding request gets one retry before going to research. Setting **max_retries_per_task** to zero allows one attempt per role. To limit a task to one worker, list only its primary role. The same task and criteria are sent to each attempted worker. A timeout can occur after a worker has started processing a request.

## Configuration and privacy

The optional **./run.sh env** command creates a commented template at **config/.env**. Settings use plain **NAME=value** lines. Environment variables take precedence over this file, which takes precedence over JSON. For example, **ROUTER_MODEL_CODING** selects a model and **ROUTER_API_KEY_CODING** supplies an optional bearer token for that role. Keep credentials out of the example file and command line.

The router accepts literal loopback addresses, bypasses HTTP proxies and declines redirects. Setup does not scan the network. The router writes no task logs and omits error bodies, credentials and endpoint details from diagnostics. Local workers and programs that capture your terminal output have their own data-handling policies. Only send a task to workers you trust.

Exit status **0** indicates success. A health check returns **1** if any endpoint fails. Invalid settings, bad arguments and exhausted fallback lists return **2**.
