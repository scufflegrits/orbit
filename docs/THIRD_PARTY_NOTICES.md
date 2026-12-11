# Third-party notices

Orbit includes the following third-party material. Its own notices are reproduced here as their licences require; this file ships in the release zip.

## Lucide icons

Orbit draws its interface icons from [Lucide](https://lucide.dev) (`lucide-static` 1.79.0; the icons used are listed in `scripts/icons.mjs`, and their shapes are in `src/ui/icon-data.js` and the built `orbit.js`; the browser-tab icon in `index.html` is Lucide's "orbit" icon on a dark square). Some Lucide icons are derived from the Feather project. The full licence text, as published with `lucide-static` 1.79.0:

```text
ISC License

Copyright (c) 2026 Lucide Icons and Contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

---

The following Lucide icons are derived from the Feather project:

airplay, alert-circle, alert-octagon, alert-triangle, aperture, arrow-down-circle, arrow-down-left, arrow-down-right, arrow-down, arrow-left-circle, arrow-left, arrow-right-circle, arrow-right, arrow-up-circle, arrow-up-left, arrow-up-right, arrow-up, at-sign, calendar, cast, check, chevron-down, chevron-left, chevron-right, chevron-up, chevrons-down, chevrons-left, chevrons-right, chevrons-up, circle, clipboard, clock, code, columns, command, compass, corner-down-left, corner-down-right, corner-left-down, corner-left-up, corner-right-down, corner-right-up, corner-up-left, corner-up-right, crosshair, database, divide-circle, divide-square, dollar-sign, download, external-link, feather, frown, hash, headphones, help-circle, info, italic, key, layout, life-buoy, link-2, link, loader, lock, log-in, log-out, maximize, meh, minimize, minimize-2, minus-circle, minus-square, minus, monitor, moon, more-horizontal, more-vertical, move, music, navigation-2, navigation, octagon, pause-circle, percent, plus-circle, plus-square, plus, power, radio, rss, search, server, share, shopping-bag, sidebar, smartphone, smile, square, table-2, tablet, target, terminal, trash-2, trash, triangle, tv, type, upload, x-circle, x-octagon, x-square, x, zoom-in, zoom-out

The MIT License (MIT) (for the icons listed above)

Copyright (c) 2013-present Cole Bemis

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Fonts

Orbit ships three fonts in `fonts/`, all under the **SIL Open Font License, Version 1.1**. Each font's copyright notice and the full licence text are in the `-LICENSE.txt` file beside it, copied verbatim from its source; they ship together in the release zip.

| File | Font | Source and version | SHA-256 | Licence file |
| --- | --- | --- | --- | --- |
| `fonts/Inter.woff2` | Inter (variable, weights 100–900), Orbit's default | `rsms/inter` tag `v4.1`, `docs/font-files/InterVariable.woff2` | `693b77d4f32ee9b8bfc995589b5fad5e99adf2832738661f5402f9978429a8e3` | `fonts/Inter-LICENSE.txt` |
| `fonts/DMSans.woff2` | DM Sans (variable, Latin), Orbit classic body text | npm `@fontsource-variable/dm-sans` 5.3.0, `files/dm-sans-latin-wght-normal.woff2` (Google Fonts build of `googlefonts/dm-fonts`) | `9fea608a947e67020c33cad9a6fe3d60c54119dfb8cff87768a8117a15ed7543` | `fonts/DMSans-LICENSE.txt` |
| `fonts/SpaceGrotesk.woff2` | Space Grotesk (variable, Latin), Orbit classic labels and headings | npm `@fontsource-variable/space-grotesk` 5.3.0, `files/space-grotesk-latin-wght-normal.woff2` (Google Fonts build of `floriankarsten/space-grotesk`) | `0640890476fc1198ab4de571fb658de443c4d85b66466ec09534a8737ab1ce9d` | `fonts/SpaceGrotesk-LICENSE.txt` |

Copyright lines: Inter, Copyright (c) 2016 The Inter Project Authors; DM Sans, Copyright 2014 The DM Sans Project Authors; Space Grotesk, Copyright 2020 The Space Grotesk Project Authors.

## Northrop Grumman spacecraft background

`assets/backgrounds/northrop-mev.webp` is a muted crop of the Mission Extension Vehicle photograph from Northrop Grumman's [official Mission Extension Vehicle fact sheet](https://cdn.northropgrumman.com/-/media/wp-content/uploads/Mission-Extension-Vehicle-MEV-fact-sheet.pdf?v=1.0.0). The crop excludes the fact sheet's surrounding layout and branding. Image is Copyright © 2021 Northrop Grumman; included here for the Orbit Northrop theme/background.

`assets/backgrounds/northrop-production.webp` is the full, uncropped Northrop Grumman satellite production-line photograph from the [Satellites at Scale page](https://www.northropgrumman.com/what-we-do/space/missions/proliferated-space-systems/satellites-at-scale). Its color and brightness are softened for use as a background; the Orbit overlay further dims it.



## Launchpad backdrop

Orbit adapts the particles and backdrop design from Launchpad, Copyright (c) 2026 Jake Houghton, https://github.com/J-Houghton/launchpad. The source is available under the MIT License.

```text
MIT License

Copyright (c) 2026 Jake Houghton

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
