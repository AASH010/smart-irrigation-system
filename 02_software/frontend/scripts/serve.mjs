// Zero-dependency static file server for the frontend. Usage: node scripts/serve.mjs [port]
import http from 'node:http'; import fs from 'node:fs'; import path from 'node:path'; import { fileURLToPath } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..'); const port = Number(process.argv[2] || process.env.PORT || 5173);
const T = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.png': 'image/png', '.gif': 'image/gif', '.mp4': 'video/mp4', '.svg': 'image/svg+xml', '.json': 'application/json' };
http.createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, 'http://x').pathname); if (p === '/') p = '/index.html'; const f = path.join(root, p);
  if (!f.startsWith(root) || f.includes(path.sep + 'node_modules' + path.sep) || f.includes(path.sep + 'tests' + path.sep)) { res.writeHead(403); return res.end('Forbidden'); }
  fs.stat(f, (e, st) => { if (e || !st.isFile()) { res.writeHead(404); return res.end('Not found'); }
    const type = T[path.extname(f)] || 'application/octet-stream'; const range = req.headers.range;
    if (range && type === 'video/mp4') { const m = /bytes=(\d+)-(\d*)/.exec(range); const s = Number(m[1]), en = m[2] ? Number(m[2]) : st.size - 1; res.writeHead(206, { 'Content-Type': type, 'Content-Range': `bytes ${s}-${en}/${st.size}`, 'Accept-Ranges': 'bytes', 'Content-Length': en - s + 1 }); return fs.createReadStream(f, { start: s, end: en }).pipe(res); }
    res.writeHead(200, { 'Content-Type': type, 'Content-Length': st.size, 'Cache-Control': 'no-cache' }); fs.createReadStream(f).pipe(res); });
}).listen(port, '127.0.0.1', () => console.log(`AeroSoil frontend on http://127.0.0.1:${port}`));
