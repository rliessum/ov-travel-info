"""Custom Pylint AST checker enforcing Home Assistant and domain invariants."""
from __future__ import annotations

from typing import TYPE_CHECKING

from astroid import nodes
from pylint.checkers import BaseChecker

if TYPE_CHECKING:
    from pylint.lint import PyLinter

_PACKAGE_PREFIX = "custom_components.ret_ns_departures"
_FORBIDDEN_HTTP_MODULES = frozenset({"requests", "httpx", "urllib.request"})
_HTTP_METHODS = frozenset({"get", "post", "put", "delete", "patch", "head", "request"})
_ENTITY_BASES = frozenset(
    {
        "SensorEntity",
        "BinarySensorEntity",
        "ImageEntity",
        "DepartureSensorBase",
    }
)
_ABSTRACT_ENTITY_BASES = frozenset({"DepartureSensorBase"})


def _in_integration_module(node: nodes.NodeNG) -> bool:
    """Return True when ``node`` belongs to ``custom_components.ret_ns_departures``."""
    root = node.root()
    name = getattr(root, "name", "") or ""
    return name == _PACKAGE_PREFIX or name.startswith(f"{_PACKAGE_PREFIX}.")


def _enclosing_function(
    node: nodes.NodeNG,
) -> nodes.FunctionDef | nodes.AsyncFunctionDef | None:
    """Return the innermost function or coroutine containing ``node``."""
    current = node.parent
    while current is not None:
        if isinstance(current, (nodes.FunctionDef, nodes.AsyncFunctionDef)):
            return current
        current = current.parent
    return None


def _is_asyncio_timeout_call(expr: nodes.NodeNG) -> bool:
    """Return True for ``asyncio.timeout(...)`` or ``timeout(...)``."""
    if not isinstance(expr, nodes.Call):
        return False
    func = expr.func
    if isinstance(func, nodes.Attribute) and func.attrname == "timeout":
        return True
    if isinstance(func, nodes.Name) and func.name == "timeout":
        return True
    return False


def _inside_asyncio_timeout(node: nodes.NodeNG) -> bool:
    """Return True when ``node`` sits inside ``async with asyncio.timeout(...)``."""
    current = node.parent
    while current is not None and not isinstance(
        current, (nodes.FunctionDef, nodes.AsyncFunctionDef, nodes.ClassDef)
    ):
        if isinstance(current, nodes.AsyncWith):
            if any(_is_asyncio_timeout_call(ctx) for ctx, _ in current.items):
                return True
        current = current.parent
    return False


def _is_session_http_call(node: nodes.Call) -> bool:
    """Return True when ``node`` calls an aiohttp ClientSession HTTP method."""
    func = node.func
    if not isinstance(func, nodes.Attribute) or func.attrname not in _HTTP_METHODS:
        return False
    target = func.expr
    if isinstance(target, nodes.Name):
        return "session" in target.name.lower()
    if isinstance(target, nodes.Attribute):
        return "session" in target.attrname.lower()
    return False


def _has_keyword(node: nodes.Call, name: str) -> nodes.Keyword | None:
    """Return the keyword node matching ``name`` on ``node``, or None."""
    for kw in node.keywords:
        if kw.arg == name:
            return kw
    return None


def _is_false_const(node: nodes.NodeNG) -> bool:
    """Return True when ``node`` is the literal boolean ``False``."""
    return isinstance(node, nodes.Const) and node.value is False


def _class_assigns_truthy_attr(cls: nodes.ClassDef, attr_name: str) -> bool:
    """Return True if ``cls`` assigns a truthy constant to ``attr_name``."""
    for stmt in cls.body:
        if isinstance(stmt, nodes.Assign):
            targets = [
                t.name for t in stmt.targets if isinstance(t, nodes.AssignName)
            ]
            if attr_name in targets and isinstance(stmt.value, nodes.Const):
                return bool(stmt.value.value)
        elif isinstance(stmt, nodes.AnnAssign) and isinstance(
            stmt.target, nodes.AssignName
        ):
            if (
                stmt.target.name == attr_name
                and stmt.value is not None
                and isinstance(stmt.value, nodes.Const)
            ):
                return bool(stmt.value.value)
    return False


