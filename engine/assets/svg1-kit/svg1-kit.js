// SVG-1 (modular_svg): a parametric Risograph paper-cutout character kit.
// Zero dependencies, pure functions, no DOM. renderModularSvg(recipe, state, uid) -> SVG string.

// ---------------------------------------------------------------- schema

const axis = (label, def, values) => ({ label, default: def, values });

export const SCHEMA = {
  axes: {
    body_build: axis('Телосложение', 'balanced', ['slim', 'balanced', 'broad']),
    face_shape: axis('Форма лица', 'oval', ['oval', 'angular', 'square', 'soft', 'long']),
    face_detail: axis('Детали лица', 'none', ['none', 'freckles', 'laugh-lines', 'tired-eyes', 'beauty-mark']),
    hair: axis('Причёска', 'short-sweep', ['short-sweep', 'side-part', 'wavy-mid', 'long-straight', 'long-wavy', 'bun-high', 'bun-low', 'bob-sharp', 'curly-full', 'afro-crop', 'buzz', 'undercut', 'ponytail', 'bald']),
    headwear: axis('Головной убор', 'none', ['none', 'beanie', 'beret', 'flat-cap', 'headscarf', 'cap', 'headband']),
    facial_hair: axis('Борода и усы', 'none', ['none', 'stubble', 'trimmed-beard', 'full-beard', 'mustache', 'goatee']),
    glasses: axis('Очки', 'none', ['none', 'round-wire', 'square-horn', 'half-rim', 'cat-eye', 'aviator-wire', 'tinted-visor']),
    outfit: axis('Верх', 'chore-jacket', ['chore-jacket', 'long-trench', 'blazer-tie', 'blazer-open', 'ribbed-sweater', 'cardigan', 'utility-vest', 'studio-hoodie', 'turtleneck', 'rolled-shirt', 'lab-coat', 'bomber-jacket']),
    bottoms: axis('Низ', 'straight-pants', ['straight-pants', 'pleated-trousers', 'wide-culottes', 'midi-skirt', 'cargo-pants', 'cuffed-denim']),
    footwear: axis('Обувь', 'oxfords', ['oxfords', 'work-boots', 'sneakers', 'loafers', 'chelsea-boots']),
    accessory: axis('Аксессуар', 'none', ['none', 'lanyard-badge', 'draped-scarf', 'neck-headphones', 'comms-earpiece', 'pocket-chart', 'stopwatch-chain', 'messenger-strap', 'silk-neckerchief', 'clipboard']),
    lapel_pin: axis('Значок', 'none', ['none', 'diamond', 'shield', 'compass-star', 'enamel-stripes', 'quill']),
    prop: axis('Предмет', 'notebook', ['lamp', 'lens', 'shield', 'notebook', 'blueprint', 'compass', 'stopwatch', 'film', 'hourglass', 'pulse', 'megaphone', 'scales', 'wrench', 'coffee-mug', 'abacus-chart', 'key']),
  },
  colors: {
    ink: { label: 'Чернила', default: '#22231f' },
    skin: { label: 'Кожа', default: '#dcb795' },
    hair_color: { label: 'Волосы', default: '#3a2f28' },
    jacket: { label: 'Верх', default: '#5d6f68' },
    shirt: { label: 'Рубашка', default: '#efe4cc' },
    pants: { label: 'Низ', default: '#343a3b' },
    accent: { label: 'Акцент', default: '#b5472f' },
    secondary: { label: 'Вторая краска', default: '#d09a3a' },
  },
};

export const STATE_META = {
  starting: { label: 'ПРИВЕТ', color: '#2f6f80' },
  idle: { label: 'НА МЕСТЕ', color: '#74683f' },
  reading: { label: 'ЧИТАЕТ', color: '#47578c' },
  thinking: { label: 'ДУМАЕТ', color: '#335869' },
  sketching: { label: 'НАБРОСОК', color: '#6b549b' },
  working: { label: 'В РАБОТЕ', color: '#2b5d4e' },
  waiting: { label: 'ЖДУ ТЕБЯ', color: '#b87414' },
  stuck: { label: 'ТУПИК', color: '#7b5230' },
  objecting: { label: 'ВОЗРАЖАЮ', color: '#862b55' },
  handoff: { label: 'ПЕРЕДАЮ', color: '#28707a' },
  sarcastic: { label: 'САРКАЗМ', color: '#b24131' },
  eureka: { label: 'ЭВРИКА', color: '#c97416' },
  celebrating: { label: 'УРА', color: '#b83a72' },
  done: { label: 'ГОТОВО', color: '#2b5d4e' },
  error: { label: 'ОШИБКА', color: '#a8241c' },
  offline: { label: 'ТИШИНА', color: '#6c655c' },
};

// ---------------------------------------------------------------- drawing helpers

const PAPER = '#fffdf9';
const f = (n) => String(Math.round(n * 100) / 100);
const rgb = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
const mix = (a, b, t) => {
  const [p, q] = [rgb(a), rgb(b)];
  return '#' + p.map((v, i) => Math.round(v + (q[i] - v) * t).toString(16).padStart(2, '0')).join('');
};
const lum = (h) => rgb(h).map((v) => v / 255).map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4))
  .reduce((s, v, i) => s + v * [0.2126, 0.7152, 0.0722][i], 0);
const contrast = (a, b) => { const [x, y] = [lum(a), lum(b)]; return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05); };

const path = (d, fill, stroke, w = 2, extra = '') =>
  '<path d="' + d + '" fill="' + (fill || 'none') + '"' + (stroke ? ' stroke="' + stroke + '" stroke-width="' + w + '"' : '') + (extra ? ' ' + extra : '') + '/>';
const line = (d, stroke, w = 1.3, extra = '') => path(d, null, stroke, w, extra);
const dot = (x, y, r, fill, stroke, w = 1.4) =>
  '<circle cx="' + f(x) + '" cy="' + f(y) + '" r="' + f(r) + '" fill="' + (fill || 'none') + '"' + (stroke ? ' stroke="' + stroke + '" stroke-width="' + w + '"' : '') + '/>';
const g = (inner, attrs = '') => (inner ? '<g' + (attrs ? ' ' + attrs : '') + '>' + inner + '</g>' : '');
// Mirror around the body axis x = 120, or around a prop's own axis x = 24.
const flip = (inner) => g(inner, 'transform="matrix(-1 0 0 1 240 0)"');
const both = (inner) => inner + flip(inner);

// Seams stay readable on dark cloth: they switch from ink to a knocked-out light line.
const seam = (x, cloth) => (contrast(cloth, x.ink) < 2.7 ? mix(cloth, PAPER, 0.42) : x.ink);
const halftone = (x, d, dense) => path(d, 'url(#' + x.uid + (dense ? '-dots-b' : '-dots-a') + ')');

// ---------------------------------------------------------------- body

const BUILD = {
  slim: { sh: 35, ch: 25, wa: 19, hip: 21, arm: [12, 10.5, 8.5], leg: 0 },
  balanced: { sh: 39, ch: 30, wa: 24, hip: 25, arm: [14, 12.5, 10], leg: 2.5 },
  broad: { sh: 46, ch: 37, wa: 33, hip: 31, arm: [17, 15, 12], leg: 6 },
};

// Closed torso silhouette from the neck base to an arbitrary hem.
function torso(b, hem, hx, ease = 0) {
  const w = b.wa + ease, c = b.ch + ease * 0.4;
  const side = (s) => (dx) => f(120 + s * dx);
  const L = side(-1), R = side(1);
  const low = hem > 216;
  return 'M' + L(10) + ',115 C' + L(15) + ',121 ' + L(b.sh - 14) + ',121 ' + L(b.sh - 4) + ',125 Q' + L(b.sh) + ',128 ' + L(b.sh - 1) + ',136 L' + L(c) + ',152 C' + L(c) + ',172 ' + L(w) + ',188 ' + L(w) + ',' + (low ? 204 : hem) +
    (low ? ' C' + L(w + 1) + ',' + f(210 + (hem - 210) * 0.2) + ' ' + L(hx) + ',' + f(hem - (hem - 206) * 0.4) + ' ' + L(hx) + ',' + hem : '') +
    ' Q120,' + (hem + 4) + ' ' + R(low ? hx : w) + ',' + hem +
    (low ? ' C' + R(hx) + ',' + f(hem - (hem - 206) * 0.4) + ' ' + R(w + 1) + ',' + f(210 + (hem - 210) * 0.2) + ' ' + R(w) + ',204' : '') +
    ' C' + R(w) + ',188 ' + R(c) + ',172 ' + R(c) + ',152 L' + R(b.sh - 1) + ',136 Q' + R(b.sh) + ',128 ' + R(b.sh - 4) + ',125 C' + R(b.sh - 14) + ',121 ' + R(15) + ',121 ' + R(10) + ',115 Z';
}

// Tapered two-segment limb with a tailored elbow. out = side of the segment that faces away from the body.
const sub = (a, b) => [a[0] - b[0], a[1] - b[1]];
const add = (a, b, k = 1) => [a[0] + b[0] * k, a[1] + b[1] * k];
const len = (a) => Math.hypot(a[0], a[1]) || 1;
const unit = (a) => [a[0] / len(a), a[1] / len(a)];
const norm = (u) => [-u[1], u[0]];
const pt = (p) => f(p[0]) + ',' + f(p[1]);

function limb(A, E, W, w, fill, ink, out, detail) {
  const u1 = unit(sub(E, A)), u2 = unit(sub(W, E));
  const n1 = norm(u1), n2 = norm(u2);
  const hanging = u1[1] > 0.45;
  const [r0, r1, r2] = w.map((v) => v / 2);
  const a = (s) => add(A, n1, s * r0), e1 = (s) => add(E, n1, s * r1), e2 = (s) => add(E, n2, s * r1), c = (s) => add(W, n2, s * r2);
  const apex = add(A, u1, -r0);
  const sweep = out > 0 ? 1 : 0;
  const cap = hanging ? 'M' + pt(apex) + ' A' + f(r0) + ',' + f(r0) + ' 0 0 ' + (1 - sweep) + ' ' + pt(a(out)) + ' ' : 'M' + pt(add(a(out), u1, 7)) + ' ';
  const innerStop = (from, to) => pt(add(from, sub(to, from), hanging ? 0.62 : 0.8));

  if (u1[0] * u2[0] + u1[1] * u2[1] < -0.2) { // folded arm: the forearm overlaps the upper arm
    const upper = 'M' + pt(a(out)) + ' L' + pt(e1(out)) + ' A' + f(r1) + ',' + f(r1) + ' 0 0 ' + (1 - sweep) + ' ' + pt(e1(-out)) + ' L' + pt(a(-out)) + ' A' + f(r0) + ',' + f(r0) + ' 0 0 ' + (1 - sweep) + ' ' + pt(a(out)) + 'Z';
    const fore = 'M' + pt(c(1)) + ' L' + pt(e2(1)) + ' A' + f(r1) + ',' + f(r1) + ' 0 0 1 ' + pt(e2(-1)) + ' L' + pt(c(-1)) + 'Z';
    return path(upper, fill) + line(cap + 'L' + pt(e1(out)) + ' A' + f(r1) + ',' + f(r1) + ' 0 0 ' + (1 - sweep) + ' ' + pt(e1(-out)), ink, 2) + line('M' + pt(e1(-out)) + ' L' + innerStop(e1(-out), a(-out)), ink, 2) +
      path(fore, fill, ink, 2) + line('M' + pt(add(e2(out), u2, 5)) + ' l' + pt([n2[0] * -out * 5 + u2[0] * 3, n2[1] * -out * 5 + u2[1] * 3]), detail);
  }
  const turn = u1[0] * u2[1] - u1[1] * u2[0];
  const inn = turn > 0 ? 1 : -1;
  const bis = unit(add(n1, n2));
  const cos = Math.max(0.45, bis[0] * n1[0] + bis[1] * n1[1]);
  const edge = (s) => (s === inn
    ? { near: add(E, bis, (s * r1) / cos), far: null }
    : { near: e1(s), corner: add(E, bis, (s * r1) / Math.max(0.8, cos)), far: e2(s) });
  const run = (s) => { const k = edge(s); return k.far ? 'L' + pt(k.near) + ' Q' + pt(k.corner) + ' ' + pt(k.far) + ' ' : 'L' + pt(k.near) + ' '; };
  const back = (s) => { const k = edge(s); return k.far ? 'L' + pt(k.far) + ' Q' + pt(k.corner) + ' ' + pt(k.near) + ' ' : 'L' + pt(k.near) + ' '; };
  const nearIn = edge(-out).near;
  const shape = 'M' + pt(a(out)) + ' ' + run(out) + 'L' + pt(c(out)) + ' L' + pt(c(-out)) + ' ' + back(-out) + 'L' + pt(a(-out)) + ' A' + f(r0) + ',' + f(r0) + ' 0 0 ' + (1 - sweep) + ' ' + pt(a(out)) + 'Z';
  const outline = cap + run(out) + 'L' + pt(c(out)) + ' L' + pt(c(-out)) + ' ' + back(-out) + 'L' + innerStop(nearIn, a(-out));
  const crook = add(E, bis, (inn * r1) / cos);
  const folds = Math.abs(turn) > 0.25
    ? 'M' + pt(crook) + ' l' + pt([-bis[0] * inn * r1 * 0.9 + u1[0] * 3, -bis[1] * inn * r1 * 0.9 + u1[1] * 3]) + ' M' + pt(add(crook, u2, 4)) + ' l' + pt([-bis[0] * inn * r1 * 0.6 + u2[0] * 3, -bis[1] * inn * r1 * 0.6 + u2[1] * 3])
    : '';
  return path(shape, fill) + line(outline, ink, 2) + (folds ? line(folds, detail) : '');
}

// Hands live in a wrist-local frame: +y runs along the fingers, thumb on +x.
const HANDS = {
  relaxed: (s, k) => path('M-4.4,-2 C-5.6,3 -6,8 -4.4,12.5 C-3.6,16.5 -1.6,18 .6,17.6 C3,17 4,13 4.4,9 L4.6,-2Z', s, k, 1.8) + path('M3.6,1 C7,3 8,7 7,11 C6.2,13.2 4.4,12.4 4.4,10 L3.4,6', s, k, 1.6) + line('M-1.9,11 L-1.5,16.6 M1.3,11 L1.5,16.6', k, 1),
  grip: (s, k) => path('M-4.4,-2 C-6.6,2 -7,8 -5.4,11.6 C-4,14 3.4,14.2 5,11.8 C6.8,8 6.4,2 4.4,-2Z', s, k, 1.8) + line('M-5.8,5.4 L1.4,5.8 M-6,8.4 L1.6,8.8 M-5,11.3 L1.4,11.6', k, 1.1) + path('M4.8,2 C1.6,2.4 .4,4.6 1.6,6.6 C3,8 5.4,7 6,5.4', s, k, 1.5),
  open: (s, k) => path('M-4.6,-2 C-6,3 -6.6,7 -7.6,12 C-7.8,14.2 -5.6,14.6 -5,12.6 L-3.8,9 L-4,17 C-3.8,19 -1.6,19 -1.4,17 L-.8,9.6 L.4,17.8 C1,19.6 3,19.2 2.9,17.2 L2.4,9.4 L5,14.4 C6.2,16 7.8,14.8 7.2,13 C6,9 6,5.6 8.8,3.4 C10.4,1.6 8.6,-.2 6.8,1 L4.4,1.6 L4.4,-2Z', s, k, 1.7),
  point: (s, k) => path('M-4.4,-2 C-6.4,2 -6.6,7 -5,10.4 L-3.6,21 C-3,23.4 -.2,23.2 0,20.8 L.2,11.4 C2,12.6 5,12 5.6,9 C6.4,5 6,1 4.4,-2Z', s, k, 1.8) + line('M.2,11.4 L-.2,8 M3,11.4 L2.6,7.6', k, 1.1) + path('M5,1 C1.6,1.8 -1,3.8 -.4,6 C.8,7.6 4.4,6.2 6,4.6', s, k, 1.5),
  thumb: (s, k) => path('M-4.4,-2 C-6.8,2 -7.4,8 -5.8,12 C-4,14.6 3.6,14.4 5.4,12 C7,8 6.6,2 4.4,-2Z', s, k, 1.8) + line('M-6.4,3.4 L.6,3.6 M-6.8,6.6 L.8,6.8 M-6.4,9.8 L.6,10', k, 1.1) + path('M.8,9.6 L1,20 C1.2,23.4 5.4,23.6 5.8,20.4 L6.6,9.4 Q4,6.6 .8,9.6Z', s, k, 1.7),
  stop: (s, k) => path('M-5.4,-2 C-6.6,3 -7,7 -6.8,11 L-6.6,17.6 C-6.4,19.8 -3.8,19.8 -3.6,17.6 L-3.4,20.2 C-3.2,22.4 -.6,22.4 -.4,20.2 L-.2,20.8 C0,23 2.6,23 2.8,20.8 L3,18.4 C3.2,20.2 5.6,20.2 5.8,18.2 L6,10 L6.2,7.6 C8,9.4 9.6,11.6 10.6,13.4 C12,15 14,13.6 13.2,11.6 C11.8,7.6 9.4,3.6 5.4,-2Z', s, k, 1.5) + line('M-3.5,17.6 V11 M-.3,20.2 V11 M2.9,18.6 V11 M-3.8,6.4 Q.4,4 3.2,7.6 M5.8,8 Q2.2,5 1.6,.6', k, 0.9),
  chin: (s, k) => path('M-4.4,-2 C-6.4,2 -6.8,6 -5.4,9.4 C-3.4,11.6 2.6,11.6 4.8,9.4 C6.4,6 6.2,1 4.4,-2Z', s, k, 1.8) + path('M-5.4,9 C-7,13 -7.4,17 -6.4,20.4 C-5.4,22.4 -3.2,21.8 -3.1,19.6 L-1.8,10', s, k, 1.7) + line('M1.4,10.6 L1.2,7.4 M-1.8,10 L-1.8,7.4', k, 1.1),
};

