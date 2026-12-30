"""Extract structural calls from a closed set of flat modules, without importing them.

Only direct, zero-argument functions and four literal write operations are in
scope. Unsupported statements leave gaps, even inside otherwise unused code.
"""

import ast
import keyword
import sys
import warnings
from collections import ChainMap
from graphlib import CycleError, TopologicalSorter


SUPPORTED_EFFECTS = frozenset({
    "pathlib.Path.write_text", "pathlib.Path.write_bytes", "os.replace", "os.rename",
})
_STDLIB = {
    "pathlib": {"Path": "pathlib.Path"},
    "os": {"replace": "os.replace", "rename": "os.rename"},
}


def _statements(body):
    for index, stmt in enumerate(body):
        if isinstance(stmt, ast.Pass):
            continue
        if (index == 0 and isinstance(stmt, ast.Expr)
                and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str)):
            continue  # module or function docstring
        yield stmt


def _bindings(stmt):
    """Conservatively exclude names shadowed by out-of-scope syntax."""
    pending = [stmt]
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            # Defaults and decorators can bind names here. Locals in the
            # nested body cannot shadow otherwise certain calls in this scope.
            if not isinstance(node, ast.Lambda):
                yield node.name
            pending.extend(child for child in ast.iter_child_nodes(node)
                           if child is not node.body and not isinstance(child, ast.stmt))
            continue
        if isinstance(node, ast.comprehension):
            pending.extend([node.iter, *node.ifs])  # the loop target has its own scope
            continue
        pending.extend(ast.iter_child_nodes(node))
        if (isinstance(node, (ast.Name, ast.Attribute, ast.Subscript))
                and not isinstance(node.ctx, ast.Load)):
            while isinstance(node, (ast.Attribute, ast.Subscript)):
                node = node.value
            if isinstance(node, ast.Name):
                yield node.id
        elif isinstance(node, ast.alias):
            yield node.asname or node.name.split(".")[0]
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            yield from node.names
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            yield node.name
        elif isinstance(node, ast.MatchMapping) and node.rest:
            yield node.rest


class _Module:
    def __init__(self, filename, content, gaps):
        self.file = filename
        self.name = filename[:-3]
        self.gaps = gaps
        self.functions = {}
        self.imports = {}
        self.ambiguous = set()
        try:
            # Do not let parser warnings echo source lines to the caller's stderr.
            with warnings.catch_warnings(record=True) as notices:
                warnings.simplefilter("always")
                tree = ast.parse(content, filename=filename)
            for warning in notices:
                self.gap(warning.lineno, "source parser warning")
        except (SyntaxError, ValueError, RecursionError, OverflowError) as exc:
            self.gap(getattr(exc, "lineno", None) or 1, "cannot parse source")
            return

        for stmt in _statements(tree.body):
            if (isinstance(stmt, ast.FunctionDef) and not stmt.decorator_list
                    and not stmt.returns and not getattr(stmt, "type_params", ())
                    and not any(ast.iter_child_nodes(stmt.args))):
                self.declare(stmt.name, stmt.lineno)
                self.functions[stmt.name] = stmt
            elif isinstance(stmt, ast.Import) or (isinstance(stmt, ast.ImportFrom) and not stmt.level):
                for alias in stmt.names:
                    name = alias.asname or alias.name.split(".")[0]
                    self.declare(name, alias.lineno)
                    if isinstance(stmt, ast.Import):
                        self.imports[name] = (alias.name, None, alias.lineno)
                    else:
                        self.imports[name] = (stmt.module, alias.name, alias.lineno)
                    if name == "*":
                        self.gap(alias.lineno, "wildcard import")
                        self.ambiguous.add("*")
            else:
                self.gap(stmt.lineno, f"unsupported declaration ({type(stmt).__name__})")
                self.ambiguous.update(_bindings(stmt))

        if "*" in self.ambiguous:
            self.ambiguous.update(self.functions)
            self.ambiguous.update(self.imports)
        for name in self.ambiguous:
            self.functions.pop(name, None)
            self.imports.pop(name, None)

    def gap(self, line, reason):
        self.gaps.append(f"{self.file}:{line}: {reason}")

    def declare(self, name, line):
        if name == "__debug__" or name in self.functions or name in self.imports:
            self.gap(line, "reserved or duplicate binding")
            self.ambiguous.add(name)

    def resolve(self, exports, modules):
        symbols = {name: f"{self.name}.{name}" for name in self.functions}
        for name, (owner, member, line) in self.imports.items():
            if owner not in exports:
                reason = "cyclic dependency" if owner in modules else "unknown import"
                self.gap(line, reason)
            elif member is not None and member not in exports[owner]:
                self.gap(line, "unresolved import")
            else:
                symbols[name] = owner if member is None else exports[owner][member]
        return symbols


