# Live vision provider qualification

Use the same synthetic drawings to compare a Codex baseline, Gemini and a local vision model. This is a narrow reading test. It can detect transcription errors, missed changes, false alarms and conflicting explanations. It does not authorize project access, production use, changes to a CAD master or fabrication.

## Freeze the campaign

Run from the installed checkout with `./cad` or Windows `.\cad.cmd`. Keep all output folders outside the checkout. Use a separate campaign directory for each repetition, tool version or model change.

```sh
./cad ai qualify pack --output "../vision pack"
```

The pack has a manifest and three folders named `plate-a`, `plate-b` and `plate-c`. Each folder contains only `drawing.png` and `prompt.txt`. The manifest records the SHA-256 of both files and a case digest for the exact request. Plate A is the original [drawing benchmark](drawing-benchmark.md). B and C vary actual geometry, callouts and targets. Together they exercise every field, including near-threshold changes. Never reveal the solution, the evaluator checkout, other submissions or the defect distribution to a participant.

1. Agree on model versions, interfaces, first-pass budget and feedback rules. The campaign accepts one attempt per provider and sheet. Use clean sessions and the unmodified PNG and prompt. No web search, agent tools, prior answers or corrections. Keep failures. A second campaign can study repeatability.
2. Give each participant one sheet at a time. No names, paths, personal plans, account data or private designs belong in a request. Use only operator-approved services and isolated runtimes. Treat all answers as untrusted text.
3. Time the request through completion and document whether the interval includes image upload and loading. The cut-off is 300 seconds. Record process memory where measurable. Keep unknown time, cost, token counts and memory unset. Use only measured marginal costs. Retain raw receipts outside Git.
4. Put the resulting nine records in one dedicated directory, such as `../attempts`. Keep logs, billing evidence and any repeated or rejected attempts separately. Finish collecting independent readings before inspecting the scores.

## Live CLI clients

The optional `trial` action issues exactly one request for a built-in sheet. It has no file, prompt, project, host or shell options. Use the **case_sha256** of the intended sheet from the new manifest in place of `DIGEST`. A new slot is claimed before execution. A failure or interruption leaves evidence in that slot. Inspect it before starting a separate campaign.

```sh
./cad ai qualify trial ../attempts plate-a --provider codex --send-synthetic DIGEST
```

