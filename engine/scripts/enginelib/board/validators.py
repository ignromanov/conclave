"""enginelib.board.validators — slug, secret-pattern, and SVG pre-validators."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

_ADVISOR_SLUG_RE = re.compile(r"^[a-z0-9-]+$")

# Conservative, high-signal patterns to avoid false positives on ticket IDs or git SHAs.
_SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_header", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("sk_api_key", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("bearer_token", re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}")),
    ("slack_token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
)

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
_XML_NS = "http://www.w3.org/XML/1998/namespace"

_SVG_ELEMENTS = frozenset(
    "svg g defs symbol use title desc path circle ellipse rect line polyline polygon text tspan "
    "textPath linearGradient radialGradient stop clipPath mask pattern marker filter feBlend "
    "feColorMatrix feComponentTransfer feFuncR feFuncG feFuncB feFuncA feComposite "
    "feDisplacementMap feDropShadow feFlood feGaussianBlur feMerge feMergeNode feMorphology "
    "feOffset feTile feTurbulence".split()
)
_SVG_ATTRIBUTES = frozenset(
    "id class role href version viewBox preserveAspectRatio x y x1 y1 x2 y2 cx cy r rx ry fx fy fr "
    "width height d points pathLength dx dy rotate textLength lengthAdjust offset startOffset "
    "method spacing transform transform-origin gradientUnits gradientTransform spreadMethod "
    "patternUnits patternContentUnits patternTransform clipPathUnits maskUnits maskContentUnits "
    "filterUnits primitiveUnits markerUnits markerWidth markerHeight refX refY orient "
    "in in2 result mode operator type values k1 k2 k3 k4 stdDeviation radius scale "
    "xChannelSelector yChannelSelector baseFrequency numOctaves seed stitchTiles tableValues "
    "slope intercept amplitude exponent edgeMode "
    "fill fill-opacity fill-rule stroke stroke-width stroke-opacity stroke-linecap "
    "stroke-linejoin stroke-miterlimit stroke-dasharray stroke-dashoffset opacity color display "
    "visibility overflow clip-path clip-rule mask filter vector-effect paint-order "
    "shape-rendering text-rendering color-interpolation-filters pointer-events font-family "
    "font-size font-weight font-style font-variant letter-spacing word-spacing text-anchor "
    "text-decoration dominant-baseline alignment-baseline baseline-shift marker-start marker-mid "
    "marker-end stop-color stop-opacity flood-color flood-opacity".split()
)
_VALUE_FUNCTIONS = frozenset(
    "url rgb rgba hsl hsla translate translatex translatey rotate scale scalex scaley skewx skewy "
    "matrix".split()
)
_FUNCTION_RE = re.compile(r"([A-Za-z_-][\w-]*)\(")
_URL_RE = re.compile(r"url\(\s*(['\"]?)([^)]*?)\1\s*\)", re.IGNORECASE)
_FRAGMENT_RE = re.compile(r"^#[\w.:-]+$")
# An HTML parser ends `<!-->` and `<!--->` at once where XML reads on, so what XML calls a
# comment would be live markup in the page.
_MARKUP_DECL_RE = re.compile(r"<\?|<!(?!--(?!-?>))")


def validate_advisor_slug(advisor: str) -> str:
    """Validate canonical advisor slug (`^[a-z0-9-]+$`)."""
    raw = (advisor or "").strip()
    if not raw or not _ADVISOR_SLUG_RE.match(raw):
        raise ValueError(f"invalid advisor slug {advisor!r} (expected ^[a-z0-9-]+$)")
    return raw


def check_no_secrets(text: str) -> list[str]:
    """Return names of matched secret rules without echoing sensitive text."""
    if not text:
        return []
    return [name for name, pat in _SECRET_PATTERNS if pat.search(text)]


def _attribute_error(tag: str, raw_name: str, value: str) -> str | None:
    name = raw_name
    if raw_name.startswith("{"):
        ns, local = raw_name[1:].split("}", 1)
        if ns == _XML_NS and local in ("space", "lang"):
            return None
        if not (ns == _XLINK_NS and local == "href"):
            return f"forbidden attribute '{local}' on <{tag}>"
        name = "href"
    if name.lower().startswith("on"):
        return f"forbidden inline event handler attribute (on*): {name}"
    if name == "style":
        return "forbidden 'style' attribute — the room drops it; use fill=, stroke=, opacity= …"
    if name.startswith(("data-", "aria-")):
        return None
    if name not in _SVG_ATTRIBUTES:
        return f"forbidden attribute '{name}' on <{tag}>"
    if name == "href":
        if not _FRAGMENT_RE.match(value.strip()):
            return f"forbidden external reference in href on <{tag}> (only #id is allowed)"
        return None
    if "\\" in value:
        return f"forbidden backslash in '{name}' on <{tag}>"
    for func in _FUNCTION_RE.findall(value):
        if func.lower() not in _VALUE_FUNCTIONS:
            return f"forbidden function '{func}()' in '{name}' on <{tag}>"
    targets = [m.group(2) for m in _URL_RE.finditer(value)]
    if len(targets) != len(re.findall(r"url\(", value, re.IGNORECASE)) or not all(
        _FRAGMENT_RE.match(t.strip()) for t in targets
    ):
        return f"forbidden external reference in '{name}' on <{tag}> (only url(#id) is allowed)"
    return None


def validate_svg_fragment(text: str, *, max_bytes: int = 65536) -> list[str]:
    """Validate SVG an advisor drew: bare shapes, a `<g>`, or a whole `<svg>`.

    Parsed, not pattern-matched, and checked against an allow-list, so an encoded or
    protocol-relative link and unclosed markup are refused rather than missed.
    """
    raw = (text or "").strip()
    if not raw:
        return ["SVG is empty"]
    size = len(raw.encode("utf-8"))
    if size > max_bytes:
        return [f"SVG exceeds {max_bytes} bytes ({size} bytes)"]
    if _MARKUP_DECL_RE.search(raw):
        return ["forbidden <!…> or <?…?> declaration (drop the XML header and DOCTYPE)"]
    try:
        root = ET.fromstring(
            f'<svg xmlns="{_SVG_NS}" xmlns:xlink="{_XLINK_NS}">{raw}</svg>'
        )
    except ET.ParseError as exc:
        return [f"malformed SVG: {exc}"]
    if len(root) == 0:
        return ["SVG draws nothing: no elements found"]

    errors: list[str] = []
    for el in root.iter():
        if el is root:
            continue
        ns, _, tag = str(el.tag).rpartition("}")
        if ns != "{" + _SVG_NS or tag not in _SVG_ELEMENTS:
            errors.append(f"forbidden SVG tag: <{tag.lower()}>")
        elif tag in ("title", "desc") and len(el):
            errors.append(f"<{tag}> may hold text only")
        for name, value in el.attrib.items():
            problem = _attribute_error(tag, name, value)
            if problem:
                errors.append(problem)
    return list(dict.fromkeys(errors))


def validate_sketch_svg(svg: str, *, max_bytes: int = 65536) -> list[str]:
    """`validate_svg_fragment` for a drawing that must be one whole `<svg>`."""
    errors = validate_svg_fragment(svg, max_bytes=max_bytes)
    if errors:
        return errors
    root = ET.fromstring(f'<x xmlns="{_SVG_NS}" xmlns:xlink="{_XLINK_NS}">{svg.strip()}</x>')
    stray = (root.text or "").strip() or any((el.tail or "").strip() for el in root)
    if len(root) != 1 or root[0].tag != f"{{{_SVG_NS}}}svg" or stray:
        return ["must be a single <svg> root element"]
    return []
