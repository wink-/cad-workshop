# Vendored Three.js (`0.174.0`)

CAD Workshop vendors a minimal, pinned ES-module subset of [Three.js](https://threejs.org/) (`0.174.0`, MIT license) so **Studio render** mode runs 100% locally and offline under the strict `script-src 'self'` CSP with zero Node.js build step, zero CDN calls, and zero inline import maps.

## Files and SHA-256 Checksums

Checksums are recorded after rewriting bare `'three'` imports in `OrbitControls.js` and `RoomEnvironment.js` to relative `'./three.module.min.js'`.

| File | Bytes | SHA-256 | Upstream source |
| --- | ---: | --- | --- |
| `three.core.min.js` | 370199 | `5b48b9aeb135d530189b434a983ddf1d9483f67cf52f26adda8622a7bdd30708` | `https://unpkg.com/three@0.174.0/build/three.core.min.js` |
| `three.module.min.js` | 336654 | `55a51b908c29dfe6b9589d4556dba6fb870a14a118646f155b96b0d33e3e2bea` | `https://unpkg.com/three@0.174.0/build/three.module.min.js` |
| `OrbitControls.js` | 32487 | `2c6ff038ea016f2bd321466cdb93e589deb01e203f4e97e89c7190f8afd077d6` | `https://unpkg.com/three@0.174.0/examples/jsm/controls/OrbitControls.js` |
| `RoomEnvironment.js` | 3622 | `625d0d8ac8690a73799ea0e2c577d6260162e0da97698c4fe9b03715909ac214` | `https://unpkg.com/three@0.174.0/examples/jsm/environments/RoomEnvironment.js` |

## Local Modifications

- `OrbitControls.js`: rewrote `from 'three'` to `from './three.module.min.js'`.
- `RoomEnvironment.js`: rewrote `from 'three'` to `from './three.module.min.js'`.
- No modifications to `three.core.min.js` or `three.module.min.js`.

## License

```text
The MIT License

Copyright © 2010-2025 three.js authors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.
```
