---
name: workshop-tool-review
description: Qualify a proposed CAD tool, model, skill, MCP integration or version using disposable fixtures and recorded evidence before any adoption.
---

# Evaluate a tool

Read [the tool guide](../../../docs/tool-review.md). Agree on the capability and baseline first. Do not install, execute, trust or connect a candidate on the strength of a recommendation or checksum.

1. Identify the exact package, version, publisher, license, recurring costs, updates, permissions, data retention and rollback method. Dismiss a claimed signature unless independently verified. Use `cad vet init` on a local artifact to create a fresh kit.
2. Keep the current environment unchanged. Only use authorized, isolated test stations and synthetic inputs. Do not expose account sessions, MCP secrets, private projects or machine controls. An unknown tool may require a separate security assessment.
3. Record separate attempts from clean sessions. Collect the required measurements or raw challenge submissions, including failures. Complete the reviewer card with supporting evidence and leave unknowns pending.
4. Run `cad vet check` and retain decision.json and the HTML report. Investigate missed checks and regressions. A technical pass never authorizes installation. Escalate proposed changes to a maintainer for review, pilot and rollback testing. Requalify on changes to the artifact, privileges, workflow, or station and before expiry.
5. Track reviewed candidates persistently in the local ledger (see [the benchmark guide](../../../docs/benchmarks.md#software-stack-and-candidate-registry)): record `decision.json` with `cad stack record FILE --from-vet`, compare against the incumbent with `cad stack compare SLOT`, verify chain integrity with `cad stack verify`, and record a human-reviewed decision with `cad stack decide ID --decision adopted|rejected --rationale "..." [--skill-reviewed]`. Adopting requires checking the companion skill first and leaves `pyproject.toml`, `uv.lock` and `setup/apps.toml` unchanged until an explicit maintainer update.
6. Roll out proven candidate adapters gradually using strangler mode (`incumbent → shadow → canary → promoted`, with instant `rollback`): inspect with `cad stack rollout status`, transition with `cad stack rollout set`, record parity proofs with `cad stack rollout prove`, and revert anytime with `cad stack rollout rollback`. Advancing to `canary` requires at least 1 passing non-fallback proof; `promoted` requires 3 consecutive passing non-fallback proofs (any failure or fallback resets the streak). Project structure (`design.toml`, `out/build-*/`, `checks.json`, `cad validate`) and incumbent pins remain untouched until proven out.