def _class_pins_entity_id(cls: nodes.ClassDef) -> bool:
    """Return True if ``cls.__init__`` assigns ``self.entity_id``."""
    for stmt in cls.body:
        if isinstance(stmt, nodes.FunctionDef) and stmt.name == "__init__":
            for assign in stmt.nodes_of_class(nodes.AssignAttr):
                if (
                    assign.attrname == "entity_id"
                    and isinstance(assign.expr, nodes.Name)
                    and assign.expr.name == "self"
                ):
                    return True
    return False


def _class_overrides_name(cls: nodes.ClassDef) -> bool:
    """Return True if ``cls`` defines a ``name`` method or property."""
    return any(
        isinstance(stmt, nodes.FunctionDef) and stmt.name == "name"
        for stmt in cls.body
    )


def _base_names(cls: nodes.ClassDef) -> set[str]:
    """Return simple base class names declared on ``cls``."""
    names: set[str] = set()
    for base in cls.bases:
        if isinstance(base, nodes.Name):
            names.add(base.name)
        elif isinstance(base, nodes.Attribute):
            names.add(base.attrname)
        elif isinstance(base, nodes.Subscript):
            val = base.value
            if isinstance(val, nodes.Name):
                names.add(val.name)
            elif isinstance(val, nodes.Attribute):
                names.add(val.attrname)
    return names


