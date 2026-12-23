# CERTUS Brand Kit

Visual identity for the **CERTUS** suite (*Calculated Error Reduction Through Unbiased Simulation*).

## Palette

| Role | Hex | Usage |
|---|---|---|
| Primary Navy | `#05103b` | Light-theme wordmark, outer & inner arcs, dark badge background |
| Antique Gold | `#b8860b` | Middle thin-film arc & subtitle (light/dark safe, WCAG 5.45:1 on `#111827`) |
| Rich Gold | `#c99a2e` | Optical wave, focal dot, hairline rule, dark badge border |
| Classic Gold | `#d4af37` | Optical wave & focal dot on dark `#05103b` badges |
| Slate Secondary | `#334155` | Tagline & acronym text on light backgrounds |
| Dark-Theme Ink | `#e2e8f0` | Automatic replacement ink on `#111827` dark surfaces (`themed_logo_svg`) |

Module accent colors are defined once in [`certus/core/certus_hub_config.py`](../../certus/core/certus_hub_config.py) (`HUB_BRAND_*`).

## Asset Hierarchy & Minimum Sizes

| Asset | Dimensions | Min Size | Where to Use |
|---|---|---|---|
| `certus.svg` (root) | `840 × 190` | `≥ 320 px` wide | Splash screens (`CERTUS_HUB.py`), README, docs, presentations |
| `certus.png` (root) | `3360 × 760` | `≥ 320 px` wide | Raster export (transparent background) |
| `certus.ico` (root) | `16–256 px` | `16 px` | Windows executable, HUB taskbar icon |
| `assets/brand/certus_compact.svg` | `480 × 120` | `≥ 100 px` wide | Module headers (`create_header_logo_widget`), popups, navbars |
| `assets/brand/certus_icon.svg` | `256 × 256` | `≥ 24 px` | Transparent standalone mark |
| `assets/brand/certus_icon_badge_dark.svg` | `256 × 256` | `≥ 24 px` | Dark rounded badge (taskbar, shortcuts, `.ico` source) |
| `assets/brand/certus_icon_badge_light.svg` | `256 × 256` | `≥ 24 px` | Light rounded badge (avatars, dark documentation pages) |
| `assets/brand/modules/icon_<slug>.svg` | `256 × 256` | `≥ 32 px` | Per-module window/taskbar icon (with module code pill) |
| `assets/brand/modules/micro_<slug>.svg` | `256 × 256` | `16–24 px` | Small UI icons & favicons (no text pill) |
| `assets/brand/modules/banner_<slug>.svg` | `840–1132 × 190` | `≥ 320 px` wide | Module documentation banners & release slides |

## Clear Space

Keep at least **0.25×** the height of the C symbol clear around the logo on all sides. Do not stretch, rotate, or add drop shadows.

## SVG Theme Contract

Every SVG loaded via `set_themed_logo()` must use flat `#RRGGBB` or `none` values only (no gradients, no `url(#...)`). Enforced by [`tests/ui/test_ux_the_logo_reads_in_both_themes.py`](../../tests/ui/test_ux_the_logo_reads_in_both_themes.py).
