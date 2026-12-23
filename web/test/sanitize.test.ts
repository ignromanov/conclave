import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { ATTRIBUTES, safeLayer, safeSvg, TAGS } from '../src/sanitize';

const python = readFileSync('../engine/scripts/enginelib/board/validators.py', 'utf8');
const listed = (name: string) => {
  const body = python.slice(python.indexOf(name + ' = frozenset('));
  return [...body.slice(0, body.indexOf('.split()')).matchAll(/"([^"]*)"/g)].flatMap((m) => m[1].split(' ')).filter(Boolean).sort();
};

describe('drawings by advisors', () => {
  it('allows what the engine allows', () => {
    expect([...TAGS].sort()).toEqual(listed('_SVG_ELEMENTS'));
    expect([...ATTRIBUTES, 'class', 'role'].sort()).toEqual(listed('_SVG_ATTRIBUTES'));
  });
  it.each([
    '<script>alert(1)</script>', '<path d="M0 0" onclick="alert(1)"/>', '<foreignObject><b>hi</b></foreignObject>',
    '<image href="https://example.com/x.png"/>', '<use href="//example.com/x.svg#a"/>', '<rect fill="url(https://example.com/x#a)"/>',
    '<rect style="background:url(https://example.com)"/>', '<a href="javascript:alert(1)"><rect/></a>', '</svg><img src=x onerror=alert(1)>',
    '<rect class="open" role="button"/>', '<style>*{display:none}</style>', '<animate attributeName="href" to="javascript:alert(1)"/>',
  ])('drops the dangerous part of %s', (bad) => {
    const out = safeSvg('<svg viewBox="0 0 9 9">' + bad + '<circle r="1"/></svg>', 'p-');
    expect(out).not.toMatch(/script|onclick|onerror|foreignObject|example\.com|style|class=|role=|<img|animate/i);
  });
  it('keeps the drawing and gives its ids a prefix', () => {
    const out = safeSvg('<svg viewBox="0 0 9 9"><defs><linearGradient id="sky"><stop offset="0"/></linearGradient><g id="b"/></defs><rect fill="url(#sky)"/><use href="#b"/></svg>', 'kai-');
    expect(out).toContain('id="kai-sky"');
    expect(out).toContain('fill="url(#kai-sky)"');
    expect(out).toContain('href="#kai-b"');
    expect(out).toContain('viewBox="0 0 9 9"');
    expect(out).toContain('<linearGradient');
  });
  it('frames bare shapes in the board, and strips the frame from an avatar layer', () => {
    expect(safeSvg('<circle r="1"/>', 'p-')).toContain('viewBox="0 0 1600 900"');
    expect(safeLayer('<svg viewBox="0 0 240 360"><circle r="1" fill="{{accent}}"/></svg>', 'p-')).toBe('<circle r="1" fill="{{accent}}"></circle>');
  });
});
