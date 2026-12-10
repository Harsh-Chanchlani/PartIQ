# Theme: "workbench"

PCB green + copper on warm paper. All colours are design tokens defined once in
`Frontend/src/index.css` (`@theme`; Tailwind v4 turns each `--color-*` into a CSS variable and utilities such as
`bg-brand`, `text-ink-muted`, `border-sand`). Components use token names only, so colours can be tuned in one place.

## Tokens

| Token | Value | Role |
|---|---|---|
| `ink` | `#1F2A24` | sidebar/header background, headings, body text |
| `ink-muted` | `#5B6660` | secondary text, captions, timestamps |
| `bg` | `#F7F5F0` | app background (warm paper) |
| `surface` | `#FFFFFF` | cards, assistant bubbles, tables, inputs |
| `sand` | `#E4DCCD` | card borders, dividers, table header background |
| `sand-soft` | `#EFEAE0` | subtle hover and neutral chips (lighter than sand, keeps muted text ≥ 4.5:1) |
| `sand-strong` | `#8A8274` | input/checkbox borders and other control outlines |
| `zebra` | `#FBFAF7` | zebra rows |
| `disabled` | `#EFECE5` | disabled control background (text stays ink-muted) |
| `brand` | `#2F5D46` | PCB green: primary buttons, links, selected nav text |
| `brand-hover` | `#264D3A` |  |
| `brand-tint` | `#E3ECE6` | selected rows, user chat bubble |
| `copper` | `#B5562F` | accent: focus rings, active tab underline, key icons (never small text) |
| `copper-700` | `#9A4524` | copper-toned text/links, accent buttons with white text |
| `copper-hover` | `#84391D` |  |
| `copper-400` | `#D9814F` | accent on dark ink: active sidebar indicator, sidebar icons |
| `copper-tint` | `#F3E3D9` | highlight backgrounds (Ask drawer header, search hits) |
| `sidebar-text` | `#E9EEE9` | text on ink |
| `sidebar-muted` | `#A7B3AB` | secondary text on ink |
| `pass` | `#1E6B43` |  |
| `pass-tint` | `#E6F2EA` |  |
| `warn` | `#8A5A00` |  |
| `warn-tint` | `#FBF1DC` |  |
| `fail` | `#B42318` |  |
| `fail-tint` | `#FDECEA` |  |
| `unknown` | `#4B5563` |  |
| `unknown-tint` | `#EEF0EF` | provenance (distinct from status) |
| `proposed` | `#2F4F86` |  |
| `proposed-tint` | `#E8EEF8` |  |

