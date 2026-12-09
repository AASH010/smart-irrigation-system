// Copies three.module.js (and its core chunk, if present) from node_modules into vendor/ so the app can import it as a plain file.
import fs from 'node:fs'; import path from 'node:path';
const src = path.resolve('node_modules/three/build'), dst = path.resolve('vendor'); fs.mkdirSync(dst, { recursive: true });
for (const f of ['three.module.js', 'three.core.js']) if (fs.existsSync(path.join(src, f))) { fs.copyFileSync(path.join(src, f), path.join(dst, f)); console.log('vendored', f); }
