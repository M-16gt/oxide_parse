"""Zero-IO breadth-first crawler helpers built on compiled `oxide_parse` schemas and user `fetch` callbacks.

Provides URL canonicalization, `max_depth` / `max_pages` bounds, same-domain and prefix filtering, and enqueue-time
deduplication so graph cycles and diamond links never fetch a canonical URL twice.

Examples:
    >>> from oxide_parse import T, crawl
    >>> pages = {
    ...     "https://ex.test/": "<h1>Root</h1><a href='/b'>b</a><a href='/c'>c</a>",
    ...     "https://ex.test/b": "<h1>B</h1><a href='/d'>d</a>",
    ...     "https://ex.test/c": "<h1>C</h1><a href='/d'>d</a>",
    ...     "https://ex.test/d": "<h1>D</h1><a href='/'>home</a>",
    ... }
    >>> res = crawl("https://ex.test/", T.css("h1").text(), fetch=lambda url: pages[url], max_depth=2)
    >>> [(p.data, p.depth) for p in res]
    [('Root', 0), ('B', 1), ('C', 1), ('D', 2)]
"""
from __future__ import annotations

import asyncio
import functools
import inspect
import ipaddress
import socket
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Callable, Deque, Dict, Iterable, List, Literal, Optional, Sequence, Set, Tuple, Union
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from .expr import T
from .plan import Backend, OxideParseError, Plan, _unpack_envelope

_CGNAT_NET = ipaddress.IPv4Network("100.64.0.0/10")


@dataclass(frozen=True)
class _ParsedPrefix:
    scheme: str
    host: str
    port: Optional[int]
    path: str
    query: str


@dataclass(frozen=True)
class CrawlPage:
    """Result record produced for each visited URL during `crawl()` or `acrawl()`.

    Examples:
        >>> from oxide_parse import CrawlPage
        >>> CrawlPage(url="https://ex.test/", depth=0, data={"title": "Home"}, links=[])
        CrawlPage(url='https://ex.test/', depth=0, data={'title': 'Home'}, links=[], error=None)
    """

    url: str
    """Canonical URL visited for this page."""
    depth: int
    """Zero-based link distance from the starting seed URL(s)."""
    data: Any
    """Extracted value returned by `schema`, or `None` if an error was collected."""
    links: List[str] = field(default_factory=list)
    """Canonical outgoing URLs accepted by crawl scope rules from this page."""
    error: Optional[str] = None
    """Error message when `on_error="collect"` recorded a failure on this page."""


def _parse_nonstandard_ipv4(host: str) -> Optional[ipaddress.IPv4Address]:
    """Parse decimal/hex/octal shorthand IPv4 hosts like `0x7f000001` or `2130706433`."""
    parts = host.split(".")
    if not (1 <= len(parts) <= 4):
        return None
    nums: List[int] = []
    for p in parts:
        if not p:
            return None
        try:
            if p.startswith(("0x", "0X")):
                if len(p) <= 2 or not all(c in "0123456789abcdefABCDEF" for c in p[2:]):
                    return None
                nums.append(int(p, 16))
            elif len(p) > 1 and p.startswith("0"):
                if not all(c in "01234567" for c in p):
                    return None
                nums.append(int(p, 8))
            else:
                if not p.isdigit():
                    return None
                nums.append(int(p, 10))
        except ValueError:
            return None
    if len(nums) == 1 and 0 <= nums[0] <= 0xFFFFFFFF:
        return ipaddress.IPv4Address(nums[0])
    if len(nums) == 2 and nums[0] <= 0xFF and nums[1] <= 0xFFFFFF:
        return ipaddress.IPv4Address((nums[0] << 24) | nums[1])
    if len(nums) == 3 and nums[0] <= 0xFF and nums[1] <= 0xFF and nums[2] <= 0xFFFF:
        return ipaddress.IPv4Address((nums[0] << 24) | (nums[1] << 16) | nums[2])
    if len(nums) == 4 and all(n <= 0xFF for n in nums):
        return ipaddress.IPv4Address((nums[0] << 24) | (nums[1] << 16) | (nums[2] << 8) | nums[3])
    return None