// Offsets are measured from the shoulder joint: +o points away from the body, +y down.
// 'at' pins the wrist to the head instead, so a hand meets the chin on every build.
// stance shifts the left and right foot, in px at the sole.
const POSES = {
  working: { L: { e: [9, 41], w: [-25, 55], hand: 'relaxed' }, R: { e: [13, 40], w: [-9, 45], hand: 'grip' }, hold: { arm: 'R', turn: -8 }, stance: [-2, 3], tilt: 4, gaze: [0.9, 1] },
  thinking: { L: { e: [9, 41], w: [5, 66], hand: 'grip' }, R: { e: [9, 27], at: [136, 125], hand: 'chin', bend: 10 }, hold: { arm: 'L', turn: -6 }, stance: [3, 7], tilt: -7, gaze: [-1.5, -0.8] },
  waiting: { L: { e: [11, 41], w: [32, 20], hand: 'open', bend: 24 }, R: { e: [10, 41], w: [3, 60], hand: 'grip' }, hold: { arm: 'R', turn: 4 }, stance: [0, 0], tilt: 0, gaze: [0, 0] },
  sarcastic: { L: { e: [31, 34], w: [1, 64], hand: 'grip', bend: -30 }, R: { e: [11, 40], w: [19, 9], hand: 'grip' }, hold: { arm: 'R', turn: 12 }, stance: [2, 11], tilt: 6, gaze: [1.7, 0] },
  eureka: { L: { e: [30, -14], w: [24, -52], hand: 'point' }, R: { e: [14, 38], w: [-2, 34], hand: 'grip' }, hold: { arm: 'R', turn: 8 }, stance: [-6, 6], tilt: -4, gaze: [0, -0.7] },
  done: { L: { e: [9, 41], w: [22, 14], hand: 'thumb', aim: 176 }, R: { e: [11, 41], w: [-5, 56], hand: 'grip' }, hold: { arm: 'R', turn: 0 }, stance: [-3, 7], tilt: -2, gaze: [0, 0] },
  error: { L: { e: [27, -8], at: [87, 85], hand: 'relaxed', bend: 6 }, R: { e: [9, 42], w: [10, 70], hand: 'grip' }, hold: { arm: 'R', turn: 38 }, stance: [-9, 8], tilt: 5, gaze: [0.4, 1.1] },
  starting: { L: { e: [27, 4], w: [30, -34], hand: 'open', aim: 172, size: 1.12 }, R: { e: [9, 41], w: [2, 62], hand: 'grip' }, hold: { arm: 'R', turn: 4 }, stance: [-5, 5], tilt: -5, gaze: [0, 0] },
  idle: { L: { e: [12, 40], w: [-8, 36], hand: 'grip' }, R: { e: [8, 42], w: [3, 68], hand: 'grip' }, hold: { arm: 'R', turn: 8 }, extra: { arm: 'L', turn: 0, item: 'mug' }, stance: [1, 9], tilt: 3, gaze: [1.5, 0.2] },
  reading: { L: { e: [11, 41], at: [95, 183], hand: 'grip', bend: 20 }, R: { e: [11, 41], at: [145, 183], hand: 'grip', bend: 20 }, shared: { item: 'book', at: [120, 176] }, stance: [2, -2], tilt: 3, gaze: [0.3, 1.9] },
  sketching: { L: { e: [9, 41], w: [4, 64], hand: 'grip' }, R: { e: [20, 26], w: [26, -14], hand: 'grip' }, hold: { arm: 'L', turn: -6 }, extra: { arm: 'R', turn: 24, item: 'pencil' }, stance: [-2, 6], tilt: 5, gaze: [1.6, -0.8] },
  stuck: { L: { e: [10, 38], w: [33, 24], hand: 'open', bend: 34 }, R: { e: [10, 38], w: [33, 24], hand: 'open', bend: 34 }, loose: { at: [186, 316], turn: 74, scale: 0.86 }, stance: [-2, 2], tilt: -8, gaze: [-1.2, -1] },
  objecting: { L: { e: [9, 41], w: [4, 64], hand: 'grip' }, R: { e: [15, 37], w: [25, -1], hand: 'stop', aim: 184, size: 1.32 }, hold: { arm: 'L', turn: -6 }, stance: [-7, 7], tilt: 0, gaze: [0, 0] },
  handoff: { L: { e: [9, 41], w: [4, 64], hand: 'grip' }, R: { e: [14, 36], at: [181, 149], hand: 'grip' }, hold: { arm: 'L', turn: -6 }, extra: { arm: 'R', turn: -8, item: 'envelope' }, stance: [-2, 10], tilt: 4, gaze: [1.7, 0.3] },
  celebrating: { L: { e: [27, -14], w: [24, -52], hand: 'open', aim: 170 }, R: { e: [27, -14], w: [24, -52], hand: 'open', aim: 190 }, loose: { at: [207, 40], turn: 22, scale: 0.78 }, stance: [-11, 11], tilt: -3, gaze: [0, 0] },
  offline: { L: { e: [3, 43], w: [3, 81], hand: 'relaxed' }, R: { e: [5, 43], w: [4, 72], hand: 'grip' }, hold: { arm: 'R', turn: 16 }, stance: [4, -4], tilt: 9, gaze: [0, 1] },
};

function drawArm(x, side) {
  const pose = POSES[x.state], arm = pose[side], b = x.b, dir = side === 'L' ? -1 : 1;
  const drop = x.state === 'offline' ? 3 : x.state === 'error' ? -2 : x.state === 'stuck' ? -4 : 0;
  const A = [120 + dir * (b.sh - b.arm[0] / 2), 131 + drop];
  const at = ([o, y]) => [A[0] + dir * o, A[1] + y];
  const E = at(arm.e), W = arm.at || at(arm.w);
  const out = side === 'L' ? 1 : -1;
  const s = x.sleeve, cloth = s.color, detail = seam(x, cloth);
  const u2 = unit(sub(W, E)), n2 = norm(u2);
  const puff = s.puff || 0;
  const w = b.arm.map((v, i) => v + (i === 1 ? puff : puff * 0.7));
  let svg = '';
  let end = W, endW = w[2];
  if (s.rolled) {
    svg += limb(A, E, W, b.arm.map((v) => v * 0.8), x.skin, x.ink, out, mix(x.skin, x.ink, 0.5));
    end = add(E, sub(W, E), 0.36);
    endW = w[1] * 0.98;
  }
  svg += limb(A, E, end, [w[0], w[1], endW], cloth, x.ink, out, detail);
  // Cuff: a band perpendicular to the forearm.
  const cw = endW / 2 + (s.cuff === 'rib' ? 0.2 : 1), depth = s.rolled ? 6 : 5;
  const p = (side_, back) => pt(add(add(end, n2, side_ * cw), u2, back));
  svg += path('M' + p(1, -depth + 2) + ' L' + p(1, 2) + ' L' + p(-1, 2) + ' L' + p(-1, -depth + 2) + 'Z', s.cuffColor || cloth, x.ink, 1.7);
  if (s.cuff === 'rib') for (const k of [-0.5, 0, 0.5]) svg += line('M' + pt(add(add(end, n2, k * cw), u2, -depth + 3)) + ' L' + pt(add(add(end, n2, k * cw), u2, 1)), seam(x, s.cuffColor || cloth), 0.9);
  if (s.mark) svg += s.mark(add(A, sub(E, A), 0.5), dir);

  const angle = arm.aim ? arm.aim : (Math.atan2(u2[1], u2[0]) * 180) / Math.PI - 90 + (arm.bend || 0) * dir;
  const base = add(W, u2, 1);
  const hand = g(HANDS[arm.hand](x.skin, x.ink), 'transform="translate(' + pt(base) + ') rotate(' + f(angle) + ')' + (dir > 0 ? ' scale(-1,1)' : '') + (x.recipe.body_build === 'slim' ? ' scale(.92)' : x.recipe.body_build === 'broad' ? ' scale(1.12)' : '') + (arm.size ? ' scale(' + arm.size + ')' : '') + '"');
  const palm = add(base, u2, 7);
  const place = (held, turn) => g(held.draw(x), 'transform="translate(' + pt(palm) + ') rotate(' + f(turn * dir) + ') scale(' + (dir < 0 ? '-' : '') + held.scale + ',' + held.scale + ') translate(' + f(-held.grip[0]) + ',' + f(-held.grip[1]) + ')"');
  let held = '', free = false;
  if (pose.hold && pose.hold.arm === side) held = place(PROPS[x.recipe.prop], pose.hold.turn);
  if (pose.extra && pose.extra.arm === side) {
    // Two mugs would be one too many.
    free = pose.extra.item === 'mug' && x.recipe.prop === 'coffee-mug';
    if (!free) held = place(STATE_ITEMS[pose.extra.item], pose.extra.turn);
  }
  return { arm: svg + held, hand: free ? hand.replace(HANDS.grip(x.skin, x.ink), HANDS.relaxed(x.skin, x.ink)) : hand };
}

// Items that belong to neither hand: a book held by both, a tool on the floor or in the air.
function looseItem(x) {
  const pose = POSES[x.state], own = PROPS[x.recipe.prop];
  if (pose.shared) return g(STATE_ITEMS[pose.shared.item].draw(x), 'transform="translate(' + pose.shared.at + ') translate(-24,-24)"');
  if (pose.loose) return g(own.draw(x), 'transform="translate(' + pose.loose.at + ') rotate(' + pose.loose.turn + ') scale(' + f(own.scale * pose.loose.scale) + ') translate(-24,-24)"');
  return '';
}

// ---------------------------------------------------------------- head

// jaw = half width at y 88, chin = chin y, ear = half distance to the ear.
const FACES = {
  oval: { jaw: 18, chin: 108, ear: 19.6, d: 'M100.5,76 C100.5,62 108,54 120,54 C132,54 139.5,62 139.5,76 C139.5,90 131,108 120,108 C109,108 100.5,90 100.5,76Z' },
  angular: { jaw: 18, chin: 110, ear: 19.2, d: 'M101,74 C101,61 109,54 120,54 C131,54 139,61 139,74 L138,88 L128,105.5 Q120,113 112,105.5 L102,88Z' },
  square: { jaw: 20.5, chin: 108, ear: 20.6, d: 'M99.4,74 C99.4,60 108,54 120,54 C132,54 140.6,60 140.6,74 L140,95 Q138.4,103 130,107.4 Q120,109.4 110,107.4 Q101.6,103 100,95Z' },
  soft: { jaw: 20.5, chin: 106.5, ear: 20.6, d: 'M99.5,77 C99,62 108,54.5 120,54.5 C132,54.5 141,62 140.5,77 C142,95 132,106.5 120,106.5 C108,106.5 98,95 99.5,77Z' },
  long: { jaw: 16.4, chin: 114, ear: 17.8, d: 'M102.3,74 C101.6,60 109,52 120,52 C131,52 138.4,60 137.7,74 L136.6,94 C135,106 128,114 120,114 C112,114 105,106 103.4,94Z' },
};

const FACE_DETAILS = {
  none: () => '',
  freckles: (x) => [[104.6, 89], [107.4, 90.8], [110.4, 89], [106.2, 93], [131, 89], [133.8, 90.8], [136.4, 88.8], [134.6, 93], [118.4, 87.6], [123.4, 87.8]].map(([a, b]) => dot(a, b, 0.75, mix(x.skin, x.ink, 0.42))).join(''),
  'laugh-lines': (x) => line('M112.4,91 Q109.6,94.4 110,98.4 M128.4,91 Q131.2,94.4 130.8,98.4 M102.8,80 L100.8,78.4 M102.6,82.6 L100.4,82.8 M137.4,80 L139.4,78.4 M137.6,82.6 L139.8,82.8 M113,66.6 Q120,65 127,66.6', mix(x.skin, x.ink, 0.55), 1),
  'tired-eyes': (x) => line('M105.6,86.6 Q109.6,90 114,87.2 M127,87.2 Q131.4,90 135.4,86.6', mix(x.skin, x.ink, 0.6), 1.1) + path('M105.4,86 Q110,91.4 114.4,86.6 Z M126.6,86.6 Q131,91.4 135.6,86Z', x.ink, null, 0, 'opacity=".16"'),
  'beauty-mark': (x) => dot(129.8, 93.4, 1.15, x.ink),
};

function beardShape(F, depth, full) {
  const j = F.jaw + (full ? 2.2 : 0.4), c = F.chin + depth;
  const top = full ? 82 : 86;
  return 'M' + f(120 - j) + ',' + top + ' C' + f(120 - j) + ',' + f(c - 12) + ' ' + f(120 - j * 0.62) + ',' + c + ' 120,' + c + ' C' + f(120 + j * 0.62) + ',' + c + ' ' + f(120 + j) + ',' + f(c - 12) + ' ' + f(120 + j) + ',' + top +
    ' C' + f(120 + j - 3) + ',91 ' + f(120 + j - 5) + ',93.6 131,93 Q120.4,89.4 109,93 C' + f(120 - j + 5) + ',93.6 ' + f(120 - j + 3) + ',91 ' + f(120 - j) + ',' + top + 'Z ' +
    'M112.4,97.4 Q120.4,92.8 128.4,97.4 Q126,102.4 120.4,102.4 Q114.8,102.4 112.4,97.4Z';
}
const EVEN = 'fill-rule="evenodd"';
const FACIAL_HAIR = {
  none: () => '',
  stubble: (x) => g(path(beardShape(x.F, -2, false), 'url(#' + x.uid + '-stubble)', null, 0, EVEN), 'clip-path="url(#' + x.uid + '-clip-face)"'),
  'trimmed-beard': (x) => path(beardShape(x.F, 1.5, false), x.hair, x.ink, 1.3, EVEN) + line('M112,105 l1.4,2 M118,106 l.6,2.2 M125,105.4 l-.8,2.2', seam(x, x.hair), 1),
  'full-beard': (x) => path(beardShape(x.F, 13, true), x.hair, x.ink, 1.8, EVEN) + line('M107,101 Q109,109 114,114 M114.6,105.6 Q115.6,112 118.6,117 M126,105.6 Q125.2,112 122.6,117 M133,101 Q131,109 126.4,114', seam(x, x.hair), 1.1),
  mustache: (x) => path('M120.4,92.8 C116.6,90.6 110.6,92 107.4,97.2 C111,98.2 116.6,97.6 120.4,95.4 C124.2,97.6 129.8,98.2 133.4,97.2 C130.2,92 124.2,90.6 120.4,92.8Z', x.hair, x.ink, 1.2),
  goatee: (x) => path('M120.4,92.6 C117,91.2 112.6,92.4 111.4,96 L112,102 C113.6,' + f(x.F.chin + 1) + ' 117,' + f(x.F.chin + 5) + ' 120.4,' + f(x.F.chin + 5) + ' C123.8,' + f(x.F.chin + 5) + ' 127.2,' + f(x.F.chin + 1) + ' 128.8,102 L129.4,96 C128.2,92.4 123.8,91.2 120.4,92.6Z M113.6,97.4 Q120.4,93.4 127.2,97.4 Q125.4,101.8 120.4,101.8 Q115.4,101.8 113.6,97.4Z', x.hair, x.ink, 1.2, EVEN),
};

// ---- expressions: brows, eyes and mouth are state-driven, never recipe-driven

const brow = (x, cx, inY, outY, arch) => {
  const s = cx < 120 ? -1 : 1; // outward direction
  return line('M' + f(cx - s * 5.4) + ',' + f(74.6 + inY) + ' Q' + f(cx + s * 1) + ',' + f(73.4 + (inY + outY) / 2 - arch) + ' ' + f(cx + s * 6.6) + ',' + f(75 + outY), x.browColor, 2.5);
};
const eye = (x, cx, open, gaze) => {
  const y = 82, k = 4.7;
  const h = 4.4 * open, l = 2.4 * open;
  const r = Math.min(2.2, 1.75 * open);
  return path('M' + f(cx - k) + ',' + f(y + 0.5) + ' Q' + f(cx) + ',' + f(y - h) + ' ' + f(cx + k) + ',' + f(y + 0.3) + ' Q' + f(cx) + ',' + f(y + l + 1.4) + ' ' + f(cx - k) + ',' + f(y + 0.5) + 'Z', PAPER) +
    '<ellipse cx="' + f(cx + gaze[0]) + '" cy="' + f(y - 0.35 * open + gaze[1] * 0.45) + '" rx="' + f(Math.min(2.05, r)) + '" ry="' + f(r) + '" fill="' + x.ink + '"/>' +
    line('M' + f(cx - k - 0.4) + ',' + f(y + 0.8) + ' Q' + f(cx) + ',' + f(y - h) + ' ' + f(cx + k + 0.4) + ',' + f(y + 0.5), x.ink, 1.9) +
    line('M' + f(cx - 2.6) + ',' + f(y + l * 0.62 + 1.1) + ' Q' + f(cx) + ',' + f(y + l * 0.8 + 1.5) + ' ' + f(cx + 2.8) + ',' + f(y + l * 0.6 + 1), mix(x.skin, x.ink, 0.6), 0.9);
};
const lid = (x, cx, dy) => line('M' + f(cx - 5) + ',82.4 Q' + cx + ',' + f(82.4 + dy) + ' ' + f(cx + 5) + ',82.4', x.ink, 2);
const lip = (x) => line('M117.4,101.6 Q120.4,102.7 123.4,101.5', mix(x.skin, x.ink, 0.45), 1.1);

