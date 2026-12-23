import DOMPurify from 'dompurify';

// The same allow-list as enginelib/board/validators.py; test/sanitize.test.ts compares the two.
export const TAGS = ('svg g defs symbol use title desc path circle ellipse rect line polyline polygon text tspan ' +
  'textPath linearGradient radialGradient stop clipPath mask pattern marker filter feBlend ' +
  'feColorMatrix feComponentTransfer feFuncR feFuncG feFuncB feFuncA feComposite ' +
  'feDisplacementMap feDropShadow feFlood feGaussianBlur feMerge feMergeNode feMorphology ' +
  'feOffset feTile feTurbulence').split(' ');
// Without class and role: inside the page they would pick up the page's own styles and meaning.
export const ATTRIBUTES = ('id href version viewBox preserveAspectRatio x y x1 y1 x2 y2 cx cy r rx ry fx fy fr ' +
  'width height d points pathLength dx dy rotate textLength lengthAdjust offset startOffset ' +
  'method spacing transform transform-origin gradientUnits gradientTransform spreadMethod ' +
  'patternUnits patternContentUnits patternTransform clipPathUnits maskUnits maskContentUnits ' +
  'filterUnits primitiveUnits markerUnits markerWidth markerHeight refX refY orient ' +
  'in in2 result mode operator type values k1 k2 k3 k4 stdDeviation radius scale ' +
  'xChannelSelector yChannelSelector baseFrequency numOctaves seed stitchTiles tableValues ' +
  'slope intercept amplitude exponent edgeMode ' +
  'fill fill-opacity fill-rule stroke stroke-width stroke-opacity stroke-linecap ' +
  'stroke-linejoin stroke-miterlimit stroke-dasharray stroke-dashoffset opacity color display ' +
  'visibility overflow clip-path clip-rule mask filter vector-effect paint-order ' +
  'shape-rendering text-rendering color-interpolation-filters pointer-events font-family ' +
  'font-size font-weight font-style font-variant letter-spacing word-spacing text-anchor ' +
  'text-decoration dominant-baseline alignment-baseline baseline-shift marker-start marker-mid ' +
  'marker-end stop-color stop-opacity flood-color flood-opacity').split(' ');

// The names a drawing may give its moving parts: MOTION_PARTS in enginelib/board/motion.py. motion.css says what each of them does.
export const PARTS = ('blink lid look nod twitch-l twitch-r sway swing wave snip snipback scan fall rock level write lean ' +
  'strike draw tap flicker flap smoke cast').split(' ');
const PART = new RegExp('^do-(' + PARTS.join('|') + ')(?:-.*)?$');

function clean(raw: string, prefix: string): SVGSVGElement {
  const page = DOMPurify.sanitize('<svg>' + raw + '</svg>', {
    ALLOWED_TAGS: TAGS, ALLOWED_ATTR: [...ATTRIBUTES, 'xlink:href'], ALLOW_DATA_ATTR: false, ALLOW_ARIA_ATTR: false,
    SANITIZE_DOM: false, RETURN_DOM_FRAGMENT: true,
  });
  const root = page?.querySelector('svg') ?? document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  // Two advisors may both draw id="sky", and the wall shows them on one page.
  for (const el of root.querySelectorAll('*')) for (const { name, value } of [...el.attributes]) {
    if (name === 'id') {
      el.setAttribute(name, prefix + value);
      const part = value === 'alert' ? value : PART.exec(value)?.[1];
      if (part) el.setAttribute('data-do', part);
      if (value.startsWith('thing-')) el.setAttribute('data-thing', value.slice(6));
    }
    else if (name === 'href' || name === 'xlink:href') {
      if (/^\s*#/.test(value)) el.setAttribute(name, '#' + prefix + value.trim().slice(1)); else el.removeAttribute(name);
    } else if (/url\(/i.test(value)) {
      const local = value.replace(/url\(\s*(['"]?)#([\w.:-]+)\1\s*\)/gi, (_, _q, id) => 'local(#' + prefix + id + ')');
      if (/url\(/i.test(local)) el.removeAttribute(name); else el.setAttribute(name, local.replaceAll('local(#', 'url(#'));
    }
  }
  return root;
}

/** One whole drawing. Bare shapes get an <svg> of the given size around them. */
export function safeSvg(raw: string, prefix: string, box = '0 0 1600 900'): string {
  const root = clean(raw, prefix), only = root.children.length === 1 ? root.children[0] : null;
  if (only?.tagName.toLowerCase() === 'svg') return only.outerHTML;
  root.setAttribute('viewBox', box);
  return root.outerHTML;
}

/** A fragment for renderModularSvg: shapes in the coordinates of the figure, no <svg> around them. */
export function safeLayer(raw: string, prefix: string): string {
  const root = clean(raw, prefix), only = root.children.length === 1 ? root.children[0] : null;
  return only?.tagName.toLowerCase() === 'svg' ? only.innerHTML : root.innerHTML;
}
