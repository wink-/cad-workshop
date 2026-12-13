# Experimental Gemini drawing trial

This optional adapter sends **one public synthetic fixture plate per request** to Google's
Gemini API only after explicit authorization. It has no project mode. The
adapter regenerates the fixture, rejects any different input and constructs
the entire request from the built-in brief, targets and PNG. The answer key,
workspace, measurements, project files and other reviewers' responses stay
local. Treat the result as a participant's reading of a drawing. Verify the
design independently.

The original `cad ai trial` uses plate A. The separate [qualification workflow](provider-qualification.md) accepts only A, B or C and requires the matching case digest for each live request. Gemini web readings use a manual import with a separate transport label. They cannot establish Gemini API performance or pricing.

## Qualify the client separately

The candidate is Google's [Gemini API CLI v0.7.0](https://github.com/google-gemini/gemini-api-cli/releases/tag/v0.7.0)
published December 9, 2026 under [Apache 2.0](https://github.com/google-gemini/gemini-api-cli/blob/588e4f76b541d06a9e5f34640fd5dd551b3bd786/LICENSE).
Its executable is `gemini-api` or `gemini-api.exe`. The similarly named
`gemini` command and shell wrappers are ineligible. CAD Workshop does not
install, sign in to, update or bundle the candidate.

Follow the [tool review process](tool-review.md) on an authorized, disposable
station without project access, account sessions or machine controls. Compare
the download to the release's `checksums.txt` and GitHub archive digest.
The [adapter pins](../workshop/intelligence/gemini.py) cover the **extracted
executable** size and SHA-256 for Windows, Linux and macOS on x86-64 and
ARM64. Those checks establish matching bytes. Publisher signatures were not
independently verified. Requalify any changes to the tool, model or station.

For a qualified trial, set `CAD_GEMINI_API` to the absolute path of that
regular file, or place the executable on the station's PATH. A bad override
blocks discovery. Links, unsupported builds and mismatched hashes fail closed.
To stop using the candidate, set the Gemini ceiling to zero, remove the
override and remove the candidate from the isolated station's PATH. Retain
the local evidence.

## Inspect offline

Use the platform launcher for `cad`. Only the last command runs the candidate.
Keep the station disconnected for this check.

```text
cad ai providers
cad ai plan --drawing --provider gemini
cad ai dry-run
```

Discovery reads the executable without launching it. The plan reports the
case digest, blockers and local allowance. A dry run requires neither a key
nor a positive allowance. It checks the pinned client's [dry-run preview](https://github.com/google-gemini/gemini-api-cli/blob/588e4f76b541d06a9e5f34640fd5dd551b3bd786/internal/client/diagnostics.go#L788-L839)
against the fixed POST URL and complete request body, including the client's
redacted PNG byte count. It returns a digest and settings only. A network-isolated
Linux x86-64 dry run passed under WSL with Bubblewrap. Live service behavior,
responses, billing and the other platform builds remain unverified.

## Understand the request and its costs

The client runs from a fresh temporary directory using the verified bytes,
a temporary home, a restricted environment and JSON on stdin. This limits
inherited configuration. The operator must still provide OS isolation.
The [generate command](https://github.com/google-gemini/gemini-api-cli/blob/588e4f76b541d06a9e5f34640fd5dd551b3bd786/internal/cli/agent/intent_generate.go#L36-L125)
uses [fixed flags](https://github.com/google-gemini/gemini-api-cli/blob/588e4f76b541d06a9e5f34640fd5dd551b3bd786/internal/cli/root.go#L154-L205)
to disable keyring use, prompts, retries and automatic continuation. The HTTP
timeout is 30 seconds and the process timeout is 40 seconds.

The [Interactions API](https://aistudio.google.com/api-reference/interactions-api/create-interaction)
request goes to `https://generativelanguage.googleapis.com/v1beta/interactions`
with the standard tier of `gemini-3.5-flash-lite`, no tools, no streaming,
`store: false` and prefix caching off. Google may still retain data or use it
for product improvement and human review under its [service terms](https://aistudio.google.com/docs/terms#data-use-unpaid).
The CLI license does not cover the hosted model or guarantee free service.

At the [December 13, 2026 standard list prices](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite),
one million input tokens cost $0.30 and one million output tokens cost $2.50.
The calculation uses a conservative 16,384-token input allowance for a prompt
capped at 8 KiB, the fixed JSON schema and one [high-resolution image](https://aistudio.google.com/docs/media-resolution#token-counts)
(1,120 image tokens). The image file is limited to 128 KiB. The response is
capped at 2,048 tokens [including thinking](https://aistudio.google.com/docs/thinking#token-limits),
with minimal thinking and no summaries. The combined estimate at these bounds
is 10,036 micro USD rounded up. Each attempted call reserves **11,000 micro
USD ($0.011)**, even if it fails or qualifies for free usage.

The default local ceiling is zero. It covers cumulative reservations in this
checkout, including interrupted attempts. Price changes, provider-side token
accounting, taxes, other clients and other checkouts can affect actual billing.
The input allowance is checked against the reply. Set independent provider
limits and verify pricing before authorizing any live request.

## Authorize a single synthetic submission

Only an authorized operator on an approved trial station should enable network
access and supply a dedicated, restricted key through [API keys](app.md#manage-api-keys)
or the live process environment. A nonempty `GEMINI_API_KEY` overrides the
saved key for trials. The app's access check only tests the saved key.
Keep the key out of commands, logs and files. Replace
`N` with the approved **absolute** ceiling in micro USD. Check that the plan's
`case_sha256` matches the dry run's `request_sha256` before using it as
`CASE_SHA256`. Choose a new, private output directory outside Git.

```text
cad ai budget gemini --limit-micro-usd N
cad ai plan --drawing --provider gemini
cad ai trial --provider gemini --send-synthetic CASE_SHA256 --output NEW_DIRECTORY
cad ai usage
```

The adapter accepts a completed response from the selected model only when
the single JSON answer passes the observation checks and the reported token
totals reconcile. The output count includes thinking. The receipt's cost is
an estimate derived from those counts. Check the separate drawing score for
accuracy. An error or timeout can still incur charges. Inspect local attempts
and provider billing before considering another submission.
