"""Local import evidence and explicitly configured direct dependency rules."""

import ast
import json
import posixpath
import re
from collections import defaultdict, deque
from pathlib import Path

from quality import test_path
from review_policy import CLIENT, JS_IMPORT, SERVER_MODULE, clean_js

JS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
SERVER_ACTIONS = re.compile(
    r"""\s*(?:['"]use strict['"][ \t]*(?:;|\n)\s*)?['"]use server['"][ \t]*(?:;|\n|$)"""
)
EXCLUDE = {"node_modules", ".venv", "venv", ".next", "dist", "vendor", "__pycache__"}
FILE_LIMIT = 256 * 1024
TOTAL_LIMIT = 12 * 1024 * 1024
MAX_SOURCES = 2000
CONFIG = ".vibecode/architecture.json"


def js_target(name, spec, files):
    if not spec.startswith(("./", "../")):
        return None
    stem = posixpath.normpath(posixpath.join(posixpath.dirname(name), spec))
    if stem in files and stem.endswith(JS):
        return stem
    if name.endswith((".ts", ".tsx")) and stem.endswith((".js", ".jsx")):
        base = posixpath.splitext(stem)[0]
        targets = [base + ext for ext in (".ts", ".tsx") if base + ext in files]
        return targets[0] if len(targets) == 1 else None
    # Leave ambiguous resolution and aliases to the project's bundler.
    for prefix in (stem, stem + "/index"):
        matches = [prefix + ext for ext in JS if prefix + ext in files]
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


def python_targets(name, source, files):
    """Common repo-root, src/ and package-relative imports. Never import project code."""
    roots = {"", "src/", name.rpartition("/")[0] + "/"}
    for node in ast.walk(ast.parse(source)):
        search = roots
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            modules = [module] if module else []
            modules.extend(".".join(filter(None, (module, alias.name))) for alias in node.names)
            if node.level:
                parent = name.split("/")[:-node.level]
                search = ["/".join(parent) + "/" if parent else ""]
        else:
            continue
        for module in modules:
            path = module.replace(".", "/")
            for root in search:
                for suffix in (".py", "/__init__.py"):
                    target = root + path + suffix
                    if target != name and target in files:
                        yield target


def client_paths(clients, actions, edges, servers, changed):
    # A path crossing the diff must not be hidden by an unrelated, shorter path.
    queue = deque((client,) for client in sorted(clients))
    seen = {(name, name in changed) for name in clients}
    while queue:
        path = queue.popleft()
        name = path[-1]
        touched = not changed.isdisjoint(path)
        if name in actions:
            continue
        if touched:
            for dep in sorted(servers.get(name, ())):
                yield " → ".join((*path, dep))
        for target in sorted(edges.get(name, ())):
            key = (target, touched or target in changed)
            if key not in seen and target not in path:
                seen.add(key)
                queue.append((*path, target))


def sources(root, git, suffixes):
    paths = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    return {
        name for name in paths.split("\0")
        if name.endswith(suffixes) and not EXCLUDE.intersection(Path(name).parts)
    }


def graph(root, files, selected):
    edges, servers = {}, {}
    actions, clients = set(), set()
    remaining = TOTAL_LIMIT
    for number, name in enumerate(selected):
        if number >= MAX_SOURCES:
            break
        file = root / name
        try:
            if file.resolve() != file or not file.is_file():
                continue
            limit = min(FILE_LIMIT, remaining)
            if file.stat().st_size > limit:
                continue
            with file.open("rb") as stream:
                data = stream.read(limit + 1)
            if len(data) > limit:
                continue
            remaining -= len(data)
            text = data.decode("utf-8-sig")
            if name.endswith(".py"):
                edges[name] = set(python_targets(name, text, files))
                continue
            text = clean_js(text)
            if SERVER_ACTIONS.match(text):
                actions.add(name)
            if CLIENT.search(text):
                clients.add(name)
            imports = set(JS_IMPORT.findall(text))
            edges[name] = {target for spec in imports if (target := js_target(name, spec, files))}
            servers[name] = {spec for spec in imports if SERVER_MODULE.fullmatch(spec)}
        except (OSError, ValueError, SyntaxError, RuntimeError):
            continue
    return edges, clients, actions, servers


