"""Multi-template HTML recognition, structured-source reconciliation, and isolated routing.

Separates deterministic document-variant classification (a single compiled probe `Plan`) from isolated variant
extraction, cross-source reconciliation (DOM + JSON-LD / embedded state), and adaptive / LLM repair.

Examples:
    >>> from oxide_parse import T
    >>> from oxide_parse.routing import StructuredSourceSpec, TemplateMatchSpec, TemplateRouter, TemplateVariant
    >>> from oxide_parse.resilience import DataContract, FieldSpec
    >>> dc = DataContract(kind="object", fields={"sku": FieldSpec(type="string", required=True), "price": FieldSpec(type="int", required=True, minimum=0)})
    >>> router = TemplateRouter(
    ...     [
    ...         TemplateVariant("card", {"sku": T.css("main[data-sku]").attr("data-sku"), "price": T.css("main[data-sku] .price").map(T.text().strip())}, TemplateMatchSpec(root_css="main[data-sku]")),
    ...         TemplateVariant("table", {"sku": T.css("table[data-sku]").attr("data-sku"), "price": T.css("table[data-sku] td").map(T.text().strip())}, TemplateMatchSpec(root_css="table[data-sku]")),
    ...     ],
    ...     structured_sources=[StructuredSourceSpec.json_ld_product("ld")],
    ...     contract=dc,
    ... )
    >>> router.route('<table data-sku="42"><tr><td>70</td></tr></table>', expected={"sku": "42"}).as_tuple()
    ('table', {'sku': '42', 'price': 70})
"""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Literal, Mapping, Optional, Sequence, Tuple, Union

from .expr import T, to_ir
from .plan import Detailed, Plan, _FetchReplay

if TYPE_CHECKING:
    from .resilience import DataContract

_SCALAR_FIELD_TYPES = frozenset({"string", "decimal", "float", "price", "int", "bool", "url"})
_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)$")


class TemplateRouteError(ValueError):
    """Raised when `SchemaRegistry.resolve(..., mode='auto'|'strict')` encounters `unknown` or `ambiguous` layouts.

    Examples:
        >>> from oxide_parse.routing import TemplateRouteError
        >>> err = TemplateRouteError("ambiguous", "two templates matched", candidates=["card", "table"])
        >>> err.status, err.candidates
        ('ambiguous', ['card', 'table'])
    """

    def __init__(
        self,
        status: str,
        message: str,
        *,
        candidates: Sequence[str] = (),
        matched_signals: Sequence[str] = (),
    ) -> None:
        super().__init__(message)
        self.status = status
        self.candidates = list(candidates)
        self.matched_signals = tuple(matched_signals)


@dataclass(frozen=True)
class TemplateMatchSpec:
    """Structural selector signature identifying when an HTML document (or card fragment) belongs to one template.

    Examples:
        >>> from oxide_parse.routing import TemplateMatchSpec
        >>> spec = TemplateMatchSpec(root_css="table[data-sku]", forbidden_css=("main[data-sku]",))
        >>> spec.to_dict()["root_css"]
        'table[data-sku]'
    """

    root_css: Optional[str] = None
    required_css: Tuple[str, ...] = ()
    forbidden_css: Tuple[str, ...] = ()
    min_roots: int = 1
    max_roots: Optional[int] = 1
    active_css: Optional[str] = None
    task: str = "default"
    url_pattern: Optional[str] = None

    def __post_init__(self) -> None:
        req = tuple(str(x) for x in self.required_css if str(x).strip())
        forb = tuple(str(x) for x in self.forbidden_css if str(x).strip())
        root = str(self.root_css).strip() if self.root_css is not None and str(self.root_css).strip() else None
        active = str(self.active_css).strip() if self.active_css is not None and str(self.active_css).strip() else None
        task = str(self.task or "default")
        url_pat = str(self.url_pattern) if self.url_pattern is not None and str(self.url_pattern) else None
        if root is None and not req:
            raise ValueError("TemplateMatchSpec requires non-empty `root_css` or `required_css`")
        if int(self.min_roots) < 1:
            raise ValueError("TemplateMatchSpec.min_roots must be >= 1")
        max_r = int(self.max_roots) if self.max_roots is not None else None
        if max_r is not None and max_r < int(self.min_roots):
            raise ValueError("TemplateMatchSpec.max_roots must be >= min_roots")
        if url_pat is not None:
            re.compile(url_pat)
        object.__setattr__(self, "root_css", root)
        object.__setattr__(self, "required_css", req)
        object.__setattr__(self, "forbidden_css", forb)
        object.__setattr__(self, "min_roots", int(self.min_roots))
        object.__setattr__(self, "max_roots", max_r)
        object.__setattr__(self, "active_css", active)
        object.__setattr__(self, "task", task)
        object.__setattr__(self, "url_pattern", url_pat)

    def to_dict(self) -> Dict[str, Any]:
        """Serialize this `TemplateMatchSpec` into a JSON-compatible dictionary.

        Examples:
            >>> from oxide_parse.routing import TemplateMatchSpec
            >>> TemplateMatchSpec(root_css="main[data-sku]").to_dict()["min_roots"]
            1
        """
        return {
            "root_css": self.root_css,
            "required_css": list(self.required_css),
            "forbidden_css": list(self.forbidden_css),
            "min_roots": self.min_roots,
            "max_roots": self.max_roots,
            "active_css": self.active_css,
            "task": self.task,
            "url_pattern": self.url_pattern,
        }

    @classmethod
    def from_dict(cls, raw: Union["TemplateMatchSpec", Mapping[str, Any]]) -> "TemplateMatchSpec":
        """Build a `TemplateMatchSpec` from an existing instance or mapping.

        Examples:
            >>> from oxide_parse.routing import TemplateMatchSpec
            >>> TemplateMatchSpec.from_dict({"root_css": "table[data-sku]", "max_roots": 1}).root_css
            'table[data-sku]'
        """
        if isinstance(raw, TemplateMatchSpec):
            return raw
        return cls(
            root_css=raw.get("root_css"),
            required_css=tuple(raw.get("required_css") or ()),
            forbidden_css=tuple(raw.get("forbidden_css") or ()),
            min_roots=int(raw.get("min_roots", 1)),
            max_roots=raw["max_roots"] if "max_roots" in raw else 1,
            active_css=raw.get("active_css"),
            task=str(raw.get("task", "default")),
            url_pattern=raw.get("url_pattern"),
        )


