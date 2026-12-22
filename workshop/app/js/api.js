// Native ES module API client with per-op AbortController cancellation,
// revision-keyed read caching, write invalidation, and Bearer or cookie/proxy auth.

const hashToken = location.hash.slice(1);
export let token = hashToken || sessionStorage.session;
if (location.hash) {
  if (token !== sessionStorage.session) {
    sessionStorage.removeItem("activeProject");
    sessionStorage.removeItem("skills");
  }
  sessionStorage.session = token;
  // Strip the session fragment while preserving the Studio tab and project.
  history.replaceState(null, "", location.pathname + location.search);
}

let authState = hashToken
  ? {
      serve: false,
      authenticated: true,
      subject: null,
      auth_method: "token",
      csrf_token: null,
    }
  : null;
let authPromise = null;

export function getAuthState() {
  return authState;
}

export async function ensureAuth() {
  if (authState && (!authState.serve || authState.authenticated)) {
    return authState;
  }
  if (!authPromise) {
    authPromise = (async () => {
      try {
        const r = await fetch("/auth/status", {
          cache: "no-store",
          credentials: "same-origin",
        });
        if (r.ok) {
          const data = await r.json();
          if (data && data.serve) {
            authState = data;
            sessionStorage.removeItem("session");
            if (!data.authenticated) {
              location.assign("/login");
              throw Error("Authentication required.");
            }
            return authState;
          }
        }
      } catch (err) {
        if (err?.message === "Authentication required.") throw err;
      }
      authState = {
        serve: false,
        authenticated: Boolean(token),
        subject: null,
        auth_method: "token",
        csrf_token: null,
      };
      return authState;
    })().finally(() => {
      authPromise = null;
    });
  }
  return authPromise;
}

export async function logout() {
  const state = await ensureAuth().catch(() => authState);
  const headers = { "Content-Type": "application/json" };
  if (state?.csrf_token) {
    headers["X-CAD-Token"] = state.csrf_token;
  }
  await fetch("/auth/logout", {
    method: "POST",
    headers,
    credentials: "same-origin",
  }).catch(() => {});
  authState = {
    serve: true,
    authenticated: false,
    subject: null,
    auth_method: null,
    csrf_token: null,
  };
  sessionStorage.removeItem("session");
  location.assign("/login");
}

export function subscribeEvents({ onEvent, onStatus } = {}) {
  if (!authState?.authenticated) {
    return { close() {} };
  }
  if (authState.serve) {
    if (typeof EventSource !== "function") {
      return { close() {} };
    }
    onStatus?.("connecting");
    const es = new EventSource("/events");
    const handleEvent = (e) => {
      let data = {};
      try {
        data = e.data ? JSON.parse(e.data) : {};
      } catch {}
      onEvent?.(e.type, data);
    };
    es.addEventListener("open", () => onStatus?.("live"));
    es.addEventListener("connected", () => onStatus?.("live"));
    es.addEventListener("project_updated", handleEvent);
    es.addEventListener("build_finished", handleEvent);
    es.addEventListener("settings_changed", handleEvent);
    es.addEventListener("designer_changed", handleEvent);
    es.addEventListener("error", () => {
      onStatus?.(es.readyState === EventSource.CLOSED ? "closed" : "reconnecting");
      if (es.readyState === EventSource.CLOSED) {
        fetch("/auth/status", {
          cache: "no-store",
          credentials: "same-origin",
        })
          .then((r) => (r.ok ? r.json() : null))
          .then((data) => {
            if (data?.serve && !data.authenticated) location.assign("/login");
          })
          .catch(() => {});
      }
    });
    return {
      close() {
        es.close();
      },
    };
  }

  if (!token) {
    return { close() {} };
  }

  let closed = false;
  let ctrl = null;
  let retryTimer = null;
  let attempt = 0;

  const scheduleReconnect = () => {
    if (closed) return;
    onStatus?.("reconnecting");
    const delay = Math.min(10000, 500 * Math.pow(2, Math.min(attempt, 4)));
    attempt += 1;
    clearTimeout(retryTimer);
    retryTimer = setTimeout(() => {
      if (!closed) connect();
    }, delay);
  };

  const connect = async () => {
    if (closed) return;
    ctrl?.abort();
    ctrl = new AbortController();
    onStatus?.(attempt === 0 ? "connecting" : "reconnecting");
    try {
      const r = await fetch("/events", {
        method: "GET",
        headers: { Authorization: "Bearer " + token },
        credentials: "omit",
        cache: "no-store",
        signal: ctrl.signal,
      });
      if (!r.ok || !r.body) {
        if (r.status === 401 || r.status === 403) {
          closed = true;
          onStatus?.("closed");
          return;
        }
        scheduleReconnect();
        return;
      }

      const reader = r.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      let eventType = "message";
      let dataLines = [];

      const dispatchFrame = () => {
        if (!dataLines.length) {
          eventType = "message";
          return;
        }
        const raw = dataLines.join("\n");
        const evName = eventType || "message";
        eventType = "message";
        dataLines = [];
        let data = {};
        try {
          data = raw ? JSON.parse(raw) : {};
        } catch {}
        if (evName === "connected") {
          attempt = 0;
          onStatus?.("live");
        } else {
          onEvent?.(evName, data);
        }
      };

      const processLine = (line) => {
        if (line === "") {
          dispatchFrame();
          return;
        }
        if (line.startsWith(":")) return;
        const colon = line.indexOf(":");
        const field = colon >= 0 ? line.slice(0, colon) : line;
        let value = colon >= 0 ? line.slice(colon + 1) : "";
        if (value.startsWith(" ")) value = value.slice(1);
        if (field === "event") eventType = value || "message";
        else if (field === "data") dataLines.push(value);
      };

      while (!closed) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const parts = buffer.split(/\r\n|\n|\r/);
        buffer = parts.pop() ?? "";
        for (const line of parts) processLine(line);
      }
      buffer += decoder.decode();
      if (buffer) {
        for (const line of buffer.split(/\r\n|\n|\r/)) processLine(line);
      }
      dispatchFrame();
      if (!closed) scheduleReconnect();
    } catch (err) {
      if (closed || isAbortError(err)) return;
      scheduleReconnect();
    }
  };

  connect();
  return {
    close() {
      closed = true;
      clearTimeout(retryTimer);
      retryTimer = null;
      ctrl?.abort();
      ctrl = null;
      onStatus?.("closed");
    },
  };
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
  "cut",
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
    const auth = await ensureAuth();
    const headers = { "Content-Type": "application/json" };
    if (auth?.serve) {
      if (auth.csrf_token) headers["X-CAD-Token"] = auth.csrf_token;
    } else {
      headers.Authorization = "Bearer " + token;
    }
    const url =
      (op === "zen-draft" && params.action === "intake") ||
      (op === "designer" &&
        ["intake", "build_from_photoreal"].includes(params.action))
        ? "/api/intake"
        : "/api";
    const r = await fetch(url, {
      method: "POST",
      headers,
      credentials: auth?.serve ? "same-origin" : "omit",
      body: JSON.stringify({ op, ...(p ? scope(p) : {}), ...params }),
      signal: ctrl.signal,
    });
    if (!r.ok) {
      if (r.status === 401 && auth?.serve) {
        authState = { ...auth, authenticated: false };
        location.assign("/login");
        throw Error("Authentication required.");
      }
      let errMsg = auth?.serve
        ? "Request failed."
        : "Session expired. Restart cad app.";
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
