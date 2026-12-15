"""Zero-IO resilience primitives: data contracts, page classification, schema registry, drift detection, and mutations.

Provides application-layer safeguards on top of `oxide_parse` plans without embedding network IO or live LLM calls:
- `DataContract` / `evaluate_contract`: field types, conditional requirements, per-record completeness, unique keys, and AST constraints;
- `classify_document` / `template_fingerprint`: separate real content from auth walls, bot challenges, shells, and empty pages;
- `generate_schema` / `SmartPlan`: multi-sample generation with holdout validation and isolated post-repair verification;
- `SchemaRegistry` / `compare_schemas`: versioned `(domain, template)` schema + fingerprint storage with atomic publish and rollback;
- `DriftDetector`: monitor coverage, count, and numeric drift against baseline batches;
- `mutate_html`: deterministic DOM mutations for resilience regression suites.

Examples:
    >>> from oxide_parse.resilience import DataContract, FieldSpec, evaluate_contract
    >>> contract = DataContract(fields={"title": FieldSpec(type="string", required=True), "price": FieldSpec(type="decimal", required=True, minimum=0)})
    >>> rep = evaluate_contract(contract, [{"title": "Book", "price": 12.5}])
    >>> rep.passed, rep.complete_record_ratio
    (True, 1.0)
"""
from __future__ import annotations

import ast
from dataclasses import asdict, dataclass, field, fields as dataclass_fields
import hashlib
from html import escape as _html_escape, unescape as _html_unescape
from html.parser import HTMLParser
from itertools import islice
import json
import os
import pathlib
import re
import statistics
import threading
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Literal, Mapping, Optional, Sequence, Tuple, Union
from urllib.parse import urlsplit

from .migrate import _is_populated_value, _validate_ir_for_crawl4ai
from .plan import Detailed, OxideParseError, Plan, _FetchReplay, compile as _compile_plan, decode_html, validate_ir

if TYPE_CHECKING:
    from .routing import (
        CatalogRouteResult,
        RouteDecision,
        RouteItemResult,
        StructuredSourceSpec,
        TemplateMatchSpec,
        TemplateRouteError,
        TemplateRouter,
        TemplateVariant,
        VariantOnboardingResult,
    )

__all__ = [
    "FieldSpec",
    "DataContract",
    "ContractReport",
    "ContractViolationError",
    "DiagnosticReport",
    "evaluate_contract",
    "PageClassification",
    "browser_visibility_script",
    "classify_document",
    "template_fingerprint",
    "compare_schemas",
    "GenerationResult",
    "generate_schema",
    "SmartPlan",
    "SchemaVersionMeta",
    "SchemaRegistry",
    "TemplateRouteError",
    "TemplateMatchSpec",
    "StructuredSourceSpec",
    "TemplateVariant",
    "RouteDecision",
    "RouteItemResult",
    "CatalogRouteResult",
    "VariantOnboardingResult",
    "TemplateRouter",
    "derive_match_spec_from_ir",
    "DriftReport",
    "DriftDetector",
    "mutate_html",
]

_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"})


def _scalar_value(v: Any) -> Any:
    if isinstance(v, dict) and "amount" in v:
        return v["amount"]
    return v


def _safe_num_cmp(op: ast.cmpop, left: Any, right: Any) -> bool:
    left_v = _scalar_value(left)
    right_v = _scalar_value(right)
    if isinstance(op, ast.Eq):
        return left_v == right_v
    if isinstance(op, ast.NotEq):
        return left_v != right_v
    if isinstance(op, ast.Is):
        return left_v is right_v
    if isinstance(op, ast.IsNot):
        return left_v is not right_v
    if isinstance(op, ast.In):
        return left_v in right_v if right_v is not None else False
    if isinstance(op, ast.NotIn):
        return left_v not in right_v if right_v is not None else False
    if left_v is None or right_v is None:
        return False
    try:
        if isinstance(op, ast.Lt):
            return bool(left_v < right_v)
        if isinstance(op, ast.LtE):
            return bool(left_v <= right_v)
        if isinstance(op, ast.Gt):
            return bool(left_v > right_v)
        if isinstance(op, ast.GtE):
            return bool(left_v >= right_v)
    except TypeError:
        return False
    raise ValueError(f"unsupported comparison operator: {type(op).__name__}")


