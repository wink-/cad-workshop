# Local engineering jobs

Use the foreground queue for builds, stock Blender renders and engineering studies. It rechecks the [machine capability store](capabilities.md) and current resource availability before starting work. The same queue is visible in **Fleet → Local job queue**. There is no background service, network listener or automatic cloud submission.

## Build two independent projects

Start with `cad workspace show` and `cad jobs list`. Use `./cad` on Linux or macOS and `.\cad.cmd` in Windows PowerShell. The following example assumes two existing projects named `plate` and `spacer`. Substitute your project names and estimates. The numbers illustrate the command syntax.

```powershell
.\cad.cmd jobs add build plate --ram-mib 1700 --disk-mib 256
.\cad.cmd jobs add build spacer --ram-mib 1700 --disk-mib 256
.\cad.cmd jobs plan --max-parallel 2
.\cad.cmd jobs run --max-parallel 2
.\cad.cmd jobs list
```

Each `add` returns a private job ID. All commands return JSON. **Run without an ID includes every pending job in the active workspace at the start of the pass.** To run only one, use `cad jobs plan ID` then `cad jobs run ID`. Inspect the latest output with `cad validate NAME --json`. Schedule derived work against the resulting checked revision.

## What can run

| Job | Required evidence |
| --- | --- |
| `cad jobs add build NAME` | Current core and CAD reference checks. For a part, the configured printer profile and hardware catalog are bound at submission. |
| `cad jobs add render NAME` | A current checked 3D revision and verified stock Cycles backend. The worker checks the exact device before and after rendering. Add `--cpu` for a single verified CPU attempt or `--vram-mib N` to budget GPU memory. |
| `cad jobs add simulation NAME --study structural` | A compatible checked revision, reviewed study TOML and a completed synthetic example of that study and method on this setup. Add `--native` to require the native solver. |

Use `cad machine refresh` to check the core. Use [stock verification](hardware.md) to qualify renderers. The queue never runs a hardware probe on your behalf. For a simulation, read the [study guide](simulation.md), initialize missing settings once with `cad simulate NAME --study STUDY --init` and review all assumptions. Run `cad example simulation --study STUDY` with the same native flag as the job. Available studies are structural, optimization, motion, airflow, thermal and energy.

A successful study means its outputs were verified. Review the physical assumptions and calculated limits independently. Reopen it with `cad simulate NAME --study STUDY --check`, including `--native` if requested.

## How dispatch works

- `jobs plan` samples live resources and previews the next group under `start`. The result also lists `deferred` jobs that need another group and `blocked` jobs with the reasons and next steps. It makes no reservation and writes no job state. Inputs are checked again by the worker.
- `jobs run` takes a checkout-wide dispatcher lock. It chooses jobs in submission order, skipping blocked jobs and allowing independent builds to share a group. The default is one worker. Choose 1–8 with `--max-parallel`. Each job runs in a separate process in the pinned environment. A second dispatcher cannot claim the same work.
- Only builds of distinct projects with both RAM and disk estimates can run together. Unknown workloads, studies and renders run alone. Demand is estimated in whole MiB **per job**. The scheduler uses the machine planner's idle-core and pressure checks, verifies project, checkout and temporary disk space, and leaves 10% headroom against estimated memory and storage demand. The estimates do not impose OS quotas.
- After the current group finishes, the dispatcher samples again for deferred jobs. Blocked jobs remain available for a later explicit pass. New submissions wait for the next pass. There is no infinite polling or automatic retry. A nonzero exit indicates an error or that some selected jobs did not succeed.
- Jobs bind the original workspace, master, brief if present, intent, relevant profile or study and revision. A later design edit, changed settings or a newer build can invalidate a job. The worker stages fresh results on the project's volume and rechecks inputs and evidence before publishing to a new directory under `out/`. The editable master is never rewritten.
- Keep one writer per project. The lock coordinates queue workers within one checkout. It cannot stop an external editor, another checkout, or a direct build command. Avoid switching workspaces or changing software and preferences during a pass.

## Inspect and recover

Use `cad jobs show ID` for original input hashes, elapsed workflow time and the completion receipt. Check the output name, revision and digest of `checks.json`. For a render, compare the approved renderer to the one recorded on completion. A process exit code alone cannot complete a job.

| State | Action |
| --- | --- |
| queued | Review before running. Cancel with `cad jobs cancel ID` if no longer needed. |
| running | Let the worker finish. Pending cancellation never kills an active native process. |
| blocked | Inspect `cad jobs plan ID`. Resolve the missing check or resource constraint, then run the same ID. Cancel and submit again if the estimates were wrong. |
| failed | Inspect the source and evidence. If inputs changed, review them and submit a new job. For unchanged inputs, `cad jobs retry ID` creates a separate attempt. |
| interrupted | Inspect existing outputs before retrying. Publication may have completed just before a crash. |
| cancelled | Retained in history. Use an explicit retry for unchanged inputs. |
| succeeded | Keep the receipt alongside the checked project output. Revalidate before relying on it. |

After a dispatcher crash use `cad jobs recover` in the original workspace. Recovery checks process IDs and creation times. A live dispatcher or worker prevents recovery. Check any remaining native processes independently. Recovery marks abandoned attempts interrupted without rerunning them. Each retry links to its predecessor. To try CPU after a failed GPU render, use `cad jobs retry ID --cpu`, then run the **new** ID. For a blocked render, cancel the pending attempt first. The worker verifies CPU execution separately and leaves the station preference intact.

## Privacy and remote options

The ignored `.cad/jobs.sqlite3` contains project names, a workspace digest, input hashes, estimates, local outcomes and output identifiers. Keep it private and separate from portable fleet reports. The [app](app.md) displays up to 50 recent jobs on demand. The [read-only MCP option](review.md#optional-job-status) is scoped to one project. Neither can dispatch work.

For a public CPU study on another runtime, see the [Colab and Cloud Batch guide](cloud-jobs.md). `cad jobs cloud --output NEW_DIRECTORY` generates a separate offline kit for the public release. It cannot accept a local project or job ID. Blocked jobs never transfer to Google.