Rules: body text = ink on bg/surface/sand/tints; secondary = ink-muted; white text only on ink, brand, copper-700
or the solid FAIL chip. Never copper (#B5562F) as small text on light backgrounds; status colours only for check
results and states (always with icon + text); brand green never means "pass". Focus: 2px copper ring, 2px offset.
Disabled: ink-muted on `disabled` (no opacity). `sand-soft` (#EFEAE0) was added for hover and neutral chips: on
full `sand`, ink-muted would fall below 4.5:1.

## Contrast check (`npm run contrast`, 73 pairs, 0 failing)

Text pairs need ≥ 4.5:1; controls and indicators ≥ 3:1 (WCAG 2.1 AA).

| | Foreground | Background | Ratio | Min | Used for |
|---|---|---|---|---|---|
| ✓ | ink (#1F2A24) | bg (#F7F5F0) | 13.62:1 | 4.5:1 | Body text, headings on the app background |
| ✓ | ink (#1F2A24) | surface (#FFFFFF) | 14.84:1 | 4.5:1 | Text in cards, tables, inputs, assistant bubbles |
| ✓ | ink (#1F2A24) | sand (#E4DCCD) | 10.90:1 | 4.5:1 | Table header text |
| ✓ | ink (#1F2A24) | sand-soft (#EFEAE0) | 12.38:1 | 4.5:1 | Neutral chips, hover rows |
| ✓ | ink (#1F2A24) | zebra (#FBFAF7) | 14.22:1 | 4.5:1 | Zebra table rows |
| ✓ | ink (#1F2A24) | brand-tint (#E3ECE6) | 12.30:1 | 4.5:1 | User chat bubble, selected rows |
| ✓ | ink (#1F2A24) | copper-tint (#F3E3D9) | 11.87:1 | 4.5:1 | Ask drawer / dialog headers, assistant questions |
| ✓ | ink (#1F2A24) | warn-tint (#FBF1DC) | 13.23:1 | 4.5:1 | Unresolved wire rows |
| ✓ | ink (#1F2A24) | sidebar-text (#E9EEE9) | 12.63:1 | 4.5:1 | Selected mode tab in the header |
| ✓ | ink-muted (#5B6660) | bg (#F7F5F0) | 5.48:1 | 4.5:1 | Captions, timestamps on the background |
| ✓ | ink-muted (#5B6660) | surface (#FFFFFF) | 5.98:1 | 4.5:1 | Secondary text in cards |
| ✓ | ink-muted (#5B6660) | sand-soft (#EFEAE0) | 4.98:1 | 4.5:1 | Secondary text on chips / hover |
| ✓ | ink-muted (#5B6660) | zebra (#FBFAF7) | 5.72:1 | 4.5:1 | Secondary text in zebra rows |
| ✓ | ink-muted (#5B6660) | disabled (#EFECE5) | 5.06:1 | 4.5:1 | Disabled control text |
| ✓ | ink-muted (#5B6660) | brand-tint (#E3ECE6) | 4.95:1 | 4.5:1 | Secondary text on selected rows |
| ✓ | brand (#2F5D46) | bg (#F7F5F0) | 6.95:1 | 4.5:1 | Links, selected nav text on the background |
| ✓ | brand (#2F5D46) | surface (#FFFFFF) | 7.57:1 | 4.5:1 | Links in cards |
| ✓ | brand (#2F5D46) | brand-tint (#E3ECE6) | 6.27:1 | 4.5:1 | Template mode badge |
| ✓ | copper-700 (#9A4524) | surface (#FFFFFF) | 6.46:1 | 4.5:1 | AI-suggested badge, copper links, uploaded-citation chips |
| ✓ | copper-700 (#9A4524) | bg (#F7F5F0) | 5.93:1 | 4.5:1 | Copper links on the background |
| ✓ | copper-700 (#9A4524) | copper-tint (#F3E3D9) | 5.17:1 | 4.5:1 | Inline page links on hover |
| ✓ | copper-700 (#9A4524) | sand-soft (#EFEAE0) | 5.39:1 | 4.5:1 | Uploaded-citation chip text |
| ✓ | white (#FFFFFF) | brand (#2F5D46) | 7.57:1 | 4.5:1 | Primary button |
| ✓ | white (#FFFFFF) | brand-hover (#264D3A) | 9.52:1 | 4.5:1 | Primary button (hover) |
| ✓ | white (#FFFFFF) | copper-700 (#9A4524) | 6.46:1 | 4.5:1 | Accent button (Upload datasheet) |
| ✓ | white (#FFFFFF) | copper-hover (#84391D) | 8.13:1 | 4.5:1 | Accent button (hover) |
| ✓ | white (#FFFFFF) | fail (#B42318) | 6.57:1 | 4.5:1 | Solid FAIL chip |
| ✓ | white (#FFFFFF) | ink (#1F2A24) | 14.84:1 | 4.5:1 | Selected sidebar item text |
| ✓ | white (#FFFFFF) | white/10 over ink | 10.92:1 | 4.5:1 | Selected sidebar item (translucent highlight) |
| ✓ | sidebar-text (#E9EEE9) | ink (#1F2A24) | 12.63:1 | 4.5:1 | Sidebar and header text |
| ✓ | sidebar-muted (#A7B3AB) | ink (#1F2A24) | 6.84:1 | 4.5:1 | Sidebar secondary text |
| ✓ | sidebar-text (#E9EEE9) | white/10 over ink | 9.29:1 | 4.5:1 | Header buttons / sidebar rows on hover, live-model name beside the Reasoning dot |
| ✓ | copper-400 (#D9814F) | ink (#1F2A24) | 5.09:1 | 4.5:1 | Sidebar error text, active sidebar icon |
| ✓ | pass (#1E6B43) | pass-tint (#E6F2EA) | 5.63:1 | 4.5:1 | PASS / Verified / Indexed |
| ✓ | warn (#8A5A00) | warn-tint (#FBF1DC) | 5.28:1 | 4.5:1 | WARN / Processing |
| ✓ | fail (#B42318) | fail-tint (#FDECEA) | 5.75:1 | 4.5:1 | FAIL / errors |
| ✓ | fail (#B42318) | surface (#FFFFFF) | 6.57:1 | 4.5:1 | Form error text |
| ✓ | unknown (#4B5563) | unknown-tint (#EEF0EF) | 6.60:1 | 4.5:1 | UNKNOWN / Not indexed / No relevant passage |
| ✓ | proposed (#2F4F86) | proposed-tint (#E8EEF8) | 6.97:1 | 4.5:1 | AI-proposed badge, AI agent mode |
| ✓ | unknown (#4B5563) | surface (#FFFFFF) | 7.56:1 | 4.5:1 | Architecture: UNKNOWN — missing <field> text in power cards |
| ✓ | unknown (#4B5563) | bg (#F7F5F0) | 6.94:1 | 4.5:1 | Architecture: UNKNOWN budget text on rail cards |
| ✓ | ink (#1F2A24) | fail-tint (#FDECEA) | 12.98:1 | 4.5:1 | Architecture: supply-into-rail-pin flag (FAIL) text |
| ✓ | ink (#1F2A24) | unknown-tint (#EEF0EF) | 12.97:1 | 4.5:1 | Architecture: supply-into-rail-pin flag (UNKNOWN) text |
| ✓ | sidebar-text (#E9EEE9) | ink (#1F2A24) | 12.63:1 | 4.5:1 | Firmware code (plain) |
| ✓ | sidebar-muted (#A7B3AB) | ink (#1F2A24) | 6.84:1 | 4.5:1 | Firmware comments, punctuation |
| ✓ | copper-400 (#D9814F) | ink (#1F2A24) | 5.09:1 | 4.5:1 | Firmware keywords |
| ✓ | brand-tint (#E3ECE6) | ink (#1F2A24) | 12.30:1 | 4.5:1 | Firmware strings |
| ✓ | copper-tint (#F3E3D9) | ink (#1F2A24) | 11.87:1 | 4.5:1 | Firmware numbers |
| ✓ | sand-strong (#8A8274) | surface (#FFFFFF) | 3.80:1 | 3:1 | Input / checkbox / secondary-button borders |
| ✓ | sand-strong (#8A8274) | bg (#F7F5F0) | 3.49:1 | 3:1 | Control borders on the background |
| ✓ | copper (#B5562F) | surface (#FFFFFF) | 4.84:1 | 3:1 | Focus ring on cards / inputs |
| ✓ | copper (#B5562F) | bg (#F7F5F0) | 4.44:1 | 3:1 | Focus ring on the background |
| ✓ | copper (#B5562F) | copper-tint (#F3E3D9) | 3.87:1 | 3:1 | Focus ring inside drawer headers |
| ✓ | copper (#B5562F) | sand-soft (#EFEAE0) | 4.04:1 | 3:1 | Focus ring on chips |
| ✓ | copper-400 (#D9814F) | ink (#1F2A24) | 5.09:1 | 3:1 | Active sidebar indicator bar, focus on the dark header |
| ✓ | sidebar-muted (#A7B3AB) | ink (#1F2A24) | 6.84:1 | 3:1 | Header button / segmented-control outlines |
| ✓ | brand (#2F5D46) | bg (#F7F5F0) | 6.95:1 | 3:1 | Primary button edge on the background |
| ✓ | brand (#2F5D46) | surface (#FFFFFF) | 7.57:1 | 3:1 | Primary button edge in cards, checkbox accent |
| ✓ | brand (#2F5D46) | sand-soft (#EFEAE0) | 6.31:1 | 3:1 | Progress bar on its track |
| ✓ | copper-400 (#D9814F) | ink (#1F2A24) | 5.09:1 | 3:1 | Accent button border in the header |
| ✓ | copper (#B5562F) | bg (#F7F5F0) | 4.44:1 | 3:1 | Key icons (datasheet, upload) on the background |
| ✓ | copper (#B5562F) | surface (#FFFFFF) | 4.84:1 | 3:1 | Key icons in cards, selected React Flow node border |
| ✓ | pass (#1E6B43) | surface (#FFFFFF) | 6.48:1 | 3:1 | AI status dot: online (white ring on the header) |
| ✓ | warn (#8A5A00) | surface (#FFFFFF) | 5.93:1 | 3:1 | AI status dot: slow / degraded |
| ✓ | fail (#B42318) | surface (#FFFFFF) | 6.57:1 | 3:1 | AI status dot: offline |
| ✓ | ink (#1F2A24) | surface (#FFFFFF) | 14.84:1 | 3:1 | Power wires (React Flow) |
| ✓ | brand (#2F5D46) | surface (#FFFFFF) | 7.57:1 | 3:1 | Signal wires (React Flow) |
| ✓ | ink-muted (#5B6660) | surface (#FFFFFF) | 5.98:1 | 3:1 | Ground wires (dashed), edge labels (React Flow) |
| ✓ | warn (#8A5A00) | surface (#FFFFFF) | 5.93:1 | 3:1 | Unresolved wires (dashed, React Flow) |
| ✓ | ink-muted (#5B6660) | sand-soft (#EFEAE0) | 4.98:1 | 3:1 | Pin map: hatching on restricted pins |
| ✓ | copper (#B5562F) | surface (#FFFFFF) | 4.84:1 | 3:1 | Block diagram: 5 V domain border, PWM / switched-load lines |
| ✓ | brand (#2F5D46) | surface (#FFFFFF) | 7.57:1 | 3:1 | Block diagram: 3.3 V domain border, digital / analog lines, used pins |
| ✓ | sand-strong (#8A8274) | surface (#FFFFFF) | 3.80:1 | 3:1 | Pin map: free pin outline; unknown-voltage block border |
