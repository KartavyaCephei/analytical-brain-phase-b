"""Measurement-only helpers. They never alter candidate ranking or expected answers."""
import json
from copy import deepcopy
import re
from contextlib import contextmanager
from pathlib import Path

from phase_b.flow import b4_tools
from phase_b.index import cards, policy


def render_once(planner, question, pack, ctx):
    prompt = planner._user_prompt(question, pack, ctx)
    match = re.search(r"<context_data>(.*?)</context_data>", prompt, re.S)
    if match is None:
        raise ValueError("Product prompt has no quoted context")
    return prompt, json.loads(match[1])


@contextmanager
def cached_definitions(ctx):
    """Measurement-only immutable metadata/query cache. Scope and inputs are part of every key."""
    original_definition = b4_tools.definition
    expected_info = policy.get_model(ctx.manifest)
    original_policy = {name: getattr(policy, name)
                       for name in ("member_views", "allowed_members", "allowed_views")}
    permissions = {name: fn(expected_info, ctx.user) for name, fn in original_policy.items()}
    cache = {}
    for name, original in original_policy.items():
        def lookup(model, user, _name=name, _original=original):
            if policy.get_model(model) is expected_info and user == ctx.user:
                return deepcopy(permissions[_name])
            return _original(model, user)
        setattr(policy, name, lookup)
    def definition(info, mid, user):
        if info is not expected_info or user != ctx.user:
            return original_definition(info, mid, user)
        if mid not in cache:
            cache[mid] = original_definition(info, mid, user)
        return deepcopy(cache[mid])
    b4_tools.definition = definition
    search_names = ("vector_search", "short_name_search", "fuzzy_search",
                    "fts_search", "exact_search", "content_hit")
    original_search = {name: getattr(cards, name) for name in search_names}
    queries = {}
    def freeze(value):
        if isinstance(value, (set, frozenset)):
            return tuple(sorted(freeze(v) for v in value))
        if isinstance(value, (list, tuple)):
            return tuple(freeze(v) for v in value)
        if isinstance(value, dict):
            return tuple(sorted((k, freeze(v)) for k, v in value.items()))
        return value
    for name, original in original_search.items():
        def search(conn, *args, _name=name, _original=original, **kwargs):
            db = getattr(getattr(conn, "info", None), "dbname", None)
            key = _name, db, freeze(args), freeze(kwargs)
            if key not in queries:
                queries[key] = _original(conn, *args, **kwargs)
            return deepcopy(queries[key])
        setattr(cards, name, search)
    try:
        yield
    finally:
        b4_tools.definition = original_definition
        for name, original in original_policy.items():
            setattr(policy, name, original)
        for name, original in original_search.items():
            setattr(cards, name, original)


def checkpoint(path):
    path = Path(path)
    if not path.exists():
        return {}
    rows = json.loads(path.read_text())
    result = {}
    for row in rows:
        key = row["set"], row["mode"], row["question_index"]
        if key in result:
            raise ValueError("Duplicate measurement checkpoint record")
        result[key] = row
    return result