def _eval_ast_node(node: ast.AST, env: Dict[str, Any]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        if node.id == "null":
            return None
        if node.id == "true":
            return True
        if node.id == "false":
            return False
        if node.id in env:
            return env[node.id]
        return None
    if isinstance(node, ast.Subscript):
        container = _eval_ast_node(node.value, env)
        idx = _eval_ast_node(node.slice, env)
        if container is None:
            return None
        try:
            return container[idx]
        except (KeyError, IndexError, TypeError):
            return None
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            for val_node in node.values:
                if not bool(_eval_ast_node(val_node, env)):
                    return False
            return True
        if isinstance(node.op, ast.Or):
            for val_node in node.values:
                if bool(_eval_ast_node(val_node, env)):
                    return True
            return False
    if isinstance(node, ast.UnaryOp):
        operand = _eval_ast_node(node.operand, env)
        if isinstance(node.op, ast.Not):
            return not bool(operand)
        if operand is None:
            return None
        if isinstance(node.op, ast.UAdd):
            return +_scalar_value(operand)
        if isinstance(node.op, ast.USub):
            return -_scalar_value(operand)
    if isinstance(node, ast.BinOp):
        lv = _scalar_value(_eval_ast_node(node.left, env))
        rv = _scalar_value(_eval_ast_node(node.right, env))
        if lv is None or rv is None:
            return None
        if isinstance(node.op, ast.Add):
            return lv + rv
        if isinstance(node.op, ast.Sub):
            return lv - rv
        if isinstance(node.op, ast.Mult):
            return lv * rv
        if isinstance(node.op, ast.Div):
            return lv / rv if rv != 0 else None
    if isinstance(node, ast.Compare):
        left = _eval_ast_node(node.left, env)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval_ast_node(comp, env)
            if not _safe_num_cmp(op, left, right):
                return False
            left = right
        return True
    raise ValueError(f"disallowed AST node in DataContract constraint: {type(node).__name__}")


def _eval_safe_constraint(expr_str: str, record: Dict[str, Any]) -> bool:
    tree = ast.parse(expr_str, mode="eval")
    return bool(_eval_ast_node(tree, record))


@dataclass(frozen=True)
class FieldSpec:
    """Validation and coverage specification for one extracted field.

    Examples:
        >>> from oxide_parse.resilience import FieldSpec
        >>> fs = FieldSpec(type="decimal", required=True, minimum=0.0, min_coverage=0.95)
        >>> fs.type, fs.min_coverage
        ('decimal', 0.95)
    """

    type: Literal["string", "decimal", "float", "price", "int", "bool", "url", "any"] = "any"
    required: bool = False
    required_if: Optional[Dict[str, Any]] = None
    min_length: Optional[int] = None
    max_length: Optional[int] = None
    minimum: Optional[float] = None
    maximum: Optional[float] = None
    pattern: Optional[str] = None
    unique: bool = False
    min_coverage: Optional[float] = None


@dataclass(frozen=True)
class DataContract:
    """Consumer-owned quality contract evaluated independently of LLM schema generation.

    Examples:
        >>> from oxide_parse.resilience import DataContract
        >>> dc = DataContract.from_dict({"type": "list", "fields": {"price": {"type": "decimal", "required": True, "minimum": 0}}})
        >>> dc.fields["price"].required
        True
    """

    kind: Literal["list", "object"] = "list"
    fields: Dict[str, FieldSpec] = field(default_factory=dict)
    constraints: Tuple[str, ...] = ()
    min_records: int = 1
    unique_key: Optional[Tuple[str, ...]] = None
    min_complete_ratio: Optional[float] = None

    @classmethod
    def from_dict(cls, spec: Dict[str, Any]) -> "DataContract":
        """Build a `DataContract` from a plain dict/YAML/JSON mapping.

        Examples:
            >>> from oxide_parse.resilience import DataContract
            >>> dc = DataContract.from_dict({"fields": {"title": {"type": "string", "min_length": 2}}, "constraints": ["title != null"]})
            >>> dc.fields["title"].min_length
            2
        """
        raw_top = spec.get("contract")
        raw: Dict[str, Any] = raw_top if isinstance(raw_top, dict) else spec
        kind_raw = str(raw.get("type", "list")).lower()
        kind: Literal["list", "object"] = "object" if kind_raw == "object" else "list"
        fields_out: Dict[str, FieldSpec] = {}
        for name, cfg in (raw.get("fields") or {}).items():
            if not isinstance(cfg, dict):
                raise ValueError(f"DataContract field {name!r} spec must be a dict")
            fields_out[str(name)] = FieldSpec(
                type=cfg.get("type", "any"),
                required=bool(cfg.get("required", False)),
                required_if=cfg.get("required_if"),
                min_length=cfg.get("min_length"),
                max_length=cfg.get("max_length"),
                minimum=cfg.get("minimum"),
                maximum=cfg.get("maximum"),
                pattern=cfg.get("pattern"),
                unique=bool(cfg.get("unique", False)),
                min_coverage=cfg.get("min_coverage"),
            )
        ukey_raw = raw.get("unique_key")
        ukey = tuple(str(x) for x in ukey_raw) if isinstance(ukey_raw, (list, tuple)) and ukey_raw else None
        constraints = tuple(str(c) for c in (raw.get("constraints") or ()))
        return cls(
            kind=kind,
            fields=fields_out,
            constraints=constraints,
            min_records=int(raw.get("min_records", 1)),
            unique_key=ukey,
            min_complete_ratio=raw.get("min_complete_ratio"),
        )


@dataclass(frozen=True)
class ContractReport:
    """Structured evaluation report of a `DataContract` run.

    Examples:
        >>> from oxide_parse.resilience import DataContract, FieldSpec, evaluate_contract
        >>> rep = evaluate_contract(DataContract(fields={"x": FieldSpec(required=True)}), [{"x": "ok"}])
        >>> rep.passed
        True
    """

    passed: bool
    total_records: int
    applicable_records: int
    complete_records: int
    complete_record_ratio: float
    coverage_by_field: Dict[str, Optional[float]]
    validity_by_field: Dict[str, Optional[float]]
    discovery_recall: Optional[float]
    extraction_precision: Optional[float]
    silent_error_rate: Optional[float]
    skipped_records: int
    skip_reasons: Tuple[str, ...]
    detection_completeness: Literal["measured", "unknown"]
    reasons: Tuple[str, ...]
    field_issues: Tuple[Dict[str, Any], ...]
    duplicate_keys: Tuple[Any, ...]


class ContractViolationError(ValueError):
    """Raised when extracted output or a repair candidate violates `DataContract` under `on_violation='raise'`.

    Examples:
        >>> from oxide_parse.resilience import ContractViolationError
        >>> err = ContractViolationError("price exceeded maximum")
        >>> str(err)
        'price exceeded maximum'
    """

    def __init__(
        self,
        message: str,
        *,
        report: Optional[ContractReport] = None,
        detailed: Optional[Detailed] = None,
    ) -> None:
        super().__init__(message)
        self.report = report
        self.detailed = detailed


def _check_field_value(spec: FieldSpec, val: Any) -> Optional[str]:
    if spec.type == "string":
        if not isinstance(val, str):
            return f"expected string, got {type(val).__name__}"
        if spec.min_length is not None and len(val) < spec.min_length:
            return f"length {len(val)} < min_length {spec.min_length}"
        if spec.max_length is not None and len(val) > spec.max_length:
            return f"length {len(val)} > max_length {spec.max_length}"
    elif spec.type in ("decimal", "float", "price"):
        num = val["amount"] if isinstance(val, dict) and "amount" in val else val
        if isinstance(num, bool) or not isinstance(num, (int, float)):
            return f"expected decimal/number, got {type(val).__name__}"
        if spec.minimum is not None and num < spec.minimum:
            return f"value {num} < minimum {spec.minimum}"
        if spec.maximum is not None and num > spec.maximum:
            return f"value {num} > maximum {spec.maximum}"
    elif spec.type == "int":
        if isinstance(val, bool) or not isinstance(val, int):
            return f"expected int, got {type(val).__name__}"
        if spec.minimum is not None and val < spec.minimum:
            return f"value {val} < minimum {spec.minimum}"
        if spec.maximum is not None and val > spec.maximum:
            return f"value {val} > maximum {spec.maximum}"
    elif spec.type == "bool":
        if not isinstance(val, bool):
            return f"expected bool, got {type(val).__name__}"
    elif spec.type == "url":
        if not isinstance(val, str):
            return f"expected url str, got {type(val).__name__}"
        p = urlsplit(val.strip())
        if p.scheme.lower() not in ("http", "https") or not p.netloc:
            return f"invalid http(s) url {val!r}"
    if spec.pattern is not None:
        if not isinstance(val, str) or re.search(spec.pattern, val) is None:
            return f"value {val!r} failed pattern {spec.pattern!r}"
    return None


def _is_field_applicable(spec: FieldSpec, rec: Dict[str, Any]) -> bool:
    if not spec.required_if:
        return True
    for dep_key, expected_val in spec.required_if.items():
        if rec.get(dep_key) != expected_val:
            return False
    return True


def evaluate_contract(
    contract: DataContract,
    result: Any,
    *,
    list_field: Optional[str] = None,
    expected_count: Optional[int] = None,
    expected_records: Optional[Sequence[Dict[str, Any]]] = None,
    id_key: str = "id",
) -> ContractReport:
    """Evaluate extracted records (or `Detailed`) against a `DataContract`.

    Preserves `0`, `0.0`, and `False` as valid populated values, returns `None` for zero-denominator metrics, surfaces
    records dropped by `on_error="skip"` when a `Detailed` object is passed, and measures recall/precision when ground
    truth (`expected_count` / `expected_records`) is supplied.

    Examples:
        >>> from oxide_parse.resilience import DataContract, FieldSpec, evaluate_contract
        >>> dc = DataContract(fields={"price": FieldSpec(type="decimal", required=True, min_coverage=0.95)})
        >>> rep = evaluate_contract(dc, [{"price": 100}] + [{}] * 99)
        >>> rep.passed, round(rep.coverage_by_field["price"] or 0.0, 2)
        (False, 0.01)
    """
    skipped_records = 0
    skip_reasons: List[str] = []
    data = result
    if isinstance(result, Detailed):
        data = result.data
        skipped_records = len(result.errors)
        skip_reasons = [str(e.get("message", "")) for e in result.errors]

    if isinstance(data, dict) and list_field is not None:
        data = data.get(list_field)
    elif contract.kind == "list" and isinstance(data, dict):
        list_vals = [v for v in data.values() if isinstance(v, list)]
        if len(list_vals) == 1:
            data = list_vals[0]

    records: List[Dict[str, Any]]
    if data is None:
        records = []
    elif isinstance(data, list):
        records = [r if isinstance(r, dict) else {"value": r} for r in data]
    elif isinstance(data, dict):
        records = [data]
    else:
        records = [{"value": data}]

    total_records = len(records)
    raw_total = total_records + skipped_records
    reasons: List[str] = []
    issues: List[Dict[str, Any]] = []
    coverage_by_field: Dict[str, Optional[float]] = {}
    validity_by_field: Dict[str, Optional[float]] = {}
    duplicates: List[Any] = []

    if contract.kind == "list" and total_records < contract.min_records and expected_count != 0:
        reasons.append(f"extracted {total_records} records, fewer than min_records={contract.min_records}")

    for fname, fspec in contract.fields.items():
        app = 0
        pop = 0
        valid = 0
        seen_unique: set[Any] = set()
        for idx, rec in enumerate(records):
            if not _is_field_applicable(fspec, rec):
                continue
            app += 1
            val = rec.get(fname)
            if _is_populated_value(val):
                pop += 1
                err = _check_field_value(fspec, val)
                if err is None:
                    valid += 1
                else:
                    issues.append({"index": idx, "field": fname, "reason": err, "value": val})
                if fspec.unique:
                    key_v = val if isinstance(val, (str, int, float, bool)) else json.dumps(val, sort_keys=True)
                    if key_v in seen_unique:
                        duplicates.append((fname, key_v))
                        issues.append({"index": idx, "field": fname, "reason": f"duplicate unique value {val!r}"})
                    else:
                        seen_unique.add(key_v)
            elif fspec.required or fspec.required_if is not None:
                issues.append({"index": idx, "field": fname, "reason": "missing required field"})
        cov: Optional[float] = (pop / app) if app > 0 else None
        val_r: Optional[float] = (valid / app) if app > 0 else None
        coverage_by_field[fname] = cov
        validity_by_field[fname] = val_r
        if fspec.min_coverage is not None and cov is not None and cov < fspec.min_coverage:
            reasons.append(f"{fname} coverage {cov:.2f} is below {fspec.min_coverage:.2f}")
        elif (fspec.required or fspec.required_if is not None) and app > 0 and cov == 0.0:
            reasons.append(f"required field {fname!r} is missing in all applicable records")

    if duplicates:
        reasons.append(f"unique constraint violated for {len(duplicates)} field value(s)")

    if contract.unique_key:
        seen_comp: set[Tuple[Any, ...]] = set()
        comp_dups: List[Tuple[Any, ...]] = []
        for idx, rec in enumerate(records):
            tup = tuple(rec.get(k) for k in contract.unique_key)
            if any(x is None for x in tup):
                continue
            if tup in seen_comp:
                comp_dups.append(tup)
                issues.append({"index": idx, "field": "+".join(contract.unique_key), "reason": f"duplicate key {tup!r}"})
            else:
                seen_comp.add(tup)
        if comp_dups:
            duplicates.extend(comp_dups)
            reasons.append(f"composite unique_key {contract.unique_key} duplicated {len(comp_dups)} time(s)")

    complete_records = 0
    for idx, rec in enumerate(records):
        rec_ok = True
        for fname, fspec in contract.fields.items():
            if not _is_field_applicable(fspec, rec):
                continue
            val = rec.get(fname)
            is_req = fspec.required or (fspec.required_if is not None)
            if not _is_populated_value(val):
                if is_req:
                    rec_ok = False
                continue
            if _check_field_value(fspec, val) is not None:
                rec_ok = False
        for cexpr in contract.constraints:
            try:
                if not _eval_safe_constraint(cexpr, rec):
                    rec_ok = False
                    issues.append({"index": idx, "field": "__constraint__", "reason": f"failed constraint: {cexpr}"})
            except Exception as exc:
                rec_ok = False
                issues.append({"index": idx, "field": "__constraint__", "reason": f"constraint error ({cexpr}): {exc}"})
        if rec_ok:
            complete_records += 1

    complete_ratio = (complete_records / raw_total) if raw_total > 0 else 0.0
    if contract.min_complete_ratio is not None and raw_total > 0 and complete_ratio < contract.min_complete_ratio:
        reasons.append(f"complete_record_ratio {complete_ratio:.2f} is below {contract.min_complete_ratio:.2f}")

    # Check if any record-level invalid/constraint error occurred
    if any(it.get("field") == "__constraint__" for it in issues):
        reasons.append("one or more records violated contract constraints")
    if any(fspec.required or fspec.type != "any" or fspec.minimum is not None or fspec.min_length is not None for fspec in contract.fields.values()):
        type_bad = [it for it in issues if it.get("reason") not in ("missing required field",) and it.get("field") != "__constraint__"]
        if type_bad and not contract.min_complete_ratio:
            reasons.append(f"{len(type_bad)} field value validation error(s)")

    discovery_recall: Optional[float] = None
    extraction_precision: Optional[float] = None
    silent_error_rate: Optional[float] = None
    detection_completeness: Literal["measured", "unknown"] = "unknown"

    if expected_records is not None:
        detection_completeness = "measured"
        exp_by_id = {r.get(id_key): r for r in expected_records if r.get(id_key) is not None}
        got_by_id = {r.get(id_key): r for r in records if r.get(id_key) is not None}
        if exp_by_id:
            matched_ids = set(exp_by_id) & set(got_by_id)
            discovery_recall = len(matched_ids) / len(exp_by_id)
            extraction_precision = (len(matched_ids) / len(got_by_id)) if got_by_id else None
            wrong = 0
            checked = 0
            for mid in matched_ids:
                exp_r = exp_by_id[mid]
                got_r = got_by_id[mid]
                for fname in contract.fields or exp_r:
                    if fname in exp_r and fname in got_r:
                        checked += 1
                        if _scalar_value(got_r[fname]) != _scalar_value(exp_r[fname]):
                            wrong += 1
            silent_error_rate = (wrong / checked) if checked > 0 else None
            if discovery_recall < 1.0 and skipped_records > 0:
                reasons.append(f"discovery_recall {discovery_recall:.2f} with {skipped_records} skipped record(s)")
        elif len(expected_records) > 0:
            discovery_recall = min(1.0, len(records) / len(expected_records))
    elif expected_count is not None:
        detection_completeness = "measured"
        if expected_count > 0:
            discovery_recall = min(1.0, total_records / expected_count)
            extraction_precision = min(1.0, expected_count / total_records) if total_records > 0 else None
            if total_records < expected_count:
                reasons.append(f"extracted {total_records}/{expected_count} expected records (recall {discovery_recall:.2f})")

    if isinstance(result, Detailed) and skipped_records > 0 and detection_completeness == "unknown":
        detection_completeness = "measured"
        silent_error_rate = 0.0

    if any(it.get("reason") == "missing required field" for it in issues) and contract.min_complete_ratio is None:
        # Reject if required fields are missing without an explicit permissive min_coverage below 1.0
        for fname, fspec in contract.fields.items():
            cov = coverage_by_field.get(fname)
            req_floor = 1.0 if fspec.required_if is not None else (fspec.min_coverage if fspec.min_coverage is not None else 1.0)
            if (fspec.required or fspec.required_if is not None) and cov is not None and cov < req_floor:
                reasons.append(f"{fname} coverage {cov:.2f} is below required {req_floor:.2f}")

    dedup_reasons = tuple(dict.fromkeys(reasons))
    return ContractReport(
        passed=(len(dedup_reasons) == 0),
        total_records=total_records,
        applicable_records=raw_total,
        complete_records=complete_records,
        complete_record_ratio=complete_ratio,
        coverage_by_field=coverage_by_field,
        validity_by_field=validity_by_field,
        discovery_recall=discovery_recall,
        extraction_precision=extraction_precision,
        silent_error_rate=silent_error_rate,
        skipped_records=skipped_records,
        skip_reasons=tuple(skip_reasons),
        detection_completeness=detection_completeness,
        reasons=dedup_reasons,
        field_issues=tuple(issues),
        duplicate_keys=tuple(duplicates),
    )


@dataclass(frozen=True)
class PageClassification:
    """Result of classifying an HTML response before extraction, training, or adaptive repair.

    Examples:
        >>> from oxide_parse.resilience import classify_document
        >>> classify_document('<form><input type="password" name="pw"></form>').kind
        'auth_wall'
    """

    kind: Literal["content", "auth_wall", "challenge_stub", "empty_results", "incomplete_shell"]
    is_valid_sample: bool
    allow_fingerprint_update: bool
    layout_kind: Literal["desktop", "mobile"]
    reason: str
    signals: Tuple[str, ...]


_HIDDEN_START_RE = re.compile(r"<!--|<(script|style|noscript)(?=[\s/>])[^<>]*>")
_HIDDEN_END_RE: Dict[Optional[str], re.Pattern] = {
    tag: re.compile(rf"</{tag}\s*>") for tag in ("script", "style", "noscript")
}
_HIDDEN_END_RE[None] = re.compile("-->")
_ALL_TAGS_RE = re.compile(r"<[^<>]+>")
_EMPTY_MOUNT_RE = re.compile(
    r"""<([a-z][\w-]*)(?=\s)[^<>]*\sid\s*=\s*["']?(?:root|app|__next)(?=["'\s>])[^<>]*>\s*</\1\s*>"""
)
_EMPTY_RESULTS_RE = re.compile(r"\b(?:no results found|nothing found|0 results|ничего не найдено|нет товаров|0 товаров)\b")
_WIDGET_RE = re.compile(
    r"""<[\w-]+(?=\s)[^<>]*\s(?:class|id)\s*=\s*["']?(?:[^"'<>]*?\s)?"""
    r"""(?:g-recaptcha|h-captcha|cf-turnstile|cf-browser-verification)(?=["'\s/>])"""
)
_GATE_PROMPTS = (
    "checking your browser", "verify you are human to continue", "verify that you are human to continue",
    "complete the captcha", "проверка браузера", "подтвердите, что вы человек", "подтвердите, что вы не робот",
)


def _visible_markup(low: str) -> str:
    """Skip raw script/style bodies and comments, including a truncated final block."""
    parts = []
    pos = 0
    while start := _HIDDEN_START_RE.search(low, pos):
        parts.append(low[pos:start.start()])
        end = _HIDDEN_END_RE[start[1]].search(low, start.end())
        if end is None:
            return " ".join(parts)
        pos = end.end()
    if not parts:
        return low
    parts.append(low[pos:])
    return " ".join(parts)


def _is_challenge(markup: str, visible: str, has_catalog: bool) -> bool:
    # A long page can retain the old catalogue below a challenge. Require both
    # a prominent prompt and an actual widget before blocking that snapshot.
    short = len(visible) < 350
    lead = visible[:350]
    prompted = any(marker in lead for marker in _GATE_PROMPTS)
    if short and not has_catalog and (prompted or "enable javascript" in lead or "включите javascript" in lead):
        return True
    prompted = prompted or "verify you are human" in lead
    if not short and not prompted:
        return False
    if not any(token in markup for token in ("captcha", "cf-turnstile", "cf-browser-verification")):
        return False
    if not _WIDGET_RE.search(markup):
        return False
    return prompted or (not has_catalog and "data-sku" not in markup)


def classify_document(html: str, *, expected_template: Optional[str] = None) -> PageClassification:
    """Classify an HTML document so auth walls, bot challenges, shells, or empty pages never poison schemas/fingerprints.

    Examples:
        >>> from oxide_parse.resilience import classify_document
        >>> classify_document('<div id="__next"></div>Loading...').kind
        'incomplete_shell'
    """
    del expected_template
    return _classify_lowercase(decode_html(html).lower())


def _classify_lowercase(low: str) -> PageClassification:
    markup = _visible_markup(low)
    visible = _ALL_TAGS_RE.sub(" ", markup)
    if "&" in visible:
        visible = _html_unescape(visible).lower()
    vis_low = " ".join(visible.split())

    is_mobile = (
        'class="mobile' in low
        or "data-device=\"mobile\"" in low
        or "data-view=\"mobile\"" in low
        or 'name="viewport"' in low and "mobile" in low
        or "mobile-catalog" in low
    )
    layout_kind: Literal["desktop", "mobile"] = "mobile" if is_mobile else "desktop"

    article_count = markup.count("<article")
    has_catalog_density = (
        article_count >= 2 or "application/ld+json" in low
        or ("itemprop" in markup and bool(re.search(r"""\sitemprop\s*=\s*["']?price(?=["'\s/>])""", markup)))
    )

    if _is_challenge(markup, vis_low, has_catalog_density):
        return PageClassification("challenge_stub", False, False, layout_kind, "Bot challenge or JS gate detected", ("bot_challenge_marker",))

    # 2. Auth wall / login page
    has_pw = "password" in markup and bool(re.search(r"""<input\b[^<>]*\stype\s*=\s*["']?password(?=["'\s/>])""", markup))
    if has_pw or (len(vis_low) < 350 and not has_catalog_density and any(
        tok in vis_low for tok in ("sign in", "log in", "войти", "авторизац", "enter password")
    )):
        signal = "auth_form" if has_pw else "login_prompt"
        return PageClassification("auth_wall", False, False, layout_kind, "Login or authentication wall detected", (signal,))

    # 3. Incomplete SPA shell / loading container
    if len(vis_low) < 160:
        has_spa_mount = "id" in markup and bool(_EMPTY_MOUNT_RE.search(markup))
        has_loading_msg = any(tok in vis_low for tok in ("loading", "загрузка", "please wait"))
        if has_spa_mount or (has_loading_msg and not has_catalog_density):
            signal = "spa_empty_mount" if has_spa_mount else "loading_stub"
            return PageClassification("incomplete_shell", False, False, layout_kind, "Incomplete client shell or loading stub", (signal,))

    # 4. Legitimate empty search / category results
    if not article_count and _EMPTY_RESULTS_RE.search(vis_low):
        return PageClassification("empty_results", True, False, layout_kind, "Legitimate empty search/listing results", ("empty_results_banner",))

    return PageClassification("content", True, True, layout_kind, "Regular content document", ("content_ok",))


def template_fingerprint(html: str, *, url: Optional[str] = None) -> Dict[str, Any]:
    """Compute a lightweight structural template signature for template matching and routing.

    Examples:
        >>> from oxide_parse.resilience import template_fingerprint
        >>> fp = template_fingerprint('<main class="mobile-catalog"><script type="application/ld+json">{}</script></main>', url='https://ex.test/m/books')
        >>> fp["layout_kind"], fp["has_json_ld"]
        ('mobile', True)
    """
    low = decode_html(html).lower()
    cls = _classify_lowercase(low)
    route = urlsplit(url).path if url else ""
    tokens = [m[1] for m in islice(re.finditer(r"<([a-z][a-z0-9-]*)", low), 20)]
    digest = hashlib.sha256((f"{cls.layout_kind}:{'/'.join(tokens)}").encode("utf-8")).hexdigest()[:16]
    return {
        "route": route,
        "layout_kind": cls.layout_kind,
        "page_kind": cls.kind,
        "has_json_ld": "application/ld+json" in low,
        "has_microdata": "itemscope" in low,
        "has_next_data": "__next_data__" in low,
        "top_tags": tokens[:12],
        "structural_hash": digest,
    }


def compare_schemas(
    current_ir: Dict[str, Any],
    candidate_ir: Dict[str, Any],
    corpus: Sequence[str],
    *,
    contract: Optional[DataContract] = None,
    backend: str = "lite",
    max_coverage_drop: float = 0.02,
) -> Dict[str, Any]:
    """Run current and candidate IR schemas side-by-side over the same corpus and detect regressions (§9).

    Examples:
        >>> from oxide_parse import to_ir, T
        >>> from oxide_parse.resilience import compare_schemas
        >>> cur = to_ir(T.css(".card").map({"title": T.css("h2").text(), "price": T.css(".price").text()}))
        >>> bad = to_ir(T.css(".card").map({"title": T.css("h2").text(), "price": T.css(".wrong").text()}))
        >>> cmp_res = compare_schemas(cur, bad, ['<div class="card"><h2>A</h2><span class="price">10</span></div>'])
        >>> cmp_res["regressed"]
        True
    """
    if not corpus:
        return {"regressed": True, "reasons": ["empty comparison corpus"], "current": {}, "candidate": {}}

    cur_plan = Plan.from_ir(current_ir, backend=backend)
    cand_plan = Plan.from_ir(candidate_ir, backend=backend)

    def _run_corpus(plan: Plan) -> Tuple[List[Dict[str, Any]], float, Dict[str, float]]:
        all_recs: List[Dict[str, Any]] = []
        for html in corpus:
            out = plan.extract(html)
            if isinstance(out, list):
                all_recs.extend(x if isinstance(x, dict) else {"value": x} for x in out)
            elif isinstance(out, dict):
                list_vals = [v for v in out.values() if isinstance(v, list)]
                if len(list_vals) == 1:
                    all_recs.extend(x if isinstance(x, dict) else {"value": x} for x in list_vals[0])
                else:
                    all_recs.append(out)
        if contract is not None:
            rep = evaluate_contract(contract, all_recs)
            cov = {k: (v if v is not None else 0.0) for k, v in rep.coverage_by_field.items()}
            return all_recs, rep.complete_record_ratio, cov
        keys = sorted({str(k) for r in all_recs for k in r.keys()})
        cov = {}
        for k in keys:
            cov[k] = (sum(1 for r in all_recs if _is_populated_value(r.get(k))) / len(all_recs)) if all_recs else 0.0
        comp = (
            sum(1 for r in all_recs if keys and all(_is_populated_value(r.get(k)) for k in keys)) / len(all_recs)
            if all_recs
            else 0.0
        )
        return all_recs, comp, cov

    cur_recs, cur_comp, cur_cov = _run_corpus(cur_plan)
    cand_recs, cand_comp, cand_cov = _run_corpus(cand_plan)

    reasons: List[str] = []
    if cand_comp + max_coverage_drop < cur_comp:
        reasons.append(f"complete_record_ratio dropped from {cur_comp:.3f} to {cand_comp:.3f}")
    for k, old_c in cur_cov.items():
        new_c = cand_cov.get(k, 0.0)
        if new_c + max_coverage_drop < old_c:
            reasons.append(f"coverage for {k!r} dropped from {old_c:.3f} to {new_c:.3f}")
    if contract is not None:
        cand_rep = evaluate_contract(contract, cand_recs)
        if not cand_rep.passed:
            reasons.extend(cand_rep.reasons)

    return {
        "regressed": bool(reasons),
        "reasons": list(dict.fromkeys(reasons)),
        "current": {"records": len(cur_recs), "complete_record_ratio": cur_comp, "coverage_by_field": cur_cov},
        "candidate": {"records": len(cand_recs), "complete_record_ratio": cand_comp, "coverage_by_field": cand_cov},
    }


@dataclass(frozen=True)
class GenerationResult:
    """Result of multi-sample, holdout-verified schema generation.

    Examples:
        >>> from oxide_parse.resilience import GenerationResult
        >>> gr = GenerationResult(accepted=False, ir=None, attempts=1, candidates_evaluated=1, reasons=("bad",), train_reports=(), holdout_reports=())
        >>> gr.accepted
        False
    """

    accepted: bool
    ir: Optional[Dict[str, Any]]
    attempts: int
    candidates_evaluated: int
    reasons: Tuple[str, ...]
    train_reports: Tuple[Dict[str, Any], ...]
    holdout_reports: Tuple[Dict[str, Any], ...]


def _invalid_holdout(samples: Sequence[Any]) -> Optional[str]:
    for index, sample in enumerate(samples):
        if isinstance(sample, (str, bytes, bytearray)):
            page = classify_document(decode_html(sample))
            if not page.is_valid_sample:
                return f"holdout sample {index} rejected by classifier ({page.kind})"
    return None


def generate_schema(
    samples: Sequence[str],
    *,
    generate_fn: Callable[[str, Optional[str], int], Any],
    validation_samples: Sequence[str] = (),
    query: Optional[str] = None,
    contract: Optional[DataContract] = None,
    expected_fields: Optional[List[str]] = None,
    output: Literal["ir", "crawl4ai"] = "ir",
    max_attempts: int = 3,
    candidates: int = 1,
    backend: str = "lite",
    min_field_coverage: float = 0.95,
    min_complete_ratio: float = 0.95,
) -> GenerationResult:
    """Generate and validate a schema across multiple layout samples plus unseen holdout documents (§6).

    Rejects invalid training inputs (`auth_wall`, `challenge_stub`, `incomplete_shell`), sends multi-variant prompts
    to `generate_fn(prompt, feedback, attempt)` without exposing `validation_samples`, verifies candidates against
    both training coverage and `DataContract`, and tests accepted candidates independently on `validation_samples`.

    Examples:
        >>> from oxide_parse import to_ir, T
        >>> from oxide_parse.resilience import generate_schema
        >>> ir = to_ir(T.css("article").map({"title": T.css("h2").text(), "price": T.css(".p").text().float()}))
        >>> res = generate_schema(
        ...     ['<article><h2>A</h2><span class="p">10</span></article>'],
        ...     generate_fn=lambda prompt, fb, att: ir,
        ...     validation_samples=['<article><h2>B</h2><span class="p">20</span></article>'],
        ...     expected_fields=["title", "price"],
        ... )
        >>> res.accepted
        True
    """
    from .migrate import from_crawl4ai
    from .prompts import build_crawl4ai_schema_prompt

    usable_train = [s for s in samples if classify_document(s).is_valid_sample]
    rejection = _invalid_holdout(validation_samples) if usable_train else "no valid content training samples after page classification"
    if rejection:
        return GenerationResult(
            accepted=False,
            ir=None,
            attempts=0,
            candidates_evaluated=0,
            reasons=(rejection,),
            train_reports=(),
            holdout_reports=(),
        )

    prompt = build_crawl4ai_schema_prompt(
        usable_train[0],
        query=query,
        output=output,
        samples=usable_train[1:],
    )
    feedback: Optional[str] = None
    best_ir: Optional[Dict[str, Any]] = None
    best_holdout: Tuple[Dict[str, Any], ...] = ()
    best_train: Tuple[Dict[str, Any], ...] = ()
    last_reasons: List[str] = []
    evaluated = 0
    attempts = 0
    opt_fields: List[str] = (
        [
            k
            for k, fs in contract.fields.items()
            if not fs.required and fs.required_if is None and (fs.min_coverage is None or fs.min_coverage == 0.0)
        ]
        if contract is not None
        else []
    )
    cond_fields: Dict[str, Dict[str, Any]] = (
        {
            k: dict(fs.required_if)
            for k, fs in contract.fields.items()
            if not fs.required and fs.required_if is not None
        }
        if contract is not None
        else {}
    )
    field_min_cov: Dict[str, float] = (
        {k: fs.min_coverage for k, fs in contract.fields.items() if fs.min_coverage is not None}
        if contract is not None
        else {}
    )
    opt_set = set(opt_fields)
    cond_set = set(cond_fields)
    if expected_fields is not None:
        req_fields: Optional[List[str]] = [f for f in expected_fields if f not in opt_set and f not in cond_set]
    elif contract is not None:
        req_fields = [
            k
            for k, fs in contract.fields.items()
            if fs.required or (fs.required_if is None and fs.min_coverage is not None and fs.min_coverage > 0.0)
        ]
    else:
        req_fields = None
    eff_min_complete = contract.min_complete_ratio if (contract is not None and contract.min_complete_ratio is not None) else min_complete_ratio

    for attempt in range(1, max(1, max_attempts) + 1):
        attempts = attempt
        cand_list: List[Any] = []
        for _ in range(max(1, candidates)):
            cand_list.append(generate_fn(prompt, feedback, attempt))

        attempt_failures: List[str] = []
        for raw_cand in cand_list:
            evaluated += 1
            cand_ir: Optional[Dict[str, Any]] = None
            if isinstance(raw_cand, dict) and "baseSelector" in raw_cand:
                try:
                    cand_ir = from_crawl4ai(raw_cand)
                except Exception as exc:
                    attempt_failures.append(f"Crawl4AI migration error: {exc}")
                    continue
            elif isinstance(raw_cand, dict):
                cand_ir = raw_cand
            else:
                attempt_failures.append(f"unexpected candidate type {type(raw_cand).__name__}")
                continue

            t_reps: List[Dict[str, Any]] = []
            train_ok = True
            for ts in usable_train:
                rep = _validate_ir_for_crawl4ai(
                    cand_ir,
                    ts,
                    expected_fields=req_fields,
                    min_field_coverage=min_field_coverage,
                    min_complete_ratio=eff_min_complete,
                    optional_fields=opt_fields,
                    conditional_fields=cond_fields,
                    field_min_coverage=field_min_cov,
                    backend=backend,
                )
                if contract is not None and rep.get("execution_verified"):
                    plan = Plan.from_ir(cand_ir, backend=backend)
                    crep = evaluate_contract(contract, plan.extract_detailed(ts))
                    if not crep.passed:
                        rep = {**rep, "accepted": False, "success": False, "reasons": list(dict.fromkeys([*rep.get("reasons", []), *crep.reasons]))}
                t_reps.append(rep)
                if not rep.get("accepted"):
                    train_ok = False
                    attempt_failures.extend(rep.get("reasons") or ["training validation failed"])

            if not train_ok:
                continue

            h_reps: List[Dict[str, Any]] = []
            holdout_ok = True
            for hs in validation_samples:
                hrep = _validate_ir_for_crawl4ai(
                    cand_ir,
                    hs,
                    expected_fields=req_fields,
                    min_field_coverage=min_field_coverage,
                    min_complete_ratio=eff_min_complete,
                    optional_fields=opt_fields,
                    conditional_fields=cond_fields,
                    field_min_coverage=field_min_cov,
                    backend=backend,
                )
                if contract is not None and hrep.get("execution_verified"):
                    plan = Plan.from_ir(cand_ir, backend=backend)
                    crep = evaluate_contract(contract, plan.extract_detailed(hs))
                    if not crep.passed:
                        hrep = {**hrep, "accepted": False, "success": False, "reasons": list(dict.fromkeys([*hrep.get("reasons", []), *crep.reasons]))}
                h_reps.append(hrep)
                if not hrep.get("accepted"):
                    holdout_ok = False

            if holdout_ok:
                return GenerationResult(
                    accepted=True,
                    ir=cand_ir,
                    attempts=attempts,
                    candidates_evaluated=evaluated,
                    reasons=(),
                    train_reports=tuple(t_reps),
                    holdout_reports=tuple(h_reps),
                )
            best_ir = cand_ir
            best_train = tuple(t_reps)
            best_holdout = tuple(h_reps)
            attempt_failures.append("candidate passed training samples but failed holdout validation")

        last_reasons = list(dict.fromkeys(attempt_failures)) or ["candidate rejected"]
        feedback = "Previous attempt failed:\n" + "\n".join(f"- {r}" for r in last_reasons)

    return GenerationResult(
        accepted=False,
        ir=best_ir,
        attempts=attempts,
        candidates_evaluated=evaluated,
        reasons=tuple(last_reasons),
        train_reports=best_train,
        holdout_reports=best_holdout,
    )


@dataclass(frozen=True)
class DiagnosticReport:
    """Result of isolated inspection/diagnostics distinguishing blocked, empty, violation, and error states.

    Examples:
        >>> from oxide_parse import T
        >>> from oxide_parse.resilience import SmartPlan
        >>> rep = SmartPlan({"p": T.css("#x").text()}).diagnose('<div id="__next"></div>Loading...')
        >>> rep.classification.kind, rep.decision, rep.allow_training
        ('incomplete_shell', 'diagnostic', False)
    """

    classification: PageClassification
    decision: Literal["extract", "diagnostic", "blocked", "empty", "violation", "error"]
    data: Any
    diagnostic_data: Optional[Dict[str, Any]] = None
    errors: Tuple[Dict[str, Any], ...] = ()
    misses: Tuple[Dict[str, Any], ...] = ()
    contract_report: Optional[ContractReport] = None
    allow_training: bool = False


def browser_visibility_script() -> str:
    """Return a zero-dependency JavaScript snippet collecting browser DOM visibility metadata for `meta['visibility']`.

    Evaluates `getComputedStyle` and `getBoundingClientRect` for every element inside `document.documentElement`
    and keys results by canonical `tag[nth]/...` DOM paths (as well as `#id` and `data-oxide-vid`).

    Examples:
        >>> from oxide_parse.resilience import browser_visibility_script
        >>> "getComputedStyle" in browser_visibility_script()
        True
    """
    return r"""(() => {
  const nodes = {};
  const vw = window.innerWidth || document.documentElement.clientWidth || 0;
  const vh = window.innerHeight || document.documentElement.clientHeight || 0;
  function pathOf(el) {
    const parts = [];
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const tag = cur.tagName.toLowerCase();
      let idx = 0;
      let sib = cur.previousElementSibling;
      while (sib) {
        if (sib.tagName.toLowerCase() === tag) idx++;
        sib = sib.previousElementSibling;
      }
      parts.push(tag + "[" + idx + "]");
      cur = cur.parentElement;
    }
    return parts.reverse().join("/");
  }
  const all = document.documentElement ? [document.documentElement, ...document.documentElement.querySelectorAll("*")] : [];
  for (const el of all) {
    const st = window.getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    const reasons = [];
    if (st.display === "none") reasons.push("display_none");
    if (st.visibility === "hidden") reasons.push("visibility_hidden");
    if (st.visibility === "collapse") reasons.push("visibility_collapse");
    const op = parseFloat(st.opacity || "1");
    if (!Number.isNaN(op) && op <= 0) reasons.push("opacity_zero");
    const inLayout = st.display !== "none" && st.visibility !== "collapse" && (rect.width > 0 || rect.height > 0);
    const visible = st.display !== "none" && st.visibility === "visible" && (Number.isNaN(op) || op > 0) && (rect.width > 0 || rect.height > 0);
    const inViewport = visible && rect.bottom > 0 && rect.right > 0 && rect.top < vh && rect.left < vw;
    const rec = {
      state: visible ? "visible" : "hidden",
      in_layout: inLayout,
      interactive: visible && !el.disabled && st.pointerEvents !== "none",
      in_viewport: inViewport,
      reasons: reasons
    };
    nodes[pathOf(el)] = rec;
    if (el.id) nodes["#" + el.id] = rec;
    const vid = el.getAttribute("data-oxide-vid");
    if (vid) nodes[vid] = rec;
  }
  return {
    viewport: { width: vw, height: vh, dpr: window.devicePixelRatio || 1 },
    captured_at: new Date().toISOString(),
    nodes: nodes
  };
})()"""


def _native_error_entry(exc: OxideParseError) -> Dict[str, str]:
    """Unpack the display format of core::Error used by the PyO3 exception."""
    message = str(exc)
    path = "$"
    kind = "extraction_error"
    match = re.match(r"^(compile|extraction) error at `(\$.*?)`: ", message, re.DOTALL)
    if match:
        phase, path = match.groups()
        message = message[match.end():]
        if phase == "compile":
            kind = "compile_error"
    op = message.partition(":")[0]
    if op in {"base64_decode", "hex_decode", "url_decode", "decode_jwt_unverified", "parse_data_uri"}:
        kind = "decode_error"
    elif op in {"js_string", "js_call", "js_json", "parse_json"}:
        kind = "invalid_format"
    elif message.startswith("schema cannot be streamed:") or re.match(
        r"^(?:IR error: )?engine `[^`]+` is not compiled into this build", message
    ):
        kind = "unsupported_engine"
    elif message.startswith("document error:"):
        kind = "document_error"
    elif message.startswith("session error:"):
        kind = "session_error"
    return {"path": path, "kind": kind, "message": message}


def _contract_error_entries(crep: ContractReport, contract: DataContract) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen = set()
    for iss in crep.field_issues:
        idx = int(iss.get("index", 0) or 0)
        fld = str(iss.get("field", ""))
        why = str(iss.get("reason", "contract validation error"))
        if fld == "__constraint__":
            path = "$" if contract.kind == "object" and idx == 0 else f"$[{idx}]"
            kind = "invalid_constraint"
        else:
            path = f"$.{fld}" if contract.kind == "object" and idx == 0 else f"$[{idx}].{fld}"
            kind = "missing_required" if "missing" in why else "invalid_format"
        sig = (path, kind, why)
        if sig in seen:
            continue
        seen.add(sig)
        out.append({"path": path, "kind": kind, "message": f"{fld}: {why}" if fld != "__constraint__" else why})
    return out


class SmartPlan:
    """High-level wrapper pairing an `oxide_parse.Plan` with a `DataContract`, page classifier, and isolated repair.

    Examples:
        >>> from oxide_parse import T
        >>> from oxide_parse.resilience import DataContract, FieldSpec, SmartPlan
        >>> sp = SmartPlan({"title": T.css("h1").text(), "price": T.css(".p").text().float()}, contract=DataContract(kind="object", fields={"title": FieldSpec(required=True), "price": FieldSpec(type="decimal", required=True)}))
        >>> sp.extract('<h1>Item</h1><span class="p">50</span>')
        {'title': 'Item', 'price': 50.0}
    """

    def __init__(
        self,
        schema: Any,
        *,
        backend: str = "lite",
        contract: Optional[DataContract] = None,
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validation_samples: Sequence[str] = (),
        diagnostic_schema: Any = None,
        protect_fingerprints: bool = True,
        on_violation: Literal["null", "raise", "keep"] = "null",
        dedup_fetch: bool = False,
        adaptive_store: Optional[Union[str, os.PathLike[str]]] = None,
        _ir: bool = False,
    ) -> None:
        if _ir:
            self.plan = Plan.from_ir(schema, backend=backend, adaptive_store=adaptive_store)
        else:
            self.plan = _compile_plan(schema, backend=backend, adaptive_store=adaptive_store)
        self.contract = contract
        self.repair = repair
        self.repair_batch = repair_batch
        self.validation_samples = tuple(validation_samples)
        self.diagnostic_schema = diagnostic_schema
        self.protect_fingerprints = protect_fingerprints
        self.on_violation = on_violation
        self.dedup_fetch = dedup_fetch

    @classmethod
    def generate(
        cls,
        samples: Sequence[str],
        *,
        generate_fn: Callable[[str, Optional[str], int], Any],
        contract: Optional[DataContract] = None,
        validation_samples: Sequence[str] = (),
        query: Optional[str] = None,
        backend: str = "lite",
        **kw: Any,
    ) -> "SmartPlan":
        """Generate a schema from `samples`, verify on holdout `validation_samples`, and wrap it as `SmartPlan`.

        Examples:
            >>> from oxide_parse import to_ir, T
            >>> from oxide_parse.resilience import DataContract, FieldSpec, SmartPlan
            >>> ir = to_ir(T.css("article").map({"title": T.css("h2").text()}))
            >>> sp = SmartPlan.generate(['<article><h2>A</h2></article>'], generate_fn=lambda p, f, a: ir, contract=DataContract(fields={"title": FieldSpec(required=True)}))
            >>> sp.extract('<article><h2>B</h2></article>')
            [{'title': 'B'}]
        """
        res = generate_schema(
            samples,
            generate_fn=generate_fn,
            validation_samples=validation_samples,
            query=query,
            contract=contract,
            backend=backend,
        )
        if not res.accepted or res.ir is None:
            raise ValueError("SmartPlan.generate() rejected all candidates: " + "; ".join(res.reasons))
        return cls(res.ir, backend=backend, contract=contract, validation_samples=validation_samples, _ir=True, **kw)

    def extract_detailed(self, source: str, *, meta: Optional[dict] = None, fetch: Optional[Callable[..., Any]] = None) -> Detailed:
        """Extract `source` with page classification protection, `DataContract` enforcement, and optional isolated repair.

        Examples:
            >>> from oxide_parse import T
            >>> from oxide_parse.resilience import SmartPlan
            >>> sp = SmartPlan({"title": T.css("h1").text()})
            >>> det = sp.extract_detailed('<form><input type="password"></form>')
            >>> bool(det.errors)
            True
        """
        pcls = classify_document(source) if self.protect_fingerprints and isinstance(source, (str, bytes, bytearray)) else None
        return self._extract_classified(source, pcls, meta=meta, fetch=fetch)

    def _extract_classified(
        self, source: str, pcls: Optional[PageClassification], *, meta: Optional[dict], fetch: Optional[Callable[..., Any]]
    ) -> Detailed:
        if self.protect_fingerprints and pcls is not None:
            if not pcls.is_valid_sample:
                msg = f"blocked {pcls.kind}: {pcls.reason}"
                err = [{"path": "$", "kind": "blocked", "message": msg}]
                bad_det = Detailed(None, err, [], {})
                if self.on_violation == "raise":
                    raise ContractViolationError(msg, detailed=bad_det)
                return bad_det
            if pcls.kind == "empty_results":
                empty_data: Any = [] if (self.contract and self.contract.kind == "list") else None
                return Detailed(empty_data, [], [], {})

        if self.repair is not None or self.repair_batch is not None:
            on_reject: Literal["pre_repair", "null", "raise"] = (
                "null" if self.on_violation == "null" else ("raise" if self.on_violation == "raise" else "pre_repair")
            )
            rr = self.plan.extract_or_repair(
                source,
                repair=self.repair,
                repair_batch=self.repair_batch,
                meta=meta,
                fetch=fetch,
                contract=self.contract,
                validation_samples=self.validation_samples or None,
                protect_fingerprints=self.protect_fingerprints and bool(self.validation_samples),
                on_reject=on_reject,
                dedup_fetch=self.dedup_fetch,
            )
            self.plan = rr.plan
            det = Detailed(rr.data, list(rr.errors), list(rr.misses), {})
        elif self.contract is not None and self.protect_fingerprints:
            base_state = self.plan.export_adaptive_store()
            base_sample_state = self.plan._export_sample_state()
            iso = Plan(
                self.plan._ir,
                self.plan._backend,
                adaptive_store=None,
                adaptive_state=base_state,
                engine_strict=self.plan._engine_strict,
                _ir=True,
            )
            iso._import_sample_state(base_sample_state)
            use_fetch = _FetchReplay(fetch, dedup=True).pass_fetcher() if self.dedup_fetch else fetch
            det = iso.extract_detailed(source, meta=meta, fetch=use_fetch)
            crep = evaluate_contract(self.contract, det)
            if not crep.passed:
                self.plan._import_sample_state(iso._export_sample_state())
                msg = f"contract violation: {'; '.join(crep.reasons)}"
                errs = list(det.errors)
                if not any("contract violation:" in str(e.get("message", "")) for e in errs):
                    errs.append({"path": "$", "kind": "violation", "message": msg})
                errs.extend(_contract_error_entries(crep, self.contract))
                out_data = det.data if self.on_violation == "keep" else None
                bad_det = Detailed(out_data, errs, list(det.misses), dict(det.repairs))
                if self.on_violation == "raise":
                    raise ContractViolationError("; ".join(crep.reasons), report=crep, detailed=bad_det)
                return bad_det
            new_state = iso.export_adaptive_store()
            if new_state != base_state:
                self.plan.import_adaptive_store(new_state)
            self.plan._import_sample_state(iso._export_sample_state())
            return det
        else:
            use_fetch = _FetchReplay(fetch, dedup=True).pass_fetcher() if self.dedup_fetch else fetch
            det = self.plan.extract_detailed(source, meta=meta, fetch=use_fetch)

        if self.contract is not None:
            already_rejected = any("repair rejected:" in str(e.get("message", "")) for e in det.errors)
            crep = evaluate_contract(self.contract, det)
            if already_rejected and self.on_violation == "null":
                errs = list(det.errors)
                errs.extend(_contract_error_entries(crep, self.contract))
                return Detailed(None, errs, list(det.misses), dict(det.repairs))
            if not crep.passed:
                msg = f"contract violation: {'; '.join(crep.reasons)}"
                errs = list(det.errors)
                if not any(
                    "repair rejected:" in str(e.get("message", "")) or "contract violation:" in str(e.get("message", ""))
                    for e in errs
                ):
                    errs.append({"path": "$", "kind": "violation", "message": msg})
                errs.extend(_contract_error_entries(crep, self.contract))
                out_data = det.data if self.on_violation == "keep" else None
                bad_det = Detailed(out_data, errs, list(det.misses), dict(det.repairs))
                if self.on_violation == "raise":
                    raise ContractViolationError("; ".join(crep.reasons), report=crep, detailed=bad_det)
                return bad_det
        return det

    def diagnose(
        self,
        source: str,
        *,
        schema: Any = None,
        meta: Optional[dict] = None,
    ) -> DiagnosticReport:
        """Read metadata or status fields from any page (including service/blocked pages) without training or IO.

        Executes `schema` (or `self.diagnostic_schema`, or a default `{title, heading, lang, message}` schema) on a
        fresh isolated in-memory `Plan` with `fetch=None`, zero adaptive mutations, and `allow_training=False`.

        Examples:
            >>> from oxide_parse import T
            >>> from oxide_parse.resilience import SmartPlan
            >>> sp = SmartPlan({"price": T.css(".p").text().float()})
            >>> rep = sp.diagnose('<html lang="ru"><title>Wait</title><body><div id="__next"></div>Loading...</body></html>')
            >>> rep.classification.kind, rep.diagnostic_data["lang"], rep.allow_training
            ('incomplete_shell', 'ru', False)
        """
        return self._diagnose_classified(source, classify_document(source), schema=schema, meta=meta)

    def _diagnose_classified(
        self, source: str, pcls: PageClassification, *, schema: Any, meta: Optional[dict]
    ) -> DiagnosticReport:
        from .expr import T as _T, to_ir as _to_ir
        from .routing import _contains_network_ops, _looks_like_ir

        target_schema = schema if schema is not None else self.diagnostic_schema
        if target_schema is None:
            target_schema = {
                "title": _T.css("title").text(),
                "heading": _T.css("h1").text(),
                "lang": _T.css("html").attr("lang"),
                "message": _T.coalesce(_T.css("#content p, main p, body p").text(), _T.css("#content, main").text()),
            }
        diag_ir = dict(target_schema) if _looks_like_ir(target_schema) else _to_ir(target_schema)
        if _contains_network_ops(diag_ir):
            raise ValueError("SmartPlan.diagnose(): diagnostic schema cannot contain `follow` or `paginate`")
        diag_backend = "lite" if self.plan._backend in ("stream", "json", "xml") else self.plan._backend
        iso = Plan(
            diag_ir,
            backend=diag_backend,
            adaptive_store=None,
            adaptive_state=None,
            engine_strict=False,
            _ir=True,
        )
        det = iso.extract_detailed(source, meta=meta, fetch=None)
        diag_dict = det.data if isinstance(det.data, dict) else {"value": det.data}
        return DiagnosticReport(
            classification=pcls,
            decision="diagnostic",
            data=det.data,
            diagnostic_data=diag_dict,
            errors=tuple(det.errors),
            misses=tuple(det.misses),
            contract_report=None,
            allow_training=False,
        )

    def inspect(
        self,
        source: str,
        *,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        mode: Literal["normal", "diagnose"] = "normal",
    ) -> DiagnosticReport:
        """Inspect `source` and return a structured `DiagnosticReport` explaining classification, data, and errors.

        Examples:
            >>> from oxide_parse import T
            >>> from oxide_parse.resilience import DataContract, FieldSpec, SmartPlan
            >>> sp = SmartPlan({"label": T.css("#content p").text()}, contract=DataContract(kind="object", fields={"label": FieldSpec(type="string", required=True)}))
            >>> rep = sp.inspect('<div id="content"><span>No text</span></div>')
            >>> rep.decision, rep.errors[-1]["path"], rep.errors[-1]["kind"]
            ('violation', '$.label', 'missing_required')
        """
        pcls = classify_document(source)
        try:
            if mode == "diagnose":
                return self._diagnose_classified(source, pcls, schema=None, meta=meta)
            det = self._extract_classified(source, pcls, meta=meta, fetch=fetch)
        except ContractViolationError as exc:
            errs = tuple(exc.detailed.errors) if exc.detailed is not None else ({"path": "$", "kind": "violation", "message": str(exc)},)
            return DiagnosticReport(
                classification=pcls,
                decision="violation",
                data=exc.detailed.data if exc.detailed is not None else None,
                diagnostic_data=None,
                errors=errs,
                misses=tuple(exc.detailed.misses) if exc.detailed is not None else (),
                contract_report=exc.report,
                allow_training=False,
            )
        except OxideParseError as exc:
            return DiagnosticReport(
                classification=pcls,
                decision="error",
                data=None,
                diagnostic_data=None,
                errors=(_native_error_entry(exc),),
                misses=(),
                contract_report=None,
                allow_training=False,
            )

        crep = evaluate_contract(self.contract, det) if (self.contract is not None and pcls.is_valid_sample and pcls.kind != "empty_results") else None
        if not pcls.is_valid_sample:
            decision: Literal["extract", "diagnostic", "blocked", "empty", "violation", "error"] = "blocked"
        elif pcls.kind == "empty_results":
            decision = "empty"
        elif det.errors or (crep is not None and not crep.passed):
            decision = "violation"
        else:
            decision = "extract"
        allow_train = decision == "extract" and pcls.is_valid_sample and pcls.allow_fingerprint_update
        return DiagnosticReport(
            classification=pcls,
            decision=decision,
            data=det.data,
            diagnostic_data=None,
            errors=tuple(det.errors),
            misses=tuple(det.misses),
            contract_report=crep,
            allow_training=allow_train,
        )

    def extract(self, source: str, *, meta: Optional[dict] = None, fetch: Optional[Callable[..., Any]] = None) -> Any:
        """Extract data from `source`, returning the extracted payload directly.

        Examples:
            >>> from oxide_parse import T
            >>> from oxide_parse.resilience import SmartPlan
            >>> SmartPlan({"t": T.css("b").text()}).extract("<b>ok</b>")
            {'t': 'ok'}
        """
        return self.extract_detailed(source, meta=meta, fetch=fetch).data


def _atomic_write_json(target: pathlib.Path, payload: Dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.tmp.{os.getpid()}.{threading.get_ident()}")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class SchemaVersionMeta:
    """Version metadata recorded when publishing a schema revision into `SchemaRegistry`.

    Examples:
        >>> from oxide_parse.resilience import SchemaVersionMeta
        >>> m = SchemaVersionMeta(domain="ex.test", template="product", schema_version=1, previous_schema_version=None, contract_version=1, prompt_version=1, prompt_hash="", model="", oxide_version="9.1.5", engine="lite", ir={})
        >>> m.schema_version
        1
    """

    domain: str
    template: str
    schema_version: int
    previous_schema_version: Optional[int]
    contract_version: int
    prompt_version: int
    prompt_hash: str
    model: str
    oxide_version: str
    engine: str
    ir: Dict[str, Any]
    adaptive_state: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)
    match: Optional[Dict[str, Any]] = None


_SCHEMA_META_KEYS = frozenset(f.name for f in dataclass_fields(SchemaVersionMeta))


def _meta_from_dict(raw: Mapping[str, Any]) -> SchemaVersionMeta:
    filtered = {k: v for k, v in raw.items() if k in _SCHEMA_META_KEYS}
    return SchemaVersionMeta(**filtered)


class SchemaRegistry:
    """Versioned schema and adaptive-fingerprint store keyed by `(domain, template)` with atomic rollback (§9).

    Examples:
        >>> import tempfile
        >>> from oxide_parse import T, to_ir
        >>> from oxide_parse.resilience import SchemaRegistry
        >>> with tempfile.TemporaryDirectory() as d:
        ...     reg = SchemaRegistry(d)
        ...     _ = reg.register("ex.test", "product", to_ir({"title": T.css("h1").text()}))
        ...     reg.resolve(url="https://ex.test/p/1", html="<h1>Book</h1>").extract("<h1>Book</h1>")
        {'title': 'Book'}
    """

    def __init__(self, root: Union[str, os.PathLike[str]], *, resolve_mode: Literal["legacy", "auto", "strict"] = "legacy") -> None:
        """Open or initialize a persistent `SchemaRegistry` at `root`."""
        self.root = pathlib.Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.resolve_mode = resolve_mode
        self._revision = 0
        self._router_cache: Dict[Tuple[Any, ...], Any] = {}

    def _index_path(self, domain: str, template: str) -> pathlib.Path:
        safe_d = re.sub(r"[^a-zA-Z0-9._-]", "_", domain.lower())
        safe_t = re.sub(r"[^a-zA-Z0-9._-]", "_", template.lower())
        return self.root / f"{safe_d}__{safe_t}.json"

    def _structured_path(self, domain: str) -> pathlib.Path:
        safe_d = re.sub(r"[^a-zA-Z0-9._-]", "_", domain.lower())
        return self.root / f"{safe_d}____structured__.json"

    def _domain_stamp(self, domain: str) -> Tuple[Any, ...]:
        dom = domain.lower()
        prefix = re.sub(r"[^a-zA-Z0-9._-]", "_", dom) + "__" if dom else ""
        items: List[Tuple[str, int, int]] = []
        for p in sorted(self.root.glob(f"{prefix}*.json")):
            try:
                st = p.stat()
                items.append((p.name, st.st_mtime_ns, st.st_size))
            except OSError:
                continue
        return (self._revision, tuple(items))

    def _load_bundle(self, domain: str, template: str) -> Dict[str, Any]:
        p = self._index_path(domain, template)
        if not p.is_file():
            return {"active_version": None, "versions": {}}
        return dict(json.loads(p.read_text(encoding="utf-8")))

    def register(
        self,
        domain: str,
        template: str,
        ir: Dict[str, Any],
        *,
        adaptive_state: Optional[str] = None,
        contract_version: int = 1,
        prompt_version: int = 1,
        prompt_hash: str = "",
        model: str = "",
        engine: str = "lite",
        corpus: Optional[Sequence[str]] = None,
        contract: Optional[DataContract] = None,
        extra: Optional[Dict[str, Any]] = None,
        match: Optional[Union["TemplateMatchSpec", Mapping[str, Any]]] = None,
    ) -> SchemaVersionMeta:
        """Validate and atomically publish a new schema version for `(domain, template)`.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     meta = reg.register("ex.test", "product", to_ir({"t": T.css("h1").text()}))
            ...     meta.schema_version
            1
        """
        from . import __version__ as ox_ver

        match_dict: Optional[Dict[str, Any]] = None
        if match is not None:
            from .routing import TemplateMatchSpec

            match_dict = TemplateMatchSpec.from_dict(match).to_dict()

        errs = validate_ir(ir, backend=engine)
        if errs:
            raise ValueError("SchemaRegistry.register(): invalid IR: " + "; ".join(errs))

        if contract is not None and corpus is not None and len(corpus) == 0:
            raise ValueError("SchemaRegistry.register(): non-empty corpus is required when contract is provided")

        if contract is not None and corpus:
            cand_plan = Plan.from_ir(ir, backend=engine)
            doc_failures: List[str] = []
            for doc_idx, doc_html in enumerate(corpus):
                det = cand_plan.extract_detailed(doc_html)
                out = det.data
                payload: Any = out
                if contract.kind == "list" and isinstance(out, dict):
                    list_vals = [v for v in out.values() if isinstance(v, list)]
                    if len(list_vals) == 1:
                        payload = list_vals[0]
                crep = evaluate_contract(contract, Detailed(payload, det.errors, det.misses, det.repairs))
                if not crep.passed:
                    doc_failures.append(f"corpus[{doc_idx}]: {'; '.join(crep.reasons)}")
            if doc_failures:
                raise ValueError("SchemaRegistry.register(): candidate failed contract: " + "; ".join(doc_failures))

        with self._lock:
            bundle = self._load_bundle(domain, template)
            versions: Dict[str, Any] = bundle.setdefault("versions", {})
            prev_ver = bundle.get("active_version")
            if corpus and prev_ver is not None and str(prev_ver) in versions:
                prev_ir = versions[str(prev_ver)]["ir"]
                cmp_res = compare_schemas(prev_ir, ir, corpus, contract=contract, backend=engine)
                if cmp_res["regressed"]:
                    raise ValueError("SchemaRegistry.register(): candidate regressed: " + "; ".join(cmp_res["reasons"]))

            next_ver = max((int(k) for k in versions), default=0) + 1
            extra_out = dict(extra or {})
            if contract is not None and "contract" not in extra_out:
                extra_out["contract"] = {
                    "type": contract.kind,
                    "fields": {fk: asdict(fv) for fk, fv in contract.fields.items()},
                    "constraints": list(contract.constraints),
                    "min_records": contract.min_records,
                    "unique_key": list(contract.unique_key) if contract.unique_key else None,
                    "min_complete_ratio": contract.min_complete_ratio,
                }
            meta_obj = SchemaVersionMeta(
                domain=domain.lower(),
                template=template,
                schema_version=next_ver,
                previous_schema_version=prev_ver,
                contract_version=contract_version,
                prompt_version=prompt_version,
                prompt_hash=prompt_hash,
                model=model,
                oxide_version=ox_ver,
                engine=engine,
                ir=ir,
                adaptive_state=adaptive_state,
                extra=extra_out,
                match=match_dict,
            )
            versions[str(next_ver)] = asdict(meta_obj)
            bundle["active_version"] = next_ver
            _atomic_write_json(self._index_path(domain, template), bundle)
            self._revision += 1
            return meta_obj

    def get_active(self, domain: str, template: str) -> Optional[SchemaVersionMeta]:
        """Return the currently active `SchemaVersionMeta` for `(domain, template)`, if any.

        Examples:
            >>> import tempfile
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     SchemaRegistry(d).get_active("ex.test", "product") is None
            True
        """
        bundle = self._load_bundle(domain, template)
        ver = bundle.get("active_version")
        if ver is None or str(ver) not in bundle.get("versions", {}):
            return None
        return _meta_from_dict(bundle["versions"][str(ver)])

    def list_active(self, domain: str, *, task: Optional[str] = None) -> List[SchemaVersionMeta]:
        """Return all active `SchemaVersionMeta` records for `domain`, sorted deterministically by template name.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     _ = reg.register("ex.test", "table", to_ir({"p": T.css("td").text()}))
            ...     _ = reg.register("ex.test", "card", to_ir({"p": T.css(".p").text()}))
            ...     [m.template for m in reg.list_active("ex.test")]
            ['card', 'table']
        """
        dom = domain.lower()
        prefix = re.sub(r"[^a-zA-Z0-9._-]", "_", dom) + "__" if dom else ""
        metas: List[SchemaVersionMeta] = []
        for p in sorted(self.root.glob(f"{prefix}*.json")):
            if p.name.endswith("____structured__.json"):
                continue
            try:
                bundle = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            ver = bundle.get("active_version")
            versions = bundle.get("versions") or {}
            if ver is None or str(ver) not in versions:
                continue
            meta = _meta_from_dict(versions[str(ver)])
            if task is not None:
                mtask = str((meta.match or {}).get("task", "default"))
                if mtask not in ("default", task):
                    continue
            metas.append(meta)
        metas.sort(key=lambda m: m.template)
        return metas

    def update_adaptive_state(
        self,
        domain: str,
        template: str,
        adaptive_state: Optional[str],
        *,
        version: Optional[int] = None,
    ) -> SchemaVersionMeta:
        """Persist updated `adaptive_state` strictly on `(domain, template, version)` without affecting other versions.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     _ = reg.register("ex.test", "card", to_ir({"p": T.css(".p").text()}))
            ...     reg.update_adaptive_state("ex.test", "card", '{"fp":1}').adaptive_state
            '{"fp":1}'
        """
        with self._lock:
            bundle = self._load_bundle(domain, template)
            versions = bundle.get("versions", {})
            target = version if version is not None else bundle.get("active_version")
            if target is None or str(target) not in versions:
                raise KeyError(f"no schema version {target!r} for ({domain!r}, {template!r})")
            versions[str(target)]["adaptive_state"] = adaptive_state
            _atomic_write_json(self._index_path(domain, template), bundle)
            self._revision += 1
            return _meta_from_dict(versions[str(target)])

    def register_structured_source(
        self,
        domain: str,
        source: Union["StructuredSourceSpec", Mapping[str, Any]],
    ) -> "StructuredSourceSpec":
        """Persist a `StructuredSourceSpec` (such as JSON-LD `Product`) alongside templates for `domain`.

        Examples:
            >>> import tempfile
            >>> from oxide_parse.resilience import SchemaRegistry, StructuredSourceSpec
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     reg.register_structured_source("ex.test", StructuredSourceSpec.json_ld_product("ld")).name
            'ld'
        """
        from .routing import StructuredSourceSpec

        spec = StructuredSourceSpec.from_dict(source)
        dom = domain.lower()
        with self._lock:
            p = self._structured_path(dom)
            if p.is_file():
                data = dict(json.loads(p.read_text(encoding="utf-8")))
            else:
                data = {"sources": {}}
            sources = dict(data.get("sources") or {})
            sources[spec.name] = spec.to_dict()
            _atomic_write_json(p, {"sources": {k: sources[k] for k in sorted(sources)}})
            self._revision += 1
            return spec

    def get_structured_sources(self, domain: str) -> List["StructuredSourceSpec"]:
        """Return registered `StructuredSourceSpec` definitions for `domain` sorted by source name.

        Examples:
            >>> import tempfile
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     SchemaRegistry(d).get_structured_sources("ex.test")
            []
        """
        from .routing import StructuredSourceSpec

        p = self._structured_path(domain.lower())
        if not p.is_file():
            return []
        data = json.loads(p.read_text(encoding="utf-8"))
        raw_sources = data.get("sources") or {}
        return [StructuredSourceSpec.from_dict(raw_sources[k]) for k in sorted(raw_sources)]

    def rollback(self, domain: str, template: str, version: Optional[int] = None) -> SchemaVersionMeta:
        """Atomically revert the active schema and fingerprints to `version` or `previous_schema_version`.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     _ = reg.register("ex.test", "p", to_ir({"t": T.css("h1").text()}))
            ...     _ = reg.register("ex.test", "p", to_ir({"t": T.css("h2").text()}))
            ...     reg.rollback("ex.test", "p").schema_version
            1
        """
        with self._lock:
            bundle = self._load_bundle(domain, template)
            cur_ver = bundle.get("active_version")
            versions = bundle.get("versions", {})
            if cur_ver is None or str(cur_ver) not in versions:
                raise KeyError(f"no active schema for ({domain!r}, {template!r})")
            target = version if version is not None else versions[str(cur_ver)].get("previous_schema_version")
            if target is None or str(target) not in versions:
                raise KeyError(f"no rollback target version for ({domain!r}, {template!r})")
            bundle["active_version"] = int(target)
            _atomic_write_json(self._index_path(domain, template), bundle)
            self._revision += 1
            return _meta_from_dict(versions[str(target)])

    def resolve(
        self,
        *,
        url: str = "",
        html: str = "",
        template: Optional[str] = None,
        backend: Optional[str] = None,
        mode: Optional[Literal["legacy", "auto", "strict"]] = None,
        task: Optional[str] = None,
    ) -> Plan:
        """Select the best matching active schema for `url` / `html` layout and compile it.

        When `mode="legacy"` (the default for backward compatibility) or an explicit `template=` is given, preserves
        domain + mobile priority lookup. When `mode="auto"` or `"strict"`, probes all active templates by
        `TemplateMatchSpec` (or selectors derived from IR) and raises `TemplateRouteError` on `unknown` or `ambiguous`.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     _ = reg.register("shop.test", "mobile", to_ir({"t": T.css("p").text()}))
            ...     p = reg.resolve(url="https://shop.test/item", html='<main class="mobile-catalog"><p>M</p></main>')
            ...     p.extract('<main class="mobile-catalog"><p>M</p></main>')
            {'t': 'M'}
        """
        domain = (urlsplit(url).hostname or "").lower()
        eff_mode = mode or self.resolve_mode
        if template or eff_mode == "legacy" or (not html and eff_mode == "auto"):
            fp = template_fingerprint(html, url=url)
            candidates: List[str] = []
            if template:
                candidates.append(template)
            else:
                if fp["layout_kind"] == "mobile":
                    candidates.extend(["mobile", "catalog_mobile", "product_mobile"])
                candidates.extend(["product", "catalog", "default"])
                prefix = re.sub(r"[^a-zA-Z0-9._-]", "_", domain) + "__" if domain else ""
                for p in sorted(self.root.glob(f"{prefix}*.json")):
                    if p.name.endswith("____structured__.json"):
                        continue
                    tname = p.stem[len(prefix) :]
                    if tname not in candidates:
                        candidates.append(tname)
            for cand_tpl in candidates:
                meta = self.get_active(domain, cand_tpl)
                if meta is not None:
                    return Plan.from_ir(
                        meta.ir,
                        backend=backend or meta.engine,
                        adaptive_state=meta.adaptive_state,
                    )
            raise KeyError(f"no active schema found in SchemaRegistry for domain={domain!r}")

        from .routing import TemplateMatchSpec, TemplateRouteError, TemplateRouter, TemplateVariant, derive_match_spec_from_ir

        metas = self.list_active(domain, task=task)
        if not metas:
            raise KeyError(f"no active schema found in SchemaRegistry for domain={domain!r}")

        meta_by_name = {m.template: m for m in metas}
        variants: List[TemplateVariant] = []
        for m in metas:
            ms = TemplateMatchSpec.from_dict(m.match) if m.match is not None else derive_match_spec_from_ir(m.ir, task=task or "default")
            if ms is not None:
                variants.append(TemplateVariant(m.template, m.ir, ms, adaptive_state=m.adaptive_state, is_ir=True))

        if not variants:
            raise TemplateRouteError(
                "unknown",
                f"no routable template match specs found for domain={domain!r}",
                candidates=[m.template for m in metas],
            )

        eng = backend or metas[0].engine or "lite"
        router = TemplateRouter(variants, backend=eng, classify_pages=False)
        p_out = router.probe(html, url=url, task=task)
        signals = tuple(p_out["signals"])
        if p_out["multiplicity_ambiguous"]:
            raise TemplateRouteError(
                "ambiguous",
                "; ".join(p_out["multiplicity_ambiguous"]),
                candidates=[v.name for v in p_out["matched_variants"]],
                matched_signals=signals,
            )

        matched: List[TemplateVariant] = list(p_out["matched_variants"])
        if len(matched) > 1:
            ac = p_out["active_counts"]
            active_ok = [
                v
                for v in matched
                if v.match.active_css
                and ac.get(v.name, 0) >= v.match.min_roots
                and (v.match.max_roots is None or ac.get(v.name, 0) <= v.match.max_roots)
            ]
            inactive_others = all(
                v.match.active_css is not None and ac.get(v.name, 0) == 0 for v in matched if v not in active_ok
            )
            if len(active_ok) == 1 and inactive_others:
                matched = active_ok
            else:
                raise TemplateRouteError(
                    "ambiguous",
                    f"multiple templates matched for domain={domain!r}: {[v.name for v in matched]}",
                    candidates=[v.name for v in matched],
                    matched_signals=signals,
                )

        if not matched:
            raise TemplateRouteError(
                "unknown",
                f"no active template matched HTML for domain={domain!r}",
                candidates=[m.template for m in metas],
                matched_signals=signals,
            )

        chosen = meta_by_name[matched[0].name]
        return Plan.from_ir(
            chosen.ir,
            backend=backend or chosen.engine,
            adaptive_state=chosen.adaptive_state,
        )

    def _build_router(
        self,
        domain: str,
        *,
        contract: Optional[DataContract] = None,
        backend: Optional[str] = None,
        classify_pages: bool = True,
        empty_ok_tasks: Sequence[str] = ("search",),
        identity_fields: Sequence[str] = ("sku",),
        reconcile_fields: Optional[Sequence[str]] = None,
        coerce_scalars: bool = True,
        ascii_digits_only: bool = True,
        max_int_digits: Optional[int] = 9,
    ) -> Tuple["TemplateRouter", Dict[str, SchemaVersionMeta]]:
        from .routing import TemplateMatchSpec, TemplateRouter, TemplateVariant, derive_match_spec_from_ir

        dom = domain.lower()
        metas = self.list_active(dom)
        meta_by_name = {m.template: m for m in metas}
        structured = self.get_structured_sources(dom)
        eff_backend = backend or (metas[0].engine if metas else "lite")

        ckey = (
            dom,
            eff_backend,
            bool(classify_pages),
            tuple(empty_ok_tasks),
            tuple(identity_fields),
            tuple(reconcile_fields) if reconcile_fields is not None else None,
            bool(coerce_scalars),
            bool(ascii_digits_only),
            max_int_digits,
            id(contract) if contract is not None else None,
            self._domain_stamp(dom),
        )
        cached = self._router_cache.get(ckey)
        if cached is not None:
            return cached, meta_by_name

        variants: List[TemplateVariant] = []
        for m in metas:
            ms = TemplateMatchSpec.from_dict(m.match) if m.match is not None else derive_match_spec_from_ir(m.ir)
            if ms is None:
                continue
            v_contract = contract
            if v_contract is None and isinstance(m.extra.get("contract"), dict):
                v_contract = DataContract.from_dict(m.extra["contract"])
            variants.append(
                TemplateVariant(
                    m.template,
                    m.ir,
                    ms,
                    contract=v_contract,
                    contract_version=m.contract_version,
                    adaptive_state=m.adaptive_state,
                    is_ir=True,
                )
            )

        router = TemplateRouter(
            variants,
            structured_sources=structured,
            contract=contract,
            backend=eff_backend,
            classify_pages=classify_pages,
            empty_ok_tasks=empty_ok_tasks,
            identity_fields=identity_fields,
            reconcile_fields=reconcile_fields,
            coerce_scalars=coerce_scalars,
            ascii_digits_only=ascii_digits_only,
            max_int_digits=max_int_digits,
        )
        self._router_cache[ckey] = router
        return router, meta_by_name

    def route(
        self,
        html: str,
        *,
        url: str = "",
        domain: str = "",
        task: Optional[str] = None,
        page: int = 1,
        expected: Optional[Mapping[str, Any]] = None,
        contract: Optional[DataContract] = None,
        gate: Optional[str] = None,
        backend: Optional[str] = None,
        empty_ok_tasks: Sequence[str] = ("search",),
        identity_fields: Sequence[str] = ("sku",),
        reconcile_fields: Optional[Sequence[str]] = None,
        coerce_scalars: bool = True,
        ascii_digits_only: bool = True,
        max_int_digits: Optional[int] = 9,
        meta: Optional[dict] = None,
        fetch: Optional[Callable[..., Any]] = None,
        repair: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        repair_batch: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, str]]]] = None,
        validation_samples: Optional[Sequence[str]] = None,
        commit_state: bool = True,
    ) -> "RouteDecision":
        """Route, extract in isolation, cross-check structured sources, and commit state only on accepted runs.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry, TemplateMatchSpec
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     _ = reg.register("shop.test", "table", to_ir({"sku": T.css("table").attr("data-sku"), "price": T.css("td").text()}), match=TemplateMatchSpec(root_css="table[data-sku]"))
            ...     reg.route('<table data-sku="42"><tr><td>70</td></tr></table>', url="https://shop.test/p/42").as_tuple()
            ('table', {'sku': '42', 'price': '70'})
        """
        dom = (domain or urlsplit(url).hostname or "").lower()
        router, meta_by_name = self._build_router(
            dom,
            contract=contract,
            backend=backend,
            classify_pages=True,
            empty_ok_tasks=empty_ok_tasks,
            identity_fields=identity_fields,
            reconcile_fields=reconcile_fields,
            coerce_scalars=coerce_scalars,
            ascii_digits_only=ascii_digits_only,
            max_int_digits=max_int_digits,
        )
        decision = router.route(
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
        )
        if commit_state and decision.accepted and decision.template and decision.template in meta_by_name:
            orig_meta = meta_by_name[decision.template]
            if decision.repaired and decision.repaired_ir is not None:
                self.register(
                    dom,
                    decision.template,
                    decision.repaired_ir,
                    adaptive_state=decision.adaptive_state,
                    contract_version=orig_meta.contract_version,
                    prompt_version=orig_meta.prompt_version,
                    prompt_hash=orig_meta.prompt_hash,
                    model=orig_meta.model,
                    engine=backend or orig_meta.engine,
                    extra=orig_meta.extra,
                    match=orig_meta.match,
                )
            elif decision.adaptive_state is not None and decision.adaptive_state != orig_meta.adaptive_state:
                self.update_adaptive_state(
                    dom,
                    decision.template,
                    decision.adaptive_state,
                    version=orig_meta.schema_version,
                )
        return decision

    def route_items(
        self,
        html: str,
        *,
        item_css: str,
        url: str = "",
        domain: str = "",
        task: Optional[str] = None,
        expected: Optional[Mapping[str, Any]] = None,
        fragment: Optional[str] = None,
        contract: Optional[DataContract] = None,
        backend: Optional[str] = None,
        identity_fields: Sequence[str] = ("sku",),
        reconcile_fields: Optional[Sequence[str]] = None,
        coerce_scalars: bool = True,
        ascii_digits_only: bool = True,
        max_int_digits: Optional[int] = 9,
    ) -> "CatalogRouteResult":
        """Route a mixed catalog container item by item using all registered templates for `domain`.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry, TemplateMatchSpec
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     _ = reg.register("shop.test", "card", to_ir({"sku": T.css("main").attr("data-sku")}), match=TemplateMatchSpec(root_css="main[data-sku]"))
            ...     reg.route_items('<div><main data-sku="1"></main><aside>ad</aside></div>', item_css="div > *", domain="shop.test").records
            [{'sku': '1'}]
        """
        dom = (domain or urlsplit(url).hostname or "").lower()
        router, _ = self._build_router(
            dom,
            contract=contract,
            backend=backend,
            classify_pages=True,
            identity_fields=identity_fields,
            reconcile_fields=reconcile_fields,
            coerce_scalars=coerce_scalars,
            ascii_digits_only=ascii_digits_only,
            max_int_digits=max_int_digits,
        )
        return router.route_items(
            html,
            item_css=item_css,
            url=url,
            task=task,
            expected=expected,
            fragment=fragment,
        )

    def onboard_variant(
        self,
        domain: str,
        *,
        train_samples: Sequence[str],
        holdout_samples: Sequence[str] = (),
        negative_samples: Sequence[str] = (),
        candidate: Optional[Any] = None,
        generate_fn: Optional[Callable[[str, Optional[str], int], Any]] = None,
        contract: Optional[DataContract] = None,
        expected_holdout: Optional[Sequence[Mapping[str, Any]]] = None,
        template: Optional[str] = None,
        match: Optional[Union["TemplateMatchSpec", Mapping[str, Any]]] = None,
        task: str = "default",
        query: Optional[str] = None,
        engine: str = "lite",
        prompt_version: int = 1,
        contract_version: int = 1,
        model: str = "",
        allow_follow: bool = False,
        coerce_scalars: bool = True,
        ascii_digits_only: bool = True,
        max_int_digits: Optional[int] = 9,
        max_attempts: int = 2,
    ) -> "VariantOnboardingResult":
        """Validate an LLM or Crawl4AI variant candidate in isolation before publishing to `SchemaRegistry`.

        Examples:
            >>> import tempfile
            >>> from oxide_parse import T, to_ir
            >>> from oxide_parse.resilience import SchemaRegistry
            >>> with tempfile.TemporaryDirectory() as d:
            ...     reg = SchemaRegistry(d)
            ...     res = reg.onboard_variant("shop.test", train_samples=['<table data-sku="42"><tr><td>70</td></tr></table>'], candidate={"template": "table", "match": {"root_css": "table[data-sku]"}, "ir": to_ir({"sku": T.css("table").attr("data-sku")})})
            ...     res.accepted, res.template
            (True, 'table')
        """
        from . import migrate, prompts
        from .routing import (
            TemplateMatchSpec,
            TemplateRouter,
            TemplateVariant,
            VariantOnboardingResult,
            _contains_network_ops,
            derive_match_spec_from_ir,
        )

        if not train_samples:
            raise ValueError("onboard_variant(): `train_samples` must not be empty")
        if expected_holdout is not None and len(expected_holdout) != len(holdout_samples):
            raise ValueError("onboard_variant(): `expected_holdout` length must match `holdout_samples`")
        if candidate is None and generate_fn is None:
            raise ValueError("onboard_variant(): provide either `candidate` or `generate_fn`")

        for idx, smp in enumerate((*train_samples, *holdout_samples)):
            pcls = classify_document(smp)
            if not pcls.is_valid_sample or pcls.kind == "empty_results":
                return VariantOnboardingResult(
                    accepted=False,
                    status="rejected",
                    reasons=(f"sample {idx} rejected by classifier ({pcls.kind})",),
                )

        prompt = prompts.build_variant_onboarding_prompt(
            train_samples,
            fields=list(contract.fields) if contract else None,
            query=query,
        )
        prompt_hash = hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:16]

        def _parse_candidate(raw_cand: Any) -> Tuple[Optional[str], Optional[str], Optional[TemplateMatchSpec], Optional[Dict[str, Any]], List[str]]:
            obj = raw_cand
            if isinstance(obj, str):
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", obj.strip(), flags=re.I | re.S)
                try:
                    obj = json.loads(cleaned)
                except ValueError as exc:
                    return None, None, None, None, [f"invalid candidate JSON: {exc}"]
            if not isinstance(obj, Mapping):
                return None, None, None, None, ["candidate must be a dict or JSON object"]
            if obj.get("status") == "insufficient_evidence":
                return "insufficient_evidence", None, None, None, [str(obj.get("reason", "insufficient evidence"))]

            if "ir" in obj and isinstance(obj["ir"], Mapping):
                cand_ir = dict(obj["ir"])
                tpl_name = str(template or obj.get("template") or "variant")
                m_raw = match if match is not None else obj.get("match")
            elif "baseSelector" in obj or "fields" in obj:
                try:
                    cand_ir = migrate.from_crawl4ai(dict(obj))
                except Exception as exc:
                    return None, None, None, None, [f"Crawl4AI migration error: {exc}"]
                tpl_name = str(template or obj.get("name") or "variant")
                base_sel = obj.get("baseSelector")
                m_raw = match if match is not None else ({"root_css": str(base_sel), "task": task} if base_sel else None)
            else:
                cand_ir = dict(obj)
                tpl_name = str(template or "variant")
                m_raw = match

            if not allow_follow and _contains_network_ops(cand_ir):
                return None, None, None, None, ["network operations (follow/paginate) are disallowed during variant onboarding"]
            ir_errs = validate_ir(cand_ir, backend=engine)
            if ir_errs:
                return None, None, None, None, [f"invalid IR: {'; '.join(ir_errs)}"]

            try:
                ms = (
                    TemplateMatchSpec.from_dict({**dict(m_raw), "task": task} if isinstance(m_raw, Mapping) and "task" not in m_raw else m_raw)
                    if m_raw is not None
                    else derive_match_spec_from_ir(cand_ir, task=task)
                )
            except Exception as exc:
                return None, None, None, None, [f"invalid TemplateMatchSpec: {exc}"]
            if ms is None:
                return None, None, None, None, ["candidate lacks positive root/required CSS match rules"]
            return "ok", tpl_name, ms, cand_ir, []

        total_trials = 1 if candidate is not None else max(1, int(max_attempts))
        feedback: Optional[str] = None
        last_reasons: List[str] = []
        last_tpl: Optional[str] = None
        last_match: Optional[TemplateMatchSpec] = None
        last_ir: Optional[Dict[str, Any]] = None

        for attempt in range(1, total_trials + 1):
            raw_cand = candidate if candidate is not None else generate_fn(prompt, feedback, attempt)  # type: ignore[misc]
            c_status, tpl_name, ms, cand_ir, parse_errs = _parse_candidate(raw_cand)
            if c_status == "insufficient_evidence":
                return VariantOnboardingResult(
                    accepted=False,
                    status="insufficient_evidence",
                    attempts=attempt,
                    reasons=tuple(parse_errs),
                )
            if parse_errs or tpl_name is None or ms is None or cand_ir is None:
                last_reasons = parse_errs or ["candidate parsing failed"]
                feedback = "\n".join(last_reasons)
                continue

            last_tpl, last_match, last_ir = tpl_name, ms, cand_ir
            cand_var = TemplateVariant(tpl_name, cand_ir, ms, contract=contract, contract_version=contract_version, is_ir=True)
            router = TemplateRouter(
                [cand_var],
                contract=contract,
                backend=engine,
                classify_pages=True,
                coerce_scalars=coerce_scalars,
                ascii_digits_only=ascii_digits_only,
                max_int_digits=max_int_digits,
            )

            trial_errs: List[str] = []
            for neg_i, neg_html in enumerate(negative_samples):
                neg_probe = router.probe(neg_html, task=task)
                if neg_probe["matched_variants"] or neg_probe["multiplicity_ambiguous"]:
                    trial_errs.append(f"negative_sample[{neg_i}] matched candidate template {tpl_name!r}")

            for tr_i, tr_html in enumerate(train_samples):
                dec = router.route(tr_html, task=task)
                if not dec.accepted or dec.template != tpl_name:
                    trial_errs.append(f"train_sample[{tr_i}] failed ({dec.status}): {'; '.join(dec.reasons)}")

            for ho_i, ho_html in enumerate(holdout_samples):
                exp_row = expected_holdout[ho_i] if expected_holdout is not None else None
                dec = router.route(ho_html, task=task, expected=exp_row)
                if not dec.accepted or dec.template != tpl_name:
                    trial_errs.append(f"holdout_sample[{ho_i}] failed ({dec.status}): {'; '.join(dec.reasons)}")
                elif exp_row is not None and isinstance(dec.data, dict):
                    for ek, ev in exp_row.items():
                        if dec.data.get(ek) != ev:
                            trial_errs.append(f"holdout_sample[{ho_i}] {ek!r}={dec.data.get(ek)!r} != {ev!r}")

            if not trial_errs:
                meta = self.register(
                    domain,
                    tpl_name,
                    cand_ir,
                    contract_version=contract_version,
                    prompt_version=prompt_version,
                    prompt_hash=prompt_hash,
                    model=model,
                    engine=engine,
                    corpus=[*train_samples, *holdout_samples],
                    contract=contract if not coerce_scalars else None,
                    match=ms,
                )
                return VariantOnboardingResult(
                    accepted=True,
                    status="registered",
                    template=tpl_name,
                    match=ms,
                    ir=cand_ir,
                    schema_version=meta.schema_version,
                    attempts=attempt,
                    reasons=(),
                )

            last_reasons = trial_errs
            feedback = "\n".join(trial_errs)

        return VariantOnboardingResult(
            accepted=False,
            status="rejected",
            template=last_tpl,
            match=last_match,
            ir=last_ir,
            attempts=total_trials,
            reasons=tuple(dict.fromkeys(last_reasons)) or ("candidate rejected",),
        )