def _ip_is_non_public(ip: Union[ipaddress.IPv4Address, ipaddress.IPv6Address]) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv4Address) and ip in _CGNAT_NET:
        return True
    return bool(
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _ascii_host(host: str) -> Optional[str]:
    """Return `host` as lowercase ASCII (NFKC + IDNA/punycode), or `None` if invalid.

    HTTP clients (httpx, browsers) map Unicode full stops (U+3002, U+FF0E, U+FF61) and fullwidth digits
    to ASCII *after* URL splitting. Normalizing first ensures the private-network guard, `allowed_hosts`,
    and crawl frontier deduplication evaluate the same host the transport connects to.
    """
    h = host.strip().lower().rstrip(".")
    if h.isascii():
        return h
    try:
        return unicodedata.normalize("NFKC", h).encode("idna").decode("ascii").lower().rstrip(".")
    except (UnicodeError, ValueError):
        return None


def _is_non_public_host(host: str, *, resolve_dns: bool = False) -> bool:
    ascii_host = _ascii_host(host)
    if ascii_host is None:  # not IDNA-encodable: fail closed
        return True
    h = ascii_host
    if h.startswith("[") and h.endswith("]"):
        h = h[1:-1]
    h_no_zone = h.split("%", 1)[0]
    if not h_no_zone or h_no_zone == "localhost" or h_no_zone.endswith(".localhost"):
        return True
    try:
        ip = ipaddress.ip_address(h_no_zone)
    except ValueError:
        v4 = _parse_nonstandard_ipv4(h_no_zone)
        if v4 is not None:
            return _ip_is_non_public(v4)
    else:
        return _ip_is_non_public(ip)
    if not resolve_dns:
        return False
    try:
        infos = socket.getaddrinfo(h_no_zone, None)
    except OSError:
        return True
    if not infos:
        return True
    for _fam, _kind, _proto, _canon, sockaddr in infos:
        addr_str = str(sockaddr[0]).split("%", 1)[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            return True
        if _ip_is_non_public(resolved_ip):
            return True
    return False


def _has_userinfo(url: str, base_url: Optional[str] = None) -> bool:
    for candidate in (url.strip(), urljoin(base_url, url.strip()) if base_url else ""):
        if not candidate:
            continue
        try:
            parts = urlsplit(candidate)
        except ValueError:
            return True
        if parts.username is not None or parts.password is not None:
            return True
    return False


def _default_port_for(scheme: str, port: Optional[int]) -> Optional[int]:
    if (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        return None
    return port


def _compile_allow_prefixes(
    allow_prefixes: Optional[Sequence[str]],
    allowed_schemes: Set[str],
) -> Optional[Tuple[_ParsedPrefix, ...]]:
    if allow_prefixes is None:
        return None
    out: List[_ParsedPrefix] = []
    for raw in allow_prefixes:
        if not isinstance(raw, str) or _has_userinfo(raw):
            raise ValueError(f"invalid allow_prefixes entry: {raw!r}")
        canon = canonicalize_url(raw, sort_query=False, strip_fragment=True, strip_userinfo=True, allowed_schemes=sorted(allowed_schemes))
        if canon is None:
            raise ValueError(f"invalid allow_prefixes entry: {raw!r}")
        parts = urlsplit(canon)
        out.append(
            _ParsedPrefix(
                scheme=parts.scheme.lower(),
                host=(parts.hostname or "").lower(),
                port=_default_port_for(parts.scheme.lower(), parts.port),
                path=parts.path or "/",
                query=parts.query,
            )
        )
    return tuple(out)


def _matches_allow_prefix(canon: str, prefixes: Tuple[_ParsedPrefix, ...]) -> bool:
    parts = urlsplit(canon)
    u_scheme = parts.scheme.lower()
    u_host = (parts.hostname or "").lower()
    u_port = _default_port_for(u_scheme, parts.port)
    u_path = parts.path or "/"
    u_query = parts.query
    for p in prefixes:
        if u_scheme != p.scheme or u_host != p.host or u_port != p.port:
            continue
        if p.path != "/":
            p_base = p.path.rstrip("/")
            if u_path != p.path and not u_path.startswith(p_base + "/"):
                continue
        if p.query and u_query != p.query and not u_query.startswith(p.query + "&"):
            continue
        return True
    return False


def validate_fetch_url(
    url: str,
    *,
    allowed_schemes: Sequence[str] = ("http", "https"),
    allow_private: bool = False,
    allowed_hosts: Optional[Sequence[str]] = None,
    resolve_dns: bool = False,
) -> str:
    """Validate an outbound fetch URL against scheme, userinfo, host allowlist, and private-network rules.

    Raises:
        OxideParseError: When `url` is malformed, uses a disallowed scheme, contains userinfo (`user:pass@`),
            targets a private/loopback/link-local address (`allow_private=False`), or falls outside `allowed_hosts`.

    Examples:
        >>> from oxide_parse import OxideParseError, validate_fetch_url
        >>> validate_fetch_url("https://ex.test/items/1")
        'https://ex.test/items/1'
        >>> try:
        ...     validate_fetch_url("http://169.254.169.254/latest/meta-data/")
        ... except OxideParseError:
        ...     print("blocked")
        blocked
    """
    if not isinstance(url, str) or not url.strip():
        raise OxideParseError("blocked fetch URL: expected a non-empty URL string")
    raw = url.strip()
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise OxideParseError(f"blocked fetch URL {raw!r}: malformed URL ({exc})") from exc
    _ = port
    allowed_set = {s.strip().lower() for s in allowed_schemes if isinstance(s, str) and s.strip()}
    scheme = parts.scheme.lower()
    if scheme not in allowed_set:
        raise OxideParseError(f"blocked fetch URL {raw!r}: scheme {scheme or '<none>'!r} is not in {sorted(allowed_set)}")
    if parts.username is not None or parts.password is not None:
        raise OxideParseError(f"blocked fetch URL {raw!r}: URLs containing userinfo credentials are rejected")
    if not parts.hostname:
        raise OxideParseError(f"blocked fetch URL {raw!r}: missing hostname")
    host = _ascii_host(parts.hostname)
    if host is None:
        raise OxideParseError(f"blocked fetch URL {raw!r}: host is not a valid IDNA name")
    if allowed_hosts is not None:
        host_set = {
            ah
            for h in allowed_hosts
            if isinstance(h, str) and h.strip()
            for ah in (_ascii_host(h),)
            if ah is not None
        }
        if host.rstrip(".") not in host_set:
            raise OxideParseError(f"blocked fetch URL {raw!r}: host {host!r} is not in allowed_hosts")
    if not allow_private and _is_non_public_host(host, resolve_dns=resolve_dns):
        raise OxideParseError(f"blocked fetch URL {raw!r}: private, loopback, or non-public host {host!r}")
    return raw


def guard_fetch(
    fetch: Callable[..., Any],
    *,
    allowed_schemes: Sequence[str] = ("http", "https"),
    allow_private: bool = False,
    allowed_hosts: Optional[Sequence[str]] = None,
    resolve_dns: bool = False,
) -> Callable[..., Any]:
    """Wrap a sync or async `fetch` callback so outbound URLs pass `validate_fetch_url()` before calling `fetch`.

    Works transparently with both `crawl(..., fetch=...)` (`fetch(url)`) and `follow`/`paginate` (`fetch(**request)`).

    Examples:
        >>> from oxide_parse import OxideParseError, guard_fetch
        >>> safe = guard_fetch(lambda url, **_: f"body:{url}")
        >>> safe(url="https://ex.test/p")
        'body:https://ex.test/p'
    """
    if not callable(fetch):
        raise TypeError("guard_fetch() expects a callable `fetch`")

    def _check_args(args: Tuple[Any, ...], kwargs: Dict[str, Any]) -> None:
        if "url" in kwargs:
            target = kwargs["url"]
        elif args:
            target = args[0]
        else:
            raise OxideParseError("blocked fetch call: missing `url` argument")
        validate_fetch_url(
            target,
            allowed_schemes=allowed_schemes,
            allow_private=allow_private,
            allowed_hosts=allowed_hosts,
            resolve_dns=resolve_dns,
        )

    if inspect.iscoroutinefunction(fetch):

        @functools.wraps(fetch)
        async def _guarded_async(*args: Any, **kwargs: Any) -> Any:
            _check_args(args, kwargs)
            return await fetch(*args, **kwargs)

        return _guarded_async

    @functools.wraps(fetch)
    def _guarded_sync(*args: Any, **kwargs: Any) -> Any:
        _check_args(args, kwargs)
        return fetch(*args, **kwargs)

    return _guarded_sync


def canonicalize_url(
    url: str,
    *,
    base_url: Optional[str] = None,
    sort_query: bool = True,
    strip_fragment: bool = True,
    strip_userinfo: bool = True,
    allowed_schemes: Sequence[str] = ("http", "https"),
) -> Optional[str]:
    """Normalize a URL for frontier deduplication, returning `None` for non-navigable links.

    Resolves relative links against `base_url`, lowercases scheme and host, preserves `[IPv6]` brackets, drops
    embedded `user:pass@` userinfo when `strip_userinfo=True`, removes default ports (`:80` / `:443`), normalizes
    an empty path to `"/"`, drops `#fragments` when `strip_fragment=True`, and sorts query parameters when
    `sort_query=True`. Rejects blank strings, in-page anchors (`#...`), invalid ports, and disallowed schemes.

    Args:
        url: Candidate URL or relative link reference.
        base_url: Optional base URL used to resolve relative references.
        sort_query: When `True` (default), sort query pairs alphabetically for canonical equality.
        strip_fragment: When `True` (default), remove URL `#fragment` identifiers.
        strip_userinfo: When `True` (default), omit any `username:password@` credentials from netloc.
        allowed_schemes: Permitted URL schemes (default `("http", "https")`).

    Returns:
        Canonical URL string, or `None` if the URL should be ignored.

    Examples:
        >>> from oxide_parse import canonicalize_url
        >>> canonicalize_url("/items?b=2&a=1#top", base_url="https://Shop.Test:443")
        'https://shop.test/items?a=1&b=2'
        >>> canonicalize_url("http://[::1]:8080/a")
        'http://[::1]:8080/a'
        >>> canonicalize_url("javascript:void(0)") is None
        True
    """
    if not isinstance(url, str):
        return None
    raw = url.strip()
    if not raw or raw.startswith("#"):
        return None
    resolved = urljoin(base_url, raw) if base_url else raw
    try:
        parts = urlsplit(resolved)
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    allowed_set = {s.strip().lower() for s in allowed_schemes if isinstance(s, str) and s.strip()}
    if scheme not in allowed_set or not parts.hostname:
        return None
    host = _ascii_host(parts.hostname)
    if host is None:
        return None
    host_fmt = f"[{host}]" if ":" in host else host
    auth = ""
    if not strip_userinfo and parts.username is not None:
        auth = parts.username
        if parts.password is not None:
            auth += f":{parts.password}"
        auth += "@"
    port_suffix = ""
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        port_suffix = f":{port}"
    netloc = f"{auth}{host_fmt}{port_suffix}"
    path = parts.path or "/"
    query = urlencode(sorted(parse_qsl(parts.query, keep_blank_values=True)), doseq=True) if sort_query and parts.query else parts.query
    fragment = "" if strip_fragment else parts.fragment
    return urlunsplit((scheme, netloc, path, query, fragment))


def _coerce_plan(schema: Any, backend: Backend) -> Plan:
    return schema if isinstance(schema, Plan) else Plan(schema, backend)


def _normalize_links(raw: Any) -> List[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        return [raw]
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, str)]
    return []


def _accepted_url(
    raw: str,
    *,
    base_url: str,
    seed_hosts: Set[str],
    same_domain: bool,
    allow_prefixes: Optional[Tuple[_ParsedPrefix, ...]],
    allowed_schemes: Set[str],
    allow_private: bool,
    sort_query: bool = True,
) -> Optional[str]:
    if not isinstance(raw, str) or _has_userinfo(raw, base_url=base_url):
        return None
    canon = canonicalize_url(raw, base_url=base_url, sort_query=sort_query, allowed_schemes=sorted(allowed_schemes))
    if canon is None:
        return None
    host = (urlsplit(canon).hostname or "").lower()
    if same_domain and host not in seed_hosts:
        return None
    if not allow_private and _is_non_public_host(host):
        return None
    if allow_prefixes is not None and not _matches_allow_prefix(canon, allow_prefixes):
        return None
    return canon


def _extract_page(
    data_plan: Plan,
    link_plan: Plan,
    raw_resp: Any,
    *,
    req_url: str,
    depth: int,
    seed_hosts: Set[str],
    same_domain: bool,
    allow_prefixes: Optional[Tuple[_ParsedPrefix, ...]],
    allowed_schemes: Set[str],
    allow_private: bool,
    sort_query: bool = True,
) -> Tuple[Any, List[str]]:
    body, merged_meta = _unpack_envelope(raw_resp, meta={"base_url": req_url, "depth": depth}, is_json=data_plan.engine == "json")
    eff_url = (merged_meta or {}).get("base_url") or req_url
    data = data_plan.extract(body, meta=merged_meta)
    if data_plan.engine == "xml" and link_plan.engine != "xml":
        raw_links = []
    else:
        raw_links = _normalize_links(link_plan.extract(body, meta=merged_meta))
    accepted: List[str] = []
    for href in raw_links:
        canon = _accepted_url(
            href,
            base_url=eff_url,
            seed_hosts=seed_hosts,
            same_domain=same_domain,
            allow_prefixes=allow_prefixes,
            allowed_schemes=allowed_schemes,
            allow_private=allow_private,
            sort_query=sort_query,
        )
        if canon is not None:
            accepted.append(canon)
    return data, accepted


def crawl(
    seeds: Union[str, Iterable[str]],
    schema: Any,
    *,
    fetch: Callable[..., Any],
    links: Any = None,
    max_depth: int = 2,
    max_pages: int = 100,
    same_domain: bool = True,
    allow_prefixes: Optional[Sequence[str]] = None,
    backend: Backend = "auto",
    on_error: Literal["raise", "skip", "collect"] = "raise",
    allowed_schemes: Sequence[str] = ("http", "https"),
    allow_private: bool = False,
    sort_query: bool = True,
) -> List[CrawlPage]:
    """Run a breadth-first (BFS) crawl starting from `seeds` without owning network IO.

    Marks canonical URLs as seen at enqueue time so cycles and converging branches are visited in exact BFS order
    and fetched at most once. Enforces `max_depth`, `max_pages`, `same_domain`, `allow_prefixes`, `allowed_schemes`,
    and `allow_private` (default `False` blocks private, loopback, and cloud-metadata IPs).

    Args:
        seeds: Starting URL or iterable of starting URLs.
        schema: Extraction `Plan` or DSL schema (`dict`, `list`, `T` expression) evaluated per visited page.
        fetch: Sync callback `fetch(url)` (also receives keyword `url=` if needed? Called positionally `fetch(url)`).
        links: Optional schema extracting outgoing link strings per page (default `T.css("a[href]").map(T.attr("href"))`).
        max_depth: Maximum BFS depth (`0` fetches seeds only).
        max_pages: Hard cap on total visited pages (`>= 1`).
        same_domain: Keep only links sharing a hostname with `seeds` (default `True`).
        allow_prefixes: Optional allowed canonical URL prefix sequence matched by scheme, host, port, and path segment.
        backend: Engine backend when compiling `schema` (default `"auto"`).
        on_error: Failure policy: `"raise"` (default), `"skip"` (drop failed page), or `"collect"` (emit `CrawlPage`
            with `error` populated and `data=None`).
        allowed_schemes: Permitted URL schemes for seeds and discovered links (default `("http", "https")`).
        allow_private: Allow private, loopback, and link-local hosts when `True` (default `False`).
        sort_query: When `True` (default), sort URL query parameters during canonicalization; set `False` to preserve order.

    Returns:
        List of `CrawlPage` results in BFS visit order.

    Raises:
        ValueError: If `max_depth < 0`, `max_pages < 1`, `on_error` is invalid, `allow_prefixes` is invalid,
            or `seeds` yields no permitted seed URL.

    Examples:
        >>> from oxide_parse import T, crawl
        >>> graph = {"https://ex.test/": "<p>A</p><a href='/b'>b</a>", "https://ex.test/b": "<p>B</p>"}
        >>> [p.data for p in crawl("https://ex.test/", T.css("p").text(), fetch=lambda u: graph[u], max_depth=1)]
        ['A', 'B']
    """
    if max_depth < 0:
        raise ValueError("crawl(): max_depth must be >= 0")
    if max_pages < 1:
        raise ValueError("crawl(): max_pages must be >= 1")
    if on_error not in ("raise", "skip", "collect"):
        raise ValueError('crawl(): on_error must be "raise", "skip", or "collect"')
    scheme_set = {s.strip().lower() for s in allowed_schemes if isinstance(s, str) and s.strip()}
    if not scheme_set:
        raise ValueError("crawl(): allowed_schemes must contain at least one scheme")

    prefixes = _compile_allow_prefixes(allow_prefixes, scheme_set)
    seed_list = [seeds] if isinstance(seeds, str) else list(seeds)
    data_plan = _coerce_plan(schema, backend)
    link_expr = T.css("a[href]").map(T.attr("href")) if links is None else links
    link_plan = _coerce_plan(link_expr, "xml" if backend == "xml" else "auto")

    seen: Set[str] = set()
    queue: Deque[Tuple[str, int]] = deque()
    seed_hosts: Set[str] = set()
    for s in seed_list:
        if not isinstance(s, str) or _has_userinfo(s):
            continue
        c = canonicalize_url(s, sort_query=sort_query, allowed_schemes=sorted(scheme_set))
        if c is None:
            continue
        host = (urlsplit(c).hostname or "").lower()
        if not allow_private and _is_non_public_host(host):
            continue
        if c not in seen:
            seen.add(c)
            seed_hosts.add(host)
            queue.append((c, 0))
    if not queue:
        raise ValueError("crawl(): no valid HTTP(S) seed URLs provided")

    out: List[CrawlPage] = []

    while queue and len(out) < max_pages:
        url, depth = queue.popleft()
        try:
            resp = fetch(url)
            data, accepted = _extract_page(
                data_plan,
                link_plan,
                resp,
                req_url=url,
                depth=depth,
                seed_hosts=seed_hosts,
                same_domain=same_domain,
                allow_prefixes=prefixes,
                allowed_schemes=scheme_set,
                allow_private=allow_private,
                sort_query=sort_query,
            )
        except Exception as exc:
            if on_error == "raise":
                raise
            if on_error == "collect":
                out.append(CrawlPage(url=url, depth=depth, data=None, links=[], error=str(exc)))
            continue

        out.append(CrawlPage(url=url, depth=depth, data=data, links=accepted))
        if depth < max_depth:
            for nxt in accepted:
                if nxt not in seen and len(out) + len(queue) < max_pages:
                    seen.add(nxt)
                    queue.append((nxt, depth + 1))

    return out


async def acrawl(
    seeds: Union[str, Iterable[str]],
    schema: Any,
    *,
    fetch: Callable[..., Any],
    links: Any = None,
    max_depth: int = 2,
    max_pages: int = 100,
    same_domain: bool = True,
    allow_prefixes: Optional[Sequence[str]] = None,
    backend: Backend = "auto",
    on_error: Literal["raise", "skip", "collect"] = "raise",
    concurrency: int = 4,
    allowed_schemes: Sequence[str] = ("http", "https"),
    allow_private: bool = False,
    sort_query: bool = True,
) -> List[CrawlPage]:
    """Async breadth-first (BFS) crawler processing each depth level concurrently via `asyncio.gather`.

    Supports both async (`async def fetch(url)`) and sync `fetch` callbacks while preserving deterministic level-by-level
    BFS discovery and canonical URL deduplication.

    Args:
        seeds: Starting URL or iterable of starting URLs.
        schema: Extraction `Plan` or DSL schema evaluated per visited page.
        fetch: Sync or async callback `fetch(url)` returning page HTML/XML/JSON or response envelope.
        links: Optional outgoing-link expression (default `T.css("a[href]").map(T.attr("href"))`).
        max_depth: Maximum BFS depth (`0` fetches seeds only).
        max_pages: Hard cap on total visited pages (`>= 1`).
        same_domain: Restrict links to seed hostname(s) (default `True`).
        allow_prefixes: Optional allowed canonical URL prefix sequence matched by scheme, host, port, and path segment.
        backend: Engine backend when compiling `schema` (default `"auto"`).
        on_error: Failure policy: `"raise"`, `"skip"`, or `"collect"`.
        concurrency: Maximum concurrent `fetch` calls per BFS level (`>= 1`).
        allowed_schemes: Permitted URL schemes for seeds and discovered links (default `("http", "https")`).
        allow_private: Allow private, loopback, and link-local hosts when `True` (default `False`).
        sort_query: When `True` (default), sort URL query parameters during canonicalization; set `False` to preserve order.

    Returns:
        List of `CrawlPage` records in BFS order.

    Raises:
        ValueError: If `max_depth < 0`, `max_pages < 1`, `concurrency < 1`, `on_error` is invalid, or no valid seeds.

    Examples:
        >>> pages = await acrawl("https://ex.test/", T.css("h1").text(), fetch=afetch)  # doctest: +SKIP
    """
    if max_depth < 0:
        raise ValueError("acrawl(): max_depth must be >= 0")
    if max_pages < 1:
        raise ValueError("acrawl(): max_pages must be >= 1")
    if concurrency < 1:
        raise ValueError("acrawl(): concurrency must be >= 1")
    if on_error not in ("raise", "skip", "collect"):
        raise ValueError('acrawl(): on_error must be "raise", "skip", or "collect"')
    scheme_set = {s.strip().lower() for s in allowed_schemes if isinstance(s, str) and s.strip()}
    if not scheme_set:
        raise ValueError("acrawl(): allowed_schemes must contain at least one scheme")

    prefixes = _compile_allow_prefixes(allow_prefixes, scheme_set)
    seed_list = [seeds] if isinstance(seeds, str) else list(seeds)
    data_plan = _coerce_plan(schema, backend)
    link_expr = T.css("a[href]").map(T.attr("href")) if links is None else links
    link_plan = _coerce_plan(link_expr, "xml" if backend == "xml" else "auto")

    seen: Set[str] = set()
    frontier: List[str] = []
    seed_hosts: Set[str] = set()
    for s in seed_list:
        if not isinstance(s, str) or _has_userinfo(s):
            continue
        c = canonicalize_url(s, sort_query=sort_query, allowed_schemes=sorted(scheme_set))
        if c is None:
            continue
        host = (urlsplit(c).hostname or "").lower()
        if not allow_private and _is_non_public_host(host):
            continue
        if c not in seen and len(frontier) < max_pages:
            seen.add(c)
            seed_hosts.add(host)
            frontier.append(c)
    if not frontier:
        raise ValueError("acrawl(): no valid HTTP(S) seed URLs provided")

    sem = asyncio.Semaphore(concurrency)
    out: List[CrawlPage] = []

    async def one(req_url: str, depth: int) -> Tuple[str, Optional[CrawlPage], Optional[Exception]]:
        async with sem:
            try:
                res = fetch(req_url)
                if inspect.isawaitable(res):
                    res = await res
                data, accepted = _extract_page(
                    data_plan,
                    link_plan,
                    res,
                    req_url=req_url,
                    depth=depth,
                    seed_hosts=seed_hosts,
                    same_domain=same_domain,
                    allow_prefixes=prefixes,
                    allowed_schemes=scheme_set,
                    allow_private=allow_private,
                    sort_query=sort_query,
                )
                return req_url, CrawlPage(url=req_url, depth=depth, data=data, links=accepted), None
            except Exception as exc:
                return req_url, None, exc

    depth = 0
    while frontier and len(out) < max_pages and depth <= max_depth:
        remaining = max_pages - len(out)
        batch = frontier[:remaining]
        next_frontier: List[str] = []
        done = await asyncio.gather(*(one(u, depth) for u in batch))
        for req_url, page, exc in done:
            if exc is not None:
                if on_error == "raise":
                    raise exc
                if on_error == "collect":
                    out.append(CrawlPage(url=req_url, depth=depth, data=None, links=[], error=str(exc)))
                continue
            assert page is not None
            out.append(page)
            if depth < max_depth:
                for nxt in page.links:
                    if nxt not in seen and len(out) + len(next_frontier) < max_pages:
                        seen.add(nxt)
                        next_frontier.append(nxt)
        frontier = next_frontier
        depth += 1

    return out
