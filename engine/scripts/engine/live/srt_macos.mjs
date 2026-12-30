// Starts a run on macOS in place of the `srt` command, with three rules more in its profile.
//
// srt 0.0.84 lets a script on macOS read the environment of other processes of the same user
// (sysctl kern.procargs2) and ask the keychain services, and has no setting against either. It
// calls sandbox-exec itself, and macOS refuses a sandbox inside a sandbox, so the rules have to
// be in the profile srt makes. This does
// what srt's cli.js does for `--settings FILE -- COMMAND...`, with the installed package as it
// is, and changes one thing between wrapping the command and starting it.
//
// It runs OUTSIDE the sandbox: it imports nothing but node and that package, and never reads its
// stdin, which belongs to the command. Anything unexpected before the start ends it with a line
// the engine reads as `sandbox_broken`.
//
// node srt_macos.mjs PACKAGE --settings FILE -- COMMAND...

import { spawn } from 'node:child_process';
import { writeSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

// The last rule that matches wins, so these go at the end. The first two hold only together.
const RULES = [
  '(deny sysctl-read (sysctl-name-prefix "kern.procargs"))',
  '(deny process-info* (target others))',
  '(deny mach-lookup (global-name "com.apple.SecurityServer")'
    + ' (global-name "com.apple.securityd.xpc"))',
];
// One word as srt's quote() writes it, with the space or the end after it.
const WORD = /(?:'[^']*'(?:"'"'[^']*')*|[A-Za-z0-9_./:@+,-][A-Za-z0-9_./:=@+,-]*)(?: |$)/y;

function refuse(why) {
  // Short: the engine keeps only the end of stderr, and the line must keep its beginning.
  writeSync(2, `conclave-srt-refused: ${String(why).replace(/\s+/g, ' ').slice(0, 300)}\n`);
  process.exit(1);
}

// The words of the shell command srt made, with the rules added to its profile. It has to be
// exactly `env [-u NAME | NAME=value]... /usr/bin/sandbox-exec -p PROFILE SHELL -c COMMAND`:
// places are counted, so no text of a path or a host can stand for a part of it.
function guarded(wrapped, command, quote) {
  const words = [];
  WORD.lastIndex = 0;
  while (WORD.lastIndex < wrapped.length) {
    const found = WORD.exec(wrapped);
    if (!found) refuse('the command of srt is quoted in an unknown way');
    const word = found[0].replace(/ $/, '');
    words.push(word.startsWith("'") ? word.slice(1, -1).replaceAll(`'"'"'`, "'") : word);
  }
  if (quote(words) !== wrapped) refuse('the command of srt is quoted in an unknown way');
  let at = 1;
  while (at < words.length) {
    if (words[at] === '-u') at += 2;
    else if (/^[A-Za-z_][A-Za-z0-9_]*=/.test(words[at])) at += 1;
    else break;
  }
  const [exec, flag, profile, shell, dashC, inner, ...more] = words.slice(at);
  if (words[0] !== 'env' || exec !== '/usr/bin/sandbox-exec' || flag !== '-p'
      || !profile?.startsWith('(version 1)\n(deny default ') || !shell?.startsWith('/')
      || dashC !== '-c' || inner !== command || more.length) {
    refuse('the command of srt does not have the expected shape');
  }
  words[at + 2] = [profile, ...RULES].join('\n');
  return words;
}

async function main() {
  const [home, flag, settings, dashes, ...args] = process.argv.slice(2);
  if (flag !== '--settings' || dashes !== '--' || !args.length) refuse('unknown arguments');
  const load = (file) => import(pathToFileURL(join(home, 'dist', file)).href);
  const { SandboxManager } = await load('index.js');
  const { loadConfig } = await load('utils/config-loader.js');
  const { quote } = await load('utils/shell-quote.js');
  const loaded = loadConfig(settings); // the same reading and schema check as cli.js
  if (loaded.kind !== 'ok') refuse(loaded.reason ?? `the settings file is ${loaded.kind}`);

  // Until there is a child to pass a signal on to, a signal stops the run.
  const interrupted = new AbortController();
  const interrupt = (signal) => interrupted.abort(new Error(`interrupted by ${signal}`));
  process.once('SIGINT', interrupt);
  process.once('SIGTERM', interrupt);
  await SandboxManager.initialize(loaded.config); // the proxies, and their cleanup on a signal
  const command = quote(args);
  const wrapped = await SandboxManager.wrapWithSandbox(
    command, undefined, undefined, interrupted.signal);
  const [program, ...rest] = guarded(wrapped, command, quote);
  interrupted.signal.throwIfAborted();
  process.off('SIGINT', interrupt);
  process.off('SIGTERM', interrupt);

  // No shell in between: the words are what `sh -c` would have made of the string.
  const child = spawn(program, rest, { stdio: 'inherit' });
  child.on('error', (error) => refuse(error.message));
  child.on('exit', (code, signal) => {
    SandboxManager.cleanupAfterCommand();
    if (!signal) process.exit(code ?? 0);
    if (signal === 'SIGINT' || signal === 'SIGTERM') process.exit(0);
    writeSync(2, `Process killed by signal: ${signal}\n`);
    process.exit(1);
  });
  process.on('SIGINT', () => child.kill('SIGINT'));
  process.on('SIGTERM', () => child.kill('SIGTERM'));
}

main().catch((error) => refuse(error?.message ?? error));