def _resolve_imports(modules, sources):
    graph = TopologicalSorter({
        m: sorted({owner for owner, _, _ in mod.imports.values() if owner in modules})
        for m, mod in modules.items()
    })
    try:
        graph.prepare()
    except CycleError:
        # get_ready() still yields every module independent of the cycle.
        pass
    # A same-named local file invalidates the assumed standard-library binding.
    exports = {k: v for k, v in _STDLIB.items() if f"{k}.py" not in sources}
    while ready := graph.get_ready():
        for m in ready:
            exports[m] = modules[m].resolve(exports, modules)
        graph.done(*ready)
    # Keep local declarations and independent imports. Cross-references between
    # unresolved modules must not become edges just because of iteration order.
    exports.update({m: mod.resolve(exports, modules) for m, mod in modules.items() if m not in exports})
    return exports


def _literal_args(call, *types):
    return (not call.keywords and len(call.args) == len(types)
            and all(isinstance(arg, ast.Constant) and type(arg.value) is kind
                    for arg, kind in zip(call.args, types)))


def _file_path(value):
    # Apply the policy's canonical relative POSIX spelling to *both* sides
    # of a move, so a textual alias cannot make a same-path move look useful.
    return (value.isprintable() and "\\" not in value
            and all(part.strip() and part not in (".", "..") for part in value.split("/")))


def _target(call, scope, exports, functions):
    def lookup(expr):
        attrs = []
        while isinstance(expr, ast.Attribute):
            attrs.append(expr.attr)
            expr = expr.value
        symbol = scope.get(expr.id) if isinstance(expr, ast.Name) else None
        for attr in reversed(attrs):
            symbol = exports.get(symbol, {}).get(attr)
        return symbol

    callee = call.func
    if isinstance(callee, ast.Attribute) and isinstance(callee.value, ast.Call):
        path = callee.value
        if (lookup(path.func) == "pathlib.Path" and _literal_args(path, str)
                and _file_path(path.args[0].value)):
            if ((callee.attr == "write_text" and _literal_args(call, str))
                    or (callee.attr == "write_bytes" and _literal_args(call, bytes))):
                return f"pathlib.Path.{callee.attr}", path.args[0].value
    else:
        target = lookup(callee)
        if target in functions and _literal_args(call):
            return target, None
        if target in ("os.rename", "os.replace") and _literal_args(call, str, str):
            src, dst = (arg.value for arg in call.args)
            if src != dst and _file_path(src) and _file_path(dst):
                return target, dst
    return None, None


def analyze(sources: dict[str, bytes]) -> dict:
    """Return private evidence. The policy layer must redact resource literals."""
    modules, gaps = {}, []
    for file, content in sorted(sources.items()):
        name = file[:-3]
        if (not file.endswith(".py") or not name.isidentifier() or keyword.iskeyword(name)
                or name == "__init__" or name in sys.stdlib_module_names):
            gaps.append(f"{file}:1: unsupported or reserved module name")
        else:
            modules[name] = _Module(file, content, gaps)

    exports = _resolve_imports(modules, sources)
    functions = {f"{m}.{name}" for m, mod in modules.items() for name in mod.functions}
    edges = []
    for m, mod in modules.items():
        for name, fn in mod.functions.items():
            # A local assignment shadows a global even *before* that assignment.
            hidden = {key for stmt in fn.body for key in _bindings(stmt)}
            scope = ChainMap(dict.fromkeys(hidden), exports[m])
            for stmt in _statements(fn.body):
                if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
                    mod.gap(stmt.lineno, f"unsupported statement ({type(stmt).__name__})")
                    continue
                line = stmt.value.lineno
                dst, resource = _target(stmt.value, scope, exports, functions)
                if dst is None:
                    mod.gap(line, "unresolved or unsupported call")
                else:
                    site = dict(src=f"{m}.{name}", dst=dst, file=mod.file, line=line)
                    if resource is not None:
                        site["resource"] = resource
                    edges.append(site)
    effects = {edge["dst"] for edge in edges} & SUPPORTED_EFFECTS
    return dict(nodes=sorted(functions | SUPPORTED_EFFECTS), edges=edges,
                gaps=sorted(gaps), effects=sorted(effects))