@dataclass(frozen=True)
class DriftReport:
    """Statistical comparison between a live extraction batch and recorded baseline metrics.

    Examples:
        >>> from oxide_parse.resilience import DriftDetector
        >>> dd = DriftDetector()
        >>> dd.observe([{"price": 100.0}, {"price": 102.0}])
        >>> dd.check([{"price": 10.0}, {"price": 11.0}]).drifted
        True
    """

    drifted: bool
    reasons: Tuple[str, ...]
    coverage_delta: Dict[str, float]
    count_ratio: Optional[float]


class DriftDetector:
    """Detect extraction coverage drops, cardinality collapses, and numeric shifts without calling an LLM (§10).

    Examples:
        >>> from oxide_parse.resilience import DriftDetector
        >>> dd = DriftDetector()
        >>> dd.observe([{"name": "A", "price": 50.0}, {"name": "B", "price": 55.0}])
        >>> dd.check([{"name": "C"}, {"name": "D"}]).drifted
        True
    """

    def __init__(self, *, max_coverage_drop: float = 0.10, min_count_ratio: float = 0.5, max_median_shift: float = 0.5) -> None:
        """Create a `DriftDetector` configured with baseline sensitivity thresholds."""
        self.max_coverage_drop = max_coverage_drop
        self.min_count_ratio = min_count_ratio
        self.max_median_shift = max_median_shift
        self._baseline_cov: Dict[str, float] = {}
        self._baseline_count: Optional[int] = None
        self._baseline_medians: Dict[str, float] = {}

    def observe(self, records: Sequence[Dict[str, Any]]) -> None:
        """Record baseline field coverage, record count, and numeric medians from verified batches.

        Examples:
            >>> from oxide_parse.resilience import DriftDetector
            >>> dd = DriftDetector()
            >>> dd.observe([{"price": 100.0}])
            >>> dd.check([{"price": 105.0}]).drifted
            False
        """
        n = len(records)
        self._baseline_count = n
        if n == 0:
            self._baseline_cov = {}
            self._baseline_medians = {}
            return
        keys = sorted({str(k) for r in records for k in r.keys()})
        self._baseline_cov = {k: sum(1 for r in records if _is_populated_value(r.get(k))) / n for k in keys}
        medians: Dict[str, float] = {}
        for k in keys:
            nums = [
                float(_scalar_value(r[k]))
                for r in records
                if isinstance(_scalar_value(r.get(k)), (int, float)) and not isinstance(_scalar_value(r.get(k)), bool)
            ]
            if nums:
                medians[k] = float(statistics.median(nums))
        self._baseline_medians = medians

    def check(self, records: Sequence[Dict[str, Any]], *, contract: Optional[DataContract] = None) -> DriftReport:
        """Check `records` against observed baseline statistics (and optional `DataContract`).

        Examples:
            >>> from oxide_parse.resilience import DriftDetector
            >>> dd = DriftDetector()
            >>> dd.observe([{"title": "A", "price": 100.0}])
            >>> dd.check([{"title": "B", "price": 100.0}]).drifted
            False
        """
        reasons: List[str] = []
        n = len(records)
        cov_delta: Dict[str, float] = {}
        count_ratio = (n / self._baseline_count) if (self._baseline_count and self._baseline_count > 0) else None
        if count_ratio is not None and count_ratio < self.min_count_ratio:
            reasons.append(f"record count ratio {count_ratio:.2f} below {self.min_count_ratio:.2f}")

        for k, base_c in self._baseline_cov.items():
            cur_c = (sum(1 for r in records if _is_populated_value(r.get(k))) / n) if n > 0 else 0.0
            delta = cur_c - base_c
            cov_delta[k] = delta
            if delta < -self.max_coverage_drop:
                reasons.append(f"coverage for {k!r} dropped by {-delta:.2f} ({base_c:.2f} -> {cur_c:.2f})")

        for k, base_med in self._baseline_medians.items():
            if base_med == 0:
                continue
            nums = [
                float(_scalar_value(r[k]))
                for r in records
                if isinstance(_scalar_value(r.get(k)), (int, float)) and not isinstance(_scalar_value(r.get(k)), bool)
            ]
            if nums:
                cur_med = float(statistics.median(nums))
                shift = abs(cur_med - base_med) / abs(base_med)
                if shift > self.max_median_shift:
                    reasons.append(f"median for {k!r} shifted by {shift:.2f} ({base_med:.2f} -> {cur_med:.2f})")

        if contract is not None:
            rep = evaluate_contract(contract, list(records))
            if not rep.passed:
                reasons.extend(rep.reasons)

        return DriftReport(
            drifted=bool(reasons),
            reasons=tuple(dict.fromkeys(reasons)),
            coverage_delta=cov_delta,
            count_ratio=count_ratio,
        )


