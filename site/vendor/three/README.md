# Vendored three.js

- **Version:** three.js r185 (`three@0.185.0` on npm), MIT licence (`LICENSE` beside the files).
- **Source:** the npm tarball `https://registry.npmjs.org/three/-/three-0.185.0.tgz`. Its npm
  `dist.integrity` (SHA-512) `+yRrcRO2iZa8uzvNNl0d7cL4huhgKgBvVJ0njcTe8xFqZ6DMAFZdCKDP91SEAuj25bNAj7k1QQdf+srZywVK6w==`
  was checked before extracting; the tarball's SHA-256 is
  `5f52a93ffb7d5bd87735d414fad83709af45ddcb77f8c1198dda98971074433d`. The tarball itself is not committed.
- **Files:** `three.module.min.js` (the WebGL renderer and scene graph) and `three.core.min.js`
  (the core it imports, unmodified). `SHA256SUMS` pins both plus the licence; `site/tests/assets.test.mjs`
  checks them.
- **Why 0.185.0 and not newer:** 0.186.0 dropped the minified ESM builds from the npm package, leaving
  only the 2.2 MB unminified pair. 0.185.0 is the newest release that ships `three.module.min.js`
  (751 KB for both files), which keeps the page under the first-load budget that #898 owns.
- **Nothing is fetched from another host.** `site/index.html` imports `../vendor/three/three.module.min.js`
  by relative path; there is no import map and no CDN URL anywhere under `site/`.

To upgrade: download the new tarball, check `dist.integrity` from `npm view three@<version> dist.integrity`,
copy `package/build/three.module.min.js`, `package/build/three.core.min.js` and `package/LICENSE` here,
regenerate `SHA256SUMS`, and update this file.