const MOUTH = '#6e2a26';
const EXPRESSIONS = {
  working: (x) => brow(x, 110, 2, 0.4, 1.6) + brow(x, 131, 2, 0.4, 1.6) + eye(x, 110, 0.8, x.gaze) + eye(x, 131, 0.8, x.gaze) + line('M115,97.4 Q120.4,98.4 126,96.6', x.ink, 1.9) + lip(x),
  thinking: (x) => brow(x, 110, 1.6, 0.6, 0.6) + brow(x, 131, -1.6, -1.6, 3) + eye(x, 110, 0.6, x.gaze) + eye(x, 131, 0.72, x.gaze) + line('M117,98 Q120,96 123.6,97.4 Q125.4,97.8 126.6,96.4', x.ink, 1.9) + lip(x),
  waiting: (x) => brow(x, 110, -3, -1.4, 3) + brow(x, 131, -3, -1.4, 3) + eye(x, 110, 1.25, x.gaze) + eye(x, 131, 1.25, x.gaze) + path('M116.6,96.4 Q120.4,95.2 124.2,96.4 Q123.4,100.6 120.4,100.6 Q117.4,100.6 116.6,96.4Z', MOUTH, x.ink, 1.5),
  sarcastic: (x) => brow(x, 110, 3, 1.8, -0.4) + brow(x, 131, -4, -4.6, 4.4) + eye(x, 110, 0.52, x.gaze) + eye(x, 131, 0.86, x.gaze) + line('M112.8,98.8 Q120,100 125,96.8 Q128.4,94.6 129.6,92.2', x.ink, 2.1) + line('M130.8,90.4 Q132.4,92.4 131.4,95', x.ink, 1.3) + lip(x),
  eureka: (x) => brow(x, 110, -5, -3.6, 3.4) + brow(x, 131, -5, -3.6, 3.4) + eye(x, 110, 1.55, x.gaze) + eye(x, 131, 1.55, x.gaze) + path('M112.6,94.8 Q120.4,97 128.2,94.8 Q127,103.6 120.4,103.6 Q113.8,103.6 112.6,94.8Z', MOUTH, x.ink, 1.7) + path('M114,95.6 Q120.4,97.4 126.8,95.6 L126.2,98 Q120.4,99.2 114.6,98Z', PAPER),
  done: (x) => brow(x, 110, -0.6, 0.4, 2.6) + brow(x, 131, -0.6, 0.4, 2.6) + lid(x, 110, -5.4) + lid(x, 131, -5.4) + line('M112,95.4 Q120.4,103 128.8,95.4', x.ink, 2.1) + line('M110.6,94.6 L112.8,95.6 M130.2,94.6 L128,95.6', x.ink, 1.4),
  error: (x) => brow(x, 110, 4.8, -1.4, 0.2) + brow(x, 131, 4.8, -1.4, 0.2) + eye(x, 110, 0.74, x.gaze) + eye(x, 131, 0.74, x.gaze) + path('M113.4,99.6 Q114,95.4 120.4,95.4 Q126.8,95.4 127.4,99.6 Q120.4,98.6 113.4,99.6Z', PAPER, x.ink, 1.7) + line('M117,95.8 V98.8 M120.4,95.4 V98.8 M123.8,95.8 V98.8', x.ink, 1) + line('M118.6,73.4 L119.2,77.4 M122.4,73.4 L121.8,77.4', x.ink, 1.3),
  starting: (x) => brow(x, 110, -2.4, -1, 3) + brow(x, 131, -2.4, -1, 3) + eye(x, 110, 1.1, x.gaze) + eye(x, 131, 1.1, x.gaze) + path('M113.4,95.4 Q120.4,97 127.6,95.2 Q126,101.8 120.4,101.8 Q115,101.8 113.4,95.4Z', PAPER, x.ink, 1.7),
  idle: (x) => brow(x, 110, 0, 0.6, 2) + brow(x, 131, 0, 0.6, 2) + eye(x, 110, 0.9, x.gaze) + eye(x, 131, 0.9, x.gaze) + line('M114.4,97 Q120.4,100.2 126.8,96', x.ink, 1.9) + lip(x),
  reading: (x) => brow(x, 110, -1.4, 0.4, 2.4) + brow(x, 131, -1.4, 0.4, 2.4) + lid(x, 110, 2.6) + lid(x, 131, 2.6) + line('M106.6,84.4 l-1.4,1.6 M109.8,85 l-.4,1.9 M131.4,85 l.4,1.9 M134.6,84.4 l1.4,1.6', x.ink, 1.1) + line('M116.4,97.6 Q120.4,96.8 124.6,97.6', x.ink, 1.8) + lip(x),
  sketching: (x) => brow(x, 110, 2.6, 1.6, 0) + brow(x, 131, -1.6, -1, 2.8) + eye(x, 110, 0.55, x.gaze) + eye(x, 131, 1, x.gaze) + path('M122.6,97.4 Q123,102 126,101.4 Q128.4,100.4 126.6,96.4Z', '#c4615a', x.ink, 1.2) + line('M114,97.4 Q121,98.8 128,95.8', x.ink, 1.9),
  stuck: (x) => brow(x, 110, -4.4, 1.6, 0.6) + brow(x, 131, -4.4, 1.6, 0.6) + eye(x, 110, 1, x.gaze) + eye(x, 131, 1, x.gaze) + line('M113.6,98.6 q2.4,-3 4.6,-.6 t4.6,-.4 t4.6,-.8', x.ink, 2) + line('M114,68.6 q3,-1.8 6,0 t6,0', mix(x.skin, x.ink, 0.5), 1.1),
  objecting: (x) => brow(x, 110, 3.4, 0.2, 0) + brow(x, 131, 3.4, 0.2, 0) + eye(x, 110, 0.85, x.gaze) + eye(x, 131, 0.85, x.gaze) + line('M113.6,99.4 Q120.4,95.2 127.4,99.4', x.ink, 2.2) + lip(x),
  handoff: (x) => brow(x, 110, -1.6, -0.4, 2.6) + brow(x, 131, -1.6, -0.4, 2.6) + eye(x, 110, 1, x.gaze) + eye(x, 131, 1, x.gaze) + line('M113.4,95.8 Q120.8,101.6 128,95', x.ink, 2) + lip(x),
  celebrating: (x) => brow(x, 110, -5, -3.4, 3.4) + brow(x, 131, -5, -3.4, 3.4) + lid(x, 110, -6.4) + lid(x, 131, -6.4) + path('M111.6,93.6 Q120.4,95.6 129.2,93.6 Q128,104.4 120.4,104.4 Q112.8,104.4 111.6,93.6Z', MOUTH, x.ink, 1.7) + path('M113,94.6 Q120.4,96.4 127.8,94.6 L127,97.4 Q120.4,98.6 113.8,97.4Z', PAPER) + path('M116,102.6 Q120.4,99.4 124.8,102.6 Q120.4,105 116,102.6Z', '#c4615a'),
  offline: (x) => brow(x, 110, -0.6, 2.6, 0.8) + brow(x, 131, -0.6, 2.6, 0.8) + lid(x, 110, 4) + lid(x, 131, 4) + line('M116.6,98 Q120.4,97 124,98', x.ink, 1.8) + lip(x),
};

const temples = (x, y = 80) => line('M102.6,' + y + ' L' + f(120 - x.F.ear) + ',' + f(y - 1.4) + ' M138.6,' + y + ' L' + f(120 + x.F.ear) + ',' + f(y - 1.4), x.ink, 1.5);
const lens = 'fill-opacity=".28"';
const GLASSES = {
  none: () => '',
  'round-wire': (x) => temples(x) + [110, 131].map((c) => '<circle cx="' + c + '" cy="82" r="7.9" fill="' + PAPER + '" ' + lens + ' stroke="' + x.ink + '" stroke-width="1.5"/>').join('') + line('M117.8,81 Q120.5,78.6 123.2,81', x.ink, 1.5),
  'square-horn': (x) => temples(x, 79) + both(path('M101.6,76.4 Q101.4,75 103,75 L116,75.4 Q117.6,75.4 117.4,77 L116.4,86.4 Q116,88.8 113.6,88.8 L105.4,88.8 Q103,88.8 102.6,86.4Z', PAPER, x.ink, 2.7, lens)) + line('M117,78 Q120.4,76 123.4,78', x.ink, 2.7),
  'half-rim': (x) => temples(x, 79) + both(path('M102.6,78.4 L117.4,78.4 L116.4,85 Q115.4,88 112,88 L107.4,88 Q104,88 103.4,85Z', PAPER, null, 0, lens) + line('M116.8,82 L116.4,85 Q115.4,88 112,88 L107.4,88 Q104,88 103.4,85 L103,82', x.ink, 0.8) + line('M102.2,78.2 L117.8,78.2', x.ink, 2.8)) + line('M117,79.6 Q120.2,77.8 123.4,79.6', x.ink, 1.6),
  'cat-eye': (x) => both(path('M98.6,73.6 Q108,74.4 116.4,76.6 Q118.6,77.4 117.6,80.4 Q115.6,88.6 109,88.6 Q102.4,88.6 101.4,81.4 Q101,77.4 98.6,73.6Z M103.6,78.4 Q104.2,86 109.2,86 Q113.8,86 115.2,79.4 Q109.6,77.8 103.6,78.4Z', x.accent, x.ink, 1.3, EVEN)) + line('M117.4,79.4 Q120.4,77.6 123.4,79.4', x.ink, 2),
  'aviator-wire': (x) => temples(x, 78.4) + both(path('M102.4,77 Q109,75.4 117.4,77 Q118.4,83 114.4,88 Q109.4,92 105,88.4 Q101.6,84 102.4,77Z', x.secondary, x.ink, 1.5, 'fill-opacity=".3"')) + line('M117.2,79.6 Q120.4,78 123.4,79.6 M115.6,75.8 L124.8,75.8', x.ink, 1.4),
  'tinted-visor': (x) => path('M99.4,77.4 Q120.4,74 141.4,77.4 L140,86.4 Q134,90.6 125.4,88.4 Q120.4,85.6 115.4,88.4 Q106.8,90.6 100.8,86.4Z', x.secondary, x.ink, 1.9, 'fill-opacity=".62"') + line('M104,79.6 L111,78.8 M103.6,82 L107,81.6', PAPER, 1.4),
};

// ---- hair. hat = true means a hat presses the crown, so tall volumes collapse and only sides remain.

const scallop = (cx, cy, rx, ry, a0, a1, n, bump = 1.02) => {
  let d = '';
  for (let i = 0; i <= n; i++) {
    const a = ((a0 + ((a1 - a0) * i) / n) * Math.PI) / 180;
    const p = [cx + rx * Math.cos(a), cy + ry * Math.sin(a)];
    const chord = (Math.abs(a1 - a0) / n) * (Math.PI / 180) * ((rx + ry) / 2);
    d += i ? ' A' + f((chord / 2) * bump) + ',' + f((chord / 2) * bump) + ' 0 0 1 ' + pt(p) : 'M' + pt(p);
  }
  return d;
};
const sideburns = (x, y = 84) => both(path('M' + f(120 - x.F.ear - 0.6) + ',62 L' + f(120 - x.F.ear - 0.8) + ',76 L' + f(120 - x.F.ear + 1.6) + ',' + y + ' L' + f(120 - x.F.ear + 3.6) + ',70 L' + f(120 - x.F.ear + 6) + ',62Z', x.hair, x.ink, 1.6));
const slick = (x) => path('M100,77 C96.6,60 105,48.6 120,48.4 C135,48.6 143.4,60 140,77 C138.4,68 132,61.6 120.6,60.6 C108,61.6 101.6,68 100,77Z', x.hair, x.ink, 2) + line('M106,64 Q110,55 118,51.4 M113.4,61 Q116,55 120.6,51 M134,64 Q130.6,55.6 124,51.6', seam(x, x.hair), 1.1);

const HAIR = {
  'short-sweep': (x, hat) => (hat ? { front: sideburns(x) } : {
    front: path('M99.4,79 C96,69 96.2,58 102.6,52.4 C103,44 113,38.4 124,39.2 C134.6,38.4 142.6,43 142.6,50 C146.4,57 144.4,69 140.8,79 L138.4,78 C138.8,71 138,67 135.4,63.8 C131,62.6 127.6,60.6 125,57.2 C119,63.6 111.6,66.6 105.4,65.6 C103,69 102.2,73 102,78Z', x.hair, x.ink, 2) + line('M125,57.2 C121,51 113,49.4 105,53.4 M129,58.4 C126,49.4 118,44.4 109.4,46.4 M135.4,63.8 C136,53.6 131,46 122.6,43', seam(x, x.hair), 1.1),
  }),
  'side-part': (x, hat) => (hat ? { front: sideburns(x, 82) } : {
    front: path('M99.4,80 C97,66 98,54.4 107,49.6 C117,44.4 131,45 137.6,52 C143,58 142.2,70 140.6,80 L138.6,79 C138.6,72 137.4,68.6 135.4,66.4 C126,66.6 115.4,63.6 110,56.8 C108,63.4 103.6,67.6 102,79Z', x.hair, x.ink, 2) + line('M110,56.8 Q109.6,52.6 111.8,48.6 M115,60 C119,53.6 128,51.4 137,55.4 M121,63 C126,58.4 133,58.4 139.6,62', seam(x, x.hair), 1.1),
  }),
  'wavy-mid': (x) => ({
    back: path('M120,45 C102,44 93,56 93.4,71 C93.6,80 88.4,86 90.4,96 C92,103 87.6,109 92.6,117 C98.6,124 107,122 112,116 L128,116 C133,122 141.4,124 147.4,117 C152.4,109 148,103 149.6,96 C151.6,86 146.4,80 146.6,71 C147,56 138,44 120,45Z', x.hair, x.ink, 2),
    front: path('M114.6,59.4 C108.4,66 103.4,72 103,82 C102.6,90 98.6,94.6 101.4,104 C96.6,105 93.4,101 94.2,95 C95,89 91.4,84 94,75 C94.4,57 103,46 118.6,46.6 C135,46 145.6,57 146,75 C148.4,83 145,88 146,95 C146.8,101 143.4,105.4 139,104.4 C141.6,95 137.6,90 137.2,82 C136.4,71.6 127,65.6 114.6,59.4Z', x.hair, x.ink, 2) + line('M114.6,59.4 Q113.6,53 117,47.6 M98,97 C99,89 96.4,84 99.4,74 C101.4,64 106,58 111.6,53.4 M142.2,97 C141.4,89 144,84 141,74 C138.6,64 130,57 121.6,53.6', seam(x, x.hair), 1.1),
  }),
  'long-straight': (x) => ({
    back: path('M120,45.6 C104,45.6 95.4,56 95.4,72 L93,124 L147,124 L144.6,72 C144.6,56 136,45.6 120,45.6Z', x.hair, x.ink, 2),
    front: path('M120.4,57 C109,62 103.4,71 103,84 C102.6,104 104.6,130 102.4,160 L91.6,157 C92.4,130 92.6,104 95,74 C95.6,56 105,46 120,46 C135,46 144.4,56 145,74 C147.4,104 147.6,130 148.4,157 L137.6,160 C135.4,130 137.4,104 137,84 C136.6,71 131.8,62 120.4,57Z', x.hair, x.ink, 2) + line('M120.4,57 V47 M97,150 C97.4,120 98,96 99.4,78 C101,66 107,58 114,53 M143,150 C142.6,120 142,96 140.6,78 C139,66 133.4,58 126.6,53', seam(x, x.hair), 1.1),
  }),
  'long-wavy': (x) => ({
    back: path('M120,44 C101,43.4 90.6,56 91.4,72 C86,84 90,94 86.4,106 C84,116 88,122 92,128 L148,128 C152,122 156,116 153.6,106 C150,94 154,84 148.6,72 C149.4,56 139,43.4 120,44Z', x.hair, x.ink, 2),
    front: path('M127,57.4 C113,60 104.6,69 103.4,82 C102.6,92 98,98 101.4,109 C104.6,119 97.6,126 101.4,138 C103,146 99,153 93.6,157 C86.4,150 86.6,142 88.8,135 C91.4,126 85.4,119 88.6,109 C91.4,99 87.4,92 91.6,80 C91.4,56 103,44.6 121,45 C138,45 149,56 148.4,80 C152.6,92 148.6,99 151.4,109 C154.6,119 148.6,126 151.2,135 C153.4,142 153.6,150 146.4,157 C141,153 137,146 138.6,138 C142.4,126 135.4,119 138.6,109 C142,98 138.6,92 138,82 C137.4,71.4 134,63.4 127,57.4Z', x.hair, x.ink, 2) + line('M127,57.4 Q123.6,51.6 124,46 M94,146 C98,136 91,126 94.6,114 C98,102 93.4,92 97,80 C99.4,68 108,58 118,54 M146,146 C142,136 149,126 145.4,114 C142,102 146.6,92 143.4,80 C141.6,68 137,60 131,54', seam(x, x.hair), 1.1),
  }),
  'bun-high': (x, hat) => (hat ? HAIR['bun-low'](x, true) : {
    back: path('M108.4,42 C105,33.6 111,26.6 120.4,26.4 C130,26.4 135.6,33.6 132.4,42 C130.4,49 126,51.6 120.4,51.6 C114.8,51.6 110.4,49 108.4,42Z', x.hair, x.ink, 2) + line('M112,38 C115,31.6 124,30 129,35 M113.4,43.4 C118,37 125,37.6 128,42', seam(x, x.hair), 1.1),
    front: slick(x) + path('M111.4,48.8 Q120.4,45.4 129.4,48.8 L128.6,52 Q120.4,49 112.2,52Z', x.accent, x.ink, 1.3),
  }),
  'bun-low': (x, hat) => ({
    back: path('M133,92 C137,86 148,86.6 151,94 C153.4,102 147.4,110 139.6,109.4 C132.6,108.6 129.4,99 133,92Z', x.hair, x.ink, 2) + line('M137,104 C142,105.6 147.4,101.4 146.4,95 M136.6,98 C139,95 142,95.4 143,98', seam(x, x.hair), 1.1),
    front: hat ? sideburns(x, 78) : path('M99.8,79 C96,61 104.4,48.4 120,48 C136,48.4 144,61 140.2,79 C139,71.4 137,67.6 134.4,65.4 C124.4,65.4 115.4,61.8 110.4,56.4 C107,62.6 102,68.6 99.8,79Z', x.hair, x.ink, 2) + line('M110.4,56.4 Q110.8,52 113.4,49.4 M116,59.6 C122,55.4 131,56 138,63 M122.4,62.4 C128,60.4 134,63 138.8,69', seam(x, x.hair), 1.1),
  }),
  'bob-sharp': (x) => ({
    back: path('M120,45.4 C103,45.4 94,57 94,74 L91.6,103 L148.4,103 L146,74 C146,57 137,45.4 120,45.4Z', x.hair, x.ink, 2),
    front: path('M102.6,70.4 L102.4,86 L106,103.4 L90.6,104.4 L93.6,73 C94,56 104,45.4 120,45.4 C136,45.4 146,56 146.4,73 L149.4,104.4 L134.6,103.4 L138,86 L138,70.4 Q120.4,66.4 102.6,70.4Z', x.hair, x.ink, 2) + line('M99,56.6 Q106,49.4 116,48.8 M96.8,99 L98.8,76 M143.2,99 L141.2,76 M110,68 L111,60 M120.4,67.4 V58 M131,68 L130,60', seam(x, x.hair), 1.1),
  }),
  'curly-full': (x, hat) => ({
    back: hat ? both(path(scallop(100, 88, 13.5, 21, 100, 290, 7) + 'Z', x.hair, x.ink, 2)) : path(scallop(120, 75, 35, 36, 118, 422, 17) + 'Z', x.hair, x.ink, 2),
    front: hat ? sideburns(x, 80) : path(scallop(120, 68, 26, 23, 172, 368, 11) + ' C141,75 139.6,71.4 137,68.4' + ' A5,5 0 0 1 129,66 A5.4,5.4 0 0 1 120,64.4 A5.4,5.4 0 0 1 111,66 A5,5 0 0 1 103.4,69 C101,72 99,75 94.2,71.2Z', x.hair) + line('M137,68.4 A5,5 0 0 1 129,66 A5.4,5.4 0 0 1 120,64.4 A5.4,5.4 0 0 1 111,66 A5,5 0 0 1 103.4,69', x.ink, 1.8) + line('M97,60 a5,5 0 0 1 8,-4 M109,51 a5,5 0 0 1 9,-2 M125,50 a5,5 0 0 1 8,3 M137,58 a5,5 0 0 1 5,6 M112,59 a4.4,4.4 0 0 1 8,-1 M126,59 a4.4,4.4 0 0 1 7,2', seam(x, x.hair), 1.2),
  }),
  'afro-crop': (x, hat) => (hat ? { front: sideburns(x, 80) } : {
    front: path('M98.8,80 C92,66 94.4,49 106,42.4 C115,37.6 126,37.6 134.6,42.4 C146,49 148,66 141.2,80 L138.8,78 C139,71 137.4,66 134,63.4 Q120.4,58.8 106.6,63.4 C103,66 101.4,71 101.4,78Z', x.hair, x.ink, 2) + line([[103, 58], [109, 52], [116, 47], [124, 47], [131, 51], [137, 57], [113, 56], [121, 54], [128, 57], [100.4, 66], [139.6, 66]].map(([a, b]) => 'M' + a + ',' + b + ' q1.6,-2.4 3,0').join(' '), seam(x, x.hair), 1.1),
  }),
  buzz: (x) => ({
    front: path('M100.2,77 C97.6,61 106,50.6 120,50.6 C134,50.6 142.4,61 139.8,77 L138,75 C138,69 136,65.4 133.4,63 L127,62 Q120.4,60.4 113.6,62 L107,63 C104,65.4 102.4,69 102.2,75Z', mix(x.hair, x.skin, 0.22), x.ink, 1.8) + path('M102,72 C101,60 108,52.6 120,52.6 C132,52.6 139,60 138,72 L133.4,63 Q120.4,60 107,63Z', 'url(#' + x.uid + '-stubble)'),
  }),
  undercut: (x, hat) => ({
    front: both(path('M' + f(120 - x.F.ear - 0.4) + ',79 C97,70 98,62 102,57 L108,60 C104,66 102.4,71 102,79Z', mix(x.hair, x.skin, 0.4), x.ink, 1.5)) + (hat ? '' : path('M101.4,61 C97,50 103,38.6 118,37.4 C133,35.4 145.6,42 143.6,53.4 C142.6,59.4 139.4,62 137,64 C130,58.4 119,57.6 109.4,65 C107.4,62 104,61.4 101.4,61Z', x.hair, x.ink, 2) + line('M106,60 C107,49.4 117,42.6 132,42.4 M112,60.6 C116,52 127,47.6 141,50.4 M122,57.4 C127,54 134,53.6 140,57', seam(x, x.hair), 1.1)),
  }),
  ponytail: (x, hat) => ({
    back: path(hat ? 'M136,74 C146,72 156,82 155,98 C154.4,110 159,116 154,130 C148,126 143,116 144,104 C144.6,94 140,88 134,86Z' : 'M130,50 C144,43 159,54 158.4,74 C158,92 164,102 156.4,122 C149,116 145,104 146.4,90 C147.6,76 142,66 132,63Z', x.hair, x.ink, 2) + line(hat ? 'M142,80 C150,86 149,102 152,118' : 'M139,54 C152,60 152.4,76 151.6,90 C151.4,100 154,108 154.6,114', seam(x, x.hair), 1.1),
    front: hat ? sideburns(x, 78) : slick(x) + path('M133,49.6 L139,54 L135.6,60 L129.6,55Z', x.accent, x.ink, 1.4),
  }),
  bald: (x) => ({ front: line('M108,59.6 Q113,55.6 120,55.4', PAPER, 2, 'opacity=".75"') + line('M101.6,73 L102.4,68 M138.4,73 L137.6,68', mix(x.skin, x.ink, 0.35), 1) }),
};

