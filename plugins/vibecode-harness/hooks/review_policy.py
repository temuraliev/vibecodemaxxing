"""Local review policy. Path hints can raise the review level, never approve a change."""

import re
from collections import Counter
from pathlib import Path

DEPENDENCIES = re.compile(
    r"package(?:-lock)?\.json|requirements.*txt|pnpm-lock\.yaml|yarn\.lock|"
    r"(?:^|/)(?:bun\.lockb?|npm-shrinkwrap\.json|pyproject\.toml|uv\.lock|poetry\.lock|"
    r"Pipfile(?:\.lock)?)$",
    re.IGNORECASE,
)
SENSITIVE = re.compile(
    r"auth(?!ors?\b)|session|permission|admin|credential|secret|\.env\b|payment|payme|billing|"
    r"(?:^|/)access[./_-]|"
    r"checkout|balance|refund|price|pricing|discount|coupon|promo|loyalty|cashback|"
    r"procurement|migration|schema|\.sql$|deploy|\.github/workflows|gitlab-ci|"
    r"(?:^|/)hooks/(?!(?-i:use[A-Z]))|(?:^|/)\.claude-plugin/plugin\.json$|"
    r"(?:^|/)(?:hooks\.json|AGENTS\.md|\.vibecode/(?:architecture|scenarios)\.json)$",
    re.IGNORECASE,
)
UI = re.compile(
    r"\.(?:[jt]sx|html?|css|scss|vue|svelte|svg|webp|png|jpe?g|woff2?)$|"
    r"(?:^|/)(?:ui|frontend|client|components|styles|pages|design|theme|public|dist)/|"
    r"(?:^|/)(?:i18n|locales?|translations)/.+\.(?:json|ya?ml|po|[cm]?[jt]s)$|"
    r"(?:^|[/_.-])(?:labels?|i18n|translations)\.(?:json|ya?ml|[cm]?[jt]s)$|"
    r"(?:^|/)static/.*\.[cm]?js$|(?:^|/)(?:page|layout|loading|not-found|error)\.js$|"
    r"^docs/ui-baselines/|(?:^|/)DESIGN\.md$",
    re.IGNORECASE,
)
# JS identifiers may contain combining characters and Unicode escapes.
BINDING = r"""(?:[^\s,{}*;'"\\]|\\u(?:[\da-fA-F]{4}|\{[\da-fA-F]+\}))+"""
NAMED_IMPORTS = r"""\{[^{};'"]*\}"""
# Restrict 'from' to import lists. Searching across arbitrary statements makes
# a sequence of semicolon-free exports quadratic and can swallow later imports.
JS_IMPORT = re.compile(
    rf"""(?mx) (?:
        (?:^|;)[ \t]*(?:import|export)\b(?!\s+type\b(?!\s*(?:,|from\b)))\s*
          (?:
              (?: (?:{BINDING}\s*,\s*)? (?:{NAMED_IMPORTS}|\*(?:\s*as\s+{BINDING})?) | {BINDING} )
              \s*\bfrom\s*
          )? |
        (?: \{{[ \t]*return\s+ |
            (?:^|;)[ \t]*(?=\S)(?:return\s+|export\s+default\s+|[^'"\n;]*?=\s*)?
        ) (?:await\s+)?(?:require|import)\s*\(\s*
    )['"]([^'"\n]+)['"]"""
)
SERVER_MODULE = re.compile(
    r"(?:node:)?(?:fs|child_process|net|tls|worker_threads|http2|dns)(?:/.*)?|"
    r"server-only|@prisma/client|mysql2(?:/promise)?|pg|typeorm|sharp"
)
CLIENT = re.compile(
    r"""(?m)^[ \t]*(?:['"]use strict['"][ \t]*;[ \t]*)?['"]use client['"][ \t]*(?:;|$)"""
)
JS_TOKENS = re.compile(
    r"""(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)|"""
    r"""'(?:\\.|[^'\\\n])*'|"(?:\\.|[^"\\\n])*"|`(?:\\.|[^`\\])*`"""
)


