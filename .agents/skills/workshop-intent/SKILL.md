---
name: workshop-intent
description: Translate a design brief into measurable requirements, check proposed CAD changes and request bounded corrections before accepting a revision.
---

# Design requirements

Read [the intent guide](../../../docs/intent.md) and the project brief. Check the active workspace and build identity. Keep the acceptance criteria separate from the proposed design.

1. State what must change, what must remain fixed, the unit of each quantity, and any unresolved assumptions. Inspect `cad intent list NAME`. Prefer reopened STEP or verified schedules for output dimensions. Use source locks for inputs. Preserve the existing intent.json. Do not loosen an acceptance rule to make a candidate pass.
2. For an unambiguous new brief, use `cad intent init NAME --target KEY=VALUE --lock FIELD` with supported keys from the list. Check the values against the brief, including units, thickness stacks, pattern center spacing and usable clearances. Avoid overwriting a reviewed contract.
3. Use `cad intent check NAME --set FIELD=VALUE --json` for a temporary proposal. On a failure, give the agent observed and required values and identify exactly which inputs may vary. Use `cad intent suggest NAME --vary FIELD` for continuous dimensions. Stop when requirements conflict, the solver cannot verify the proposal, or the agreed attempt budget runs out.
4. Inspect changes, previews and physical limitations. Use the ordinary save procedure only when authorized. Rerun `cad validate NAME --json` and `cad intent check NAME --json` for the saved project. Verify the release digest and report unresolved requirements separately from geometry errors.

For a request to preserve the wood cuts while adjusting fittings, retain the baseline schedules and compare piece IDs, quantities, finished dimensions and machining operations after rebuilding. Record the allowed hardware changes and each motion assumption separately. If the intent schema lacks a swing constraint, report that check with its own evidence.

On benchmark tasks use only the issued brief and participant materials. Preserve the first submission and every correction. Count all time and cost and never inspect evaluator controls to construct an answer.