const HEADWEAR = {
  none: () => '',
  beanie: (x) => path('M95.4,62 C93,42 105,32.4 120.4,32.4 C136,32.4 147.6,42 145,62Z', x.accent, x.ink, 2) + halftone(x, 'M122,33 C137,33 147.6,42 145,62 L132,62 C135,50 131,39 122,33Z', true) + line('M106,57 C106,47 109,40 114,36 M120.4,57 V35 M134.6,57 C134.6,47 132,40 127,36', seam(x, x.accent), 1.2) + path('M94,58.4 Q120.4,51.6 146.4,58.4 L146.8,68.6 Q120.4,62.4 93.6,68.6Z', mix(x.accent, PAPER, 0.16), x.ink, 2) + line([99, 105, 111, 117, 123, 129, 135, 141].map((v) => 'M' + v + ',' + f(58 + Math.abs(v - 120) * 0.06) + ' v6.6').join(' '), seam(x, x.accent), 1.1),
  beret: (x) => path('M97,65 C82,62 80,47 96,39.6 C113,31.4 142,33.4 152,45.4 C158,54 153,63.4 143.4,66 Q120.4,55.4 97,65Z', x.accent, x.ink, 2) + halftone(x, 'M118,37 C140,34 158,46 151,60 Q148,65 143.4,66 Q134,61 126,60 C136,54 133,43 118,37Z', true) + line('M118,35.6 L119.6,30.4', x.ink, 2.6) + path('M97,65 Q120.4,55.4 143.4,66 L143.2,69 Q120.4,60 97.4,68.4Z', mix(x.accent, x.ink, 0.45), x.ink, 1.6) + line('M92,48 C98,42.6 107,40.6 114,41', seam(x, x.accent), 1.2),
  'flat-cap': (x) => path('M94.8,65 C90.6,51 102,40 121,39.4 C140,39 150.4,51 146,65 Q120.4,54 94.8,65Z', x.jacket, x.ink, 2) + halftone(x, 'M94.8,65 C90.6,51 102,40 121,39.4 C140,39 150.4,51 146,65 Q120.4,54 94.8,65Z', true) + line('M120.6,39.6 V57 M106,43.6 Q103,51 103.6,59 M135,43.6 Q138,51 137.4,59.4', seam(x, x.jacket), 1.1) + dot(120.6, 39.8, 1.8, x.jacket, x.ink) + path('M96,64.8 Q120.4,51.4 145,64.8 Q147,68.4 143.6,70.4 Q120.4,60.6 97.4,70.4 Q94,68.4 96,64.8Z', mix(x.jacket, x.ink, 0.35), x.ink, 2),
  headscarf: (x) => path('M120.4,40 C140,40 149.4,55 148,76 C147.4,92 149,104 156,116 C160,125 152,132 142,130 Q131,139 120.4,139 Q110,139 99,130 C88,132 81,125 85,116 C92,104 93.4,92 92.8,76 C91.4,55 101,40 120.4,40Z M120.4,60 C109,60 103.4,67 102.8,78 C102.4,92 108,' + f(x.F.chin + 0.5) + ' 120.4,' + f(x.F.chin + 0.5) + ' C132.8,' + f(x.F.chin + 0.5) + ' 138.4,92 138,78 C137.4,67 132,60 120.4,60Z', x.accent, x.ink, 2, EVEN) + halftone(x, 'M137,50 C150,60 146,88 152,108 C158,120 156,130 142,130 Q131,139 120.4,139 C134,128 143,112 142,86 C141.6,70 142,60 137,50Z', true) + line('M100,58 C107,48 122,45 134,51 M97.6,80 C98,96 103,110 116,117 M143,82 C142.4,98 134,113 112,121 C105,124 99,124 92,122 M120,128 Q134,124 144,116', seam(x, x.accent), 1.2) + path('M100.4,62 C106,53 135,53 140.4,62 L138.6,67 C133,58 108,58 102.2,67Z', x.secondary, x.ink, 1.3),
  cap: (x) => path('M95.6,63 C94,45 105,36.6 120.4,36.6 C136,36.6 147,45 145.2,63 Q120.4,55 95.6,63Z', x.accent, x.ink, 2) + halftone(x, 'M124,37 C138,38 147,46 145.2,63 L133,59.6 C136,50 132,42 124,37Z', true) + line('M107,41 Q104,50 104.8,60 M133.8,41 Q137,50 136.2,60', seam(x, x.accent), 1.1) + dot(120.4, 36.8, 1.7, x.accent, x.ink) + dot(120.4, 48.6, 4.4, x.shirt, x.ink) + line('M118.2,48.8 l1.6,1.7 l3,-3.6', x.ink, 1.4) + path('M94.8,63 Q120.4,51.4 145.8,63 C154,66 157,69 156.4,71.6 C146,68.4 133,66 120.4,66 C110,66 101,67.4 96,69.4 C94,67.6 94,65 94.8,63Z', mix(x.accent, x.ink, 0.28), x.ink, 2),
  headband: (x) => path('M97.6,61.4 Q120.4,54.6 142.8,61.4 L142.4,69 Q120.4,62 98,69Z', x.accent, x.ink, 1.8) + line('M98.4,65.4 Q120.4,58.4 142.2,65.4', x.secondary, 1.8),
};

// ---------------------------------------------------------------- wardrobe

// Cloth body: fill, clipped halftone shade on the right side and at the hem, then the outline.
function cloth(x, d, fill, key) {
  const id = x.uid + '-clip-' + key;
  x.defs.push('<clipPath id="' + id + '"><path d="' + d + '"/></clipPath>');
  return path(d, fill) + g(halftone(x, 'M133,112 C126,150 136,190 127,275 H200 V112Z', true) + halftone(x, 'M60,186 Q120,176 180,186 V280 H60Z'), 'clip-path="url(#' + id + ')"') + path(d, null, x.ink, 2);
}
const wings = (x, fill) => both(path('M110.6,111 L104.8,117.4 L111.6,130 L120,121.6Z', fill, x.ink, 1.6));
const openNeck = (x) => path('M110.8,114 L120,134 L129.2,114Z', x.skin) + line('M117,123.6 L118.6,126.4 M123.4,123.4 L122,126', mix(x.skin, x.ink, 0.45), 1);
const ribs = (x, d, c) => line(d, seam(x, c), 0.95);
const buttons = (x, cx, ys, c) => ys.map((y) => dot(cx, y, 1.7, c, x.ink, 1.1)).join('');
const lapels = (x, by, fill, wide = 0) => both(path('M109.4,113 C104,117 101.4,121 ' + f(99 - wide) + ',126 L' + f(93.6 - wide) + ',135.4 L' + f(100 - wide * 0.6) + ',138 L' + f(93.4 - wide) + ',146 C99,162 109,' + f(by - 14) + ' 120,' + by + ' L111.4,118Z', fill, x.ink, 1.8));
const shirtFront = (x, by, fill) => path('M109.6,114 L120,' + by + ' L130.4,114Z', fill, x.ink, 1.4);
const flap = (x, cx, y, w, c) => path('M' + f(cx - w / 2) + ',' + y + ' h' + w + ' v5 q' + f(-w / 2) + ',2.6 ' + -w + ',0Z', c, seam(x, c), 1.3);
const patch = (x, cx, y, w, h, c) => path('M' + f(cx - w / 2) + ',' + y + ' h' + w + ' v' + h + ' q' + f(-w / 2) + ',3 ' + -w + ',0Z', c, seam(x, c), 1.4) + line('M' + f(cx - w / 2) + ',' + f(y + 4) + ' h' + w, seam(x, c), 1.1);
const coatHem = (x) => ({ d: torso(x.b, 262, x.b.hip + 13, 3), hx: x.b.hip + 13 });

const OUTFITS = {
  'chore-jacket': (x) => {
    const J = x.jacket, k = seam(x, J), w = x.b.wa;
    return {
      sleeve: { color: J, rolled: true, cuffColor: mix(J, PAPER, 0.3) },
      body: cloth(x, torso(x.b, 224, x.b.hip + 2, 2), J, 'body') + shirtFront(x, 152, x.shirt) + line('M120,152 V226', k, 1.6) + buttons(x, 123.6, [160, 177, 194, 211], x.secondary) + patch(x, 120 - w * 0.62, 192, 15, 20, J) + patch(x, 121 + w * 0.7, 192, 14, 20, J),
      collar: openNeck(x) + wings(x, x.shirt) + both(path('M108,112 C102,115 99,119 97,124 L108.4,137 L114.6,128 L107,120Z', mix(J, PAPER, 0.12), x.ink, 1.8)),
    };
  },
  'long-trench': (x) => {
    const J = x.jacket, k = seam(x, J), { d } = coatHem(x), w = x.b.wa + 3, L = mix(J, PAPER, 0.13);
    return {
      sleeve: { color: J, puff: 1.5, cuffColor: L },
      body: cloth(x, d, J, 'body') + shirtFront(x, 154, x.shirt) + lapels(x, 168, L, 3) + line('M127,168 L128.6,262 M112,214 Q108,240 106,262', k, 1.4) + buttons(x, 113.4, [177, 191], x.secondary) + buttons(x, 126, [177, 191, 222, 238], x.secondary) +
        path('M' + f(120 - w - 0.6) + ',199 Q120,204 ' + f(120 + w + 0.6) + ',199 V207 Q120,212 ' + f(120 - w - 0.6) + ',207Z', L, x.ink, 1.7) + path('M118,209 L112.6,229 L117.4,231 L121.4,210Z', L, x.ink, 1.5) + path('M119,209 L122.6,235 L128,233.6 L123.6,209Z', L, x.ink, 1.5) + path('M114.4,200.6 h11 v10 h-11Z', x.secondary, x.ink, 1.5),
      collar: openNeck(x) + wings(x, x.shirt) + both(path('M109,109 C101,113 97,119 95,125 L104.6,131 L112,119Z', L, x.ink, 1.8)),
    };
  },
  'blazer-tie': (x) => {
    const J = x.jacket, L = mix(J, PAPER, 0.13);
    return {
      sleeve: { color: J, cuffColor: x.shirt },
      body: cloth(x, torso(x.b, 228, x.b.hip + 2, 1), J, 'body') + shirtFront(x, 180, x.shirt) + path('M117.6,127 L122.4,127 L126,164 L120,176 L114.4,164Z', x.accent, x.ink, 1.5) + line('M116.8,141 l7,-5 M116,151 l8.8,-6.4 M115.2,161 l10,-7.2', x.secondary, 1.6) + lapels(x, 182, L) + line('M120,182 C120.6,200 122,214 126,228', seam(x, J), 1.5) + buttons(x, 120.6, [187], x.secondary) + flap(x, 121 + x.b.wa * 0.72, 201, 13, L) + flap(x, 119 - x.b.wa * 0.72, 201, 13, L) + path('M137,143 l3,-5 l3,3.4 l3,-3.4 l1.4,5.6Z', x.shirt, x.ink, 1.1),
      collar: wings(x, x.shirt) + path('M115.8,120.4 L124.2,120.4 L122.8,128.6 L117.2,128.6Z', x.accent, x.ink, 1.5),
    };
  },
  'blazer-open': (x) => {
    const J = x.jacket, L = mix(J, PAPER, 0.13), w = x.b.wa, h = x.b.hip;
    const half = 'M109.4,114 C104,121 ' + f(134 - x.b.sh) + ',121 ' + f(124 - x.b.sh) + ',125 Q' + f(120 - x.b.sh) + ',128 ' + f(121 - x.b.sh) + ',136 L' + f(120 - x.b.ch) + ',152 C' + f(120 - x.b.ch) + ',172 ' + f(119 - w) + ',188 ' + f(119 - w) + ',204 L' + f(117 - h) + ',228 Q' + f(113 - h * 0.5) + ',231.4 109.4,228.6 L113,204 C112.6,190 112,170 111,150Z';
    return {
      sleeve: { color: J, cuffColor: x.shirt },
      body: cloth(x, torso(x.b, 209, 0, -1), x.shirt, 'body') + path('M' + f(121 - w) + ',204 Q120,208 ' + f(119 + w) + ',204 V210 Q120,214 ' + f(121 - w) + ',210Z', x.ink, null) + path('M116,205.6 h8 v5.6 h-8Z', x.secondary, x.ink, 1.2) + both(path(half, J, x.ink, 2)) + g(halftone(x, 'M130,150 Q132,200 134,227 L' + f(124 + h) + ',229 L' + f(121 + w) + ',200 L' + f(120 + x.b.ch) + ',152 L' + f(119 + x.b.sh) + ',134Z', true)) + both(path('M109.4,113 C104,117 101.4,121 99,126 L93.6,135.4 L100,138 L93.4,146 C97,164 104,176 111,184 C112,160 111.6,140 112.6,120Z', L, x.ink, 1.8)) + flap(x, 116.6 - w * 0.62, 195, 9.4, L) + flap(x, 123.4 + w * 0.62, 195, 9.4, L),
      collar: path('M108.6,114 Q120,129 131.4,114 L133,118 Q120,135 107,118Z', x.shirt, x.ink, 1.6),
    };
  },
  'ribbed-sweater': (x) => {
    const J = x.jacket, k = seam(x, J), w = x.b.wa;
    const v = [-0.78, -0.5, -0.24, 0.24, 0.5, 0.78].map((t) => 'M' + f(120 + t * x.b.ch) + ',' + f(131 + Math.abs(t) * 5) + ' L' + f(120 + t * w) + ',204').join(' ');
    return {
      sleeve: { color: J, cuff: 'rib', cuffColor: mix(J, PAPER, 0.1) },
      body: cloth(x, torso(x.b, 214, 0, 1), J, 'body') + ribs(x, v, J) + line('M116,133 q8,6 0,12 q8,6 0,12 q8,6 0,12 q8,6 0,12 q8,6 0,12 M124,133 q-8,6 0,12 q-8,6 0,12 q-8,6 0,12 q-8,6 0,12 q-8,6 0,12', k, 1.3) + path('M' + f(118 - w) + ',205 Q120,210 ' + f(122 + w) + ',205 V215 Q120,220 ' + f(118 - w) + ',215Z', mix(J, PAPER, 0.1), x.ink, 1.8) + ribs(x, [-0.8, -0.6, -0.4, -0.2, 0, 0.2, 0.4, 0.6, 0.8].map((t) => 'M' + f(120 + t * w) + ',' + f(210 - Math.abs(t) * 2) + ' v6').join(' '), J),
      collar: path('M109,112 Q120,124 131,112 L133,117 Q120,133 107,117Z', x.shirt, x.ink, 1.4) + path('M106.6,115 Q120,132 133.4,115 L136,120 Q120,140 104,120Z', mix(J, PAPER, 0.1), x.ink, 1.8) + ribs(x, 'M110,121.6 l-1.4,4 M115,125 l-.8,4.4 M120,126.4 v4.4 M125,125 l.8,4.4 M130,121.6 l1.4,4', J),
    };
  },
  cardigan: (x) => {
    const J = x.jacket, T = x.secondary, w = x.b.wa;
    return {
      sleeve: { color: J, cuff: 'rib', cuffColor: T, puff: 1 },
      body: cloth(x, torso(x.b, 226, x.b.hip + 1, 2), J, 'body') + shirtFront(x, 176, x.shirt) + line('M120,140 V170', mix(x.shirt, x.ink, 0.4), 1.1) + buttons(x, 120, [146, 158], PAPER) + both(path('M106,115 L118,178 L118,228 L122,228 L122,176 L112,115Z', T, x.ink, 1.5)) + buttons(x, 120, [186, 200, 214], x.shirt) + patch(x, 119 - w * 0.68, 196, 13, 19, mix(J, PAPER, 0.1)) + patch(x, 121 + w * 0.68, 196, 13, 19, mix(J, PAPER, 0.1)),
      collar: openNeck(x) + wings(x, x.shirt),
    };
  },
  'utility-vest': (x) => {
    const J = x.jacket, L = mix(J, PAPER, 0.12), k = seam(x, J), c = x.b.ch;
    const vest = 'M109,114 C104,119 99,121 ' + f(128 - x.b.sh) + ',123 C' + f(130 - x.b.sh) + ',136 ' + f(124 - x.b.ch) + ',146 ' + f(119.4 - c) + ',152 C' + f(119 - c) + ',172 ' + f(117 - x.b.wa) + ',190 ' + f(117 - x.b.wa) + ',204 L' + f(117 - x.b.hip) + ',219 Q120,225 ' + f(123 + x.b.hip) + ',219 L' + f(123 + x.b.wa) + ',204 C' + f(123 + x.b.wa) + ',190 ' + f(121 + c) + ',172 ' + f(120.6 + c) + ',152 C' + f(116 + x.b.ch) + ',146 ' + f(110 + x.b.sh) + ',136 ' + f(112 + x.b.sh) + ',123 C141,121 136,119 131,114 L120,150Z';
    return {
      sleeve: { color: x.shirt, rolled: true, cuffColor: mix(x.shirt, x.ink, 0.12) },
      body: path(torso(x.b, 209, 0), x.shirt, x.ink, 2) + cloth(x, vest, J, 'body') + line('M120,150 V222', k, 1.8) + patch(x, 119 - c * 0.52, 151, 14, 15, L) + patch(x, 121 + c * 0.52, 151, 14, 15, L) + patch(x, 118 - x.b.wa * 0.6, 185, 17, 23, L) + patch(x, 122 + x.b.wa * 0.6, 185, 17, 23, L) + path('M129.6,170 h14 v4.4 h-14Z', x.accent, x.ink, 1.2) + dot(120, 157, 2, x.secondary, x.ink, 1.2),
      collar: openNeck(x) + wings(x, x.shirt),
    };
  },
  'studio-hoodie': (x) => {
    const J = x.jacket, L = mix(J, PAPER, 0.13), k = seam(x, J), w = x.b.wa + 3;
    return {
      sleeve: { color: J, puff: 2.5, cuff: 'rib', cuffColor: L },
      body: cloth(x, torso(x.b, 214, 0, 4), J, 'body') + path('M' + f(120 - w * 0.62) + ',204 L' + f(121 - w * 0.4) + ',180 H' + f(119 + w * 0.4) + ' L' + f(120 + w * 0.62) + ',204Z', L, x.ink, 1.6) + path('M' + f(118 - w) + ',204 Q120,209 ' + f(122 + w) + ',204 V215 Q120,220 ' + f(118 - w) + ',215Z', L, x.ink, 1.8) + ribs(x, [-0.8, -0.55, -0.3, 0, 0.3, 0.55, 0.8].map((t) => 'M' + f(120 + t * w) + ',' + f(209 - Math.abs(t) * 2) + ' v7').join(' '), J) + line('M112,134 q-2,12 -.6,24 M128,134 q2,10 1,19', x.shirt, 2.2) + line('M111.4,157 v4 M129,152 v4', k, 2.4),
      collar: path('M108,106 C97,109 90,117 91.6,125 C97,134 110,137 120,143 C130,137 143,134 148.4,125 C150,117 143,109 132,106 C131,117 126,126 120,131 C114,126 109,117 108,106Z', L, x.ink, 1.9) + halftone(x, 'M132,106 C143,109 150,117 148.4,125 C143,134 130,137 120,143 V131 C126,126 131,117 132,106Z', true) + path('M110,115 Q120,127 130,115 Q127,124.6 120,131 Q113,124.6 110,115Z', x.shirt, x.ink, 1.3) + line('M97,118 Q103,127 113,131 M143,118 Q137,127 127,131', k, 1.1),
    };
  },
  turtleneck: (x) => {
    const J = x.jacket, k = seam(x, J), w = x.b.wa, L = mix(J, PAPER, 0.1);
    return {
      sleeve: { color: J, cuff: 'rib', cuffColor: L },
      body: cloth(x, torso(x.b, 209, 0, -1), J, 'body') + line('M' + f(122 - x.b.ch) + ',160 q9,5 15,4 M' + f(118 + x.b.ch) + ',164 q-9,5 -16,3 M' + f(123 - w) + ',192 q10,6 18,4 M' + f(117 + w) + ',188 q-8,6 -15,6', k, 1.2) + path('M' + f(119 - w) + ',205 Q120,209 ' + f(121 + w) + ',205 V212 Q120,216 ' + f(119 - w) + ',212Z', x.ink, x.ink, 1) + path('M115,206.4 h10 v7 h-10Z', x.secondary, x.ink, 1.3),
      collar: path('M109.4,107 Q120,113 130.6,107 L131.6,119 Q133,121 135,122 Q120,131 105,122 Q107,121 108.4,119Z', L, x.ink, 1.9) + line('M109,113.4 Q120,119.6 131,113.4', k, 1.3) + ribs(x, 'M113,117 v6 M117.6,118.6 v6.4 M122.4,118.6 v6.4 M127,117 v6', J),
    };
  },
  'rolled-shirt': (x) => {
    const H = x.shirt, k = mix(H, x.ink, 0.6), w = x.b.wa;
    const brace = (s) => path('M' + f(120 + s * 13) + ',120 L' + f(120 + s * 17.4) + ',120.6 C' + f(120 + s * 20) + ',150 ' + f(120 + s * 17) + ',180 ' + f(120 + s * 14.6) + ',207 L' + f(120 + s * 10.6) + ',207 C' + f(120 + s * 13) + ',180 ' + f(120 + s * 16) + ',150 ' + f(120 + s * 13) + ',120Z', x.jacket, x.ink, 1.4);
    return {
      sleeve: { color: H, rolled: true, cuffColor: mix(H, PAPER, 0.4), puff: 1 },
      body: cloth(x, torso(x.b, 210, 0, 1), H, 'body') + line('M118,132 V208 M122.6,132 V208', k, 1) + buttons(x, 120.3, [142, 157, 172, 187], PAPER) + brace(-1) + brace(1) + path('M' + f(119 - w) + ',204 Q120,208 ' + f(121 + w) + ',204 V211.6 Q120,215.6 ' + f(119 - w) + ',211.6Z', x.ink, x.ink, 1) + path('M115,205.6 h10 v7 h-10Z', x.secondary, x.ink, 1.3),
      collar: openNeck(x) + wings(x, mix(H, PAPER, 0.35)),
    };
  },
  'lab-coat': (x) => {
    const C = mix(x.jacket, '#fdfbf4', 0.86), k = seam(x, C), { d } = coatHem(x), w = x.b.wa;
    return {
      sleeve: { color: C, puff: 1.5, cuffColor: C },
      body: cloth(x, d, C, 'body') + shirtFront(x, 176, x.shirt) + path('M117.4,126 L122.6,126 L125,156 L120,164 L115.4,156Z', x.accent, x.ink, 1.4) + lapels(x, 178, PAPER) + line('M120,178 L121.6,262', k, 1.6) + buttons(x, 125, [188, 206, 224], x.secondary) + patch(x, 119 - w * 0.78, 206, 17, 23, PAPER) + patch(x, 123 + w * 0.78, 206, 17, 23, PAPER) + patch(x, 139, 146, 13, 14, PAPER) + line('M136,146 v-6 M140,146 v-7', x.accent, 2.4) + line('M143.4,146 v-5', x.secondary, 2.2),
      collar: wings(x, x.shirt) + path('M116,120.4 L124,120.4 L122.6,127.6 L117.4,127.6Z', x.accent, x.ink, 1.4),
    };
  },
  'bomber-jacket': (x) => {
    const J = x.jacket, L = mix(J, x.ink, 0.35), w = x.b.wa + 4, k = seam(x, J);
    const band = 'M' + f(120 - w) + ',204 Q120,209 ' + f(120 + w) + ',204 L' + f(119 + w) + ',216 Q120,221 ' + f(121 - w) + ',216Z';
    return {
      sleeve: { color: J, puff: 3.5, cuff: 'rib', cuffColor: L, mark: (p, dir) => (dir > 0 ? path('M' + f(p[0] - 2) + ',' + f(p[1] - 6) + ' l6,1 l-1,11 l-6,-1Z', x.secondary, x.ink, 1.2) : '') },
      body: cloth(x, torso(x.b, 207, 0, 6), J, 'body') + path('M110,114 L120,146 L130,114Z', x.shirt, x.ink, 1.4) + line('M120,146 V206', x.secondary, 2.6) + line('M118,146 V206 M122,146 V206', k, 0.9) + line('M' + f(124 - w) + ',182 l9,12 M' + f(116 + w) + ',182 l-9,12', k, 1.8) + path(band, L, x.ink, 1.8) + line('M' + f(121 - w) + ',208.4 Q120,213 ' + f(119 + w) + ',208.4 M' + f(121 - w) + ',212 Q120,217 ' + f(119 + w) + ',212', x.secondary, 1.5),
      collar: path('M108.6,113 Q120,128 131.4,113 L133,117 Q120,133 107,117Z', x.shirt, x.ink, 1.3) + both(path('M108,110 C102,113 99,118 99,123 C106,127 113,135 119,145 L119.8,137 C114,128 109,120 108,110Z', L, x.ink, 1.8) + line('M103.4,117.4 C109.6,121 115,130 119.4,139', x.secondary, 1.3)),
    };
  },
};

