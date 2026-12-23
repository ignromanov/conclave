# Writing a PreToolUse hook — what reaches the agent

A `PreToolUse` hook is the only carrier that fires on a *command* rather than on a file being
opened. Measured on Claude Code 2.1.280 with a scratch hook on `Bash`:

| what the hook returns | what reaches the agent |
|---|---|
| plain text on stdout, exit 0 | **nothing** |
| `hookSpecificOutput.additionalContext`, exit 0 | **nothing** |
| `hookSpecificOutput.permissionDecision: "deny"` + `permissionDecisionReason` | the command does **not** run, and the reason arrives verbatim: `PreToolUse:Bash hook error: <reason>` |

The payload carries the command as `tool_input.command`.

- **The enforcing channel is the only channel.** A rule worth a hook is a rule worth denying on. One
  not worth denying on belongs in a contract with no claim of enforcement attached (GH#315).
- **Match on invocation shape** (command position, after `npm run`), never on vocabulary. A word
  match also fires on a path segment, a filename being `cat`-ed, and a `grep` pattern, where an
  escaped `\|` reads as a shell pipe.
- Keep those scenarios in a test beside the hook.
