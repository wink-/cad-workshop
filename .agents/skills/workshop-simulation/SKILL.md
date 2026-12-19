---
name: workshop-simulation
description: Run and audit engineering studies on checked CAD Workshop designs. Use for stress, deflection, stock thickness, door dynamics, bore flow, wall heat transfer and building energy.
---

# Engineering studies

For [queued studies](../../../docs/jobs.md), check the current source and study settings. Run the matching synthetic example before dispatch. Select `--native` explicitly for both example and job when required. Reopen the result using the same study and fidelity.

Use the [machine skill](../workshop-machine/SKILL.md) and `cad machine recommend simulation` before a large solve. Check installed solvers and completed examples separately. Supply peak memory and scratch estimates when known. Defer a job that does not fit. Preserve mesh requirements, convergence tests, loads and acceptance limits.

Read AGENTS.md, the project brief, the editable design, [simulation guide](../../../docs/simulation.md) and the selected method guide. Use `./cad` or `.\cad.cmd` at the repository root. Preserve the private project's state and previous studies.

1. Identify the physical question, reference faces, units, material evidence, load combinations, environmental assumptions and acceptance limits. State which are hypothetical. For an unconfirmed setup, start with `cad example simulation --study STUDY`. Do not infer mechanical properties from a slicer profile.
2. Validate the latest CAD build. Choose a supported study. Run `cad simulate NAME --study STUDY --init` only if its input file is missing. Review `projects/NAME/src/STUDY.toml`. Confirm the actual door ID, passage, restraint, load face or envelope as applicable. Never execute a project-provided solver script.
3. Run the screening model first. For an installed solver, use `cad simulate NAME --study STUDY --native --json`. Only claim a native run if its engine and version are recorded. Report unavailable tools and failed checks. Never substitute a successful screen for a failed solve.
4. Run `cad simulate NAME --study STUDY --check` with the same fidelity, including `--native` for a native result, immediately before relying on a result. Check the revision and figures, compare to a separate reference, and inspect all warnings. Review mesh sensitivity, reactions and hotspot locations for stress. A valid calculation can exceed its design limit.
5. For a motion question, separate geometric interference from a dynamics study. Record the pivot, swept envelope, motion order and sampling interval. Repeat near the closest approach with finer steps and test an adverse clearance assumption. The viewer alone cannot determine force, stability or load capacity.
6. Report actual units and numerical changes, assumptions, material data, excluded effects, detailed evidence and outstanding physical checks. Preserve the master. Require the normal CAD review of any chosen variant, including fit, engagement and tolerance effects. Keep studies local and get qualified review for safety-critical choices.