// ---- bottoms and footwear

const legCenter = (x) => 105 - x.b.leg;
// Each leg leans from the hip, which gives every state its own weight shift.
const lean = (dx, inner) => g(inner, 'transform="matrix(1 0 ' + f3(dx / 126) + ' 1 ' + f((-208 * dx) / 126) + ' 0)"');
const f3 = (n) => String(Math.round(n * 1000) / 1000);
// Outer edge from the waist to the hip: at the waistband no wider than a tucked shirt, full width only below a jacket's hem.
const hipLine = (x, h) => f(121 - x.b.wa) + ',204 C' + f(120.5 - x.b.wa) + ',216 ' + f(120 - h) + ',227 ' + f(120 - h) + ',243';
const legs = (x, one) => lean(x.stance[0], one) + lean(x.stance[1], flip(one));
function trousers(x, o) {
  const c = legCenter(x), h = x.b.hip + (o.ease || 0), P = o.color || x.pants, k = seam(x, P);
  const hem = o.hem || 319, t = o.half, kn = o.knee || t + 1.6;
  const leg = 'M120.6,204 L' + hipLine(x, h) + ' C' + f(120 - h) + ',249 ' + f(c - kn) + ',254 ' + f(c - kn) + ',266 L' + f(c - t) + ',' + hem + ' Q' + c + ',' + (hem + 2) + ' ' + f(c + t) + ',' + (hem - 0.6) + ' L' + f(Math.min(118.4, c + kn)) + ',266 Q' + f(Math.min(119, c + kn + 1)) + ',246 120.6,235Z';
  const shade = 'M' + f(c + 2) + ',240 Q' + f(c + 1) + ',280 ' + f(c + 1) + ',' + hem + ' L' + f(c + t) + ',' + hem + ' L' + f(Math.min(118.4, c + kn)) + ',266 L120,236Z';
  const one = path(leg, P, x.ink, 2) + halftone(x, shade, true) + (o.detail ? o.detail(c, t, k, P) : '');
  return legs(x, one) + line('M120,212 V232', k, 1.4);
}
const shins = (x, color, y = 270) => legs(x, path('M' + f(legCenter(x) - 6) + ',' + y + ' C' + f(legCenter(x) - 7) + ',292 ' + f(legCenter(x) - 4.6) + ',306 ' + f(legCenter(x) - 4.4) + ',319 H' + f(legCenter(x) + 4.6) + ' C' + f(legCenter(x) + 5) + ',306 ' + f(legCenter(x) + 7) + ',292 ' + f(legCenter(x) + 6) + ',' + y + 'Z', color, x.ink, 1.8));

const BOTTOMS = {
  'straight-pants': (x) => ({ front: trousers(x, { half: 8.6, detail: (c, _t, k) => line('M' + f(c - 1) + ',262 L' + c + ',312', k, 1) }) }),
  'pleated-trousers': (x) => ({ front: trousers(x, { half: 7.6, knee: 12, ease: 2.5, hem: 314, detail: (c, t, k, P) => line('M' + f(c + 1) + ',212 Q' + f(c - 1) + ',250 ' + c + ',312 M' + f(c - 3.6) + ',214 L' + f(c - 4.4) + ',230 M' + f(c + 7) + ',212 L' + f(c + 5) + ',228', k, 1.2) + path('M' + f(c - t - 0.6) + ',308.6 H' + f(c + t + 0.4) + ' V315 H' + f(c - t - 0.4) + 'Z', mix(P, PAPER, 0.12), x.ink, 1.5) }) }),
  'wide-culottes': (x) => ({ back: shins(x, x.secondary), front: trousers(x, { half: 17, knee: 16, ease: 3, hem: 289, detail: (c, _t, k) => line('M' + f(c - 9) + ',232 L' + f(c - 11) + ',286 M' + f(c) + ',224 L' + f(c - 1) + ',287 M' + f(c + 7) + ',250 L' + f(c + 8) + ',286', k, 1.2) }) }),
  'midi-skirt': (x) => {
    const h = x.b.hip, P = x.pants, k = seam(x, P);
    const d = 'M' + hipLine(x, h) + ' C' + f(119 - h) + ',254 ' + f(111 - h) + ',270 ' + f(108 - h) + ',284 Q' + f(116 - h) + ',290 ' + f(124 - h) + ',287 Q120,293 ' + f(116 + h) + ',287 Q' + f(124 + h) + ',290 ' + f(132 + h) + ',284 C' + f(129 + h) + ',270 ' + f(121 + h) + ',254 ' + f(120 + h) + ',243 C' + f(120 + h) + ',227 ' + f(119.5 + x.b.wa) + ',216 ' + f(119 + x.b.wa) + ',204Z';
    return { back: shins(x, mix(x.pants, x.skin, 0.22)), front: path(d, P, x.ink, 2) + halftone(x, 'M126,208 L132,290 Q' + f(116 + h) + ',290 ' + f(132 + h) + ',284 C' + f(128 + h) + ',256 ' + f(121 + h) + ',226 ' + f(120 + h) + ',204Z', true) + line([-0.75, -0.42, -0.1, 0.25, 0.58, 0.86].map((t) => 'M' + f(120 + t * h * 0.8) + ',214 L' + f(120 + t * (h + 11)) + ',286').join(' '), k, 1.2) };
  },
  'cargo-pants': (x) => ({ front: trousers(x, { half: 9.4, knee: 13, ease: 3, hem: 311, detail: (c, t, k, P) => path('M' + f(c - 14) + ',250 h13 v19 q-6,2 -12.4,0Z', mix(P, PAPER, 0.1), k, 1.4) + path('M' + f(c - 14.6) + ',249 h14 v6 h-14Z', mix(P, PAPER, 0.16), k, 1.3) + dot(c - 7.6, 252.6, 1.2, x.secondary) + line('M' + f(c - 7) + ',284 q6,4 13,2 M' + f(c - 6) + ',298 q6,3 11,1', k, 1.2) + path('M' + f(c - t + 0.6) + ',306 h' + f(t * 2 - 1.6) + ' v6 h' + f(-t * 2 + 1.6) + 'Z', mix(P, x.ink, 0.3), x.ink, 1.5) }) }),
  'cuffed-denim': (x) => ({ back: shins(x, x.accent, 290), front: trousers(x, { half: 9.6, knee: 11, ease: 1, hem: 304, detail: (c, t, _k, P) => line('M' + f(c - 8.4) + ',240 L' + f(c - 7.4) + ',296 M' + f(121.6 - x.b.hip) + ',220 Q' + f(130 - x.b.hip) + ',221 ' + f(131 - x.b.hip) + ',211', x.secondary, 1.1, 'stroke-dasharray="3 2.2"') + path('M' + f(c - t - 1.4) + ',296 Q' + c + ',299 ' + f(c + t + 1.2) + ',296 V306.4 Q' + c + ',309 ' + f(c - t - 1.4) + ',306.4Z', mix(P, PAPER, 0.5), x.ink, 1.8) }) }),
};

const SHOE = 'M99.4,311 C99.6,318 96,322 91,325 C87,327.4 85,329.4 85.2,332 L112.4,332 C113.4,325 112.4,318 111,311Z';
const shaft = (y) => 'M98.6,' + y + ' C98.8,316 97,321 91.4,324.4 C87,327 84.8,329.2 85,332 L112.8,332 C113.8,324 112.8,316 112.4,' + y + 'Z';
const sole = (x, h, c) => path('M84.4,' + f(334 - h) + ' H113 V334 H85.4 Q84,334 84.4,' + f(334 - h) + 'Z', c || x.ink, x.ink, 1.2);
const FOOTWEAR = {
  oxfords: (x) => { const c = mix(x.ink, x.accent, 0.22), k = seam(x, c); return path(SHOE, c, x.ink, 1.9) + line('M94.4,323 Q96.6,327 95.4,331.6 M99.6,320.6 l6.6,2 M98,323.4 l6.6,2 M106,318 Q109,325 112.4,326', k, 1.2) + sole(x, 2.6); },
  'work-boots': (x) => { const c = mix(x.secondary, x.ink, 0.38), k = seam(x, c); return path(shaft(303), c, x.ink, 1.9) + path('M97.4,302 H113.4 V307.4 H97.6Z', mix(c, PAPER, 0.25), x.ink, 1.5) + line('M100,311 h8 M99.6,315 h8 M98.6,319 h7.6 M96.4,322.6 h7', PAPER, 1.4) + line('M92.4,324.2 Q95.6,327 95,330', k, 1.3) + sole(x, 4.4); },
  sneakers: (x) => path(SHOE, PAPER, x.ink, 1.9) + path('M103,322 L107,331 L110.4,331 L106.6,320.6Z', x.accent) + path('M85.6,330 C86,327.4 88.6,326 91.6,324.8 Q95,327 94.6,331.4 L85.4,331.4Z', x.secondary, x.ink, 1.2) + line('M99.8,317.6 l6.4,1.4 M98,321 l6.4,1.6', x.ink, 1.3) + sole(x, 4.4, PAPER) + line('M85,331.8 H112.6', x.accent, 1),
  loafers: (x) => { const c = mix(x.accent, x.ink, 0.42), k = seam(x, c); return path('M99.6,309 H111 L111.6,322 H98Z', x.shirt, x.ink, 1.5) + path('M98.6,319.6 C95,322.6 87.4,325 85.6,329 L85.2,332 H112.4 C113.4,327 113,322 111.6,318.4 Q106,323.4 98.6,319.6Z', c, x.ink, 1.9) + path('M94.6,322 Q99.6,326.4 107,324.4 L107.4,327.6 Q99,329.6 92.6,324.4Z', x.secondary, x.ink, 1.1) + line('M88,328.6 q3,-1.4 5,.6', k, 1.1) + sole(x, 2.6); },
  'chelsea-boots': (x) => { const c = mix(x.ink, x.secondary, 0.2), k = seam(x, c); return path(shaft(304), c, x.ink, 1.9) + path('M104.6,305 h6 l-.6,13 q-2.8,2 -5.2,0Z', x.accent, x.ink, 1.1) + line('M99,303.4 v-4', c, 2.4) + line('M89,328 q3,-2 6,-1.8', k, 1.2) + sole(x, 3); },
};

// ---- chest and neck accessories

