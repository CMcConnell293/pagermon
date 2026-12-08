# Vendored front-end files

All files come from the npm registry. Nothing is loaded from a CDN.

| Directory | Package | Tarball SHA-256 | Changes |
|-----------|---------|-----------------|---------|
| bootswatch-paper-3.3.7 | bootswatch@3.3.7 (paper/bootstrap.min.css, fonts/) | fc82fe3976471d3f0f826293d2e321066e46593bc5c547adfafb8934548c3a2d | Removed line 1: `@import` of Google Fonts (Roboto comes from roboto-5.2.5). |
| roboto-5.2.5 | @fontsource/roboto@5.2.5 (latin 300/400/500/700, woff2 + woff) | 1da9fd807b185004b9c411605e4466a800eba3979db782ab8f3429db504bc185 | roboto.css written here. |
| fontawesome-free-5.15.4 | @fortawesome/fontawesome-free@5.15.4 (all.min.css, v4-shims.min.css, woff2 + woff) | 6d890608585d48f50f6434a90ed3f581e76d360edb26800dba2f782ef3e77e11 | None. v4-shims keeps legacy icon names (fa-refresh, fa-sign-out) working. |

To check a tarball: `npm pack <package>@<version>` and `sha256sum`.