The baseline uses the installed [Codex CLI](https://developers.openai.com/codex/cli/reference/) 0.177.4 with an existing ChatGPT login and requests `gpt-6.3-astra`. It runs in a temporary directory with the PNG, an ephemeral session, read-only sandbox, user configuration ignored and host skills, plugins, shell and web search disabled. It rejects unexpected tool events and multiple turns. A client version check relies on a trusted installation. Subscription usage limits still apply. Do not automate a paid API fallback.

For an approved Gemini API trial, follow [the pinned client and budget guide](gemini.md) first. An explicit synthetic request requires its own digest, the restricted key and available allowance. The command reuses the same per-checkout reservation ledger. The three approved case definitions are the entire input allowlist.

```sh
./cad ai dry-run --variant plate-b
./cad ai qualify trial ../attempts plate-b --provider gemini --send-synthetic DIGEST
./cad ai usage
```

The Gemini API adapter retains the normalized JSON response when available. It can reject a malformed or unverifiable provider reply before scoring. A failed call may still incur charges. No other provider is tried automatically.

## Manual and local participants

Use `record` to import a response from a separately operated participant. This command is offline. For Gemini web use a fresh temporary chat for each sheet, attach only the supplied PNG, paste its prompt unchanged, and record the displayed mode. Capture the entire answer, including any additional prose. A single Markdown JSON fence is accepted. A web label cannot identify a hidden backend version or qualify the API.

```sh
./cad ai qualify record ../attempts plate-a --transport gemini-web --model "DISPLAYED MODE" --case-sha256 DIGEST --response "../raw/a.txt"
./cad ai qualify record ../attempts plate-b --transport llama.cpp --model "MODEL AND QUANTIZATION" --case-sha256 DIGEST --response "../raw/plate-b.txt"
```

Use the appropriate transport from `codex-cli`, `codex-agent`, `gemini-web`, `gemini-api`, `llama.cpp` or `ollama`. Add measured `--seconds`, `--peak-rss-mib`, `--input-tokens`, `--output-tokens` or `--cost-usd` if available. Use `--failure failed` or `--failure timeout` in place of `--response` for a missing answer. Do not edit a broken answer to pass the parser. Model and transport must stay fixed within each provider's three readings. A file import cannot prove the origin of a response or its timing.

### Isolated Qwen CPU runner

The optional [runner](../integrations/vision_local.py) targets Ubuntu x86-64 with Python 3.12, Bubblewrap, procps and the listed system libraries. On Windows it can run inside WSL. Check `cad machine recommend inference` and estimated RAM before starting. Use a disposable environment, unlinked local paths, no credentials and private output. Review the [tool procedure](tool-review.md). Never weaken isolation to make a trial pass.

Stage only these three public artifacts from the linked versions in a private directory. The runner checks the byte digests in `PINS` and the prompt and image digests in `PACK`. It never downloads a model.

- [Qwen3-VL-4B-Instruct-GGUF](https://huggingface.co/Qwen/Qwen3-VL-4B-Instruct-GGUF/tree/1cd86afb9a95c410a6038ab3b40d8b578c892266) provides `Qwen3VL-4B-Instruct-Q4_K_M.gguf` and `mmproj-Qwen3VL-4B-Instruct-F16.gguf`.
- [llama.cpp b12977](https://github.com/ggml-org/llama.cpp/releases/tag/b12977) provides `llama-b12977-bin-ubuntu-x64.tar.gz`. Use the matching CPU runtime.

```sh
python3 integrations/vision_local.py ../artifacts "../vision pack" ../preflight --check-only
python3 integrations/vision_local.py ../artifacts "../vision pack" ../local-evidence
```

Preflight runs the isolated version command without inference. The second command runs three separate single-turn CPU processes with eight threads, temperature zero, an 8192-token context and a 2048-token generation limit. The guest receives read-only runtime libraries, weights, projector, one PNG and one prompt. It has no network, credentials or workspace mount. Keep the complete output directory with its pins, timings and raw streams. For each successful process, import the matching `.txt` via `record`. Use the measured elapsed seconds and divide the model process's observed high-water mark in KiB by 1024 for MiB. Treat sampled memory as a lower bound. A wrapper's memory and a generated token count cannot establish model memory or billing.

## Replay and independent citation review

```sh
./cad ai qualify run ../attempts --output "../first score"
./cad ai qualify verify "../first score/report.json"
```

Open **Benchmarks → Vision comparison → Load vision report** to recompute a report locally. The app keeps no report history. The report includes original readings, scored fields and per-attempt digests. Expect up to 21 fields per provider. The original 0.01 mm inclusive threshold applies to transcription only. A reported conflict must agree with the reported number. Inconsistent, duplicate or malformed observations invalidate that reading. A failed sheet earns no credit. Unknowns and misses count only on scored sheets. Pairwise changes compare exactly the fields both participants scored. Time and cost totals remain unknown when incomplete. Timing medians require three returned responses within the time limit.

Inspect citations against the drawing. To dispute a citation, create a separate local review file with a `flags` array. For each flag, copy the corresponding trial's `sha256` from `report.json` and identify the exact sheet and field.

```json
{"flags":[{"provider":"local","variant":"plate-a","field":"pitch_x","sha256":"REPLACE_WITH_TRIAL_HASH","reason":"Describe the disputed reference lines."}]}
```

```sh
./cad ai qualify run ../attempts --review ../review.json --output "../reviewed score"
```

A citation dispute preserves the numerical score and blocks qualification. A campaign is **incomplete** with missing slots, **blocked** with a failed numeric check, timeout, invalid reading or disputed citation, and **needs_review** when all checks pass. Only the last state returns zero from `run`. A successful `verify` means replay matched, even for a blocked campaign. Replaying a digest cannot authenticate a model identity or guarantee that a reviewer examined every citation.

No result changes routing, costs, defaults or permissions. Examine additional drawings, correction trials, privacy and independent repeated evidence under the [tool review procedure](tool-review.md) before adoption.
