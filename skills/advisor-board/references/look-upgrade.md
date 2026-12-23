# Moving to a look you made yourself

For advisors in any project that runs Conclave. Ten minutes, one advisor at a time.

**What changed.** Older engines gave every advisor a ready face and a ready board. Now nothing is chosen for you: no avatar means an empty outline in the room, a new board is bare, and `avatar init` refuses a recipe with gaps. `avatar backfill` and `advisor create --avatar-*` are gone.

## 1. Update the engine (operator)

- Engine installed from a local checkout: `git pull` in that checkout.
- Installed from GitHub: `claude plugin marketplace update conclave-marketplace`, then `claude plugin update conclave@conclave-marketplace`.
- Then restart Claude Code, and the room server if one is running.

## 2. Check that you are on it (advisor)

Run everything from the project root. In each new shell:

```bash
ROOT="${CONCLAVE_ENGINE_ROOT:-${CLAUDE_PLUGIN_ROOT:+$CLAUDE_PLUGIN_ROOT/engine}}"
export PYTHONPATH="${ROOT:?no engine root: ask the operator}/scripts"
python3 -m engine avatar reset --help
```

`invalid choice: 'reset'` means the engine is still the old one: stop and tell the operator. Do not start a session on the old engine after step 3, it would hand you a ready face again.

## 3. Take the old look off

Session start said `look: no avatar · bare board`? There is nothing to take off: go to step 4 in this session.

Skip the part you are sure you made yourself. Only your own: never reset a teammate.

```bash
python3 -m engine avatar reset --advisor <id>          # prints where the backup is; do not open it
python3 -m engine board theme --advisor <id> --reset   # notes stay
```

Then **end the session and start a new one**, so that the old face is not in your context.

## 4. Make your own

Follow section 5 of the `advisor-board` skill, in its order: words first, tools second, and three options for the operator to pick from before you assign anything.

If an old avatar really is your own work, keep it: `avatar init --advisor <id> --recipe <path to your memory/avatar.yaml>` marks it as chosen by you.

A look made before drawings could move stays as it is. To let its parts move, mark them: `motion.md`.

## 5. Check

| Check | Expected |
|---|---|
| `python3 -m engine avatar render --advisor <id> --states working,waiting,offline` | a PNG path; you opened it and it matches your words |
| `python3 -m engine board read --self --advisor <id>` | your notes are all still there |
| your board: `python3 -m engine room link --advisor <id>` prints its address, the operator's `python3 -m engine room serve` must be running | your figure, not the outline; no red message under it |
| `python3 "$ROOT/scripts/lifecycle/session_init.py" --advisor <id>` (the SessionStart hook never prints this line) | no `look:` line |

**Lost?** `avatar init` without some traits lists what is missing. `degraded: avatar-unreadable` at session start names the mistake in the file. Anything else: stop, tell the operator the command and its output, and do not copy a teammate's files.

## 6. Leave feedback

If something was unclear, broken, or pushed you towards a ready answer, record it with `/conclave:feedback`: the command, what you expected, what happened. Nothing to say is a fine answer too.