@dataclass(frozen=True)
class StructuredSourceSpec:
    """Declaration of a structured data source (e.g. JSON-LD `Product`) probed alongside DOM templates.

    Examples:
        >>> from oxide_parse.routing import StructuredSourceSpec
        >>> src = StructuredSourceSpec.json_ld_product("ld")
        >>> src.name, src.field_map["price"]
        ('ld', 'offers.price')
    """

    name: str = "ld"
    probe_ir: Dict[str, Any] = field(default_factory=lambda: to_ir(T.json_ld("Product", resolve_refs=True)))
    identity_map: Dict[str, str] = field(default_factory=lambda: {"sku": "sku"})
    field_map: Dict[str, str] = field(default_factory=lambda: {"sku": "sku", "price": "offers.price"})
    task: str = "default"
    url_pattern: Optional[str] = None

    def __post_init__(self) -> None:
        if not str(self.name).strip():
            raise ValueError("StructuredSourceSpec.name must not be empty")
        if self.url_pattern is not None and str(self.url_pattern):
            re.compile(str(self.url_pattern))
        object.__setattr__(self, "name", str(self.name))
        object.__setattr__(self, "probe_ir", dict(self.probe_ir))
        object.__setattr__(self, "identity_map", {str(k): str(v) for k, v in self.identity_map.items()})
        object.__setattr__(self, "field_map", {str(k): str(v) for k, v in self.field_map.items()})
        object.__setattr__(self, "task", str(self.task or "default"))
        object.__setattr__(self, "url_pattern", str(self.url_pattern) if self.url_pattern else None)

    @classmethod
    def json_ld_product(
        cls,
        name: str = "ld",
        *,
        sku_path: str = "sku",
        price_path: str = "offers.price",
        extra_fields: Optional[Dict[str, str]] = None,
        resolve_refs: bool = True,
        task: str = "default",
    ) -> "StructuredSourceSpec":
        """Create a `StructuredSourceSpec` targeting Schema.org `Product` JSON-LD blocks.

        Examples:
            >>> from oxide_parse.routing import StructuredSourceSpec
            >>> s = StructuredSourceSpec.json_ld_product(extra_fields={"currency": "offers.priceCurrency"})
            >>> sorted(s.field_map)
            ['currency', 'price', 'sku']
        """
        fmap = {"sku": sku_path, "price": price_path}
        if extra_fields:
            fmap.update({str(k): str(v) for k, v in extra_fields.items()})
        return cls(
            name=name,
            probe_ir=to_ir(T.json_ld("Product", resolve_refs=resolve_refs)),
            identity_map={"sku": sku_path},
            field_map=fmap,
            task=task,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Serialize this `StructuredSourceSpec` into a JSON-compatible dictionary.

        Examples:
            >>> from oxide_parse.routing import StructuredSourceSpec
            >>> StructuredSourceSpec.json_ld_product("ld").to_dict()["name"]
            'ld'
        """
        return {
            "name": self.name,
            "probe_ir": self.probe_ir,
            "identity_map": dict(self.identity_map),
            "field_map": dict(self.field_map),
            "task": self.task,
            "url_pattern": self.url_pattern,
        }

    @classmethod
    def from_dict(cls, raw: Union["StructuredSourceSpec", Mapping[str, Any]]) -> "StructuredSourceSpec":
        """Build a `StructuredSourceSpec` from an existing instance or mapping.

        Examples:
            >>> from oxide_parse.routing import StructuredSourceSpec
            >>> d = StructuredSourceSpec.json_ld_product("ld").to_dict()
            >>> StructuredSourceSpec.from_dict(d).name
            'ld'
        """
        if isinstance(raw, StructuredSourceSpec):
            return raw
        return cls(
            name=str(raw["name"]),
            probe_ir=dict(raw["probe_ir"]),
            identity_map=dict(raw.get("identity_map") or {}),
            field_map=dict(raw.get("field_map") or {}),
            task=str(raw.get("task", "default")),
            url_pattern=raw.get("url_pattern"),
        )


@dataclass(frozen=True)
class TemplateVariant:
    """Registered extraction template combining a variant name, `oxide_parse` schema/IR, and match rules.

    Examples:
        >>> from oxide_parse import T
        >>> from oxide_parse.routing import TemplateMatchSpec, TemplateVariant
        >>> v = TemplateVariant("card", {"price": T.css("main[data-sku] .price").text().int()}, TemplateMatchSpec(root_css="main[data-sku]"))
        >>> v.name, v.match.root_css
        ('card', 'main[data-sku]')
    """

    name: str
    ir: Dict[str, Any]
    match: TemplateMatchSpec
    contract: Optional["DataContract"] = None
    contract_version: int = 1
    adaptive_state: Optional[str] = None
    is_ir: bool = field(default=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not str(self.name).strip():
            raise ValueError("TemplateVariant.name must not be empty")
        match_obj = TemplateMatchSpec.from_dict(self.match)
        if self.is_ir or _looks_like_ir(self.ir):
            ir_doc = dict(self.ir)
        else:
            ir_doc = to_ir(self.ir)
        object.__setattr__(self, "name", str(self.name))
        object.__setattr__(self, "ir", ir_doc)
        object.__setattr__(self, "match", match_obj)
        object.__setattr__(self, "contract_version", int(self.contract_version))


@dataclass(frozen=True)
class RouteDecision:
    """Outcome of routing, extracting, validating, and cross-checking one HTML document.

    Examples:
        >>> from oxide_parse.routing import RouteDecision
        >>> d = RouteDecision(status="card", data={"sku": "42", "price": 70}, template="card", accepted=True)
        >>> d.as_tuple()
        ('card', {'sku': '42', 'price': 70})
    """

    status: str
    data: Optional[Any]
    template: Optional[str] = None
    accepted: bool = False
    matched_signals: Tuple[str, ...] = ()
    reasons: Tuple[str, ...] = ()
    repaired: bool = False
    repaired_ir: Optional[Dict[str, Any]] = None
    adaptive_state: Optional[str] = None

    def as_tuple(self) -> Tuple[str, Optional[Any]]:
        """Return `(status, data)` matching single-document router contract assertions.

        Examples:
            >>> from oxide_parse.routing import RouteDecision
            >>> RouteDecision("unknown", None).as_tuple()
            ('unknown', None)
        """
        return (self.status, self.data)


@dataclass(frozen=True)
class RouteItemResult:
    """Per-item outcome emitted by `TemplateRouter.route_items()` in source document order.

    Examples:
        >>> from oxide_parse.routing import RouteItemResult
        >>> r = RouteItemResult(index=0, status="card", template="card", data={"sku": "42"}, accepted=True)
        >>> r.status, r.accepted
        ('card', True)
    """

    index: int
    status: str
    template: Optional[str]
    data: Optional[Dict[str, Any]]
    accepted: bool
    matched_signals: Tuple[str, ...] = ()
    reasons: Tuple[str, ...] = ()


@dataclass(frozen=True)
class CatalogRouteResult:
    """Aggregated result of routing a mixed listing/catalog container item by item.

    Examples:
        >>> from oxide_parse.routing import CatalogRouteResult
        >>> cr = CatalogRouteResult(records=[{"sku": "1"}], items=(), ignored_count=1, invalid_count=0)
        >>> len(cr.records), cr.ignored_count
        (1, 1)
    """

    records: List[Dict[str, Any]]
    items: Tuple[RouteItemResult, ...]
    ignored_count: int
    invalid_count: int
    page_status: Optional[str] = None


@dataclass(frozen=True)
class VariantOnboardingResult:
    """Verification outcome of `SchemaRegistry.onboard_variant()` before publishing a new template.

    Examples:
        >>> from oxide_parse.routing import VariantOnboardingResult
        >>> res = VariantOnboardingResult(accepted=False, status="rejected", reasons=("overbroad selector",))
        >>> res.accepted, res.status
        (False, 'rejected')
    """

    accepted: bool
    status: str
    template: Optional[str] = None
    match: Optional[TemplateMatchSpec] = None
    ir: Optional[Dict[str, Any]] = None
    schema_version: Optional[int] = None
    attempts: int = 0
    reasons: Tuple[str, ...] = ()


def _looks_like_ir(obj: Any) -> bool:
    return isinstance(obj, Mapping) and (
        (len(obj) == 1 and next(iter(obj)) in ("pipe", "object", "list", "lit"))
        or (set(obj) == {"oxide_ir", "integrations", "schema"} and _looks_like_ir(obj["schema"]))
        or (set(obj) == {"defs", "schema"} and isinstance(obj["defs"], Mapping) and _looks_like_ir(obj["schema"]))
    )


def _contains_network_ops(ir_node: Any) -> bool:
    if isinstance(ir_node, Mapping):
        for k, v in ir_node.items():
            if k in ("follow", "paginate"):
                return True
            if _contains_network_ops(v):
                return True
    elif isinstance(ir_node, list):
        return any(_contains_network_ops(item) for item in ir_node)
    return False


def _has_adaptive_ops(ir_node: Any) -> bool:
    if isinstance(ir_node, Mapping):
        for k, v in ir_node.items():
            if k == "adaptive":
                return True
            if _has_adaptive_ops(v):
                return True
    elif isinstance(ir_node, list):
        return any(_has_adaptive_ops(item) for item in ir_node)
    return False


def _leading_css_from_ir(expr_node: Any) -> Optional[str]:
    if not isinstance(expr_node, Mapping):
        return None
    pipe = expr_node.get("pipe")
    if isinstance(pipe, list) and pipe:
        first = pipe[0]
        if isinstance(first, Mapping):
            call = first.get("call")
            if isinstance(call, Mapping) and isinstance(call.get("args"), list) and call["args"]:
                return _leading_css_from_ir(call["args"][0])
            if isinstance(first.get("css"), str) and first["css"].strip():
                return first["css"].strip()
            ad = first.get("adaptive")
            if isinstance(ad, Mapping) and isinstance(ad.get("css"), str) and ad["css"].strip():
                return ad["css"].strip()
    return None


def derive_match_spec_from_ir(ir: Dict[str, Any], *, task: str = "default") -> Optional[TemplateMatchSpec]:
    """Infer a best-effort `TemplateMatchSpec` directly from a compiled IR dictionary without running extraction.

    Examples:
        >>> from oxide_parse import T, to_ir
        >>> from oxide_parse.routing import derive_match_spec_from_ir
        >>> ir = to_ir({"price": T.css("td.val").text().int()})
        >>> derive_match_spec_from_ir(ir).required_css
        ('td.val',)
    """
    if not isinstance(ir, Mapping):
        return None
    for keys in ({"oxide_ir", "integrations", "schema"}, {"defs", "schema"}):
        if set(ir) == keys and isinstance(ir["schema"], dict):
            ir = ir["schema"]
    lead = _leading_css_from_ir(ir)
    if lead is not None:
        return TemplateMatchSpec(root_css=lead, max_roots=None, task=task)
    obj = ir.get("object")
    if isinstance(obj, Mapping):
        sels: List[str] = []
        seen = set()
        for sub in obj.values():
            sel = _leading_css_from_ir(sub)
            if sel and sel not in seen:
                seen.add(sel)
                sels.append(sel)
        if sels:
            return TemplateMatchSpec(required_css=tuple(sels), root_css=None, max_roots=None, task=task)
    return None


def _dot_get_strict(obj: Any, path: str) -> Tuple[bool, Any]:
    if not path:
        return True, obj
    cur = obj
    for seg in path.split("."):
        if not isinstance(cur, Mapping) or seg not in cur:
            return False, None
        cur = cur[seg]
    return True, cur


def _strip_empty_or_coerce(
    val: Any,
    field_name: str,
    fspec: Optional[Any],
    *,
    coerce_scalars: bool,
    ascii_digits_only: bool,
    max_int_digits: Optional[int],
) -> Tuple[Any, Optional[str]]:
    ftype = getattr(fspec, "type", "any") if fspec is not None else "any"
    is_scalar = fspec is None or ftype in _SCALAR_FIELD_TYPES
    if isinstance(val, list) and is_scalar:
        if len(val) == 0:
            return None, None
        if len(val) > 1:
            return None, f"field {field_name!r}: expected single value, got {len(val)}"
        val = val[0]

    if isinstance(val, str):
        s = val.strip()
        if s == "":
            return None, None
        if not coerce_scalars:
            return val, None
        if ftype == "int":
            if ascii_digits_only and not s.isascii():
                return None, f"field {field_name!r}: non-ASCII integer {val!r}"
            if not _INT_RE.match(s):
                return None, f"field {field_name!r}: invalid integer {val!r}"
            digits = s.lstrip("+-")
            f_max = getattr(fspec, "maximum", None) if fspec is not None else None
            if max_int_digits is not None and f_max is None and len(digits) > max_int_digits:
                return None, f"field {field_name!r}: integer exceeds {max_int_digits} digits"
            return int(s), None
        if ftype in ("decimal", "float", "price"):
            if ascii_digits_only and not s.isascii():
                return None, f"field {field_name!r}: non-ASCII number {val!r}"
            if not _FLOAT_RE.match(s):
                return None, f"field {field_name!r}: invalid number {val!r}"
            return float(s), None
        if ftype == "bool":
            low = s.lower()
            if low in ("true", "1", "yes"):
                return True, None
            if low in ("false", "0", "no"):
                return False, None
            return None, f"field {field_name!r}: invalid bool {val!r}"
        if ftype == "string":
            return s, None
        return s, None

    if ftype == "int" and coerce_scalars and isinstance(val, float) and not isinstance(val, bool):
        if val.is_integer():
            return int(val), None
    return val, None


def _normalize_record(
    raw: Any,
    contract: Optional["DataContract"],
    *,
    coerce_scalars: bool,
    ascii_digits_only: bool,
    max_int_digits: Optional[int],
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    if not isinstance(raw, Mapping):
        return None, [f"expected dict record, got {type(raw).__name__}"]
    out: Dict[str, Any] = {}
    errors: List[str] = []
    fields_map = contract.fields if contract is not None else {}
    for k, v in raw.items():
        ks = str(k)
        norm_v, err = _strip_empty_or_coerce(
            v,
            ks,
            fields_map.get(ks),
            coerce_scalars=coerce_scalars,
            ascii_digits_only=ascii_digits_only,
            max_int_digits=max_int_digits,
        )
        if err is not None:
            errors.append(err)
        out[ks] = norm_v
    return out, errors


def _partial_contract_for_fields(contract: Optional["DataContract"], present_keys: Iterable[str]) -> Optional["DataContract"]:
    if contract is None:
        return None
    from .resilience import DataContract

    pset = set(present_keys)
    sub_fields = {k: v for k, v in contract.fields.items() if k in pset}
    if not sub_fields:
        return None
    return DataContract(kind="object", fields=sub_fields, constraints=(), min_records=1, min_complete_ratio=None)


class TemplateRouter:
    """Single-probe multi-template HTML router with isolated extraction, cross-source reconciliation, and repair scope.

    Examples:
        >>> from oxide_parse import T
        >>> from oxide_parse.routing import TemplateMatchSpec, TemplateRouter, TemplateVariant
        >>> router = TemplateRouter([
        ...     TemplateVariant("card", {"price": T.css("main .price").text().int()}, TemplateMatchSpec(root_css="main[data-sku]")),
        ...     TemplateVariant("table", {"price": T.css("table td").text().int()}, TemplateMatchSpec(root_css="table[data-sku]")),
        ... ])
        >>> router.route('<table data-sku="42"><tr><td>70</td></tr></table>').as_tuple()
        ('table', {'price': 70})
    """

    def __init__(
        self,
        variants: Sequence[TemplateVariant] = (),
        *,
        structured_sources: Sequence[StructuredSourceSpec] = (),
        contract: Optional["DataContract"] = None,
        backend: str = "lite",
        classify_pages: bool = True,
        empty_ok_tasks: Sequence[str] = ("search",),
        identity_fields: Sequence[str] = ("sku",),
        reconcile_fields: Optional[Sequence[str]] = None,
        coerce_scalars: bool = True,
        ascii_digits_only: bool = True,
        max_int_digits: Optional[int] = 9,
    ) -> None:
        """Create a router compiling a shared structural probe over `variants` and `structured_sources`."""
        self.backend = backend
        self.contract = contract
        self.classify_pages = classify_pages
        self.empty_ok_tasks = tuple(str(t) for t in empty_ok_tasks)
        self.identity_fields = tuple(str(f) for f in identity_fields)
        self.reconcile_fields = tuple(str(f) for f in reconcile_fields) if reconcile_fields is not None else None
        self.coerce_scalars = coerce_scalars
        self.ascii_digits_only = ascii_digits_only
        self.max_int_digits = max_int_digits

        vmap: Dict[str, TemplateVariant] = {}
        for v in variants:
            if v.name in vmap:
                raise ValueError(f"duplicate TemplateVariant name: {v.name!r}")
            vmap[v.name] = v
        # Canonical name sort prevents registration order from ever affecting selection
        self._variants: Dict[str, TemplateVariant] = {k: vmap[k] for k in sorted(vmap)}

        smap: Dict[str, StructuredSourceSpec] = {}
        for s in structured_sources:
            if s.name in smap:
                raise ValueError(f"duplicate StructuredSourceSpec name: {s.name!r}")
            smap[s.name] = s
        self._structured: Dict[str, StructuredSourceSpec] = {k: smap[k] for k in sorted(smap)}

        self._probe_cache: Dict[
            Tuple[Optional[str], Tuple[str, ...], Tuple[str, ...]],
            Tuple[Plan, Dict[str, str], Dict[str, str]],
        ] = {}
        self._static_plans: Dict[str, Plan] = {}
        self._local_plans: Dict[str, Plan] = {}

    def _candidate_variants(self, *, url: str, task: Optional[str]) -> List[TemplateVariant]:
        out: List[TemplateVariant] = []
        for name in sorted(self._variants):
            v = self._variants[name]
            if task is not None and v.match.task not in ("default", task):
                continue
            if v.match.url_pattern and not re.search(v.match.url_pattern, url):
                continue
            out.append(v)
        return out

    def _candidate_structured(self, *, url: str, task: Optional[str]) -> List[StructuredSourceSpec]:
        out: List[StructuredSourceSpec] = []
        for name in sorted(self._structured):
            s = self._structured[name]
            if task is not None and s.task not in ("default", task):
                continue
            if s.url_pattern and not re.search(s.url_pattern, url):
                continue
            out.append(s)
        return out

    def _get_probe(
        self,
        variants: Sequence[TemplateVariant],
        structured: Sequence[StructuredSourceSpec],
        task: Optional[str],
    ) -> Tuple[Plan, Dict[str, str], Dict[str, str]]:
        key = (task, tuple(v.name for v in variants), tuple(s.name for s in structured))
        cached = self._probe_cache.get(key)
        if cached is not None:
            return cached

        css_to_slot: Dict[str, str] = {}
        probe_obj: Dict[str, Any] = {}

        def _reg_css(sel: Optional[str]) -> None:
            if sel and sel not in css_to_slot:
                slot = f"__css_{len(css_to_slot)}"
                css_to_slot[sel] = slot
                probe_obj[slot] = {"pipe": [{"css": sel}, "count"]}

        for v in variants:
            _reg_css(v.match.root_css)
            _reg_css(v.match.active_css)
            for s in v.match.required_css:
                _reg_css(s)
            for s in v.match.forbidden_css:
                _reg_css(s)

        str_to_slot: Dict[str, str] = {}
        for src in structured:
            slot = f"__str_{len(str_to_slot)}"
            str_to_slot[src.name] = slot
            probe_obj[slot] = src.probe_ir

        probe_ir = {"object": probe_obj} if probe_obj else {"lit": {}}
        plan = Plan.from_ir(probe_ir, backend=self.backend)
        entry = (plan, css_to_slot, str_to_slot)
        self._probe_cache[key] = entry
        return entry

    def _get_static_plan(self, var: TemplateVariant) -> Optional[Plan]:
        if var.adaptive_state is not None or _has_adaptive_ops(var.ir):
            return None
        cached = self._static_plans.get(var.name)
        if cached is None:
            cached = Plan.from_ir(var.ir, backend=self.backend)
            self._static_plans[var.name] = cached
        return cached

    def probe(self, html: str, *, url: str = "", task: Optional[str] = None) -> Dict[str, Any]:
        """Run a single compiled probe over `html` to classify matching DOM templates and structured sources.

        Examples:
            >>> from oxide_parse import T
            >>> from oxide_parse.routing import TemplateMatchSpec, TemplateRouter, TemplateVariant
            >>> r = TemplateRouter([TemplateVariant("t", {"x": T.css("p").text()}, TemplateMatchSpec(root_css="main"))])
            >>> [v.name for v in r.probe("<main><p>1</p></main>")["matched_variants"]]
            ['t']
        """
        c_vars = self._candidate_variants(url=url, task=task)
        c_strs = self._candidate_structured(url=url, task=task)
        probe_plan, css_to_slot, str_to_slot = self._get_probe(c_vars, c_strs, task)
        obs = probe_plan.extract(html)
        if not isinstance(obs, dict):
            obs = {}

        matched_variants: List[TemplateVariant] = []
        active_counts: Dict[str, int] = {}
        active_used: Dict[str, bool] = {}
        multiplicity_ambiguous: List[str] = []
        signals: List[str] = []

        for v in c_vars:
            forb_hit = any(int(obs.get(css_to_slot[s], 0) or 0) > 0 for s in v.match.forbidden_css)
            if forb_hit:
                continue
            req_missing = any(int(obs.get(css_to_slot[s], 0) or 0) == 0 for s in v.match.required_css)
            if req_missing:
                continue

            ac = int(obs.get(css_to_slot[v.match.active_css], 0) or 0) if v.match.active_css else 0
            active_counts[v.name] = ac
            active_used[v.name] = False

            if v.match.root_css is not None:
                rc = int(obs.get(css_to_slot[v.match.root_css], 0) or 0)
                if rc == 0:
                    continue
                in_bounds = rc >= v.match.min_roots and (v.match.max_roots is None or rc <= v.match.max_roots)
                if not in_bounds:
                    if (
                        v.match.active_css
                        and ac >= v.match.min_roots
                        and (v.match.max_roots is None or ac <= v.match.max_roots)
                    ):
                        active_used[v.name] = True
                        matched_variants.append(v)
                        signals.append(f"{v.name}:active={v.match.active_css}({ac})")
                    else:
                        multiplicity_ambiguous.append(f"{v.name}:root={v.match.root_css}({rc})")
                        signals.append(f"{v.name}:root={v.match.root_css}({rc})")
                    continue
                signals.append(f"{v.name}:root={v.match.root_css}({rc})")
            for req in v.match.required_css:
                signals.append(f"{v.name}:req={req}({int(obs.get(css_to_slot[req], 0) or 0)})")
            matched_variants.append(v)

        structured_raw = {src.name: obs.get(str_to_slot[src.name]) for src in c_strs}
        return {
            "matched_variants": matched_variants,
            "active_counts": active_counts,
            "active_used": active_used,
            "multiplicity_ambiguous": multiplicity_ambiguous,
            "signals": signals,
            "structured_candidates": c_strs,
            "structured_raw": structured_raw,
        }

    def route(
        self,
        html: str,
        *,
        url: str = "",
        task: Optional[str] = None,
        page: int = 1,
        expected: Optional[Mapping[str, Any]] = None,
        gate: Optional[str] = None,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validation_samples: Optional[Sequence[str]] = None,
    ) -> RouteDecision:
        """Recognize the active template, extract in isolation, reconcile structured sources, and validate output.

        Examples:
            >>> from oxide_parse import T
            >>> from oxide_parse.routing import TemplateMatchSpec, TemplateRouter, TemplateVariant
            >>> router = TemplateRouter([TemplateVariant("card", {"price": T.css("main .price").text().int()}, TemplateMatchSpec(root_css="main[data-sku]"))])
            >>> router.route("<h1>Verify you are human</h1>").status
            'unknown'
        """
        return self._route_impl(
            html,
            url=url,
            task=task,
            page=page,
            expected=expected,
            gate=gate,
            meta=meta,
            fetch=fetch,
            repair=repair,
            repair_batch=repair_batch,
            validation_samples=validation_samples,
            use_classifier=self.classify_pages,
        )

    def _route_impl(
        self,
        html: str,
        *,
        url: str = "",
        task: Optional[str] = None,
        page: int = 1,
        expected: Optional[Mapping[str, Any]] = None,
        gate: Optional[str] = None,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validation_samples: Optional[Sequence[str]] = None,
        use_classifier: bool = True,
    ) -> RouteDecision:
        from .resilience import _invalid_holdout, classify_document, evaluate_contract

        if gate is not None:
            return RouteDecision(
                status=gate,
                data=None,
                accepted=False,
                reasons=(f"upstream gate: {gate}",),
            )

        if use_classifier:
            pcls = classify_document(html)
            if not pcls.is_valid_sample:
                return RouteDecision(
                    status=pcls.kind,
                    data=None,
                    accepted=False,
                    matched_signals=pcls.signals,
                    reasons=(pcls.reason,),
                )
            if pcls.kind == "empty_results":
                if (task or "") in self.empty_ok_tasks and page == 1:
                    return RouteDecision(
                        status="empty_results",
                        data=[],
                        template=None,
                        accepted=True,
                        matched_signals=pcls.signals,
                    )
                return RouteDecision(
                    status="empty_results",
                    data=None,
                    accepted=False,
                    matched_signals=pcls.signals,
                    reasons=("empty_results is allowed only on page 1 of configured tasks",),
                )

        p_out = self.probe(html, url=url, task=task)
        signals = list(p_out["signals"])
        if p_out["multiplicity_ambiguous"]:
            return RouteDecision(
                status="ambiguous",
                data=None,
                accepted=False,
                matched_signals=tuple(signals),
                reasons=tuple(p_out["multiplicity_ambiguous"]),
            )

        dom_hits: List[TemplateVariant] = list(p_out["matched_variants"])
        if len(dom_hits) > 1:
            active_counts = p_out["active_counts"]
            active_ok = [
                v
                for v in dom_hits
                if v.match.active_css
                and active_counts.get(v.name, 0) >= v.match.min_roots
                and (v.match.max_roots is None or active_counts.get(v.name, 0) <= v.match.max_roots)
            ]
            inactive_others = all(
                v.match.active_css is not None and active_counts.get(v.name, 0) == 0
                for v in dom_hits
                if v not in active_ok
            )
            if len(active_ok) == 1 and inactive_others:
                dom_hits = active_ok
                signals.append(f"{active_ok[0].name}:active_disambiguated={active_ok[0].match.active_css}")
            else:
                return RouteDecision(
                    status="ambiguous",
                    data=None,
                    accepted=False,
                    matched_signals=tuple(signals),
                    reasons=(f"multiple DOM templates matched: {[v.name for v in dom_hits]}",),
                )

        def _filter_structured(exp_ids: Dict[str, Any]) -> Tuple[Optional[str], List[Tuple[StructuredSourceSpec, Dict[str, Any]]]]:
            hits: List[Tuple[StructuredSourceSpec, Dict[str, Any]]] = []
            for src in p_out["structured_candidates"]:
                raw_val = p_out["structured_raw"].get(src.name)
                if isinstance(raw_val, Mapping):
                    cand_list = [dict(raw_val)]
                elif isinstance(raw_val, list):
                    cand_list = [dict(it) for it in raw_val if isinstance(it, Mapping)]
                else:
                    cand_list = []

                matching: List[Dict[str, Any]] = []
                if exp_ids:
                    for item in cand_list:
                        ok = True
                        for id_k, exp_v in exp_ids.items():
                            path = src.identity_map.get(id_k, id_k)
                            found_path, got_v = _dot_get_strict(item, path)
                            if not found_path or got_v is None or str(got_v).strip() != str(exp_v).strip():
                                ok = False
                                break
                        if ok:
                            matching.append(item)
                else:
                    for item in cand_list:
                        ok = True
                        for id_k, path in src.identity_map.items():
                            found_path, got_v = _dot_get_strict(item, path)
                            if not found_path or got_v is None:
                                ok = False
                                break
                        if ok:
                            matching.append(item)

                if len(matching) > 1:
                    return f"multiple structured items matched in {src.name!r}", []
                if len(matching) == 1:
                    hits.append((src, matching[0]))
            return None, hits

        exp_ids_ext = {k: expected[k] for k in self.identity_fields if expected and k in expected}
        struct_hits: List[Tuple[StructuredSourceSpec, Dict[str, Any]]] = []
        if len(dom_hits) == 0 or exp_ids_ext:
            struct_err, struct_hits = _filter_structured(exp_ids_ext)
            if struct_err is not None:
                return RouteDecision(
                    status="ambiguous",
                    data=None,
                    accepted=False,
                    matched_signals=tuple(signals),
                    reasons=(struct_err,),
                )

        if len(dom_hits) == 0 and len(struct_hits) > 1:
            return RouteDecision(
                status="ambiguous",
                data=None,
                accepted=False,
                matched_signals=tuple(signals),
                reasons=(f"multiple structured sources matched: {[s.name for s, _ in struct_hits]}",),
            )

        if len(dom_hits) == 0 and len(struct_hits) == 0:
            return RouteDecision(
                status="unknown",
                data=None,
                accepted=False,
                matched_signals=tuple(signals),
                reasons=("no positive template or structured features matched",),
            )

        dom_var: Optional[TemplateVariant] = dom_hits[0] if dom_hits else None
        dom_rec: Optional[Dict[str, Any]] = None
        was_repaired = False
        repaired_ir: Optional[Dict[str, Any]] = None
        final_adaptive_state: Optional[str] = dom_var.adaptive_state if dom_var is not None else None

        def reconcile(
            dom_rec: Optional[Dict[str, Any]],
            struct_hits: List[Tuple[StructuredSourceSpec, Dict[str, Any]]],
            signals: List[str],
        ) -> RouteDecision:
            if dom_rec is not None and not exp_ids_ext:
                dom_ids = {k: dom_rec[k] for k in self.identity_fields if dom_rec.get(k) is not None}
                error, struct_hits = _filter_structured(dom_ids)
                if error is not None:
                    return RouteDecision(
                        status="ambiguous", data=None, accepted=False,
                        matched_signals=tuple(signals), reasons=(error,),
                    )

            struct_recs: List[Tuple[StructuredSourceSpec, Dict[str, Any]]] = []
            eff_struct_contract = (dom_var.contract if dom_var is not None else None) or self.contract
            for src, s_obj in struct_hits:
                mapped: Dict[str, Any] = {}
                for out_k, path in src.field_map.items():
                    ok_path, path_val = _dot_get_strict(s_obj, path)
                    if not ok_path:
                        return RouteDecision(
                            status="invalid",
                            data=None,
                            accepted=False,
                            matched_signals=tuple(signals),
                            reasons=(f"invalid structured path {path!r} in {src.name!r}",),
                        )
                    mapped[out_k] = path_val
                s_rec, s_errs = _normalize_record(
                    mapped,
                    eff_struct_contract,
                    coerce_scalars=self.coerce_scalars,
                    ascii_digits_only=self.ascii_digits_only,
                    max_int_digits=self.max_int_digits,
                )
                if s_errs or s_rec is None:
                    return RouteDecision(
                        status="invalid",
                        data=None,
                        accepted=False,
                        matched_signals=tuple(signals),
                        reasons=tuple(s_errs or ["structured normalization failed"]),
                    )
                if expected:
                    for ek, ev in expected.items():
                        if ek in s_rec:
                            got_v = s_rec.get(ek)
                            if got_v is None or str(got_v).strip() != str(ev).strip():
                                return RouteDecision(
                                    status="invalid",
                                    data=None,
                                    accepted=False,
                                    matched_signals=tuple(signals),
                                    reasons=(f"structured {src.name!r} expected {ek}={ev!r}, got {got_v!r}",),
                                )
                check_contract = (
                    eff_struct_contract
                    if dom_rec is None
                    else _partial_contract_for_fields(eff_struct_contract, s_rec.keys())
                )
                if check_contract is not None:
                    screp = evaluate_contract(check_contract, s_rec)
                    if not screp.passed:
                        return RouteDecision(
                            status="invalid",
                            data=None,
                            accepted=False,
                            matched_signals=tuple(signals),
                            reasons=screp.reasons,
                        )
                signals.append(f"{src.name}:structured(1)")
                struct_recs.append((src, s_rec))

            if dom_rec is not None and dom_var is not None:
                merged = dict(dom_rec)
                for src, s_rec in struct_recs:
                    cmp_keys = (
                        set(self.reconcile_fields)
                        if self.reconcile_fields is not None
                        else (set(merged.keys()) & set(s_rec.keys()))
                    )
                    for ck in sorted(cmp_keys):
                        dv = merged.get(ck)
                        sv = s_rec.get(ck)
                        if dv is not None and sv is not None and dv != sv:
                            return RouteDecision(
                                status="conflict",
                                data=None,
                                accepted=False,
                                matched_signals=tuple(signals),
                                reasons=(f"conflict on {ck!r}: {dom_var.name}={dv!r} vs {src.name}={sv!r}",),
                            )
                    for sk, sv in s_rec.items():
                        if merged.get(sk) is None and sv is not None:
                            merged[sk] = sv
                return RouteDecision(
                    status=dom_var.name,
                    data=merged,
                    template=dom_var.name,
                    accepted=True,
                    matched_signals=tuple(signals),
                    repaired=was_repaired,
                    repaired_ir=repaired_ir,
                    adaptive_state=final_adaptive_state,
                )

            src0, s_rec0 = struct_recs[0]
            return RouteDecision(
                status=src0.name,
                data=s_rec0,
                template=src0.name,
                accepted=True,
                matched_signals=tuple(signals),
            )

        if dom_var is not None:
            eff_contract = dom_var.contract or self.contract
            replay = _FetchReplay(fetch)

            iso_plan = self._get_static_plan(dom_var)
            if iso_plan is None:
                iso_plan = Plan.from_ir(
                    dom_var.ir,
                    backend=self.backend,
                    adaptive_store=None,
                    adaptive_state=dom_var.adaptive_state,
                )

            # A local projection must never substitute dummy responses for follow/paginate.
            # A field depending on a response can only be compared in the final pass.
            fields = dom_var.ir.get("object")
            has_sources = any(p_out["structured_raw"].values())
            if has_sources and isinstance(fields, Mapping) and _contains_network_ops(fields):
                local = {k: v for k, v in fields.items() if not _contains_network_ops(v)}
                deferred_ids = set(self.identity_fields).intersection(fields.keys() - local.keys())
                if local and deferred_ids.issubset(exp_ids_ext):
                    local_plan = self._local_plans.get(dom_var.name)
                    if local_plan is None:
                        local_plan = Plan.from_ir(
                            {"object": local}, backend=self.backend, adaptive_state=dom_var.adaptive_state,
                        )
                        if not _has_adaptive_ops(local) and dom_var.adaptive_state is None:
                            self._local_plans[dom_var.name] = local_plan
                    preview = local_plan.extract_detailed(html, meta=meta)
                    row, errors = _normalize_record(
                        preview.data, eff_contract, coerce_scalars=self.coerce_scalars,
                        ascii_digits_only=self.ascii_digits_only, max_int_digits=self.max_int_digits,
                    )
                    if row is not None:
                        if errors and not preview.misses:
                            return RouteDecision(status="invalid", data=None, accepted=False, reasons=tuple(errors))
                        for key, value in exp_ids_ext.items():
                            if key in row and row[key] is not None and str(row[key]).strip() != str(value).strip():
                                return RouteDecision(
                                    status="invalid", data=None, accepted=False,
                                    reasons=(f"expected {key}={value!r}, got {row[key]!r}",),
                                )
                        checked = reconcile(row, struct_hits, list(signals))
                        if not checked.accepted:
                            return checked

            det = iso_plan.extract_detailed(html, meta=meta, fetch=replay.pass_fetcher())
            active_plan = iso_plan

            if det.misses and (repair is not None or repair_batch is not None):
                if use_classifier and validation_samples:
                    rejection = _invalid_holdout(validation_samples)
                    if rejection:
                        return RouteDecision(
                            status="invalid", data=None, accepted=False, matched_signals=tuple(signals), reasons=(rejection,),
                        )

                # Local-only plans already have their preview in det.
                if has_sources:
                    partial, _ = _normalize_record(
                        det.data, eff_contract, coerce_scalars=self.coerce_scalars,
                        ascii_digits_only=self.ascii_digits_only, max_int_digits=self.max_int_digits,
                    )
                    if partial is not None:
                        checked = reconcile(partial, struct_hits, list(signals))
                        if not checked.accepted:
                            return checked
                rr = iso_plan.extract_or_repair(
                    html,
                    repair=repair,
                    repair_batch=repair_batch,
                    meta=meta,
                    fetch=replay.pass_fetcher(),
                    protect_fingerprints=False,
                    on_reject="null",
                )
                if not rr.repaired:
                    return RouteDecision(
                        status="invalid",
                        data=None,
                        accepted=False,
                        matched_signals=tuple(signals),
                        reasons=("repair declined or failed to produce selectors",),
                    )
                cand_plan = rr.plan
                # Validate repaired plan on source + any holdout validation_samples with strict normalization & contract
                for s_idx, s_doc in enumerate((html, *(validation_samples or ())) ):
                    s_det = cand_plan.extract_detailed(s_doc, meta=meta, fetch=replay.pass_fetcher() if s_idx == 0 else fetch)
                    s_rec, s_norm_errs = _normalize_record(
                        s_det.data,
                        eff_contract,
                        coerce_scalars=self.coerce_scalars,
                        ascii_digits_only=self.ascii_digits_only,
                        max_int_digits=self.max_int_digits,
                    )
                    if s_norm_errs or s_rec is None or s_det.misses or s_det.errors:
                        return RouteDecision(
                            status="invalid",
                            data=None,
                            accepted=False,
                            matched_signals=tuple(signals),
                            reasons=tuple(s_norm_errs or [f"repaired candidate invalid on sample {s_idx}"]),
                        )
                    if eff_contract is not None:
                        s_crep = evaluate_contract(eff_contract, Detailed(s_rec, s_det.errors, s_det.misses, {}))
                        if not s_crep.passed:
                            return RouteDecision(
                                status="invalid",
                                data=None,
                                accepted=False,
                                matched_signals=tuple(signals),
                                reasons=s_crep.reasons,
                            )
                    if s_idx == 0:
                        det = s_det
                was_repaired = True
                active_plan = cand_plan
                repaired_ir = dict(cand_plan.ir)

            dom_rec, norm_errs = _normalize_record(
                det.data,
                eff_contract,
                coerce_scalars=self.coerce_scalars,
                ascii_digits_only=self.ascii_digits_only,
                max_int_digits=self.max_int_digits,
            )
            if norm_errs or dom_rec is None:
                return RouteDecision(
                    status="invalid",
                    data=None,
                    accepted=False,
                    matched_signals=tuple(signals),
                    reasons=tuple(norm_errs or ["DOM extraction did not return a dict object"]),
                )

            if expected:
                for ek, ev in expected.items():
                    got_v = dom_rec.get(ek)
                    if got_v is None or str(got_v).strip() != str(ev).strip():
                        return RouteDecision(
                            status="invalid",
                            data=None,
                            accepted=False,
                            matched_signals=tuple(signals),
                            reasons=(f"expected {ek}={ev!r}, got {got_v!r}",),
                        )

            if det.misses and repair is None and repair_batch is None:
                return RouteDecision(
                    status="invalid",
                    data=None,
                    accepted=False,
                    matched_signals=tuple(signals),
                    reasons=(f"unresolved adaptive miss for {[m['key'] for m in det.misses]}",),
                )

            if eff_contract is not None:
                crep = evaluate_contract(eff_contract, Detailed(dom_rec, det.errors, det.misses, {}))
                if not crep.passed:
                    return RouteDecision(
                        status="invalid",
                        data=None,
                        accepted=False,
                        matched_signals=tuple(signals),
                        reasons=crep.reasons,
                    )

            if _has_adaptive_ops(repaired_ir or dom_var.ir):
                final_adaptive_state = active_plan.export_adaptive_store()

        return reconcile(dom_rec, struct_hits, signals)

    def route_items(
        self,
        html: str,
        *,
        item_css: str,
        url: str = "",
        task: Optional[str] = None,
        expected: Optional[Mapping[str, Any]] = None,
        fragment: Optional[str] = None,
    ) -> CatalogRouteResult:
        """Route each matched catalog/listing container independently, keeping order and skipping `unknown` blocks.

        Examples:
            >>> from oxide_parse import T
            >>> from oxide_parse.routing import TemplateMatchSpec, TemplateRouter, TemplateVariant
            >>> r = TemplateRouter([
            ...     TemplateVariant("card", {"sku": T.css("main").attr("data-sku")}, TemplateMatchSpec(root_css="main[data-sku]")),
            ...     TemplateVariant("table", {"sku": T.css("table").attr("data-sku")}, TemplateMatchSpec(root_css="table[data-sku]")),
            ... ])
            >>> cat = r.route_items('<div><main data-sku="1"></main><aside class="ad">Ad</aside><table data-sku="2"></table></div>', item_css="div > *")
            >>> cat.records, cat.ignored_count
            ([{'sku': '1'}, {'sku': '2'}], 1)
        """
        if self.classify_pages:
            from .resilience import classify_document

            page_class = classify_document(html)
            if not page_class.allow_fingerprint_update:
                return CatalogRouteResult([], (), 0, 0, page_status=page_class.kind)

        frag_meta = {"fragment": fragment} if fragment else None
        splitter = Plan.from_ir(to_ir(T.css(item_css).map(T.html())), backend=self.backend)
        frags = splitter.extract(html, meta=frag_meta) or []
        items: List[RouteItemResult] = []
        records: List[Dict[str, Any]] = []
        ignored = 0
        invalid = 0
        for idx, frag_html in enumerate(frags):
            dec = self._route_impl(
                str(frag_html),
                url=url,
                task=task,
                expected=expected,
                meta=frag_meta,
                use_classifier=False,
            )
            rec = dict(dec.data) if dec.accepted and isinstance(dec.data, Mapping) else None
            if dec.accepted and rec is not None:
                records.append(rec)
            elif dec.status == "unknown":
                ignored += 1
            else:
                invalid += 1
            items.append(
                RouteItemResult(
                    index=idx,
                    status=dec.status,
                    template=dec.template,
                    data=rec,
                    accepted=dec.accepted,
                    matched_signals=dec.matched_signals,
                    reasons=dec.reasons,
                )
            )
        return CatalogRouteResult(
            records=records,
            items=tuple(items),
            ignored_count=ignored,
            invalid_count=invalid,
        )
