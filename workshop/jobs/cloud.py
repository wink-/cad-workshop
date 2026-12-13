"""Generate public, synthetic reference jobs offline. No cloud client or submission."""

import hashlib
import json
from pathlib import Path

from ..benchmark import write
from ..parts.catalog import require

REVISION = "32c538afa3888504d83ed8853a73cd9992e806a3"
LOCK = "57414b1f4ff6658b5f135860d8fc3f31bf60bf0846a8e902c7e508715812563e"
INSTALLER = "b123a9c194011588a17765cd7a92d798746d94398c2c0a7d380d92bd2c48aee2"
STUDY = "cfade7654fc22fa86280283ba56c9b433468bceb194b29d187c1a3a495adadb4"

# Both destinations run exactly the same reviewed commands. No local strings
# (including home, project, output, queue, environment or station) enter them.
SCRIPT = f"""set -euo pipefail
umask 077
echo 'Checking public CAD Workshop v0.18.0' >&2
git init -q .
git fetch -q --no-tags --depth=1 https://github.com/wink-/cad-workshop.git refs/tags/v0.18.0
test "$(git rev-parse 'FETCH_HEAD^{{commit}}')" = '{REVISION}'
git -c core.autocrlf=false checkout -q --detach {REVISION}
test "$(git rev-parse HEAD)" = '{REVISION}'
sha256sum --check --status <<'PINS'
{LOCK}  uv.lock
{INSTALLER}  setup/install.sh
{STUDY}  examples/simulation/structural.toml
PINS
echo 'Installing the locked core and running doctor' >&2
bash setup/install.sh >setup.log 2>&1
echo 'Checking the public structural example' >&2
./cad example simulation --study structural --json
"""

WORKER = """import json
import os
import platform
import shutil
import subprocess
import tempfile


def reference():
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise RuntimeError("Use a Linux x86-64 CPU runtime.")
    command = ["/usr/bin/timeout", "--kill-after=15s", "900s", "/bin/bash", "-c", script]
    with tempfile.TemporaryDirectory(prefix="cad-public-", dir="/tmp") as root:
        identity = {}
        if os.geteuid() == 0:
            shutil.chown(root, user="nobody", group="nogroup")
            identity = dict(user="nobody", group="nogroup", extra_groups=[])
        environment = dict(
            HOME=root, TMPDIR=root, PATH="/usr/bin:/bin", LC_ALL="C.UTF-8",
            GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1",
            OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1",
        )
        run = subprocess.run(
            command, cwd=root, env=environment, **identity, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, encoding="utf8", timeout=945,
        )
        if run.returncode:
            raise RuntimeError(f"Reference failed at the last stage above (exit {run.returncode}).")
        result = json.loads(run.stdout)
        row, = result["studies"]
        if (result["ok"] is not True or row["study"] != "structural"
                or row["native"] is not False or not row["checks"]
                or not all(v is True for v in row["checks"].values())):
            raise RuntimeError("Structural reference checks failed.")
        summary = {k: row[k] for k in ("study", "engine", "metrics", "checks", "warnings")}
        return dict(commit=commit, synthetic=True, native=False, **summary)
"""

PROGRAM = f'commit = "{REVISION}"\nscript = r"""{SCRIPT}"""\n\n' + WORKER
EXECUTE = "print(json.dumps(reference(), allow_nan=False, sort_keys=True))\n"

BATCH_SCRIPT = (
    """#!/bin/bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
echo 'Preparing disposable Debian VM prerequisites'
timeout --kill-after=15s 180s bash -ec '
    apt-get update -qq
    apt-get -qq install -y --no-install-recommends \\
        ca-certificates python3 git curl unzip libgl1 libglu1-mesa \\
        libxrender1 libxext6 libsm6 libx11-6 libglib2.0-0
'
cd /tmp
/usr/bin/python3 -I - <<'REFERENCE'
"""
    + PROGRAM
    + EXECUTE
    + "REFERENCE\n"
)

INTRO = f"""# Public CAD Workshop CPU reference

Review the files before use. Nothing has been submitted. Both targets use
[v0.18.0](https://github.com/wink-/cad-workshop/commit/{REVISION}).
They fetch the public checkout and locked dependencies in a fresh Linux x86-64
runtime. Only the built-in structural plate is supported. Keep personal designs,
machine data, credentials, storage mounts and private networks out of the runtime.

## Colab

Read the [terms](https://research.google.com/colaboratory/tos_v5.html) and
[usage limits](https://research.google.com/colaboratory/faq.html). Open only
`workshop.ipynb` in a fresh hosted CPU session and work through it interactively.
Do not automate Colab or connect a worker. Resources and completion are not guaranteed.
"""

