"""Workspace settings route handlers for the local Web Studio."""

import copy
from pathlib import Path
from tempfile import TemporaryDirectory

from ..parts.catalog import require


def _get_settings():
    try:
        from .. import settings as settings_mod

        return settings_mod
    except ImportError:
        return None


def _ensure_demo_settings(session, settings_mod):
    if session.demo_settings is None:
        session.demo_settings = {
            entry["key"]: copy.deepcopy(entry["default"])
            for entry in settings_mod.schema_info()
        }
        session.demo_settings_version = 1
    return session.demo_settings


def _handle_settings(session, q):
    settings_mod = _get_settings()
    require(settings_mod is not None, "Workspace settings are unavailable.")
    action = q.get("action")
    require(
        isinstance(action, str) and action in ("get", "set", "reset"),
        "Choose a settings action.",
    )
    if action == "get":
        require(
            q.keys() <= {"op", "action", "category"},
            "Unexpected settings options.",
        )
        category = q.get("category")
        if category is not None:
            require(
                isinstance(category, str) and bool(category.strip()),
                "Choose a valid settings category.",
            )
        if not session.demo:
            return settings_mod.describe(session.home, category=category)
        schema = settings_mod.schema_info(category=category)
        if category is not None:
            require(bool(schema), f"Unknown settings category: {category}.")
        current = _ensure_demo_settings(session, settings_mod)
        allowed_keys = {entry["key"] for entry in schema}
        filtered = {
            k: copy.deepcopy(v) for k, v in current.items() if k in allowed_keys
        }
        return {
            "settings": filtered,
            "schema": schema,
            "version": session.demo_settings_version,
        }

    if action == "set":
        require(
            q.keys() <= {"op", "action", "patch", "dry_run"},
            "Unexpected settings update options.",
        )
        patch = q.get("patch")
        require(isinstance(patch, dict), "Supply a settings patch object.")
        dry_run = q.get("dry_run", False)
        require(isinstance(dry_run, bool), "dry_run must be a boolean.")
        if not session.demo:
            res = settings_mod.update(patch, root=session.home, dry_run=dry_run)
            if not dry_run and res.get("changed"):
                session._publish_event(
                    "settings_changed",
                    {"changed": res["changed"], "settings": res["settings"]},
                )
            return res

        current = _ensure_demo_settings(session, settings_mod)
        with TemporaryDirectory() as tmp_dir:
            next_settings, changed = settings_mod.apply_patch(
                current, patch, root=Path(tmp_dir)
            )
        if not dry_run:
            session.demo_settings = next_settings
            if changed:
                session.demo_settings_version += 1
                session._publish_event(
                    "settings_changed",
                    {
                        "changed": changed,
                        "settings": copy.deepcopy(session.demo_settings),
                    },
                )
        return {
            "changed": changed,
            "settings": copy.deepcopy(next_settings),
            "dry_run": dry_run,
        }

    require(
        q.keys() <= {"op", "action", "keys", "category"},
        "Unexpected settings reset options.",
    )
    keys = q.get("keys")
    category = q.get("category")
    if keys is not None:
        require(
            isinstance(keys, list) and all(isinstance(k, str) for k in keys),
            "keys must be a list of setting names.",
        )
    if category is not None:
        require(
            isinstance(category, str) and bool(category.strip()),
            "Choose a valid settings category.",
        )
    if not session.demo:
        res = settings_mod.reset(keys=keys, category=category, root=session.home)
        if res.get("changed"):
            session._publish_event(
                "settings_changed",
                {"changed": res["changed"], "settings": res["settings"]},
            )
        return res

    current = _ensure_demo_settings(session, settings_mod)
    all_schema = settings_mod.schema_info()
    by_key = {entry["key"]: entry for entry in all_schema}
    if category is not None:
        cat_keys = {
            entry["key"] for entry in all_schema if entry["category"] == category
        }
        require(bool(cat_keys), f"Unknown settings category: {category}.")
    else:
        cat_keys = set(by_key.keys())
    if keys is not None:
        for k in keys:
            require(k in by_key, f"Unknown setting key: {k}.")
        target_keys = set(keys) & cat_keys if category is not None else set(keys)
    else:
        target_keys = cat_keys
    changed = {}
    for k in target_keys:
        before = copy.deepcopy(current.get(k))
        after = copy.deepcopy(by_key[k]["default"])
        if before != after:
            changed[k] = {"before": before, "after": after}
        current[k] = after
    if changed:
        session.demo_settings_version += 1
        session._publish_event(
            "settings_changed",
            {"changed": changed, "settings": copy.deepcopy(current)},
        )
    return {"changed": changed, "settings": copy.deepcopy(current)}