const ACCESSORIES = {
  none: () => '',
  'lanyard-badge': (x) => line('M109,119 L119.4,160 M131,119 L120.6,160', x.ink, 4) + line('M109,119 L119.4,160 M131,119 L120.6,160', x.accent, 2.4) + path('M111.6,162 H128.4 Q129.4,162 129.4,163 V184 Q129.4,185 128.4,185 H111.6 Q110.6,185 110.6,184 V163 Q110.6,162 111.6,162Z', PAPER, x.ink, 1.7) + path('M110.8,162.6 H129.2 V167 H110.8Z', x.accent) + path('M113.4,170 h6.4 v8 h-6.4Z', x.secondary) + dot(116.6, 172.6, 1.6, x.ink) + line('M122,171.4 h5 M122,174.4 h5 M122,177.4 h3.4 M113.4,181.4 h13', x.ink, 1.1),
  'draped-scarf': (x) => path('M125,124 L139.6,124 C142,146 139.6,166 143,190 L127.4,193 C126,168 128.6,146 125,124Z', x.accent, x.ink, 1.9) + line('M126.6,150 l14.4,-1.4 M127,157 l14,-1.4 M127,176 l14.4,-2 M127.2,182 l14.8,-2', x.secondary, 2.2) + line('M129,193 v6 M132.6,192.4 v6.2 M136.2,191.8 v6.2 M139.8,191 v6.2', x.accent, 1.9) + path('M104.4,113 C101,121 104,131 112,134 C120,137 132,136 137,129 C140,123 138,116 135.6,112 C131,121 110,122 104.4,113Z', x.accent, x.ink, 1.9) + line('M107,122 C114,129 127,130 136.4,121.6 M110,130 C118,133 127,132.4 133,129.4', seam(x, x.accent), 1.2),
  'neck-headphones': (x) => line('M103,125 C102,109 111,113.4 111,113.4 M137,125 C138,109 129,113.4 129,113.4', x.ink, 6) + line('M103,125 C102,110 111,113.8 111,113.8 M137,125 C138,110 129,113.8 129,113.8', x.secondary, 2.8) + both(path('M95.4,125 Q95.4,120 100,120 H107 Q111.4,120 111.4,125 V136 Q111.4,141 107,141 H100 Q95.4,141 95.4,136Z', x.accent, x.ink, 2) + path('M99,125.4 h8.6 v10.4 h-8.6Z', x.ink) + dot(103.3, 130.6, 2.4, x.secondary)),
  'comms-earpiece': () => '', // drawn as earpiece() inside the head group so it turns with the ear
  'pocket-chart': (x) => path('M130.6,133 L145.8,130 L147.6,152 L132,154Z', PAPER, x.ink, 1.6) + line('M134,147 L137.4,141 L140.4,143.6 L144.4,135.6', x.accent, 2) + line('M133,137 l5,-1 M134.4,149.6 l10,-1.2', x.ink, 1) + path('M128.6,147 H148.4 V165 Q138.4,169.4 128.6,165Z', mix(x.outfitColor, PAPER, 0.14), x.ink, 1.7) + line('M128.6,151.4 H148.4', seam(x, x.outfitColor), 1.2),
  'stopwatch-chain': (x) => line('M109,119 C110,140 114,154 119,164 M131,119 C130,140 126,154 121,164', x.ink, 2.6) + line('M109,119 C110,140 114,154 119,164 M131,119 C130,140 126,154 121,164', x.secondary, 1.6, 'stroke-dasharray="2.6 1.8"') + path('M117.4,162 h5.2 v5 h-5.2Z', x.secondary, x.ink, 1.3) + dot(120, 175, 9, x.secondary, x.ink, 1.8) + dot(120, 175, 6.4, PAPER, x.ink, 1) + line('M120,175 V170.6 M120,175 L123.4,176.8', x.ink, 1.5),
  'messenger-strap': (x) => { const c = mix(x.secondary, x.ink, 0.2), h = x.b.hip; return path('M133,120 L142.4,123 L' + f(127 - h) + ',207 L' + f(119 - h) + ',203Z', c, x.ink, 1.7) + path('M124.6,150.4 l8,3.6 l-3,6 l-8,-3.8Z', x.shirt, x.ink, 1.2) + path('M' + f(108 - h) + ',203 h29 q2,0 2,2 v20 q0,3 -3,3 h-28 q-3,0 -3,-3 v-19 q0,-3 3,-3Z', c, x.ink, 1.9) + path('M' + f(105.4 - h) + ',204 h33 l-2,13 q-14,4 -29,0Z', mix(c, PAPER, 0.16), x.ink, 1.6) + path('M' + f(119 - h) + ',214 h6 v7 h-6Z', x.accent, x.ink, 1.3); },
  'silk-neckerchief': (x) => path('M118,128 C108,132 105,142 107.4,149 C114,147 119,140 121,131Z M121,129 C130,131 136,139 136,147.4 C128,147 122,140 119,131Z', x.accent, x.ink, 1.7) + path('M107,113 C105.6,120 110,127 120,129.6 C130,127 134.4,120 133,113 C129,120 111,120 107,113Z', x.accent, x.ink, 1.8) + path('M115.6,125.6 Q120,122.6 124.6,125.6 L123.6,133 Q120,135 116.6,133Z', mix(x.accent, PAPER, 0.18), x.ink, 1.6) + [[111.4, 119.6], [116.4, 122], [124, 122], [129, 119.4], [111, 140], [114.4, 136], [130.6, 141], [126.6, 136]].map(([a, b]) => dot(a, b, 1.15, x.shirt)).join(''),
  clipboard: (x) => path('M104,203 q3,-4 6,0 v8 h-6Z', x.secondary, x.ink, 1.4) + g(path('M94,210 h25 v33 h-25Z', mix(x.secondary, x.ink, 0.3), x.ink, 1.9) + path('M96.6,214 h19.8 v26.4 h-19.8Z', PAPER, x.ink, 1.1) + path('M101.6,207.4 h9.8 v5.6 h-9.8Z', x.accent, x.ink, 1.4) + line('M99,219.6 l1.6,1.8 l2.6,-3.4 M99,226.6 l1.6,1.8 l2.6,-3.4', x.accent, 1.5) + line('M106,220 h7.6 M106,227 h7.6 M99.6,234 h12', x.ink, 1.2), 'transform="rotate(5 107 206)"'),
};
const earpiece = (x) => { const e = 120 + x.F.ear; return line('M' + f(e + 1) + ',87 C' + f(e + 6) + ',95 ' + f(e - 4) + ',101 ' + f(e) + ',108 C' + f(e + 5) + ',115 ' + f(e - 3) + ',118 ' + f(e - 1) + ',127', x.ink, 1.7) + dot(e + 0.8, 83.4, 4.4, x.ink, x.ink, 1) + dot(e + 0.8, 83.4, 1.9, x.accent) + line('M' + f(e - 0.4) + ',87 C' + f(e - 1) + ',96 136,100.6 129.6,100.4', x.ink, 1.8) + dot(129, 100.4, 1.9, x.ink); };

// ---- lapel pins, centred on (99, 143)
const PINS = {
  none: () => '',
  diamond: (x) => path('M99,136.6 L104.4,143 L99,149.4 L93.6,143Z', x.secondary, x.ink, 1.5) + line('M93.6,143 H104.4 M99,136.6 L96.8,143 L99,149.4', x.ink, 0.8),
  shield: (x) => path('M99,136.6 L104.6,138.6 V143.4 Q104.4,147.6 99,150 Q93.6,147.6 93.4,143.4 V138.6Z', x.accent, x.ink, 1.5) + path('M99,140 a1.7,1.7 0 0 1 .9,3.1 l.5,2.9 h-2.8 l.5,-2.9 a1.7,1.7 0 0 1 .9,-3.1Z', PAPER),
  'compass-star': (x) => dot(99, 143, 6.4, PAPER, x.ink, 1.4) + path('M99,134.6 L100.8,141.2 L107.4,143 L100.8,144.8 L99,151.4 L97.2,144.8 L90.6,143 L97.2,141.2Z', x.accent, x.ink, 1),
  'enamel-stripes': (x) => path('M93.6,137.4 H104.4 V148.6 H93.6Z', PAPER, x.ink, 1.5) + path('M94.4,138.2 h9.2 v3 h-9.2Z', x.accent) + path('M94.4,144.6 h9.2 v3.2 h-9.2Z', x.secondary),
  quill: (x) => path('M94,150.4 C93.4,143 97,136.4 105,134.4 C106,141 102.4,147.4 95.8,148.6Z', PAPER, x.ink, 1.4) + line('M93.4,152 C95.4,146 98.6,141 102.6,137.4', x.accent, 1.5),
};

// ---- props on a 0..48 grid. grip = the point that lands in the palm.
const rect = (X, Y, w, h, r, fill, stroke, sw = 2, extra = '') => '<rect x="' + X + '" y="' + Y + '" width="' + w + '" height="' + h + '" rx="' + r + '" fill="' + (fill || 'none') + '"' + (stroke ? ' stroke="' + stroke + '" stroke-width="' + sw + '"' : '') + (extra ? ' ' + extra : '') + '/>';
const item = (scale, grip, draw) => ({ scale, grip, draw });
const PROPS = {
  lamp: item(0.95, [24, 43], (x) => line('M24,-6 V-1 M7,1 L10,5 M41,1 L38,5 M0,16 H4.6 M48,16 H43.4', x.secondary, 2.4) + path('M24,3 C14.6,3 9,9.6 9,17.4 C9,25 15.4,27.6 16.6,34 H31.4 C32.6,27.6 39,25 39,17.4 C39,9.6 33.4,3 24,3Z', x.secondary, x.ink, 2.2) + path('M14,17 C14,11.6 18,8 22.6,7.6', null, PAPER, 2.4) + line('M20,33 L18.6,20 L22,23 L24,19 L26,23 L29.4,20 L28,33', x.ink, 1.5) + rect(17, 34, 14, 10, 2, x.ink, x.ink, 1.6) + line('M17.6,37.4 H30.4 M17.6,40.6 H30.4', PAPER, 1.2)),
  lens: item(0.92, [36, 40], (x) => path('M27.6,27.6 L31.4,24 L43,40.6 Q43.6,46 38,45.6Z', x.accent, x.ink, 2) + dot(19, 17, 15, x.secondary, x.ink, 2.2) + '<circle cx="19" cy="17" r="11.4" fill="' + PAPER + '" stroke="' + x.ink + '" stroke-width="1.4"/>' + line('M12,17 Q12.6,10.4 19,9.6', x.secondary, 2.2) + line('M14.6,22 h9 M17,18.6 h6', x.ink, 1.3)),
  shield: item(0.9, [30, 40], (x) => path('M24,1 L42,7 V22 C42,34.6 34.6,42.6 24,47 C13.4,42.6 6,34.6 6,22 V7Z', x.accent, x.ink, 2.3) + path('M24,6 L37.6,10.6 V22 C37.6,31.6 32.4,38 24,41.8Z', mix(x.accent, PAPER, 0.2)) + path('M24,6 L37.6,10.6 V22 C37.6,31.6 32.4,38 24,41.8 C15.6,38 10.4,31.6 10.4,22 V10.6Z', null, PAPER, 1.3) + path('M24,14.6 a5,5 0 0 1 2.6,9.2 L28.4,32 H19.6 L21.4,23.8 A5,5 0 0 1 24,14.6Z', x.ink)),
  notebook: item(0.88, [32, 41], (x) => path('M7,5 L36,3 Q39,3 39,6 L40,42 Q40,45 37,45 L9,46 Q6,46 6,43Z', x.accent, x.ink, 2.2) + path('M12,4.8 L13.4,45.8', null, x.ink, 1.8) + path('M18,11.4 L33.6,10.6 L34,20 L18.4,20.8Z', PAPER, x.ink, 1.4) + line('M21,14.8 l9.6,-.5 M21,17.6 l6.4,-.3', x.ink, 1.1) + path('M35,3 L35.6,45', null, x.secondary, 2) + line('M4.6,12 h4 M4.6,20 h4 M4.6,28 h4 M4.6,36 h4', x.ink, 1.6)),
  blueprint: item(1.02, [36, 40], (x) => path('M4,8 L38,5 L40,38 L6,41Z', x.accent, x.ink, 2.2) + line('M10,15 l22,-2 M10.6,22 l22,-2 M11,29 l22,-2 M15,11 l2,26 M23,10.4 l2,26 M31,9.6 l2,26', mix(x.accent, PAPER, 0.35), 0.9) + path('M12.6,32 L13,20 L20,14.6 L28,19 L28.4,31Z', null, PAPER, 1.8) + line('M18,31.6 V25 h5 v6.2', PAPER, 1.5) + path('M2,5.4 Q3,2.6 6,2.4 L38,-.4 Q42,0 41.6,4 Q41,7.4 38,7.6 L6,10.6 Q1.6,10.4 2,5.4Z', PAPER, x.ink, 1.9) + line('M37.6,2 q2,1.6 0,3.4', x.ink, 1.2)),
  compass: item(0.86, [24, 45], (x) => path('M20,-1 h8 v5 h-8Z', x.secondary, x.ink, 1.8) + dot(24, 24, 20.4, x.secondary, x.ink, 2.2) + dot(24, 24, 15.6, PAPER, x.ink, 1.4) + line('M24,10.4 v3 M24,34.6 v3 M10.4,24 h3 M34.6,24 h3', x.ink, 1.6) + path('M32,14 L27,27 L21,21Z', x.accent, x.ink, 1.1) + path('M16,34 L27,27 L21,21Z', x.ink) + dot(24, 24, 1.8, PAPER)),
  stopwatch: item(0.84, [24, 46], (x) => path('M20,-2 h8 v7 h-8Z', x.ink) + path('M37,5 l4.4,4 l-3,3.4 l-4.4,-4Z', x.ink) + dot(24, 25, 20.4, x.accent, x.ink, 2.2) + dot(24, 25, 15.6, PAPER, x.ink, 1.4) + path('M24,25 V11.6 A13.4,13.4 0 0 1 36.4,30Z', x.secondary) + line('M24,25 V13 M24,25 L31,28.4', x.ink, 2) + line('M24,10.8 v2 M24,37.2 v2 M9.8,25 h2 M36.2,25 h2', x.ink, 1.4)),
  film: item(0.96, [34, 40], (x) => rect(5, 16, 36, 28, 2, x.ink, x.ink, 2) + path('M9,21 h28 v18 h-28Z', PAPER) + path('M19.4,24.6 L29,30 L19.4,35.4Z', x.accent, x.ink, 1.3) + g(rect(4, 7, 38, 8, 1.4, PAPER, x.ink, 2) + path('M9,7.4 l6,0 l-4,7.2 l-6,0Z M20,7.4 h6 l-4,7.2 h-6Z M31,7.4 h6 l-4,7.2 h-6Z', x.ink), 'transform="rotate(-13 5 15)"')),
  hourglass: item(0.9, [24, 42], (x) => path('M12,5 H36 C36,16 27.4,19 27.4,24 C27.4,29 36,32 36,43 H12 C12,32 20.6,29 20.6,24 C20.6,19 12,16 12,5Z', PAPER, x.ink, 2.1) + path('M15,13 H33 C31,18 26.6,20 25,23.4 H23 C21.4,20 17,18 15,13Z', x.secondary) + path('M14.4,41.6 C16,35 21,34 24,31.6 C27,34 32,35 33.6,41.6Z', x.secondary) + line('M24,23 V32', x.secondary, 1.6) + rect(8, 0, 32, 5.4, 1.6, x.accent, x.ink, 2) + rect(8, 42.6, 32, 5.4, 1.6, x.accent, x.ink, 2)),
  pulse: item(0.94, [36, 38], (x) => rect(3, 7, 40, 32, 4, x.ink, x.ink, 2.2) + rect(7, 11, 32, 24, 1.6, mix(x.secondary, PAPER, 0.78), null) + line('M8,24 H15 L18,17.6 L22.6,31 L26.4,14.6 L29.6,24 H38', x.accent, 2.4) + dot(35, 15, 1.7, x.accent)),
  megaphone: item(1, [19, 32], (x) => path('M14,28 h9 l2,13 q-4,2.6 -8,0Z', x.ink, x.ink, 1.8) + path('M6,17 L18,15 L40,3 L43,35 L18,29 L7,28 Q2,22 6,17Z', x.accent, x.ink, 2.2) + path('M18,15 L18,29', null, x.ink, 1.6) + '<ellipse cx="41.6" cy="19" rx="4.4" ry="16.2" fill="' + x.secondary + '" stroke="' + x.ink + '" stroke-width="2" transform="rotate(-5 41.6 19)"/>' + line('M22,18 L36,11.4', PAPER, 1.8)),
  scales: item(1.04, [24, 40], (x) => line('M24,4 V44', x.ink, 4.4) + line('M24,5 V43', x.secondary, 1.8) + line('M5,11 L43,8', x.ink, 4) + line('M6,11 L42,8.2', x.secondary, 1.6) + dot(24, 5, 3.4, x.accent, x.ink, 1.8) + line('M6,11 L1,26 M6,11 L12,26 M42,8.4 L36,23 M42,8.4 L47.4,23', x.ink, 1.2) + path('M-1,26 H14 Q13,33 6.5,33 Q0,33 -1,26Z', x.accent, x.ink, 1.8) + path('M34,23 H49 Q48,30 41.5,30 Q35,30 34,23Z', x.accent, x.ink, 1.8) + path('M15,43 h18 v4 h-18Z', x.secondary, x.ink, 1.8)),
  wrench: item(1.02, [24, 38], (x) => path('M18.6,45 L19.6,21 C12.6,18 10.4,9.6 15,3 L18.6,2 V11.6 L24,14.6 L29.4,11.6 V2 L33,3 C37.6,9.6 35.4,18 28.4,21 L29.4,45 Q24,50 18.6,45Z', mix(x.secondary, PAPER, 0.25), x.ink, 2.2) + path('M21.8,26 h4.4 l.4,14 h-5.2Z', x.accent, x.ink, 1.2)),
  'coffee-mug': item(0.76, [38, 29], (x) => line('M14,4 q-4,-5 0,-9 M22,4 q-4,-5 0,-9 M30,4 q-4,-5 0,-9', x.ink, 1.7, 'opacity=".55"') + path('M34,16 H39 Q46,16 46,25 Q46,34 38,34 H33', null, x.ink, 6.4) + path('M34,16 H39 Q46,16 46,25 Q46,34 38,34 H33', null, x.accent, 2.6) + path('M5,9 H36 V37 Q36,44 29,44 H12 Q5,44 5,37Z', x.accent, x.ink, 2.3) + '<ellipse cx="20.5" cy="9.6" rx="15.4" ry="3.4" fill="' + mix(x.ink, x.secondary, 0.35) + '" stroke="' + x.ink + '" stroke-width="1.8"/>' + path('M5,22 H36 V29 H5Z', x.shirt, x.ink, 1.3)),
  'abacus-chart': item(1, [36, 41], (x) => rect(3, 3, 40, 40, 2.4, PAPER, x.ink, 2.6) + line('M11,4 V42 M19,4 V42 M27,4 V42 M35,4 V42', x.ink, 1.2) + [[11, 38, 1], [11, 32.4, 1], [19, 38, 1], [19, 32.4, 1], [19, 26.8, 1], [27, 38, 1], [27, 32.4, 1], [27, 26.8, 1], [27, 21.2, 1], [35, 38, 0], [35, 32.4, 0], [35, 26.8, 0], [35, 21.2, 0], [35, 15.6, 0]].map(([a, b, c]) => '<ellipse cx="' + a + '" cy="' + b + '" rx="3.5" ry="2.7" fill="' + (c ? x.accent : x.secondary) + '" stroke="' + x.ink + '" stroke-width="1.1"/>').join('') + line('M8,25 L19,18 L27,12.6 L36,7', x.ink, 1.6)),
  key: item(1.02, [24, 15], (x) => path('M20.6,19 H27.4 V46 H20.6Z', x.secondary, x.ink, 2) + path('M27.4,33 h8 v5 h-4 v3 h4 v5 h-8Z', x.secondary, x.ink, 1.9) + path('M24,-3 C33,-3 37.6,3 36.6,10 C35.6,17 30,20.4 24,20.4 C18,20.4 12.4,17 11.4,10 C10.4,3 15,-3 24,-3Z M24,3 C20,3 17,5.6 17.4,9.4 C18,13 21,14.6 24,14.6 C27,14.6 30,13 30.6,9.4 C31,5.6 28,3 24,3Z', x.secondary, x.ink, 2, EVEN)),
};

