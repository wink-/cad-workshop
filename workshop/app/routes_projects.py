"""Project lifecycle and design.toml source editor route handlers."""

from contextlib import ExitStack, contextmanager

from ..parts.catalog import require
from . import projects


@contextmanager
def _acquire_locks(session, names):
    unique = sorted({name for name in names if isinstance(name, str) and name})
    with ExitStack() as stack:
        for name in unique:
            stack.enter_context(session._project_lock(name))
        yield


def _handle_project_manage(session, q):
    action = q.get("action")
    require(
        isinstance(action, str) and action in ("duplicate", "rename", "archive"),
        "Choose a project action (duplicate, rename, or archive).",
    )
    if action in ("duplicate", "rename"):
        require(
            q.keys() == {"op", "action", "name", "new_name"},
            "Unexpected project management options.",
        )
        name = q.get("name")
        new_name = q.get("new_name")
        require(
            isinstance(name, str) and isinstance(new_name, str),
            "Choose valid project names.",
        )
        with _acquire_locks(session, (name, new_name)):
            if action == "duplicate":
                result = projects.duplicate(
                    session.projects, name, new_name, session.config
                )
                event_payload = {
                    "op": "project-manage",
                    "action": "duplicate",
                    "project": result["project"]["name"],
                    "source": name,
                }
            else:
                result = projects.rename(
                    session.projects, name, new_name, session.config
                )
                event_payload = {
                    "op": "project-manage",
                    "action": "rename",
                    "project": result["project"]["name"],
                    "old_name": name,
                }
        session._publish_event("workspace_changed", event_payload)
        return result

    require(
        q.keys() == {"op", "action", "name"},
        "Unexpected project archive options.",
    )
    name = q.get("name")
    require(isinstance(name, str), "Choose a valid project name.")
    with _acquire_locks(session, (name,)):
        result = projects.archive(session.projects, name)
    session._publish_event(
        "workspace_changed",
        {
            "op": "project-manage",
            "action": "archive",
            "archived": result["archived"],
            "archive_name": result["archive_name"],
        },
    )
    return result


def _handle_project_source(session, q):
    action = q.get("action")
    require(
        isinstance(action, str) and action in ("read", "preview", "save", "joinery"),
        "Choose a source action (read, joinery, preview, or save).",
    )
    base_fields = {"op", "action", "name", "sha", "revision", "digest", "intent_sha"}
    if action == "read":
        allowed = base_fields
        required_base = {"op", "action", "name", "sha", "revision"}
    elif action == "joinery":
        allowed = base_fields | {"plan"}
        required_base = {"op", "action", "name", "sha", "revision", "digest", "plan"}
    elif action == "preview":
        allowed = base_fields | {"text"}
        required_base = {"op", "action", "name", "sha", "revision", "text"}
    else:
        allowed = base_fields | {"text", "preview"}
        required_base = {"op", "action", "name", "sha", "revision", "text", "preview"}
    require(
        required_base <= q.keys() <= allowed,
        "Unexpected project source options.",
    )
    name = q.get("name")
    require(isinstance(name, str), "Choose a valid project name.")
    with _acquire_locks(session, (name,)):
        folder = projects.folder_at(session.projects, name)
        if action == "read":
            return projects.read_source(folder, q)
        if action == "joinery":
            from .joinery import propose
            require(isinstance(q["digest"], str) and q["digest"], "Choose a checked revision.")
            return propose(projects.guard(folder, q), q["plan"])
        if action == "preview":
            return projects.preview_source(folder, q, session.config)
        info = projects.save_source(folder, q, session.config)
    session._publish_event(
        "workspace_changed",
        {
            "op": "project-source",
            "action": "save",
            "project": info["name"],
            "revision": info.get("revision", ""),
            "sha": info.get("sha", ""),
            "status": info.get("status", ""),
        },
    )
    return info
