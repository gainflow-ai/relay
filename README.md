# Relay

**Give a team of agents one copy of a web page. Let each agent ask a different question.**

One agent checks storage pricing, another checks retrieval fees, a third verifies the quote. Relay reads the page once, finds passages for each question and lets the reviewer reopen the exact same version offline. The agents can run in separate terminals.

Built by [Gainflow](https://gainflow.ai). Local Rust reader, Python MCP server, no account needed. Experimental.

[Run the demo](#run-the-demo) · [Connect an agent](#connect-an-agent) · [Benchmark design](bench/README.md) · [Regional pricing](#regional-pricing)

## Run the demo

Use macOS or Linux, Python 3.10+, stable Rust with Cargo, a C compiler and a local filesystem with POSIX locks. Python uses only the standard library. The first build can download dependencies from the locked Cargo graph.

```sh
git clone https://github.com/gainflow-ai/relay.git
cd relay
python3 build.py
python3 demo.py 100 https://developers.cloudflare.com/r2/pricing/ \
  'Free tier Class A operations' 'Data retrieval Infrequent Access' \
  'Standard storage per GB' 'Class B operations' 'Minimum storage duration'
```

[One recorded run](bench/demo.json) had **100 MCP clients, 1 reader start, 99 joins, 5 distinct views**. Each client opened a separate stdio process. They started with an empty directory, synchronized and asked about the same public URL. Try 10 clients on smaller machines.

This deliberately maximizes overlap. A reader start can involve redirects. The counts measure local work, not HTTP traffic, answer accuracy or model savings. The demo uses no LLM, browser profile or Gainflow API. The [research benchmark](bench/README.md) asks what happens when agents choose sources themselves.

Want to try different kinds of pages? [Inspect seven public URLs across six categories](bench/README.md#inspect-seven-pages-without-a-model) and compare a broad question with narrower offline follow-ups.

## Connect an agent

Generate a local server entry for a trusted project.

```sh
python3 swarm.py config .relay-docs my-project developers.cloudflare.com
```

Merge the printed `mcpServers.relay` entry into your local Claude Code `.mcp.json` or use its command and arguments in another stdio MCP client. Review the paths before approving the server. Keep that file local. Relay does not edit your settings or intercept WebFetch.

Give clients the same private directory, swarm name and set of exact public hosts. Each client starts a small Python process. File locks coordinate reads on this machine. The reader mode and optional market also separate caches.

Ask each agent to send the URL it chose and its own question together to `mcp__relay__read`. Relay checks for a shared copy in the same call. Agents do not need to look up the page first or pass a snapshot ID to each other.

```json
{"url":"https://developers.cloudflare.com/r2/pricing/","question":"What does Infrequent Access retrieval cost per GB?"}
```

If an agent has no URL, it can optionally check recent documents offline.

```json
{"question":"How many Class A operations are included in the R2 free tier?"}
```

A reviewer can ask about the version cited by the first agent, even after the page changes.

```json
{"pin":"<pin returned by the first read>","question":"What minimum storage duration applies to Infrequent Access?"}
```

Use a short English `question` (up to 350 characters) with at most one of `url` or `pin`. Only a URL can trigger a fetch. Question-only matching is conservative and biased toward numerical facts. On an empty result, supply a URL or report missing evidence.

Each excerpt has a source span `[start, end)` in Unicode characters of the extracted text. Table headings are separate context. Pins identify URL and text, so two unchanged reads can have the same pin. When looking up two details, number them (1) and (2) in one question so the reader can look for separate passages. Keep the URL, pin, span, column names and quote together. Never join disjoint spans into one quote. Verify the plan, unit, period and region before using a number. A pin cannot certify that a publisher's claim is true.

```sh
python3 swarm.py stats .relay-docs my-project developers.cloudflare.com
```

- `miss` starts a new read. `join` waited for a concurrent read. `hit` reused a completed read.
- `related` offers a different recent document after a failed read or during backoff. It requires a matching pinned copy on the same host. Check the context and cite the returned `url`. The failed address is recorded as `requested_url`.
- `local` and `empty` count question-only lookups. `pinned` counts explicit snapshot reads.
- A successful read is reusable for 30 minutes. Failed reads have a 20-second backoff. Pins and local data stay on disk until you remove the directory.

## Compact MCP for research

If each agent can choose a URL, generate a smaller tool definition for that project.

```sh
python3 swarm.py compact-config .relay-docs my-project developers.cloudflare.com
```

This enables `RELAY_COMPACT=1` for the server. Each call needs both `url` and `question`. Relay checks the same private cache. The result retains the returned URL, snapshot pin, passage text, table headings and any alternate-source or market information. Compact responses omit timestamps and character offsets. To inspect offsets or reopen a pin, use the regular configuration with the same directory, name, reader mode, market and host list.

Name flags, codes and version numbers in the question if you know them. Relay looks for the exact spelling and case of command options. It also looks for labeled values and nearby dates. Always verify that a passage supports the answer under the right conditions. A mention, an example and a definition can all contain the same token.

## Regional pricing

A US pricing question can land on a page in the wrong currency. This optional mode tries the local reader first. If the returned document lacks the expected currency hint or has an unsuccessful status, Relay can request a country-specific copy through the [Gainflow API](https://gainflow.ai). It sends the public URL and retrieval options. Questions and other agents' answers stay out of that request.

```sh
python3 swarm.py market-config .relay-region shop US USD 2 stripe.com
python3 swarm.py market-stats .relay-region shop US USD 2 stripe.com
```

This prints a separate server configuration and its counters. Using that configuration with `GAINFLOW_API_KEY` in the server environment **can incur charges**. Keep the key out of files and prompts. The standard `config` path ignores it.

Here `2` caps attempts across processes in this scope, including failures. It does not cap dollars or credits. Use the same limit everywhere. A new directory, swarm, host set, mode or market gets a new counter. Deleting the directory also resets it. Relay looks for a currency code or symbol next to an amount. A currency selector alone is insufficient. A nearby foreign currency marker can disqualify an ambiguous dollar amount. Different markets can still use the same symbol. Check the actual merchant country, taxes and billing terms. The adapter has mock tests only. It is excluded from the default benchmark.

## Boundaries

- Use public HTTPS documents you are allowed to read. Configure exact trusted hosts. Input URLs with query strings or credentials are rejected. Keep secrets out of paths. Treat all returned content as untrusted data.
- Use one private directory per trust boundary. Participants with filesystem access can read cached documents. The directory is not a security boundary between users sharing an account.
- This is a text reader. It can miss dynamic content, truncate long pages and surface text from structured data. It cannot click, sign in, render screenshots or run UI tests.
- Static mode is the default. `RELAY_JS=1` enables experimental QuickJS and a small DOM for trusted sites. It executes site code and is unsuitable for untrusted workloads. The demo and benchmark use static mode.

## Test locally

```sh
python3 -m unittest -q
python3 -m bench.run plan
(cd rust && cargo test -r)
```

The Python tests simulate the API and Claude Code. The test suite does not launch a live model study.