class RETNSIntegrationChecker(BaseChecker):
    """Enforce event-loop, HTTP timeout, timezone, and HA entity contracts."""

    name = "ret-ns-contracts"
    msgs = {
        "R9001": (
            "Synchronous BeautifulSoup() inside async function %r blocks the Home "
            "Assistant event loop; offload HTML parsing with asyncio.to_thread()",
            "sync-html-parse-in-coroutine",
            "HTML parsing with BeautifulSoup is CPU-bound and must run off the event loop.",
        ),
        "R9002": (
            "Blocking HTTP client import %r is forbidden in integration code; "
            "use async_get_clientsession(hass) with aiohttp",
            "blocking-http-import",
            "Home Assistant integrations must use the shared aiohttp ClientSession.",
        ),
        "R9003": (
            "HTTP call %r has no enclosing 'async with asyncio.timeout(...)'; "
            "bound every upstream request",
            "unbounded-http-call",
            "Every aiohttp session request must be bounded by asyncio.timeout().",
        ),
        "R9004": (
            "Entity class %r violates Home Assistant entity contract: %s",
            "entity-contract-violation",
            "Concrete HA entities must enable _attr_has_entity_name and set _attr_translation_key.",
        ),
        "R9005": (
            "Naive or ambiguous datetime call %r is forbidden; pass an explicit timezone "
            "(ZoneInfo(TIMEZONE) or timezone.utc) or call dt_util.utcnow() / .astimezone(timezone.utc)",
            "naive-datetime-call",
            "Schedule and DST calculations require explicit timezone-aware datetimes.",
        ),
        "R9006": (
            "Entity class %r overrides 'name' dynamically without pinning "
            "'self.entity_id' in __init__; live text would leak into entity IDs",
            "unpinned-dynamic-entity-name",
            "Entities with dynamic names must pin self.entity_id in __init__.",
        ),
        "R9007": (
            "HTTP call %r passes custom 'headers' without 'allow_redirects=False'; "
            "aiohttp forwards custom headers such as API keys across cross-origin redirects",
            "authenticated-http-redirects",
            "Disable redirects on aiohttp requests that carry custom authentication headers.",
        ),
    }

    def visit_import(self, node: nodes.Import) -> None:
        """Reject blocking HTTP client imports inside integration modules."""
        if not _in_integration_module(node):
            return
        for mod_name, _ in node.names:
            if mod_name in _FORBIDDEN_HTTP_MODULES or mod_name.startswith("requests."):
                self.add_message("blocking-http-import", node=node, args=(mod_name,))

    def visit_importfrom(self, node: nodes.ImportFrom) -> None:
        """Reject from-imports of blocking HTTP clients inside integration modules."""
        if not _in_integration_module(node):
            return
        mod_name = node.modname or ""
        if mod_name in _FORBIDDEN_HTTP_MODULES or mod_name.startswith("requests."):
            self.add_message("blocking-http-import", node=node, args=(mod_name,))
        elif mod_name == "urllib" and any(name == "request" for name, _ in node.names):
            self.add_message("blocking-http-import", node=node, args=("urllib.request",))

    def visit_call(self, node: nodes.Call) -> None:
        """Check calls for sync BeautifulSoup in async defs, unbounded HTTP, and naive datetimes."""
        if not _in_integration_module(node):
            return

        func = node.func
        call_name = func.as_string()

        # R9001: BeautifulSoup(...) directly inside async def
        is_bs4_call = (
            isinstance(func, nodes.Name) and func.name == "BeautifulSoup"
        ) or (isinstance(func, nodes.Attribute) and func.attrname == "BeautifulSoup")
        if is_bs4_call:
            enclosing = _enclosing_function(node)
            if isinstance(enclosing, nodes.AsyncFunctionDef):
                self.add_message(
                    "sync-html-parse-in-coroutine",
                    node=node,
                    args=(enclosing.name,),
                )

        # R9003: session.get/post/... without async with asyncio.timeout(...)
        # R9007: session.get/post/... with custom headers must pass allow_redirects=False
        if _is_session_http_call(node):
            if not _inside_asyncio_timeout(node):
                self.add_message("unbounded-http-call", node=node, args=(call_name,))
            if _has_keyword(node, "headers") is not None:
                redirects_kw = _has_keyword(node, "allow_redirects")
                if redirects_kw is None or not _is_false_const(redirects_kw.value):
                    self.add_message(
                        "authenticated-http-redirects",
                        node=node,
                        args=(call_name,),
                    )

        # R9005: datetime.utcnow(), zero-arg datetime.now(), tz-less fromtimestamp(),
        # or dt_util.as_utc() (silently treats naive datetimes as local time)
        if isinstance(func, nodes.Attribute) and isinstance(func.expr, nodes.Name):
            if func.expr.name == "datetime":
                if func.attrname == "utcnow":
                    self.add_message(
                        "naive-datetime-call", node=node, args=(call_name,)
                    )
                elif func.attrname == "now" and not node.args and not node.keywords:
                    self.add_message(
                        "naive-datetime-call", node=node, args=(call_name,)
                    )
                elif func.attrname == "fromtimestamp":
                    has_tz = len(node.args) >= 2 or any(
                        kw.arg == "tz" for kw in node.keywords
                    )
                    if not has_tz:
                        self.add_message(
                            "naive-datetime-call", node=node, args=(call_name,)
                        )
            elif func.attrname == "as_utc":
                self.add_message(
                    "naive-datetime-call", node=node, args=(call_name,)
                )
        elif isinstance(func, nodes.Name) and func.name == "as_utc":
            self.add_message("naive-datetime-call", node=node, args=(call_name,))

    def visit_classdef(self, node: nodes.ClassDef) -> None:
        """Check concrete Home Assistant entity classes for naming and translation attributes."""
        if not _in_integration_module(node):
            return
        bases = _base_names(node)
        if not (bases & _ENTITY_BASES) or node.name in _ABSTRACT_ENTITY_BASES:
            return

        inherits_has_name = False
        inherits_pinned_id = False
        module = node.root()
        for base_name in bases:
            for sibling in module.body:
                if isinstance(sibling, nodes.ClassDef) and sibling.name == base_name:
                    if _class_assigns_truthy_attr(sibling, "_attr_has_entity_name"):
                        inherits_has_name = True
                    if _class_pins_entity_id(sibling):
                        inherits_pinned_id = True

        if not (
            inherits_has_name
            or _class_assigns_truthy_attr(node, "_attr_has_entity_name")
        ):
            self.add_message(
                "entity-contract-violation",
                node=node,
                args=(node.name, "missing '_attr_has_entity_name = True'"),
            )

        if not _class_assigns_truthy_attr(node, "_attr_translation_key"):
            self.add_message(
                "entity-contract-violation",
                node=node,
                args=(node.name, "missing non-empty '_attr_translation_key'"),
            )

        if _class_overrides_name(node) and not (
            inherits_pinned_id or _class_pins_entity_id(node)
        ):
            self.add_message(
                "unpinned-dynamic-entity-name",
                node=node,
                args=(node.name,),
            )


def register(linter: PyLinter) -> None:
    """Register the custom RET & NS AST checker with Pylint."""
    linter.register_checker(RETNSIntegrationChecker(linter))