// Items a state brings along, on the same grid as the props.
const STATE_ITEMS = {
  mug: PROPS['coffee-mug'],
  pencil: item(1, [24, 34], (x) => path('M20,2 L24,-9 L28,2 V40 H20Z', x.secondary, x.ink, 2) + path('M20,2 L24,-9 L28,2 Q26,4.4 24,2.4 Q22,4.4 20,2Z', mix(x.skin, PAPER, 0.3), x.ink, 1.4) + path('M22.7,-5.4 L24,-9 L25.3,-5.4Z', x.ink, x.ink, 1) + line('M24,5 V34', x.ink, 1.1) + path('M20,38 h8 v3 q-4,4 -8,0Z', x.accent, x.ink, 1.5)),
  envelope: item(0.98, [5, 29], (x) => path('M1,7 H45 V38 H1Z', PAPER, x.ink, 2.2) + line('M2,37 L18,22 M44,37 L28,22', x.ink, 1.4) + path('M1,7 L23,27 L45,7Z', mix(x.shirt, PAPER, 0.3), x.ink, 1.9) + dot(23, 23.6, 5, x.accent, x.ink, 1.5) + dot(23, 23.6, 1.8, PAPER)),
  // The open book turns its cover to us; the role prop is stamped on it so the reader keeps an identity.
  book: { draw: (x) => path('M-6,0 Q9,-6 24,1 Q39,-6 54,0 V38 Q39,32 24,39 Q9,32 -6,38Z', PAPER, x.ink, 1.8) + path('M-8,4 Q8,-1 24,6 V44 Q8,37 -8,42Z', x.accent, x.ink, 2.1) + path('M56,4 Q40,-1 24,6 V44 Q40,37 56,42Z', x.accent, x.ink, 2.1) + line('M20.6,5.4 V42 M27.4,5.4 V42', seam(x, x.accent), 1.1) + path('M31,9.4 Q41,6.4 51.4,8.4 V33.4 Q41,31.4 31,34.6Z', x.shirt, x.ink, 1.3) + g(PROPS[x.recipe.prop].draw(x), 'transform="translate(41.2,20.6) scale(.4) translate(-24,-24)"') + line('M-3,11 Q6,8.4 15,11.6 M-3,16 Q4,14 10,15.8', x.shirt, 1.8) },
};

// ---- state FX: always behind the paper cutout
const FX = {
  starting: (c) => line('M33,60 Q24,72 29,86 M22,54 Q10,72 17,92', c, 3.4) + path('M176,58 A18,18 0 0 1 212,58Z', c) + line('M168,58 H220 M194,32 V24 M173,41 L167,35 M215,41 L221,35', c, 3.4),
  idle: (c) => dot(194, 48, 19, null, c, 3.4) + line('M188,40 V56 M200,40 V56', c, 5),
  reading: (c) => line('M176,28 H216 M176,38 H210', c, 3.6, 'opacity=".4"') + path('M172,45 H220 V56 H172Z', c) + line('M176,50.5 H212', PAPER, 3) + line('M176,64 H204', c, 3.6, 'opacity=".4"'),
  sketching: (c) => line('M172,20 V52 H222', c, 2.6) + line('M174,49 C184,47 186,28 196,32 C205,36 207,24 220,16', c, 4) + line('M196,32 V52', c, 2, 'stroke-dasharray="3 4"') + dot(196, 32, 3.8, PAPER, c, 2.6),
  stuck: (c) => line('M172,50 C160,30 190,14 203,28 C216,42 186,62 178,46 C172,30 204,18 214,34 C222,50 196,64 188,50 C182,36 200,28 206,38 C210,48 198,54 194,46', c, 3) + line('M172,50 C168,58 160,56 158,64', c, 3),
  objecting: (c) => path('M186,18 H206 L220,32 V52 L206,66 H186 L172,52 V32Z', c) + path('M187.6,22 H204.4 L216,33.6 V50.4 L204.4,62 H187.6 L176,50.4 V33.6Z', null, PAPER, 1.6) + line('M184,42 H208', PAPER, 6),
  handoff: (c) => line('M160,60 C172,34 194,30 212,42', c, 4.4) + path('M203,48 L219,48 L214,32Z', c, c, 2) + dot(160, 60, 4.6, PAPER, c, 3),
  celebrating: (c) => [[24, 44, 20], [38, 96, -30], [92, 16, 40], [120, 8, 0], [150, 18, -25], [204, 92, 15], [224, 72, 50], [30, 130, 60], [214, 128, -40], [52, 20, -15], [178, 12, 70], [12, 82, 35]].map(([a, b, r], i) => '<rect x="' + (a - 4) + '" y="' + (b - 2.4) + '" width="8" height="4.8" rx=".8" fill="' + [c, '#d59a2c', '#2b5d4e'][i % 3] + '" transform="rotate(' + r + ' ' + a + ' ' + b + ')"/>').join('') + line('M70,14 q5,5 0,10 t0,10 M16,108 q6,3 2,9 t3,9 M226,100 q-6,4 -1,9 t-2,9', c, 2.8) + [[78, 44], [108, 20], [136, 24], [44, 70], [200, 110]].map(([a, b]) => dot(a, b, 2.6, '#d59a2c')).join(''),
  working: (c) => line('M196,46 A17,17 0 1 1 179.6,63', c, 4.4) + line('M179.6,56 A17,17 0 0 1 184,51', c, 4.4, 'opacity=".3"') + dot(196, 63, 4, c) + line('M36,186 H52 M30,195 H49 M37,204 H51', c, 2.6),
  thinking: (c) => dot(158, 60, 3.2, PAPER, c, 2.2) + dot(168, 48, 5, PAPER, c, 2.4) + path('M181,38 C174,28 183,17 193,20 C198,10 214,11 217,21 C229,21 232,36 222,41 C218,50 188,50 181,38Z', PAPER, c, 2.6) + dot(193, 32, 2.5, c) + dot(203, 32, 2.5, c) + dot(213, 32, 2.5, c),
  waiting: (c) => path('M174,20 H214 Q221,20 221,27 V51 Q221,58 214,58 H192 L180,70 L182,58 H174 Q167,58 167,51 V27 Q167,20 174,20Z', c) + line('M187.4,34 Q187.4,27.4 194,27.4 Q200.8,27.4 200.8,33.4 Q200.8,37 197,39.2 Q194,41 194,44.6', PAPER, 3.6) + dot(194, 50.6, 2.4, PAPER),
  sarcastic: (c) => line('M186,40 Q184,49 176,53 M198,40 Q196,49 188,53', c, 5) + line('M62,40 Q53,44 55,53 M73,40 Q64,44 66,53', c, 5) + line('M40,104 C28,140 32,214 46,262', c, 2.6, 'stroke-dasharray="7 6"'),
  eureka: (c) => line(Array.from({ length: 13 }, (_, i) => { const a = ((-172 + i * 13.7) * Math.PI) / 180, r = i % 2 ? 78 : 92; return 'M' + f(120 + 62 * Math.cos(a)) + ',' + f(84 + 58 * Math.sin(a)) + ' L' + f(120 + r * 1.06 * Math.cos(a)) + ',' + f(84 + r * 0.86 * Math.sin(a)); }).join(' '), c, 5),
  done: (c) => dot(194, 48, 20, c) + dot(194, 48, 16, null, PAPER, 1.4) + line('M185,48.6 L191.6,55.4 L203.6,41', PAPER, 4.4),
  error: (c) => path('M120,2 L133,22 L158,8 L160,32 L190,28 L179,52 L206,62 L184,80 L204,104 L176,106 L178,134 L62,134 L64,106 L36,104 L56,80 L34,62 L61,52 L50,28 L80,32 L82,8 L107,22Z', c, null, 0, 'opacity=".9"') + path('M200,118 L221,156 H179Z', PAPER, c, 4) + line('M200,132 V143', c, 4) + dot(200, 149.4, 2.3, c),
  offline: (c) => path('M196,26 A19,19 0 1 0 214,53 A15,15 0 0 1 196,26Z', c, null, 0, 'opacity=".75"') + line('M160,62 h8 l-8,9 h8 M171,45 h6 l-6,7 h6', c, 2.4),
};

export const PARTS = {
  body_build: BUILD, face_shape: FACES, face_detail: FACE_DETAILS, hair: HAIR, headwear: HEADWEAR, facial_hair: FACIAL_HAIR,
  glasses: GLASSES, outfit: OUTFITS, bottoms: BOTTOMS, footwear: FOOTWEAR, accessory: ACCESSORIES, lapel_pin: PINS, prop: PROPS,
  expression: EXPRESSIONS, pose: POSES, fx: FX,
};

// ---------------------------------------------------------------- renderer

const HEX = /^#[0-9a-f]{6}$/i;

// Fills omitted fields with defaults and reports values it had to replace, so a typo is never silent.
export function normalizeRecipe(input = {}) {
  const src = input || {}, recipe = {}, warnings = [];
  for (const [key, a] of Object.entries(SCHEMA.axes)) {
    const ok = a.values.includes(src[key]);
    recipe[key] = ok ? src[key] : a.default;
    if (!ok && src[key] !== undefined) warnings.push(key + ': unknown value "' + src[key] + '", used "' + a.default + '"');
  }
  for (const [key, c] of Object.entries(SCHEMA.colors)) {
    const ok = typeof src[key] === 'string' && HEX.test(src[key]);
    recipe[key] = ok ? src[key].toLowerCase() : c.default;
    if (!ok && src[key] !== undefined) warnings.push(key + ': expected #rrggbb, got "' + src[key] + '", used ' + c.default);
  }
  return { recipe, warnings };
}

// customLayers: [{ layer, mode: 'overlay' | 'under' | 'replace', svg, states? }], same contract as
// memory/avatar.yaml custom_layers. The svg must already be validated; palette tokens like {{accent}} are filled here.
export function renderModularSvg(input, stateName = 'working', uidRaw = 'svg1', customLayers = []) {
  const { recipe } = normalizeRecipe(input);
  const state = STATE_META[stateName] ? stateName : 'offline';
  const uid = String(uidRaw).replace(/[^\w-]/g, '_');
  const { ink, skin, jacket, shirt, pants, accent, secondary } = recipe;
  const pose = POSES[state];
  const x = {
    uid, recipe, state, ink, skin, jacket, shirt, pants, accent, secondary, hair: recipe.hair_color, defs: [],
    b: BUILD[recipe.body_build], F: FACES[recipe.face_shape], gaze: pose.gaze, stance: pose.stance,
    // Brows follow the hair but never fade into the skin.
    browColor: contrast(recipe.hair_color, skin) < 2.6 ? mix(recipe.hair_color, ink, 0.6) : mix(recipe.hair_color, ink, 0.35),
    outfitColor: recipe.outfit === 'rolled-shirt' ? shirt : recipe.outfit === 'lab-coat' ? PAPER : jacket,
  };
  const hatOn = !['none', 'headband'].includes(recipe.headwear);
  const veiled = recipe.headwear === 'headscarf';
  const hair = veiled ? {} : HAIR[recipe.hair](x, hatOn);
  const outfit = OUTFITS[recipe.outfit](x);
  x.sleeve = outfit.sleeve;
  const bottoms = BOTTOMS[recipe.bottoms](x);
  const shoe = g(FOOTWEAR[recipe.footwear](x), 'transform="translate(' + f(legCenter(x) - 105) + ',0)"');
  const slump = state === 'offline' ? 3 : state === 'error' ? 1.5 : 0;
  const turn = 'transform="translate(0,' + slump + ') rotate(' + pose.tilt + ' 120 100)"';
  const frontArms = { done: 'R', offline: 'R' }[state] || 'LR';
  const drawn = { L: drawArm(x, 'L'), R: drawArm(x, 'R') };
  const arm = { L: drawn.L.arm + drawn.L.hand, R: drawn.R.arm + drawn.R.hand };
  const front = pose.shared
    ? drawn.L.arm + drawn.R.arm + looseItem(x) + drawn.L.hand + drawn.R.hand
    : (frontArms.includes('L') ? arm.L : '') + (frontArms.includes('R') ? arm.R : '') + looseItem(x);
  const own = (name, mode) => customLayers.filter((c) => c.layer === name && (c.mode || 'overlay') === mode && (!c.states || !c.states.length || c.states.includes(state)))
    .map((c) => c.svg.replace(/\{\{(\w+)\}\}/g, (m, key) => (HEX.test(recipe[key]) ? recipe[key] : m))).join('');
  const layer = (name, s) => { const swap = own(name, 'replace'); return g(own(name, 'under') + (swap || s) + own(name, 'overlay'), 'data-layer="' + name + '"'); };

  const neck = path('M110.8,97 V113 Q110.6,117.4 106,119.6 Q120,129 134,119.6 Q129.4,117.4 129.2,113 V97Z', skin) + path('M110.8,' + f(x.F.chin - 4) + ' Q120,' + f(x.F.chin + 9) + ' 129.2,' + f(x.F.chin - 4) + ' V' + f(x.F.chin + 3) + ' Q120,' + f(x.F.chin + 11) + ' 110.8,' + f(x.F.chin + 3) + 'Z', x.ink, null, 0, 'opacity=".2"') + line('M110.8,97 V113 Q110.6,117.4 106,119.6 M129.2,97 V113 Q129.4,117.4 134,119.6', ink, 1.9);
  const ears = both('<ellipse cx="' + f(120 - x.F.ear - 0.8) + '" cy="83" rx="3.8" ry="5.8" fill="' + skin + '" stroke="' + ink + '" stroke-width="1.8"/>' + line('M' + f(119 - x.F.ear) + ',80.6 q-2,2 0,4.6', mix(skin, ink, 0.5), 1.1));
  const nose = line('M121,81.6 C121.6,85 123.6,88.4 124.2,90.4 Q123.6,92.4 120,91.8', mix(skin, ink, 0.78), 1.6);
  const blush = path('M101.4,90 a4.6,3.4 0 1 0 9.2,0 a4.6,3.4 0 1 0 -9.2,0Z M131.6,90 a4.4,3.4 0 1 0 8.8,0 a4.4,3.4 0 1 0 -8.8,0Z', mix(skin, '#b8402c', 0.6), null, 0, 'opacity=".3"');
  const faceClip = uid + '-clip-face';
  x.defs.push('<clipPath id="' + faceClip + '"><path d="' + x.F.d + '"/></clipPath>');
  const faceShade = path('M134,54 C137,70 137,92 126,114 H146 V54Z', 'url(#' + uid + '-dots-skin)');
  const head = g(
    (veiled ? '' : ears) + path(x.F.d, skin) + g(blush + faceShade, 'clip-path="url(#' + faceClip + ')"') + path(x.F.d, null, ink, 2) +
    FACE_DETAILS[recipe.face_detail](x) + FACIAL_HAIR[recipe.facial_hair](x) + nose + EXPRESSIONS[state](x) + GLASSES[recipe.glasses](x) +
    (hair.front || '') + HEADWEAR[recipe.headwear](x) + (recipe.accessory === 'comms-earpiece' ? earpiece(x) : ''), turn);

  const figure =
    layer('under-figure', '') +
    layer('back-hair', g(hair.back || '', turn)) +
    layer('legs', (bottoms.back || '') + legs(x, shoe) + bottoms.front) +
    layer('torso', outfit.body + (frontArms.includes('L') ? '' : arm.L) + (frontArms.includes('R') ? '' : arm.R)) +
    layer('neck', g(neck, turn) + outfit.collar) +
    layer('chest', ACCESSORIES[recipe.accessory](x) + PINS[recipe.lapel_pin](x)) +
    layer('head', head) +
    layer('front-arms', front) +
    layer('overlay', '');

  const dots = (id, size, r, color, op, angle) => '<pattern id="' + uid + id + '" width="' + size + '" height="' + size + '" patternUnits="userSpaceOnUse" patternTransform="rotate(' + angle + ')"><circle cx="' + size / 2 + '" cy="' + size / 2 + '" r="' + r + '" fill="' + color + '" fill-opacity="' + op + '"/></pattern>';
  const dark = (c) => lum(c) < 0.07;
  const clothDot = dark(jacket) ? mix(jacket, PAPER, 0.6) : ink;
  const flat = (id, color) => '<filter id="' + uid + id + '" x="-10%" y="-10%" width="120%" height="120%"><feFlood flood-color="' + color + '"/><feComposite in2="SourceAlpha" operator="in"/></filter>';
  const region = 'filterUnits="userSpaceOnUse" x="-10" y="-10" width="260" height="385"';
  const defs = '<defs>' + dots('-dots-a', 4, 0.8, clothDot, 0.2, 35) + dots('-dots-b', 3.4, 0.95, clothDot, 0.3, 35) + dots('-dots-skin', 2.8, 0.7, mix(skin, ink, 0.6), 0.42, 20) + dots('-stubble', 2.1, 0.62, contrast(x.hair, skin) < 2.2 ? mix(x.hair, ink, 0.6) : x.hair, 0.75, 28) +
    flat('-plate-a', accent) + flat('-plate-b', secondary) +
    '<filter id="' + uid + '-cutout" ' + region + '><feMorphology in="SourceAlpha" operator="dilate" radius="4" result="fat"/><feGaussianBlur in="fat" stdDeviation="1.1" result="soft"/><feComponentTransfer in="soft" result="edge"><feFuncA type="linear" slope="9" intercept="-3.6"/></feComponentTransfer><feFlood flood-color="' + PAPER + '"/><feComposite in2="edge" operator="in" result="paper"/><feDropShadow in="paper" dx="1.6" dy="2.6" stdDeviation="2" flood-color="#3a2f22" flood-opacity=".3" result="lifted"/><feMerge><feMergeNode in="lifted"/><feMergeNode in="SourceGraphic"/></feMerge></filter>' +
    (state === 'offline' ? '<filter id="' + uid + '-mute" color-interpolation-filters="sRGB"><feColorMatrix type="saturate" values=".2"/><feComponentTransfer><feFuncA type="linear" slope=".88"/></feComponentTransfer></filter>' : '') +
    x.defs.join('') + '</defs>';
  const plate = (id, dx, dy) => '<use href="#' + uid + '-figure" transform="translate(' + dx + ',' + dy + ')" opacity=".22" filter="url(#' + uid + id + ')"/>';

  return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 360" role="img" aria-label="' + STATE_META[state].label + '" data-state="' + state + '" stroke-linejoin="round" stroke-linecap="round">' + defs +
    layer('state-fx', FX[state](STATE_META[state].color)) +
    g(g(plate('-plate-b', -2, 1.4) + plate('-plate-a', 2.5, 2), 'data-layer="riso-offset"') + g(figure, 'id="' + uid + '-figure"' + (state === 'offline' ? ' filter="url(#' + uid + '-mute)"' : '')), 'filter="url(#' + uid + '-cutout)"') +
    '</svg>';
}

