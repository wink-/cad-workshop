# Optional local OpenSCAD compiler

The [local app](app.md) can rebuild selected meshes from a prepared, self-contained OpenSCAD master. The compiler is separate from desktop OpenSCAD and the workshop Python environment. Opening an ordinary mesh assembly does not require this bundle.

## Prepare a station

Use a trusted Ubuntu 24.04 x86-64 installation or make sure that is the **default WSL 2 distribution** on Windows. Use your regular Linux account. The host needs Python 3.12, APT with the Ubuntu Noble release and Universe package indexes, `dpkg-deb`, `prlimit` and `bwrap` with unprivileged user namespaces enabled for bubblewrap. The script cannot install these prerequisites. Keep host security settings intact. Other configurations, including native macOS, have no supported compiler here.

From the checkout root, run the command for your platform.

| Platform | First setup | Repeat without downloads |
|---|---|---|
| Windows PowerShell | `wsl.exe --exec /bin/bash setup/scad-runtime.sh` | `wsl.exe --exec /bin/bash setup/scad-runtime.sh --offline` |
| Ubuntu | `bash setup/scad-runtime.sh` | `bash setup/scad-runtime.sh --offline` |

Setup uses `apt-get download` to fetch about 45 MB of version-pinned Ubuntu packages, checks each SHA-256 and extracts the files with `dpkg-deb -x`. No sudo, package installation or maintainer scripts are involved. The bundle contains OpenSCAD 2021.01, its shared libraries and Liberation Sans fonts. The installer verifies the assembled tree and runs a synthetic text extrusion and cube through the sandbox. Look for **Isolated OpenSCAD 2021.01 ready**. Reopen the app if an earlier session showed the compiler as unavailable.

## What runs during an edit

The app passes the source and requested part names to a trusted Linux worker through a pipe. Each batch verifies the runtime digest. Each selector starts a separate OpenSCAD CLI in a fresh bubblewrap namespace without network access. Its mounts expose the read-only bundle, one read-only input, one writable output, minimal devices and temporary storage. The compiler has no project directory, host drives, user configuration or API credentials. Local staging files are removed when the worker exits normally or handles a compile failure. Compiler output and source diagnostics stay out of the browser.

- Supply one self-contained source up to 128 KiB. File directives such as `include`, `use`, `import` and `surface` are rejected. Use `Liberation Sans:style=Bold` for bold labels.
- The `part` selector accepts 1–16 distinct names per batch, each beginning with a lowercase ASCII letter and containing up to 40 lowercase letters, digits or underscores.
- Each selector gets up to 3 GiB of virtual memory, 60 seconds of CPU time, 65 seconds of elapsed time and 16 MiB of temporary storage. A batch has a 180-second compile deadline and a combined limit of 150,000 binary STL triangles.
- A failed or incomplete batch returns no meshes. There is no fallback to an unrestricted executable. Review the app's geometry checks before saving. Compilation alone cannot establish fit or printability.

## Repair or remove

The private Linux cache is `~/.cache/cad-workshop/openscad-2021.01-amd64`. Only use it with the same trusted account. An existing `runtime` directory must match the pin. If verification fails, move that directory aside and rerun setup with `--offline` to reconstruct it from the checked `packages` cache. Missing or altered archives require a clean download. If isolation fails, check the distribution, user and bubblewrap availability. Leave compilation disabled on unsupported hosts.

To disable the compiler, close the app and move the bundle directory out of this cache location. Removing the cache also removes the downloaded archives. Project sources and previous revisions live separately. The pinned libraries do not receive automatic host upgrades. Review new package versions, both sets of digests and synthetic checks together under the [tool review process](tool-review.md).
