// A real "engine room serve", two throwaway projects, the installed Chrome.
import assert from 'node:assert/strict';
import { execFileSync, spawn } from 'node:child_process';
import { appendFileSync, existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { delimiter, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright-core';

const scripts = fileURLToPath(new URL('../../engine/scripts', import.meta.url));
const home = mkdtempSync(join(tmpdir(), 'room-e2e-'));
// Every root is pinned to the throwaway folder: this check must never reach the DATA of a real project.
const env = { ...process.env, PYTHONPATH: scripts, CONCLAVE_ROOM_HOME: join(home, 'room'), CONCLAVE_AI_ROOT: join(home, 'alpha', '.conclave'), CLAUDE_PROJECT_DIR: join(home, 'alpha') };
delete env.ADVISOR_NAME;
env.CLAUDE_CODE_SESSION_ID = 'e2e';
// Invented: the script sticker is given it once allowed, and never prints it.
env.EXAMPLE_TOKEN = 'invented-value-for-e2e';
const sandbox = (env.PATH ?? '').split(delimiter).some((folder) => existsSync(join(folder, 'srt')));
const python = (...args) => execFileSync('python3', args, { env, cwd: home, encoding: 'utf8' });
const step = (name) => console.log('ok  ' + name);

let server, browser;
try {
  const [alpha, beta] = JSON.parse(python(fileURLToPath(new URL('seed.py', import.meta.url)), home));
  // Commands write a run log of their own; the question here is what the room does to boards.
  const dirty = (p) => execFileSync('git', ['status', '--porcelain', '--', 'agent-memory/advisors/boards'], { cwd: p.root, encoding: 'utf8' }).trim();
  const start = async (port) => {
    server = spawn('python3', ['-m', 'engine', 'room', 'serve', '--port', String(port)], { env, cwd: home });
    let err = '';
    server.stderr.on('data', (chunk) => { err += chunk; });
    return new Promise((done, fail) => {
      server.stdout.on('data', (chunk) => { const url = /http:\/\/127\.0\.0\.1:\d+/.exec(String(chunk)); if (url) done(url[0]); });
      server.on('exit', () => fail(new Error('server stopped: ' + err)));
    });
  };
  const url = await start(0);

  browser = await chromium.launch({ channel: 'chrome' });
  const page = await (await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'ru-RU' })).newPage();
  let complaints = [];
  page.on('console', (m) => { if (['error', 'warning'].includes(m.type())) complaints.push(m.text()); });
  page.on('pageerror', (e) => complaints.push(String(e)));
  page.on('request', (r) => { if (!r.url().startsWith(url) && !r.url().startsWith('data:')) complaints.push('left the machine: ' + r.url()); });

  await page.goto(url);
  const kai = (p) => page.locator('main [data-open="' + p.pid + '/kai-cto"]');
  await kai(beta).waitFor();
  assert.equal(await page.locator('h1').textContent(), 'Corkboard room');
  assert.equal(await page.locator('.mini').count(), 6);
  step('the wall opens in English, both projects on it');

  const picture = page.locator('.mini', { has: page.locator('[data-open="' + beta.pid + '/sage-cto"]') }).locator('.fig img');
  await page.waitForFunction((el) => el.complete, await picture.elementHandle());
  assert.equal(await picture.evaluate((el) => el.naturalWidth), 20);
  step('an avatar made of pictures is shown');

  const view = (name = 'View') => page.getByRole('button', { name, exact: true }).click();
  await view();
  await page.locator('.lang').selectOption('ru');
  assert.equal(await page.locator('h1').textContent(), 'Пробковая комната');
  await page.reload();
  await page.getByRole('heading', { name: 'Пробковая комната' }).waitFor();
  await view('Вид');
  await page.locator('.lang').selectOption('en');
  await page.keyboard.press('Escape');
  step('the language switches and is remembered');

  await kai(alpha).click();
  await page.locator('.live [data-item]').first().waitFor();
  assert.match(await page.locator('.live').textContent(), /Alpha is on schedule/);
  assert.match(await page.locator('.burned').textContent(), /expired unread: 1/);
  const plan = page.locator('.live .item', { hasText: 'Plan' });
  assert.match(await plan.textContent(), /\d{1,2} [A-Z][a-z]{2}/);
  step('a board opens with dates and the number of burned notes');

  await page.getByRole('button', { name: /^Archive/ }).click();
  await page.locator('dialog', { hasText: 'Nobody read this' }).waitFor();
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  assert.equal(await page.locator('.live').count(), 1);
  step('the archive holds the burned note; Esc closes the dialog, not the board');

  assert.equal(dirty(alpha) + dirty(beta), '');
  step('looking around leaves git clean');

  await plan.getByRole('button').click();
  assert.match(await page.locator('dialog .dim').first().textContent(), /\d+ d left/);
  assert.equal(await page.evaluate(() => document.activeElement.tagName), 'DIALOG');
  await page.locator('dialog .reply textarea').fill('Which dey?');
  await page.keyboard.press('Enter');
  await page.locator('dialog .thread', { hasText: 'Which dey?' }).waitFor();
  await page.locator('.thread').getByRole('button', { name: 'Edit' }).click();
  await page.locator('.thread textarea').fill('Which day?');
  await page.locator('.thread').getByRole('button', { name: 'Save' }).click();
  await page.locator('.thread', { hasText: 'edited' }).waitFor();
  await page.locator('.reactions button').first().click();
  await page.locator('.reactions [aria-pressed=true]').waitFor();
  await page.mouse.click(5, 895);
  await page.locator('dialog').waitFor({ state: 'detached' });
  assert.match(await plan.locator('.marks').textContent(), /👍/);
  assert.equal(await plan.locator('.slip').textContent(), '1 comment');
  assert.doesNotMatch(await plan.textContent(), /Which day/);
  const heard = python('-m', 'engine', 'board', 'read', '--self', '--advisor', 'kai-cto');
  assert.match(heard, /Which day\?/);
  assert.match(heard, /👍 the operator/);
  step('a comment and a reaction fold into the card and reach the advisor through the command line');
  python('-m', 'engine', 'board', 'comment', await plan.getAttribute('data-item'), '--advisor', 'kai-cto', '--body', 'On Friday');
  await plan.locator('.slip.new').waitFor({ timeout: 5000 });
  await plan.getByRole('button').click();
  await page.locator('dialog .thread', { hasText: 'On Friday' }).waitFor();
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  assert.equal(await plan.locator('.slip.new').count(), 0);
  step('an answer is marked as new until it is read');

  const scene = await page.locator('.live .scene').boundingBox(), at = (x, y) => [scene.x + x * scene.width / 1600, scene.y + y * scene.width / 1600];
  await page.mouse.dblclick(...at(1000, 640));
  await page.locator('dialog .fields input').fill('Look <b>here</b>');
  await page.mouse.click(5, 5);
  await page.locator('dialog').waitFor({ state: 'detached' });
  await page.mouse.dblclick(...at(1000, 640));
  assert.equal(await page.locator('dialog .fields input').inputValue(), 'Look <b>here</b>');
  await page.locator('dialog textarea').fill('A longer story');
  await page.keyboard.press('Control+Enter');
  const mine = page.locator('.live [data-move]');
  await mine.waitFor();
  assert.match(await mine.textContent(), /Look <b>here<\/b>/);
  const saved = async () => (await (await page.request.get(url + '/api/projects/' + alpha.pid + '/boards/kai-cto')).json());
  const id = await mine.getAttribute('data-item');
  const settles = async (what, check) => { for (let i = 0; i < 40; i++) { if (check(await saved())) return; await page.waitForTimeout(100); } assert.fail(what); };
  const from = (await saved()).positions[id];
  assert.ok(Math.abs(from.x - 1000) < 3 && Math.abs(from.y - 640) < 3, 'the note is not where the double click was');
  const box = await mine.boundingBox();
  await page.mouse.move(box.x + 60, box.y + 20);
  await page.mouse.down();
  await page.mouse.move(box.x + 160, box.y + 90, { steps: 6 });
  await page.mouse.up();
  await settles('the drag was not saved', (b) => b.positions[id].x !== from.x);
  assert.equal(await page.locator('dialog').count(), 0);
  const put = (await saved()).positions[id].x;
  await mine.getByRole('button').focus();
  await page.keyboard.press('ArrowLeft');
  await page.keyboard.press('ArrowLeft');
  await settles('the arrow keys were not saved', (b) => b.positions[id].x === put - 20);
  step('a double click hangs my note there, its draft survives closing; it is dragged and moved by keys');

  const before = (await saved()).positions, planId = await plan.getAttribute('data-item'), hung = await plan.boundingBox();
  await page.mouse.move(hung.x + 60, hung.y + 20);
  await page.mouse.down();
  await page.mouse.move(hung.x + 140, hung.y + 70, { steps: 6 });
  await page.mouse.up();
  await page.waitForTimeout(400);
  assert.deepEqual((await saved()).positions[planId], before[planId]);
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  step('a note of the advisor stays where it hangs');

  await mine.getByRole('button').click();
  await page.locator('dialog .fields textarea').fill('Changed');
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  await settles('the edit was not saved', (b) => b.items.find((it) => it.id === id).body === 'Changed');
  await mine.getByRole('button').click();
  await page.getByRole('button', { name: 'Remove note' }).click();
  await page.getByRole('button', { name: 'Keep note' }).click();
  assert.equal(await mine.count(), 1);
  await page.getByRole('button', { name: 'Remove note' }).click();
  await page.locator('.sure').getByRole('button', { name: 'Remove note' }).click();
  await mine.waitFor({ state: 'detached' });
  await page.locator('dialog').waitFor({ state: 'detached' });
  step('my note is edited in place and saved by closing; removing it asks first');

  python('-m', 'engine', 'board', 'state', 'waiting', '--advisor', 'kai-cto', '--speech', 'Ship on Friday?');
  await page.locator('.live .say', { hasText: 'Ship on Friday?' }).waitFor({ timeout: 5000 });
  assert.equal(await page.locator('.live .sign .tag').textContent(), 'WAITING');
  await view();
  await page.getByText('Presentation mode').click();
  await page.locator('.live .say').waitFor({ state: 'detached' });
  await page.getByText('Presentation mode').click();
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('.live').count(), 1);
  step('a new state shows up by itself; presentation mode hides the speech');

  await page.goBack();
  await kai(alpha).waitFor();
  const ask = page.locator('.ask', { hasText: 'Ship on Friday?' });
  assert.equal(await ask.count(), 1);
  assert.match(await page.title(), /^\(1\) /);
  await ask.click();
  await page.locator('.live .say', { hasText: 'Ship on Friday?' }).waitFor();
  await page.keyboard.press('Escape');
  await kai(alpha).waitFor();
  step('whoever waits for the operator is named on the wall, one click away');

  await kai(alpha).click();
  await plan.getByRole('button').click();
  await page.locator('dialog .thread textarea, dialog textarea').last().fill('Yes, Friday');
  await page.keyboard.press('Enter');
  await page.locator('.live .sign .tag', { hasText: 'ANSWERED' }).waitFor({ timeout: 5000 });
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  await page.keyboard.press('Escape');
  await kai(alpha).waitFor();
  assert.equal(await page.locator('.ask').count(), 0);
  assert.doesNotMatch(await page.title(), /^\(/);
  step('an answer on the board takes the advisor off the waiting list');
  await kai(beta).click();
  await page.locator('.live', { hasText: 'Beta is on schedule' }).waitFor();
  const tab = (name) => page.locator('.boards').getByRole('button', { name, exact: true });
  await tab('All projects').click();
  await page.locator('main [data-project="' + alpha.pid + '"]').click();
  await page.locator('.live .mate').first().waitFor();
  assert.equal(await page.locator('.live .mate').count(), 2);
  await page.keyboard.press('Escape');
  await kai(alpha).waitFor();
  step('two advisors with one id keep their own boards; Back and Esc return to the wall');
  assert.equal(dirty(beta), '');

  await kai(beta).click();
  await page.locator('.live', { hasText: 'Beta is on schedule' }).waitFor();
  await page.locator('.boards .lead').first().click();
  await page.locator('.live .brief').waitFor();
  assert.equal(await page.locator('.boards [aria-current=true]').count(), 1);
  await page.keyboard.press('Escape');
  await page.goto(url + '/#view=crowd&team=' + beta.pid);
  await page.locator('.live .brief').waitFor();
  await page.keyboard.press('Escape');
  await kai(alpha).waitFor();
  step('one bar leads from a board of one project to another; old stand-up links still open');

  // Only somebody with a live session is shown at work. Its session has begun and does nothing yet: a state the
  // engine does not know, "idle" among them, counts as working.
  python('-c', 'import sys; from enginelib.board.registry import RoomRegistry; RoomRegistry().record_session(sys.argv[1], "sage-cto", "e2e", auto_state="starting")', alpha.pid);
  await page.locator('main [data-project="' + alpha.pid + '"]').click();
  const sage = page.locator('.live [data-actor="sage-cto"]'), stage = page.locator('.live.stage');
  await sage.locator('svg [data-do=wave]').waitFor();
  // The drawing is there before the room has heard of the session.
  await page.locator('.live .mate:not(.quiet)[data-actor="sage-cto"]').waitFor({ timeout: 5000 });
  const plays = (part) => sage.locator('[data-do=' + part + ']').evaluate((el) => getComputedStyle(el).animationName);
  assert.equal(await plays('blink'), 'none');
  python('-m', 'engine', 'board', 'state', 'working', '--advisor', 'sage-cto');
  await page.locator('.live .busy[data-actor="sage-cto"]').waitFor({ timeout: 5000 });
  assert.equal(await plays('blink'), 'blink');
  await page.locator('.live .mv-work[data-actor="sage-cto"]').waitFor({ timeout: 5000 });
  assert.equal(await plays('wave'), 'wave');
  await view();
  await page.getByText('Motion', { exact: true }).click();
  assert.equal(await plays('blink'), 'none');
  assert.equal(await stage.evaluate((el) => el.getAnimations({ subtree: true }).length), 0);
  await page.getByText('Motion', { exact: true }).click();
  await page.keyboard.press('Escape');
  assert.equal(await plays('blink'), 'blink');
  const called = page.waitForFunction(() => document.querySelector('.live.calls .changed'), null, { timeout: 5000, polling: 50 });
  python('-m', 'engine', 'board', 'state', 'waiting', '--advisor', 'sage-cto', '--speech', 'Which one?');
  await called;
  await page.waitForFunction(() => !document.querySelector('.calls, .changed'), null, { timeout: 5000 });
  step('a figure at work moves the parts it names; a question plays once; Motion turns it all off');
  await page.keyboard.press('Escape');
  await kai(alpha).waitFor();
  await page.locator('main [data-open="' + beta.pid + '/sage-cto"]').click();
  const sticker = (title) => page.locator('.live .item', { has: page.getByText(title, { exact: true }) });
  const queued = sticker('Queue').locator('.lf-hero b');
  await queued.filter({ hasText: /^3$/ }).waitFor({ timeout: 10000 });
  await sticker('Specs').locator('.lf-table', { hasText: 'approved' }).waitFor({ timeout: 10000 });
  step('data stickers show what the server read');
  // The interval is 15 minutes, so only the button can bring the new value this soon.
  const snapshot = join(beta.root, 'agent-memory', 'gh-cache', 'sage-cto.md');
  writeFileSync(snapshot, readFileSync(snapshot, 'utf8').replace(/\[\{.*\}\]/, JSON.stringify([1, 2, 3, 4, 5].map((number) => ({ number, title: 'Issue ' + number, labels: [] })))));
  await page.evaluate(() => { window.notReloaded = true; });
  await sticker('Queue').getByRole('button').click();
  await page.locator('dialog .lf-refresh').click();
  await page.locator('dialog .lf-hero b', { hasText: /^5$/ }).waitFor({ timeout: 10000 });
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  assert.equal(await queued.textContent(), '5');
  assert.equal(await page.evaluate(() => window.notReloaded), true);
  assert.equal(dirty(beta), '');
  step('Refresh brings the new value without a reload, and the boards stay clean in git');

  const drafts = sticker('Drafts'), access = page.locator('dialog.access'), book = join(home, 'room', 'grants.json');
  const review = drafts.getByRole('button', { name: 'Review access' });
  await drafts.locator('.lf-state', { hasText: 'needs access' }).waitFor({ timeout: 10000 });
  await review.click();
  await access.locator('.code', { hasText: 'CONCLAVE_DATA' }).waitFor();
  for (const said of ['api.example.com', 'EXAMPLE_TOKEN', 'ops/specs', 'can send what it reads']) assert.match(await access.textContent(), new RegExp(said));
  assert.equal(await page.evaluate(() => document.activeElement.matches('dialog.access')), true);
  await page.keyboard.press('Enter');
  for (let i = 0; i < 12; i++) {
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => !!document.activeElement.closest('dialog.access') || document.activeElement === document.body), true, 'the focus left the dialog');
  }
  await page.keyboard.press('Escape');
  await access.waitFor({ state: 'detached' });
  assert.equal(await page.evaluate(() => document.activeElement.textContent), 'Review access');
  assert.equal(existsSync(book), false);
  step('a script asks on its sticker; reading it gives nothing, and the focus comes back');

  // Without the sandbox tool the grant is kept and the sticker says why it still does not run.
  const ran = sandbox ? drafts.locator('.lf-hero b', { hasText: /^2$/ }) : drafts.locator('.lf-state', { hasText: 'no sandbox here' });
  await review.click();
  await access.getByRole('button', { name: 'Allow this access' }).click();
  await access.waitFor({ state: 'detached' });
  await ran.waitFor({ timeout: 30000 });
  assert.equal(await page.locator('dialog').count(), 0);
  step(sandbox ? 'allowed, the script runs in the sandbox' : 'allowed, but there is no sandbox tool on PATH');

  await drafts.getByRole('button', { name: /^Open/ }).click();
  await page.locator('dialog .lf-access').click();
  await access.getByRole('button', { name: 'Withdraw access' }).click();
  await access.waitFor({ state: 'detached' });
  await drafts.locator('.lf-state', { hasText: 'needs access' }).waitFor({ timeout: 2000 });
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  step('withdrawn from the opened sticker, it is blocked at once');

  await review.click();
  await access.getByRole('button', { name: 'Allow this access' }).click();
  // The value of the earlier run is still on the sticker, so it says nothing: wait for the grant itself.
  await access.waitFor({ state: 'detached' });
  await drafts.locator('.lf-state', { hasText: 'needs access' }).waitFor({ state: 'detached', timeout: 30000 });
  await ran.waitFor({ timeout: 30000 });
  appendFileSync(join(beta.root, 'agent-memory', 'advisors', 'boards', 'scripts', 'sage-cto', 'drafts.py'), '# one more line \u200b\n');
  await drafts.getByRole('button', { name: /^Open/ }).click();
  await page.locator('dialog .lf-refresh').click();
  await page.locator('dialog .lf-ask').click();
  await access.locator('.code .add', { hasText: 'one more line' }).waitFor();
  assert.match(await access.textContent(), /hidden characters/);
  assert.equal(await access.locator('.code mark').first().textContent(), 'U+200B');
  await page.setViewportSize({ width: 390, height: 800 });
  assert.ok(await access.evaluate((el) => el.scrollWidth <= el.clientWidth), 'the dialog scrolls sideways on a phone');
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.keyboard.press('Escape');
  await access.waitFor({ state: 'detached' });
  assert.equal(await page.locator('dialog').count(), 1);
  await page.keyboard.press('Escape');
  await page.locator('dialog').waitFor({ state: 'detached' });
  step('one changed line takes the access back, and the dialog shows the line');
  await page.keyboard.press('Escape');
  await kai(alpha).waitFor();

  await page.setViewportSize({ width: 390, height: 800 });
  await kai(alpha).click();
  await page.locator('.live .item').first().waitFor();
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), 'the narrow board scrolls sideways');
  await page.setViewportSize({ width: 1440, height: 900 });
  step('a narrow screen gets one column');

  assert.deepEqual(complaints, []);
  step('no console or CSP errors, no request leaves the machine');

  const port = new URL(url).port;
  server.removeAllListeners('exit');
  const stopped = new Promise((done) => server.on('exit', done));
  server.kill('SIGINT');
  await stopped;
  await page.locator('.lost').waitFor({ timeout: 10000 });
  await start(port);
  await page.locator('.lost').waitFor({ state: 'detached', timeout: 20000 });
  await page.getByRole('button', { name: 'New note' }).click();
  await page.locator('dialog .fields textarea').fill('After the restart');
  await page.getByRole('button', { name: 'Pin to board' }).click();
  await page.locator('dialog .problem', { hasText: 'Reload the page' }).waitFor();
  assert.equal(await page.locator('dialog .fields textarea').inputValue(), 'After the restart');
  step('a restarted server is explained, and the typed text is kept');
} finally {
  await browser?.close();
  // A server still running may write into the folder that is being removed.
  if (server && server.exitCode === null && server.signalCode === null) {
    server.removeAllListeners('exit');
    const gone = new Promise((done) => server.on('exit', done));
    server.kill('SIGINT');
    await gone;
  }
  rmSync(home, { recursive: true, force: true });
}
