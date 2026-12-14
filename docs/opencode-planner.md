# Choosing a planner for in-app CAD edits

Use one reviewed request for a parameter proposal. Keep validation, preview and
explicit save in CAD Workshop. A proposed change is untrusted data. It grants
no permission to run code, change the master or send a second request.

The [OpenCode SDK](https://opencode.ai/docs/build/sdk/) can host sessions,
plugins and event streams in process without a listening server. Those features
could help with multi-step investigations in a disposable project. For a single
edit, stripping the extra context left the same request as the direct baseline.
[Pi Durable](https://earendil.com/posts/pi-durable/) is another candidate for
resumable jobs. It was not tested. Any resumed job would need to recheck the
revision and avoid repeating paid calls or saves.

## Other options

| Option | Where it helps | Decision for this editor |
|---|---|---|
| [Pydantic AI](https://pydantic.dev/docs/ai/core-concepts/output/) | Typed output and validation across providers | Reconsider if the proposal language grows beyond a small set of numbers. Keep provider retries under explicit control. |
| [LangGraph](https://docs.langchain.com/oss/python/langgraph/interrupts) | Checkpoints and human review during long jobs | Useful for a future multi-step study. A session token and immutable saved files cover the current single approval. |
| [Ollama](https://docs.ollama.com/capabilities/structured-outputs) | Local JSON generation with an installed model | Supported as an explicit local transport. Workshop still validates every proposed number and the resulting geometry. |
| Local command parser | Reproducible edits with no account, model or network | Default for common, specific changes. It rejects unfamiliar instructions. |

Only the direct baseline and OpenCode were compared in the experiment below.
The framework comparisons are based on documentation. Provider adapters use
simulated responses in automated tests.

## Offline SDK experiment

Tested [`@opencode/sdk` 2.5.1](https://www.npmjs.com/package/@opencode/sdk/v/2.5.1)
on Linux x64 under WSL with Node 26.12.1. Each trial used a fresh Bubblewrap
namespace with no external network, an empty home and project, synthetic
credentials and an in-memory mock for Chat Completions. No model ran.

The 72-character prompt was `For a synthetic fixture, respond only with JSON setting height_mm to 90.`
The mock returned `{"height_mm":90}` for each successful request.

| Request | Serialized JSON characters | Tool definitions | Project path |
|---|---:|---:|---|
| Direct mock baseline | 187 | 0 | Absent |
| SDK session denying `tool.use` on `*` | 20,501 | 12 | Present |
| Same session policy with a `generate` hook clearing system text and tools | 187 | 0 | Absent |

Tool definitions describe what the model sees. No tool execution was observed.
Both SDK variants also attempted three loopback discovery requests, all blocked
by the mock. With an injected transport failure and a hook configured to decline
retries, the mock recorded three generation attempts before the 15-second cutoff.
A fresh offline reinstall reproduced all four trials. These results measure
request behavior only. Live provider quality, cost and native Windows and macOS
behavior remain unverified.

To repeat, use the private SDK evidence kit on a disposable Linux x64 station.
Copy `package.json`, `package-lock.json`, `runner.mjs` and `run.sh` into an
empty directory. With the recorded npm packages cached and Bubblewrap available,
run `npm ci --offline --ignore-scripts --no-audit --no-fund` and `bash run.sh`.
The failure trial expects a timeout. Retain each log outside Git.

The pinned trial tree's npm audit flagged 8 high and 16 moderate package
entries, including transitive dependencies. Exploitability was not assessed.
Keep the SDK outside the application pending [independent review](tool-review.md).
Any pilot needs an isolated host and an external request limit that enforces
the reviewed payload and destination even if SDK settings change.