class _DomNode:
    def __init__(self, tag: str, attrs: Optional[List[Tuple[str, Optional[str]]]] = None, text: str = "") -> None:
        self.tag = tag
        self.attrs: List[Tuple[str, Optional[str]]] = list(attrs or [])
        self.children: List[_DomNode] = []
        self.text = text

    def get_attr(self, name: str) -> Optional[str]:
        for k, v in self.attrs:
            if k.lower() == name.lower():
                return v
        return None

    def set_attr(self, name: str, value: Optional[str]) -> None:
        for i, (k, _) in enumerate(self.attrs):
            if k.lower() == name.lower():
                self.attrs[i] = (name, value)
                return
        self.attrs.append((name, value))

    def remove_attr(self, name: str) -> None:
        self.attrs = [(k, v) for k, v in self.attrs if k.lower() != name.lower()]


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DomNode("#root")
        self.stack: List[_DomNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        node = _DomNode(tag.lower(), attrs)
        self.stack[-1].children.append(node)
        if tag.lower() not in _VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        self.stack[-1].children.append(_DomNode(tag.lower(), attrs))

    def handle_endtag(self, tag: str) -> None:
        tl = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tl:
                del self.stack[i:]
                break

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(_DomNode("#text", text=data))


def _serialize_dom(node: _DomNode) -> str:
    if node.tag == "#root":
        return "".join(_serialize_dom(c) for c in node.children)
    if node.tag == "#text":
        return _html_escape(node.text, quote=False)
    attr_parts = []
    for k, v in node.attrs:
        if v is None:
            attr_parts.append(f" {k}")
        else:
            attr_parts.append(f' {k}="{_html_escape(v, quote=True)}"')
    attrs_str = "".join(attr_parts)
    if node.tag in _VOID_TAGS:
        return f"<{node.tag}{attrs_str}>"
    inner = "".join(_serialize_dom(c) for c in node.children)
    return f"<{node.tag}{attrs_str}>{inner}</{node.tag}>"


def _walk_elements(node: _DomNode) -> Iterable[_DomNode]:
    for c in node.children:
        if c.tag != "#text":
            yield c
            yield from _walk_elements(c)


def mutate_html(html: str, op: str, **kwargs: Any) -> str:
    """Apply deterministic DOM mutations (`rename_class`, `remove_class`, `hash_classes`, `change_id`,
    `add_wrapper`, `remove_wrapper`, `shuffle_children`, `insert_ad`, `add_struck_price`, `swap_tag`, `mobile_layout`).

    Examples:
        >>> from oxide_parse.resilience import mutate_html
        >>> mutate_html('<span class="price">70</span>', 'rename_class', old='price', new='cost')
        '<span class="cost">70</span>'
    """
    builder = _TreeBuilder()
    builder.feed(html)
    builder.close()
    root = builder.root

    if op == "rename_class":
        old, new = str(kwargs["old"]), str(kwargs["new"])
        for el in _walk_elements(root):
            cls = el.get_attr("class")
            if cls is not None:
                toks = [new if t == old else t for t in cls.split()]
                el.set_attr("class", " ".join(toks))
    elif op == "remove_class":
        target = kwargs.get("name")
        for el in _walk_elements(root):
            if target is None:
                el.remove_attr("class")
            else:
                cls = el.get_attr("class")
                if cls is not None:
                    toks = [t for t in cls.split() if t != target]
                    if toks:
                        el.set_attr("class", " ".join(toks))
                    else:
                        el.remove_attr("class")
    elif op == "hash_classes":
        prefix = str(kwargs.get("prefix", "css-"))
        for el in _walk_elements(root):
            cls = el.get_attr("class")
            if cls is not None:
                hashed = []
                for t in cls.split():
                    h = hashlib.sha1(t.encode("utf-8")).hexdigest()[:6]
                    hashed.append(f"{prefix}{h}")
                el.set_attr("class", " ".join(hashed))
    elif op == "change_id":
        old_id, new_id = str(kwargs["old"]), str(kwargs["new"])
        for el in _walk_elements(root):
            if el.get_attr("id") == old_id:
                el.set_attr("id", new_id)
            for a_k, a_v in list(el.attrs):
                if a_v == old_id:
                    el.set_attr(a_k, new_id)
    elif op == "add_wrapper":
        target_tag = str(kwargs["tag"]).lower()
        wrap_tag = str(kwargs.get("wrapper_tag", "div")).lower()
        wrap_class = kwargs.get("wrapper_class")
        for parent in [root, *list(_walk_elements(root))]:
            new_kids: List[_DomNode] = []
            for ch in parent.children:
                if ch.tag == target_tag:
                    w = _DomNode(wrap_tag, [("class", str(wrap_class))] if wrap_class else None)
                    w.children.append(ch)
                    new_kids.append(w)
                else:
                    new_kids.append(ch)
            parent.children = new_kids
    elif op == "remove_wrapper":
        wrap_tag = str(kwargs["wrapper_tag"]).lower()
        for parent in [root, *list(_walk_elements(root))]:
            new_kids = []
            for ch in parent.children:
                if ch.tag == wrap_tag:
                    new_kids.extend(ch.children)
                else:
                    new_kids.append(ch)
            parent.children = new_kids
    elif op == "shuffle_children":
        parent_tag = kwargs.get("parent_tag")
        targets = [root] if parent_tag is None else [el for el in _walk_elements(root) if el.tag == str(parent_tag).lower()]
        for p in targets:
            elems = [c for c in p.children if c.tag != "#text"]
            if len(elems) >= 2:
                elems.reverse()
                it = iter(elems)
                p.children = [next(it) if c.tag != "#text" else c for c in p.children]
    elif op == "insert_ad":
        parent_tag = kwargs.get("parent_tag")
        ad_html = str(kwargs.get("ad_html", '<div class="ad banner">Sponsored</div>'))
        sub = _TreeBuilder()
        sub.feed(ad_html)
        sub.close()
        target = root if parent_tag is None else next((el for el in _walk_elements(root) if el.tag == str(parent_tag).lower()), root)
        pos = min(int(kwargs.get("position", 1)), len(target.children))
        for offset, node in enumerate(sub.root.children):
            target.children.insert(pos + offset, node)
    elif op == "add_struck_price":
        price_class = str(kwargs.get("class_name", "price"))
        struck_val = str(kwargs.get("struck_value", "100"))
        new_val = str(kwargs.get("new_value", "70"))
        new_tag = str(kwargs.get("new_tag", "strong")).lower()
        new_class = str(kwargs.get("new_class", "now"))
        for parent in [root, *list(_walk_elements(root))]:
            out_kids: List[_DomNode] = []
            for ch in parent.children:
                cls = ch.get_attr("class") or ""
                if price_class in cls.split():
                    struck = _DomNode("del", [("class", cls)])
                    struck.children.append(_DomNode("#text", text=struck_val))
                    fresh = _DomNode(new_tag, [("class", new_class)])
                    fresh.children.append(_DomNode("#text", text=new_val))
                    out_kids.extend([struck, fresh])
                else:
                    out_kids.append(ch)
            parent.children = out_kids
    elif op == "swap_tag":
        old_t, new_t = str(kwargs["old"]).lower(), str(kwargs["new"]).lower()
        for el in _walk_elements(root):
            if el.tag == old_t:
                el.tag = new_t
    elif op == "mobile_layout":
        container = _DomNode("main", [("class", "mobile-catalog"), ("data-device", "mobile")])
        container.children = root.children
        root.children = [container]
    else:
        raise ValueError(f"unknown mutate_html op: {op!r}")

    return _serialize_dom(root)


from .routing import (  # noqa: E402
    CatalogRouteResult,
    RouteDecision,
    RouteItemResult,
    StructuredSourceSpec,
    TemplateMatchSpec,
    TemplateRouteError,
    TemplateRouter,
    TemplateVariant,
    VariantOnboardingResult,
    derive_match_spec_from_ir,
)
