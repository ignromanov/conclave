# Corkboard room, browser part

The page that `engine room serve` shows. It is built into `engine/assets/room_ui/`, and the build is
committed, so running the room needs no Node.

```bash
pnpm install
pnpm test     # wording, sanitizer, languages, board and data stickers
pnpm build    # type check, then rewrite engine/assets/room_ui/
pnpm e2e      # a real server, two throwaway projects, installed Chrome
```

Rebuild after changing anything here or in `engine/assets/svg1-kit/svg1-kit.js`.

**Data stickers:** `src/Live.tsx` draws a result, folded on the board and whole when opened. The
server sends each value with the board and pushes every new one over the event stream. All of it
is shown as plain text: no HTML and no links.

**Add a language:** copy the `en` block in `src/locales.js` and translate the values.

**Drawings** made by advisors reach the page only through `src/sanitize.ts`.
