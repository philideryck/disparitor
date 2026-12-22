// Assemble l'application.
//   node outils/construire.mjs           -> dist/Disparitor.html, un seul fichier autonome
//   node outils/construire.mjs --leger   -> dist/web/, page et modèles séparés, pour un hébergement
import { build } from 'esbuild';
import { gzipSync } from 'node:zlib';
import fs from 'node:fs';
import path from 'node:path';

const racine = path.resolve(import.meta.dirname, '..'), lire = (p) => fs.readFileSync(path.join(racine, p)), leger = process.argv.includes('--leger');
const paquet = (p) => path.join(racine, 'node_modules', p);
// Un worker « module » est refusé en file:// : on assemble donc tout en scripts classiques.
const assembler = async (f, format, reduire = false) => (await build({ entryPoints: [path.join(racine, 'src', f)], bundle: true, write: false, format, minify: reduire, define: { 'import.meta.url': 'self.location.href' }, target: 'es2022', legalComments: 'none', external: ['node:*', 'fs', 'path'], loader: { '.js': 'js' } })).outputFiles[0].text;
const [travail, page] = await Promise.all([assembler('travail.js', 'iife', true), assembler('interface.js', 'iife')]);
const sur = (js) => js.replace(/<\/script/gi, '<\\/script').replace(/<!--/g, '<\\!--');

const polices = [['DM Sans', 400, 'dm-sans'], ['DM Sans', 500, 'dm-sans'], ['DM Sans', 700, 'dm-sans'], ['Syne', 700, 'syne'], ['Syne', 800, 'syne']].map(([n, g, d]) =>
  `@font-face{font-family:'${n}';font-weight:${g};font-display:swap;src:url(data:font/woff2;base64,${fs.readFileSync(paquet(`@fontsource/${d}/files/${d}-latin-${g}-normal.woff2`)).toString('base64')}) format('woff2')}`).join('\n');

const moteur = (v) => gzipSync(fs.readFileSync(paquet(`onnxruntime-web/dist/ort-wasm-simd-threaded${v}.wasm`)), { level: 9 });
const res = { ort: moteur('.asyncify'), ortcpu: moteur('') }; // carte graphique, puis processeur seul
for (const m of ['sam_enc', 'sam_dec', 'lama', 'migan']) res[m] = gzipSync(lire(`modeles/${m}.pack`), { level: 9 });

let fin = `<script type="text/plain" id="r-travail">${sur(travail)}</script>\n`;
const dist = path.join(racine, 'dist', leger ? 'web' : ''); fs.mkdirSync(dist, { recursive: true });
if (leger) {
  const plan = {}, T = 12e6; // morceaux de texte base64 : acceptés par tous les hébergeurs
  for (const [n, b] of Object.entries(res)) { const s = b.toString('base64'); plan[n] = []; for (let i = 0; i < s.length; i += T) { const f = `modele-${n}-${i / T}.txt`; fs.writeFileSync(path.join(dist, f), s.slice(i, i + T)); plan[n].push(f); } }
  fin += `<script>window.RESSOURCES=${JSON.stringify(plan)}</script>`;
} else for (const [n, b] of Object.entries(res)) fin += `<script type="text/plain" id="r-${n}">${b.toString('base64')}</script>\n`;

const html = lire('src/index.html').toString().replace('/*STYLE*/', () => lire('src/style.css').toString().replace('/*POLICES*/', () => polices)).replace('/*INTERFACE*/', () => sur(page)).replace('<!--RESSOURCES-->', () => fin);
const sortie = path.join(dist, leger ? 'index.html' : 'Disparitor.html'); fs.writeFileSync(sortie, html);
console.log(sortie, (fs.statSync(sortie).size / 1e6).toFixed(1), 'Mo');
