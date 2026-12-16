"""Declarative HTML and JSON extraction compiler backed by Rust.

Build schemas using the `T` expression builder, serialize or inspect them as JSON-compatible IR, and execute them on
single-pass streaming (`stream`), arena DOM (`lite`), html5ever DOM (`scraper`), or `json` backends. Network IO and
LLM calls stay outside the core via `Session`, `follow`, `paginate`, and `adaptive` repair callbacks.

Examples:
    Extract structured fields from HTML:

    >>> from oxide_parse import T, compile
    >>> html = "<h1>Shop</h1><div class='p'><b>Item</b><i>$12.50</i></div>"
    >>> schema = {"title": T.css("h1").text(), "items": T.css(".p").map({"name": T.css("b").text(), "price": T.css("i").text().float()})}
    >>> compile(schema, backend="auto").extract(html)
    {'title': 'Shop', 'items': [{'name': 'Item', 'price': 12.5}]}

    Round-trip a schema through JSON IR and back to Python code:

    >>> from oxide_parse import decompile, to_ir
    >>> ir = to_ir({"title": T.css("h1").text().strip()})
    >>> print(decompile(ir).strip())
    from oxide_parse import T
    <BLANKLINE>
    schema = {
        'title': T.css('h1').text().strip(),
    }
"""
from .crawl import CrawlPage, acrawl, canonicalize_url, crawl, guard_fetch, validate_fetch_url
from .decompile import decompile
from .expr import Expr, T, calc, coalesce, follow, if_, let_, paginate, to_ir, var
from .functions import fn
from .integrations import Integration, MissingIntegrationError, with_integrations
from .extensions import call, load_plugin, register_plugin, udf, unregister
from .formats import (
    FORMATS,
    FormatCodec,
    FormatRegistry,
    available_formats,
    dumps_format,
    get_format,
    loads_format,
    register_format,
    unregister_format,
)
from .plan import (
    Detailed,
    EngineInfo,
    OxideParseError,
    OxideParseFallbackWarning,
    Plan,
    RepairResult,
    Session,
    compile,
    decode_html,
    distill,
    engines,
    extract,
    extract_pdf_text,
    ir_schema,
    markdown,
    validate_ir,
)
from .resilience import (
    CatalogRouteResult,
    ContractReport,
    ContractViolationError,
    DataContract,
    DiagnosticReport,
    DriftDetector,
    DriftReport,
    FieldSpec,
    GenerationResult,
    PageClassification,
    RouteDecision,
    RouteItemResult,
    SchemaRegistry,
    SchemaVersionMeta,
    SmartPlan,
    StructuredSourceSpec,
    TemplateMatchSpec,
    TemplateRouteError,
    TemplateRouter,
    TemplateVariant,
    VariantOnboardingResult,
    browser_visibility_script,
    classify_document,
    compare_schemas,
    derive_match_spec_from_ir,
    evaluate_contract,
    generate_schema,
    mutate_html,
    template_fingerprint,
)

__all__ = [
    "T",
    "Expr",
    "to_ir",
    "if_",
    "fn",
    "Integration",
    "MissingIntegrationError",
    "with_integrations",
    "call",
    "udf",
    "register_plugin",
    "load_plugin",
    "unregister",
    "calc",
    "let_",
    "var",
    "coalesce",
    "follow",
    "paginate",
    "FORMATS",
    "FormatCodec",
    "FormatRegistry",
    "register_format",
    "unregister_format",
    "get_format",
    "available_formats",
    "dumps_format",
    "loads_format",
    "CrawlPage",
    "canonicalize_url",
    "crawl",
    "acrawl",
    "validate_fetch_url",
    "guard_fetch",
    "Plan",
    "compile",
    "extract",
    "decompile",
    "OxideParseError",
    "OxideParseFallbackWarning",
    "engines",
    "EngineInfo",
    "Detailed",
    "RepairResult",
    "Session",
    "decode_html",
    "extract_pdf_text",
    "distill",
    "markdown",
    "validate_ir",
    "ir_schema",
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
__version__ = "0.9.1.10"
