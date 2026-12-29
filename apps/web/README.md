# CHRONOS X web client

React 19, TypeScript and Vite. The API serves the production build from the same origin, so there is no separate web
server. Start the whole application with `scripts/start` from the repository root.

| Command | Does |
|---|---|
| `npm run build` | type check and production build into `dist/` |
| `npm run lint`, `npm run format` | ESLint, Prettier check |
| `npm test` | unit tests (Vitest) |
| `bash scripts/e2e.sh` (repository root) | browser tests against a disposable database |

| Folder | Holds |
|---|---|
| `src/api` | typed client, CSRF handling, query hooks |
| `src/components` | charts, tables, dialogs |
| `src/pages` | one file per screen |
| `src/lib` | cost and model helpers, with tests |
| `src/styles` | design tokens (`tokens.css`) and layout |
| `e2e` | journeys, accessibility, workspace isolation, screenshots |

## Design

The idea is the sky at 20:00, when the day's reports close: pearl paper, cobalt `#2F4BD6` and apricot `#FF9A4D`, with panels of
frosted glass in front of it. Light is the default theme; dark is one click away and is remembered.

- **Meaning of colour:** cobalt is what was observed and the recommended quantity, orange is the forecast. Bright apricot fails
  the contrast rule for text, so words and lines use the darker `#B8480C`. A state always has a mark and text.
- **3D sky:** `src/components/Orrery.tsx` draws the sky, a clear glass sphere and three rings with three.js. The outer ring is a
  24-hour dial with its bead at 20:00. There are no model or texture files. It loads on the sign-in page only, compiles in the
  background, and lowers its own quality when frames arrive late. Without a hardware graphics card a CSS sunset is shown.
  Charts stay flat, because perspective distorts the values.
- **Motion:** the two marquees and the 3D sky stop with one button. Charts draw once and never replay while a value is
  adjusted. With "reduce motion" on, nothing moves.
- **Fonts:** Peace Sans for titles and Open Sauce One for everything else, both under the SIL Open Font License and served
  from this application. `assetsInlineLimit` is 0 because the content security policy refuses `data:` fonts.