BATCH_GUIDE = """## Google Cloud Batch

Batch consumes [billable resources](https://cloud.google.com/batch/pricing).
Review costs, API access, outbound access and quotas with the project owner first.
Use an isolated project and an approved region. Replace `SERVICE_ACCOUNT_EMAIL`
in a private copy of `batch.json` with a dedicated job service account. Never paste
a key. Grant only Batch Agent Reporter and Logs Writer to this account.
See [Batch setup](https://docs.cloud.google.com/batch/docs/get-started).

Only after separate approval, an operator can use the Google Cloud CLI with
the reviewed copy, an explicit project, a region and an unused job name.

```sh
gcloud batch jobs submit JOB_ID --project=PROJECT_ID --location=REGION --config=batch.json
```

One task on an e2-standard-2 VM has a 20-minute run limit and no retries.
The disposable Debian VM obtains system prerequisites through apt. The checkout,
installer and simulation run unprivileged. Review job status and Cloud Logging
for the JSON result. Delete the job after review and check billing and log retention.
Costs can accrue outside the run limit.
"""

LIMITS = """## Interpret the result

Look for a successful run and all checks true. Read every warning. The core
beam estimate ignores holes and local stress concentrations. It cannot validate
a real design, qualify a device or predict local performance. The provider OS
and system packages can change. No local queue or capability history is updated.
"""


def notebook():
    def cell(kind, key, source):
        cell = {"cell_type": kind, "id": key, "metadata": {}, "source": source}
        if kind == "code":
            cell.update(execution_count=None, outputs=[])
        return cell

    return {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {
            "kernelspec": {
                "name": "python3",
                "display_name": "Python 3",
                "language": "python",
            }
        },
        "cells": [
            cell("markdown", "scope", INTRO),
            cell("code", "review", PROGRAM),
            cell(
                "markdown",
                "run",
                "Run the next cell once to fetch, install and test. "
                "The CPU example has a 15-minute timeout. Watch the stage messages.",
            ),
            cell("code", "study", "report = None\nreport = reference()\nreport\n"),
            cell(
                "markdown",
                "limits",
                LIMITS + "\nChange the metric below to inspect "
                "another value from the same run without rerunning the study.",
            ),
            cell(
                "code",
                "inspect",
                'metric = "Tip displacement (mm)"\n'
                'print(metric, report["metrics"][metric])\n'
                'for warning in report["warnings"]:\n    print(warning)\n',
            ),
        ],
    }


def batch():
    task = {
        "computeResource": {"cpuMilli": "2000", "memoryMib": "6144"},
        "maxRunDuration": "1200s",
        "maxRetryCount": 0,
        "runnables": [{"script": {"text": BATCH_SCRIPT}}],
    }
    return {
        "taskGroups": [{"taskCount": "1", "parallelism": "1", "taskSpec": task}],
        "allocationPolicy": {
            "instances": [{"policy": {"machineType": "e2-standard-2"}}],
            "serviceAccount": {"email": "SERVICE_ACCOUNT_EMAIL"},
        },
        "logsPolicy": {"destination": "CLOUD_LOGGING"},
    }


def register(actions):
    cmd = actions.add_parser(
        "cloud",
        help="write a public synthetic Colab and Batch kit offline",
        allow_abbrev=False,
    )
    cmd.add_argument("--output", required=True, type=Path, metavar="NEW_DIRECTORY")
    cmd.add_argument(
        "--json", action="store_true", help="print the kit receipt (default)"
    )


def run(args):
    output = args.output
    require(
        not output.drive.startswith("\\\\")
        and not any(
            p.is_symlink() or p.is_junction() for p in (output, *output.parents)
        ),
        "Choose a new unlinked directory for the synthetic kit.",
    )
    files = {
        "workshop.ipynb": json.dumps(notebook(), indent=2) + "\n",
        "batch.json": json.dumps(batch(), indent=2) + "\n",
        "README.md": "\n".join((INTRO, BATCH_GUIDE, LIMITS)),
    }
    write(files, "cloud", output)
    receipt = {
        "submitted": False,
        "synthetic": True,
        "commit": REVISION,
        "sha256": {k: hashlib.sha256(v.encode()).hexdigest() for k, v in files.items()},
    }
    print(json.dumps(receipt, indent=2))
    return 0
