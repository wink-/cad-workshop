// Native ES module API client with per-op AbortController cancellation,
// revision-keyed read caching, write invalidation, and Bearer auth.

export const token = location.hash.slice(1) || sessionStorage.session;
if (location.hash) {
  if (token !== sessionStorage.session) {
    sessionStorage.removeItem("activeProject");
    sessionStorage.removeItem("skills");
  }
  sessionStorage.session = token;
  history.replaceState(null, "", "/");
}

export const scope = (p) => ({
  name: p.name,
  sha: p.sha,
  revision: p.revision,
  digest: p.digest,
  intent_sha: p.intent_sha,
  edit_id: p.edit_id,
});

const READ_CACHE_OPS = new Set(["mesh", "assembly-mesh", "packet"]);
const AUTO_ABORT_OPS = new Set(["preview", "packet"]);
const WRITE_OPS = new Set([
  "save",
  "build",
  "assembly-build",
  "restore",
  "new",
  "assembly-edit",
  "intent-create",
  "intent-propose",
  "process",
]);

const readCache = new Map();
const MAX_CACHE = 24;
const inflightByKey = new Map();
const activeControllers = new Set();

export function isAbortError(err) {
  return Boolean(err && (err.name === "AbortError" || err.code === 20));
}

function stableParamsKey(params) {
  if (!params || typeof params !== "object") return "";
  const keys = Object.keys(params).sort();
  if (!keys.length) return "";
  return JSON.stringify(
    keys.map((k) => [k, params[k]]),
  );
}

function cacheKeyFor(op, params, p) {
  if (!READ_CACHE_OPS.has(op) || !p?.name || !p?.revision || !p?.sha) return null;
  return JSON.stringify([
    op,
    p.name,
    p.revision,
    p.sha,
    p.digest || "",
    stableParamsKey(params),
  ]);
}

function setCached(key, value) {
  if (readCache.has(key)) readCache.delete(key);
  else if (readCache.size >= MAX_CACHE) {
    readCache.delete(readCache.keys().next().value);
  }
  readCache.set(key, value);
}

export function invalidateProjectCache(projectName) {
  if (!projectName) {
    readCache.clear();
    return;
  }
  for (const key of [...readCache.keys()]) {
    try {
      const parsed = JSON.parse(key);
      if (parsed[1] === projectName) readCache.delete(key);
    } catch {
      readCache.delete(key);
    }
  }
}

export function clearReadCache() {
  readCache.clear();
}

export function abortPending(abortKey) {
  if (abortKey) {
    const prev = inflightByKey.get(abortKey);
    if (prev) {
      prev.abort();
      inflightByKey.delete(abortKey);
    }
    return;
  }
  for (const ctrl of [...activeControllers]) {
    if (ctrl._global) continue;
    ctrl.abort();
    activeControllers.delete(ctrl);
  }
  for (const [key, ctrl] of [...inflightByKey.entries()]) {
    if (!ctrl._global) inflightByKey.delete(key);
  }
}

function shouldInvalidateAfterWrite(op, params) {
  if (!WRITE_OPS.has(op)) return false;
  if (op === "assembly-edit") {
    return ["approve", "reject", "restore"].includes(params?.action);
  }
  if (op === "process") {
    return ["init", "run"].includes(params?.action);
  }
  return true;
}

export async function api(op, params = {}, p = null, opts = {}) {
  const cKey = opts.cache === false ? null : cacheKeyFor(op, params, p);
  if (cKey && readCache.has(cKey)) {
    return readCache.get(cKey);
  }

  const abortKey =
    opts.abortKey !== undefined
      ? opts.abortKey
      : AUTO_ABORT_OPS.has(op)
        ? op
        : null;
  if (abortKey) abortPending(abortKey);

  const ctrl = new AbortController();
  ctrl._global = Boolean(opts.global);
  activeControllers.add(ctrl);
  if (abortKey) inflightByKey.set(abortKey, ctrl);

  const externalSignal = opts.signal;
  const onExternalAbort = () => ctrl.abort();
  if (externalSignal) {
    if (externalSignal.aborted) ctrl.abort();
    else externalSignal.addEventListener("abort", onExternalAbort, { once: true });
  }

  try {
    const r = await fetch("/api", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Authorization: "Bearer " + token,
      },
      body: JSON.stringify({ op, ...(p ? scope(p) : {}), ...params }),
      signal: ctrl.signal,
    });
    if (!r.ok) {
      let errMsg = "Session expired. Restart cad app.";
      try {
        const body = await r.json();
        if (body?.error) errMsg = body.error;
      } catch {}
      throw Error(errMsg);
    }
    const data =
      r.headers.get("Content-Type") === "application/octet-stream"
        ? await r.blob()
        : await r.json();
    if (cKey) setCached(cKey, data);
    if (shouldInvalidateAfterWrite(op, params)) {
      invalidateProjectCache(op === "new" ? null : p?.name);
    }
    return data;
  } finally {
    activeControllers.delete(ctrl);
    if (abortKey && inflightByKey.get(abortKey) === ctrl) {
      inflightByKey.delete(abortKey);
    }
    if (externalSignal) {
      externalSignal.removeEventListener("abort", onExternalAbort);
    }
  }
}

export async function geo(p, framing = false, opts = {}) {
  const res = await api(
    p.kind === "assembly" ? "assembly-mesh" : "mesh",
    p.kind === "assembly" ? {} : { framing },
    p,
    opts,
  );
  return res.mesh;
}