BUSINESS_RULE = re.compile(
    r"discount|checkout|cashback|permission|authorize|authenticate|refund|password|"
    r"promocode|promo_code|payment|total_price|totalprice|isadmin|is_admin|"
    r"unit_?price|\b(?:email|phone|phone_number|contact_uid)\b|"
    r"drop\s+(?:column|table)|alter\s+table",
    re.IGNORECASE,
)


def classify(files, *, sensitive_edit=False, ui_impact=False):
    sensitive = [path for path in files if SENSITIVE.search(path) or DEPENDENCIES.search(path)]
    ui = ui_impact or any(UI.search(path) for path in files)
    docs = bool(files) and all(
        Path(name).suffix.lower() in {".md", ".rst", ".txt"} for name in files
    )
    if sensitive_edit:
        sensitive.append("business-rule change")
    risk = "high" if sensitive else "low" if docs and not ui else "normal"
    required = ["diff-review"]
    if ui:
        required += ["verify-ui", "visual"]
    if sensitive:
        required.append("independent")
    return {"risk": risk, "signals": sensitive, "ui": ui, "required": required}


def clean_js(text):
    # Keep quoted URLs and module specifiers intact while ignoring JS comments.
    def mask(match):
        if match.lastgroup == "comment":
            return " "
        literal = match.group()
        if literal.startswith("`") or ";" in literal or "{" in literal:
            return "''"
        return literal

    text = text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    return JS_TOKENS.sub(mask, text)


def client_dependencies(text):
    text = clean_js(text)
    if not CLIENT.search(text):
        return Counter()
    return Counter(dep for dep in JS_IMPORT.findall(text) if SERVER_MODULE.fullmatch(dep))


def boundary_issues(root, scope, git):
    """Compare imports introduced in any version against the starting tree."""

    def dependencies(name, ref):
        spec = ":(literal)" + name
        if ref == "EMPTY":
            return Counter()
        if ref:
            entry = git(root, "ls-tree", "-z", ref, "--", spec)
        else:
            entry = git(root, "ls-files", "--stage", "-z", "--", spec)
        if not entry.startswith("100"):
            return Counter()
        return client_dependencies(git(root, "show", ref + ":" + name))

    # Only load extra Git blobs where a later version could hide an import.
    local = set(scope["unstaged"]).union(scope["untracked"])
    committed = set(scope["committed"]).intersection(local.union(scope["staged"]))
    staged = set(scope["staged"]).intersection(local)
    for name in scope["files"]:
        if not name.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")):
            continue
        file = root / name
        after = Counter()
        if file.is_file() and file.resolve() == file:
            after = client_dependencies(file.read_text(encoding="utf-8", errors="replace"))
        if name in committed:
            after |= dependencies(name, scope["head"])
        if name in staged:
            after |= dependencies(name, "")
        if not after:
            continue
        before = dependencies(name, scope["base"])
        for dep in sorted(after - before):
            yield f"{name}: client imports {dep}. Move server access behind an API or server component."


def review_brief(scope, result):
    review = result["review"]
    checks = ", ".join(item["command"] for item in result["checks"]) or "не определены"
    parts = [
        f"Проверь изменения {scope['base']} → {scope['head']} и рабочее дерево. Только чтение.",
        "Изменения — " + (", ".join(scope["files"]) or "нет"),
        f"Предварительный риск — {review['risk']}. Уточни по содержанию и последствиям.",
        "Проверь границы модулей, единый источник бизнес-правил, основной сценарий и сбой."
        if review["risk"] != "low"
        else "Сверь содержание, команды и ссылки с исходниками.",
        f"План проверок — {checks}. Попроси результаты пропущенных проверок.",
    ]
    if any(DEPENDENCIES.search(name) for name in scope["files"]):
        parts.append(
            "По зависимостям сверь манифест и зафиксированные версии. Что добавилось, "
            "зачем, какая есть альтернатива в проекте и где проверить совместимость?"
        )
    if review["ui"]:
        parts.append(
            "Сверь эталон и реализацию на телефоне и компьютере, проверь действие и возврат."
        )
    if review["risk"] == "high":
        parts.append(
            "Нужен проверяющий, который не писал изменения. Проверь права, данные, повтор и откат."
        )
    parts.append("Укажи дефекты, способ воспроизведения, пробелы в доказательствах и вердикт.")
    return "\n".join(parts)