def load_rules(root):
    path = root / CONFIG
    if not path.exists() and not path.is_symlink():
        return []
    try:
        if path.resolve() != path or not path.is_file() or path.stat().st_size > 65536:
            raise ValueError("expected local file")
        data = json.loads(path.read_text(encoding="utf-8"))
        rules = data.get("forbid") if isinstance(data, dict) else None
        if not isinstance(rules, list) or not rules or set(data) != {"forbid"}:
            raise ValueError("expected a non-empty forbid list")
        for rule in rules:
            if not isinstance(rule, dict) or set(rule) != {"from", "to", "reason"}:
                raise ValueError("expected from, to and reason")
            if not all(isinstance(v, str) and v.strip() for v in rule.values()):
                raise ValueError("expected non-empty text")
            for value in (rule["from"], rule["to"]):
                p = Path(value)
                if p.is_absolute() or ".." in p.parts or value not in (str(p), str(p) + "/"):
                    raise ValueError("expected a relative file or directory ending in /")
        return rules
    except (ValueError, RuntimeError, OSError) as exc:
        raise ValueError(f"{CONFIG}: {exc}") from exc


def violations(root, git, rules):
    """Only declared direct edges can fail the check. Hints remain advisory."""
    def matches(name, pattern):
        return name.startswith(pattern) if pattern.endswith("/") else name == pattern

    files = sources(root, git, JS + (".py",))
    selected = set()
    for rule in rules:
        for field in ("from", "to"):
            paths = {name for name in files if matches(name, rule[field])}
            if not paths:
                raise ValueError(f"{CONFIG}: no sources for {rule[field]}")
            for name in paths:
                path = root / name
                if not path.is_file() or path.resolve() != path:
                    raise ValueError(f"{CONFIG}: missing or linked file {name}")
            if field == "from":
                selected.update(paths)
    edges, _, _, _ = graph(root, files, sorted(selected))
    missing = selected.difference(edges)
    if missing:
        raise ValueError(f"{CONFIG}: incomplete import check for {min(missing)}")
    for rule in rules:
        for caller, targets in edges.items():
            if matches(caller, rule["from"]):
                for target in sorted(targets):
                    if matches(target, rule["to"]):
                        yield f"{caller} → {target}. {rule['reason']}"


def import_hints(root, scope, git):
    """Restrict reads to relevant languages and Git-visible regular working files."""
    changed = set(scope["files"])
    suffixes = JS if any(name.endswith(JS) for name in changed) else ()
    if any(name.endswith(".py") for name in changed):
        suffixes += (".py",)
    if not suffixes:
        return []
    files = sources(root, git, suffixes)
    ordered = sorted(files, key=lambda n: (n not in changed, n))
    edges, clients, actions, servers = graph(root, files, ordered)
    skipped = files != edges.keys() or any(name.endswith(suffixes) for name in changed - files)

    notes = ["Связи на диске приблизительны. Сверь импорты с настройками проекта и сборкой."]
    routes = list(client_paths(clients, actions, edges, servers, changed))
    users = []
    callers = defaultdict(list)
    for name in sorted(edges):
        for dep in sorted(edges[name] & changed):
            users.append(f"{name} → {dep}")
            if not {"test", "tests", "__tests__"}.intersection(Path(name).parts) and not test_path(root, name):
                callers[dep].append(name)
    shared = [(dep, names) for dep, names in callers.items() if len(names) > 1]
    for dep, names in shared[:6]:
        notes.append(f"Проверь каждый вход в {dep} — " + ", ".join(names[:6])
                     + ". Для каждого найди сценарий, результат в данных и тест.")
        skipped |= len(names) > 6
    skipped |= len(shared) > 6
    for label, paths in (("Проверь границу клиента и сервера", routes), ("Потребители изменений", users)):
        if paths:
            notes.append(label + " — " + ", ".join(paths[:6]))
            skipped |= len(paths) > 6
    if skipped:
        notes.append("Часть файлов или связей пропущена. Проверь их вручную.")
    return notes