// ---------------------------------------------------------------- palettes and characters

const pal = (label, ink, skin, hair_color, jacket, shirt, pants, accent, secondary) => ({ label, colors: { ink, skin, hair_color, jacket, shirt, pants, accent, secondary } });
export const PALETTES = {
  'lumen-moss': pal('Мох и янтарь', '#20241f', '#dcb48f', '#2a2822', '#2f7a4d', '#f0dfb4', '#2b302c', '#2f7a4d', '#e0a22b'),
  'velum-oxblood': pal('Сланец и бычья кровь', '#1f2226', '#e3c4a4', '#26252b', '#33434e', '#e9e2d3', '#262b30', '#9e2b25', '#3f5a6b'),
  'kai-zinc': pal('Цинк и холодный синий', '#202326', '#e3cdb8', '#303338', '#5b636a', '#e6e1d6', '#33393e', '#2f5d8c', '#6f777d'),
  'saffron-teal': pal('Шафран и бирюза', '#1f2528', '#8a5638', '#231b19', '#d99a2b', '#f3ead6', '#1f5f63', '#1f6f73', '#d1572f'),
  'newsprint-red': pal('Газета и сурик', '#1e1d1c', '#e8c7ac', '#c9c3b8', '#2f2e2d', '#efe8da', '#7b766c', '#c2362b', '#a79f90'),
  'ledger-plum': pal('Слива и латунь', '#251f28', '#d9a98a', '#8f8a86', '#54324f', '#efe6da', '#3a2f3d', '#a87a2c', '#c7a15a'),
  'signal-olive': pal('Олива и сигнальный', '#1d211c', '#6b4330', '#1c1817', '#55603a', '#e4dcc3', '#33382c', '#e0672b', '#b9a13c'),
  'rose-cobalt': pal('Роза и кобальт', '#20222e', '#f0d2b8', '#241d22', '#d98a86', '#f7efe2', '#2d4a9a', '#2d4a9a', '#e3b23c'),
  'brick-denim': pal('Кирпич и деним', '#211f1f', '#e0ab86', '#8c4526', '#a34b32', '#eadfc8', '#4d6683', '#33587a', '#d59a3c'),
  'lilac-fern': pal('Сирень и папоротник', '#26232d', '#c98f6b', '#d8d2ca', '#8f7fb0', '#f4eee0', '#4a4460', '#3f7a5c', '#e58f5b'),
};

const person = (name, role, motto, palette, parts, tweak = {}) => ({ name, role, motto, palette, recipe: { ...parts, ...PALETTES[palette].colors, ...tweak } });
const look = (body_build, face_shape, face_detail, hair, headwear, facial_hair, glasses, outfit, bottoms, footwear, accessory, lapel_pin, prop) =>
  ({ body_build, face_shape, face_detail, hair, headwear, facial_hair, glasses, outfit, bottoms, footwear, accessory, lapel_pin, prop });

export const PRESETS = {
  'lumen-cro': person('Lumen', 'Growth & Monetization Advisor', 'Ватты обещают. Люмены доходят.', 'lumen-moss',
    look('balanced', 'oval', 'none', 'wavy-mid', 'none', 'none', 'none', 'chore-jacket', 'straight-pants', 'oxfords', 'pocket-chart', 'diamond', 'lamp')),
  'velum-cdpo': person('Velum', 'Privacy & Trust Advisor', 'Утечка есть, пока не доказано обратное.', 'velum-oxblood',
    look('slim', 'long', 'none', 'bun-low', 'none', 'none', 'round-wire', 'long-trench', 'pleated-trousers', 'chelsea-boots', 'draped-scarf', 'shield', 'shield')),
  'kai-cto': person('Kai', 'CTO Advisor', 'Бетон, а не строительные леса.', 'kai-zinc',
    look('balanced', 'angular', 'tired-eyes', 'short-sweep', 'none', 'stubble', 'none', 'ribbed-sweater', 'cargo-pants', 'work-boots', 'lanyard-badge', 'enamel-stripes', 'blueprint')),
  'azimuth-cpo': person('Azimuth', 'Product Strategist', 'Сначала направление, потом скорость.', 'saffron-teal',
    look('slim', 'oval', 'beauty-mark', 'curly-full', 'none', 'none', 'none', 'blazer-open', 'wide-culottes', 'loafers', 'silk-neckerchief', 'compass-star', 'compass')),
  'caustic-critic': person('Caustic', 'Systems Critic', 'Покажите, где это сломается.', 'newsprint-red',
    look('slim', 'long', 'laugh-lines', 'bald', 'none', 'goatee', 'square-horn', 'turtleneck', 'pleated-trousers', 'chelsea-boots', 'none', 'quill', 'lens')),
  'tally-cfo': person('Tally', 'CFO / Finance Advisor', 'Прибыль — мнение. Касса — факт.', 'ledger-plum',
    look('broad', 'square', 'laugh-lines', 'side-part', 'none', 'mustache', 'half-rim', 'blazer-tie', 'pleated-trousers', 'oxfords', 'stopwatch-chain', 'none', 'abacus-chart')),
  'bastion-ciso': person('Bastion', 'Security / CISO Advisor', 'Доверяй логам, а не людям.', 'signal-olive',
    look('balanced', 'angular', 'none', 'buzz', 'none', 'none', 'tinted-visor', 'bomber-jacket', 'cargo-pants', 'work-boots', 'comms-earpiece', 'shield', 'key')),
  'serif-design': person('Serif', 'Design Director', 'Уберите половину. Теперь ещё половину.', 'rose-cobalt',
    look('slim', 'soft', 'beauty-mark', 'bob-sharp', 'beret', 'none', 'none', 'cardigan', 'midi-skirt', 'loafers', 'none', 'none', 'film')),
  'ballast-coo': person('Ballast', 'COO / Ops Advisor', 'Готово — это когда доехало.', 'brick-denim',
    look('broad', 'square', 'none', 'short-sweep', 'flat-cap', 'full-beard', 'none', 'utility-vest', 'cuffed-denim', 'work-boots', 'clipboard', 'none', 'stopwatch')),
  'tempo-health': person('Tempo', 'Personal Energy & Health Mentor', 'Отдых тоже стоит в плане.', 'lilac-fern',
    look('balanced', 'soft', 'freckles', 'long-wavy', 'headband', 'none', 'none', 'studio-hoodie', 'straight-pants', 'sneakers', 'neck-headphones', 'none', 'pulse')),
  'clause-legal': person('Clause', 'Legal & Compliance Advisor', 'Мелкий шрифт читаю вслух.', 'saffron-teal',
    look('balanced', 'oval', 'none', 'bun-low', 'headscarf', 'none', 'cat-eye', 'blazer-open', 'midi-skirt', 'chelsea-boots', 'none', 'quill', 'scales'),
    { skin: '#c68e68', jacket: '#27424f', shirt: '#efe2c9', pants: '#6e2f3c', accent: '#8c3a4a', secondary: '#c99a3f' }),
  'quanta-data': person('Quanta', 'Research / Data Scientist', 'Среднее по больнице никого не лечит.', 'kai-zinc',
    look('slim', 'angular', 'none', 'afro-crop', 'none', 'trimmed-beard', 'aviator-wire', 'lab-coat', 'cuffed-denim', 'sneakers', 'messenger-strap', 'none', 'coffee-mug'),
    { ink: '#1f2130', skin: '#7a4b34', hair_color: '#1d1718', jacket: '#9fb8c4', shirt: '#f0c25a', pants: '#3e4f78', accent: '#4a3f94', secondary: '#e2783a' }),
};

// ---------------------------------------------------------------- casting: advisor id + role -> a coherent character

const hash = (s) => { let h = 2166136261; for (const c of String(s)) { h ^= c.codePointAt(0); h = Math.imul(h, 16777619); } return h >>> 0; };
const rng = (seed) => { let a = seed; return () => { a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; }; };

// Wardrobe per profession. Repeating a value makes it likelier.
const trade = (match, outfit, bottoms, footwear, accessory, lapel_pin, prop, headwear) => ({ match, outfit, bottoms, footwear, accessory, lapel_pin, prop, headwear });
const TRADES = {
  security: trade(/secur|\bciso\b|privacy|\btrust|\bcdpo\b|\brisk/i, ['bomber-jacket', 'long-trench', 'utility-vest', 'turtleneck'], ['cargo-pants', 'straight-pants', 'pleated-trousers'], ['work-boots', 'chelsea-boots', 'sneakers'], ['comms-earpiece', 'draped-scarf', 'lanyard-badge', 'messenger-strap'], ['shield', 'shield', 'enamel-stripes', 'none'], ['shield', 'key', 'lens'], ['none', 'none', 'cap', 'beanie']),
  legal: trade(/legal|complian|\blaw|policy|govern/i, ['blazer-tie', 'blazer-open', 'long-trench', 'cardigan'], ['midi-skirt', 'pleated-trousers', 'straight-pants'], ['oxfords', 'loafers', 'chelsea-boots'], ['silk-neckerchief', 'draped-scarf', 'none'], ['quill', 'quill', 'diamond'], ['scales', 'scales', 'notebook', 'key'], ['none', 'none', 'headscarf']),
  finance: trade(/financ|\bcfo\b|revenue|growth|\bcro\b|monetiz|pricing|\bsales/i, ['blazer-tie', 'blazer-open', 'chore-jacket', 'cardigan'], ['pleated-trousers', 'straight-pants', 'midi-skirt', 'wide-culottes'], ['oxfords', 'loafers', 'chelsea-boots'], ['stopwatch-chain', 'pocket-chart', 'pocket-chart', 'silk-neckerchief', 'none'], ['diamond', 'diamond', 'enamel-stripes', 'none'], ['abacus-chart', 'lamp', 'scales', 'megaphone'], ['none', 'none', 'none', 'beret']),
  design: trade(/design|brand|\bcxo\b|experience|creative|content|market|\bcmo\b|\bart\b/i, ['cardigan', 'chore-jacket', 'blazer-open', 'turtleneck', 'studio-hoodie'], ['wide-culottes', 'midi-skirt', 'cuffed-denim', 'pleated-trousers'], ['loafers', 'chelsea-boots', 'sneakers'], ['silk-neckerchief', 'draped-scarf', 'none', 'messenger-strap'], ['none', 'enamel-stripes', 'diamond'], ['film', 'megaphone', 'lamp', 'notebook'], ['none', 'beret', 'beret', 'headband']),
  ops: trade(/ops\b|\bcoo\b|operat|deliver|process|people|\bchro\b/i, ['utility-vest', 'rolled-shirt', 'chore-jacket', 'bomber-jacket'], ['cuffed-denim', 'cargo-pants', 'straight-pants'], ['work-boots', 'chelsea-boots', 'sneakers'], ['clipboard', 'clipboard', 'stopwatch-chain', 'messenger-strap'], ['enamel-stripes', 'none', 'shield'], ['stopwatch', 'wrench', 'megaphone', 'hourglass'], ['none', 'flat-cap', 'cap', 'beanie']),
  health: trade(/health|energy|wellbeing|coach|mentor|sport|habit/i, ['studio-hoodie', 'cardigan', 'ribbed-sweater', 'rolled-shirt'], ['straight-pants', 'cuffed-denim', 'wide-culottes'], ['sneakers', 'sneakers', 'loafers'], ['neck-headphones', 'none', 'stopwatch-chain', 'silk-neckerchief'], ['none', 'none', 'compass-star'], ['pulse', 'pulse', 'hourglass', 'coffee-mug'], ['none', 'headband', 'headband', 'beanie']),
  research: trade(/research|data|scien|analy|critic|eval/i, ['lab-coat', 'turtleneck', 'cardigan', 'rolled-shirt'], ['straight-pants', 'cuffed-denim', 'pleated-trousers', 'midi-skirt'], ['sneakers', 'loafers', 'oxfords'], ['lanyard-badge', 'messenger-strap', 'pocket-chart', 'none'], ['none', 'quill', 'compass-star'], ['lens', 'abacus-chart', 'coffee-mug', 'notebook'], ['none', 'none', 'none', 'flat-cap']),
  engineering: trade(/\bcto\b|engineer|system|architect|\bdev|tech|platform|infra/i, ['ribbed-sweater', 'studio-hoodie', 'chore-jacket', 'utility-vest', 'rolled-shirt'], ['cargo-pants', 'cuffed-denim', 'straight-pants'], ['work-boots', 'sneakers', 'chelsea-boots'], ['lanyard-badge', 'neck-headphones', 'none', 'messenger-strap'], ['enamel-stripes', 'none', 'none'], ['blueprint', 'wrench', 'coffee-mug', 'notebook'], ['none', 'none', 'beanie', 'cap']),
  strategy: trade(/./, ['blazer-open', 'long-trench', 'cardigan', 'turtleneck', 'blazer-tie'], ['pleated-trousers', 'wide-culottes', 'straight-pants', 'midi-skirt'], ['loafers', 'chelsea-boots', 'oxfords'], ['silk-neckerchief', 'pocket-chart', 'none', 'draped-scarf'], ['compass-star', 'compass-star', 'none'], ['compass', 'hourglass', 'notebook', 'megaphone'], ['none', 'none', 'none', 'beret']),
};
const HAIR_POOL = {
  femme: ['wavy-mid', 'long-straight', 'long-wavy', 'bun-high', 'bun-low', 'bob-sharp', 'curly-full', 'ponytail', 'buzz', 'side-part'],
  masc: ['short-sweep', 'side-part', 'buzz', 'undercut', 'bald', 'afro-crop', 'curly-full', 'bun-high'],
};
// Skin and the natural hair colours that sit well with it.
const COMPLEXIONS = [
  ['#f0d2b8', ['#8c4526', '#c79a55', '#3a2f28', '#241d22']], ['#e3c4a4', ['#26252b', '#5a3d2a', '#a5662f']], ['#dcb48f', ['#2a2822', '#4a3226', '#7a4a2b']],
  ['#c98f6b', ['#231b19', '#3a2720']], ['#a86f4c', ['#1f1918', '#33231d']], ['#8a5638', ['#1f1817', '#2f211c']], ['#6b4330', ['#171415', '#241b19']],
];
const SILVER = ['#c9c3b8', '#8f8a86', '#d8d2ca'];

function draw(id, role, attempt) {
  const r = rng(hash(id + '|' + role + '|' + attempt));
  const pick = (list) => list[Math.floor(r() * list.length)];
  const chance = (p) => r() < p;
  const t = Object.values(TRADES).find((k) => k.match.test(role));
  const masc = chance(0.5), senior = chance(0.3);
  const palette = pick(Object.keys(PALETTES));
  const [skin, hairs] = pick(COMPLEXIONS);
  const parts = {
    body_build: pick(['slim', 'balanced', 'balanced', 'broad']), face_shape: pick(SCHEMA.axes.face_shape.values),
    face_detail: senior ? pick(['laugh-lines', 'laugh-lines', 'tired-eyes']) : pick(['none', 'none', 'freckles', 'beauty-mark', 'tired-eyes']),
    hair: pick(HAIR_POOL[masc ? 'masc' : 'femme']), headwear: pick(t.headwear),
    facial_hair: masc ? pick(['none', 'stubble', 'trimmed-beard', 'full-beard', 'mustache', 'goatee']) : 'none',
    glasses: chance(0.5) ? pick(masc ? ['round-wire', 'square-horn', 'half-rim', 'aviator-wire'] : ['round-wire', 'cat-eye', 'square-horn', 'aviator-wire']) : 'none',
    outfit: pick(t.outfit), bottoms: pick(t.bottoms), footwear: pick(t.footwear), accessory: pick(t.accessory), lapel_pin: pick(t.lapel_pin), prop: pick(t.prop),
  };
  // Styling rules: things a wardrobe department would refuse.
  if (parts.bottoms === 'midi-skirt' && masc) parts.bottoms = 'pleated-trousers';
  if (parts.bottoms === 'midi-skirt' && parts.footwear === 'work-boots') parts.footwear = 'chelsea-boots';
  if (parts.headwear === 'headscarf') { if (masc) parts.headwear = 'none'; else if (['draped-scarf', 'silk-neckerchief', 'comms-earpiece'].includes(parts.accessory)) parts.accessory = 'none'; }
  if (parts.outfit === 'studio-hoodie' && ['draped-scarf', 'silk-neckerchief'].includes(parts.accessory)) parts.accessory = 'none';
  if (parts.outfit === 'blazer-tie' && ['silk-neckerchief', 'lanyard-badge'].includes(parts.accessory)) parts.accessory = 'none';
  if (parts.prop === 'stopwatch' && parts.accessory === 'stopwatch-chain') parts.accessory = 'clipboard';
  if (parts.hair === 'bald' && parts.facial_hair === 'none') parts.facial_hair = 'trimmed-beard';
  return { palette, recipe: { ...parts, ...PALETTES[palette].colors, skin, hair_color: senior ? pick(SILVER) : pick(hairs) } };
}

// How differently two people read across a room: silhouette first, small details last.
const WEIGHTS = { hair: 3, outfit: 4, headwear: 2, prop: 3, body_build: 2, bottoms: 1.5, facial_hair: 1.5, glasses: 1.5, accessory: 1.5, jacket: 3, skin: 1.5, hair_color: 1, face_shape: 0.5 };
export const distance = (a, b) => Object.entries(WEIGHTS).reduce((s, [k, w]) => s + (a[k] === b[k] ? 0 : w), 0);

// Same id + role always gives the same person. Pass the recipes already on the wall and the
// new hire is chosen to look least like any of them.
export function castAdvisor(id, { role = '', existing = [], overrides = {} } = {}) {
  let best = null;
  for (let attempt = 0; attempt < (existing.length ? 48 : 1); attempt++) {
    const c = draw(id, role || id, attempt);
    c.recipe = { ...c.recipe, ...overrides };
    c.score = existing.length ? Math.min(...existing.map((e) => distance(c.recipe, e))) : 0;
    if (!best || c.score > best.score) best = c;
  }
  return { id, role, palette: best.palette, recipe: best.recipe };
}

export function castTeam(members) {
  const done = [];
  for (const m of members) done.push(castAdvisor(m.id, { ...m, existing: done.map((d) => d.recipe) }));
  return done;
}
