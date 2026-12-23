# Corkboard room, browser part

The page that `engine room serve` shows. It is built into `engine/assets/room_ui/`, and the build is
committed, so running the room needs no Node.

```bash
pnpm install
pnpm test     # wording, sanitizer, languages
pnpm build    # type check, then rewrite engine/assets/room_ui/
pnpm e2e      # a real server, two throwaway projects, installed Chrome
```

Rebuild after changing anything here or in `engine/assets/svg1-kit/svg1-kit.js`.

**Add a language:** copy the `en` block in `src/locales.js` and translate the values.

**Drawings** made by advisors reach the page only through `src/sanitize.ts`.
