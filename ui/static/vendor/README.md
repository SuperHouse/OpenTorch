# Vendor files

Copies of the front-end libraries, so that the oven's screen works without the internet (no
CDN). They are the versions that Register and testomatic-ui load from jsDelivr, except
SimpleBar, which they load as `@latest`.

| Folder             | Package           | Version | Files                                                       | Licence                                            |
| ------------------ | ----------------- | ------- | ----------------------------------------------------------- | -------------------------------------------------- |
| `coreui/`          | `@coreui/coreui`  | 4.3.2   | `dist/css/coreui.min.css`, `dist/js/coreui.bundle.min.js`   | MIT                                                |
| `coreui-icons/`    | `@coreui/icons`   | 3.0.1   | `css/free.min.css`, `fonts/CoreUI-Icons-Free.{ttf,woff}`    | CC BY 4.0 (icons), SIL OFL 1.1 (fonts), MIT (code) |
| `bootstrap-icons/` | `bootstrap-icons` | 1.13.1  | `font/bootstrap-icons.min.css`, `font/fonts/*.{woff,woff2}` | MIT                                                |
| `simplebar/`       | `simplebar`       | 6.3.3   | `dist/simplebar.min.{css,js}`                               | MIT                                                |
| `chartjs/`         | `chart.js`        | 4.4.0   | `dist/chart.umd.js`                                         | MIT                                                |

Each folder has the package's licence file. The files are not changed. Only the free CoreUI
icon set (`cil-*`) is kept, not the brand and flag sets. The `.eot` and `.svg` icon fonts are
left out: browsers use the `.woff` files.

The minified files name source maps that are not kept. A browser asks for them only when its
developer tools are open, and gets a 404.

To update a package, download the same files from `https://cdn.jsdelivr.net/npm/<package>@<version>/`,
and change the version in this table.
