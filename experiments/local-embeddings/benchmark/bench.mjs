import fs from 'fs';
import { pipeline } from '@huggingface/transformers';

const CUT = 6000, CHUNK = 800, OVER = 150, K = 3;
const Q = {
  'Linked_list': [
    ['Sentinel nodes', 'How can I avoid special cases at the start and end of my list with a placeholder node?'],
    ['Linked lists vs. dynamic arrays', 'When should I use a linked list instead of a resizable array?'],
    ['Doubly linked list', 'What if each element also knew which element came before it?'],
    ['Circular linked list', 'How do I make the last element wrap around to the first?'],
    ['Linked lists using arrays of nodes', 'Can I build a linked list in a language that has no pointers?'],
    ['Language support', 'Which programming languages come with lists built in?'],
  ],
  'Hash_table': [
    ['Load factor', 'How full can the table get before it slows down?'],
    ['Separate chaining', 'What if two keys land in the same bucket and I keep a list there?'],
    ['Open addressing', 'What if I look for the next empty slot instead of using a list?'],
    ['Cuckoo hashing', 'Is there a scheme where each item has two possible homes?'],
    ['Dynamic resizing', 'What happens when the table runs out of room?'],
    ['Hashing by division', 'How do I turn an integer key into a bucket number using a remainder?'],
    ['String hashing', 'How do I hash a word instead of a number?'],
  ],
  'Quicksort': [
    ['Lomuto partition scheme', 'Which simple partition method scans from just one end?'],
    ['Hoare partition scheme', 'Is there a partition method where two indexes move toward each other?'],
    ['Choice of pivot', 'How do I pick the element that splits the array?'],
    ['Worst-case analysis', 'When does this sort become quadratic?'],
    ['Space complexity', 'How much extra memory does it need?'],
    ['Repeated elements', 'What if my array has lots of duplicates?'],
    ['Parallelization', 'Can the sort be split across several cores?'],
  ],
  'Recursion_(computer_science)': [
    ['Base case', 'What stops the function from calling itself forever?'],
    ['Tail-recursive functions', 'How do I stop the call stack from growing?'],
    ['Indirect recursion', 'What if function A calls B and B calls A?'],
    ['Wrapper function', 'Why do people write a helper that sets up the first call?'],
    ['Stack space', 'Why does very deep recursion crash my program?'],
    ['Recursion versus iteration', 'Can every loop be rewritten as recursion?'],
  ],
  'Binary_search_tree': [
    ['Deletion', 'How do I remove a node that has two children?'],
    ['Traversal', 'In what orders can I visit every node?'],
    ['Balanced binary search trees', 'How do I stop the tree from turning into a long chain?'],
    ['Successor and predecessor', 'How do I find the next larger key?'],
    ['Insertion', 'Where does a new key go?'],
    ['Priority queue operations', 'Can I use a tree as a priority queue?'],
  ],
};

function span(text, heading) {
  const re = new RegExp('^(=+) ' + heading.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' =+$', 'm');
  const m = re.exec(text); if (!m) throw new Error('no heading ' + heading);
  const level = m[1].length, start = m.index;
  const next = new RegExp('^={1,' + level + '} [^=].* =+$', 'gm'); next.lastIndex = start + m[0].length;
  const n = next.exec(text);
  return [start, n ? n.index : text.length];
}
const chunks = t => { const out = []; for (let i = 0; i < t.length; i += CHUNK - OVER) { out.push([i, Math.min(i + CHUNK, t.length)]); if (i + CHUNK >= t.length) break; } return out; };
const overlap = (a, b) => a[0] < b[1] && b[0] < a[1];
const toks = s => s.toLowerCase().match(/[a-z0-9]+/g) || [];
const STOP = new Set('the a an of to in is it i do how what if my can and or for on with that this when why which are be as at by from there does so each'.split(' '));

function bm25(docs) {
  const N = docs.length, tk = docs.map(d => toks(d).filter(w => !STOP.has(w)));
  const df = {}; tk.forEach(t => new Set(t).forEach(w => df[w] = (df[w] || 0) + 1));
  const avg = tk.reduce((s, t) => s + t.length, 0) / N;
  return q => { const qs = toks(q).filter(w => !STOP.has(w)); return tk.map(t => { const tf = {}; t.forEach(w => tf[w] = (tf[w] || 0) + 1); let s = 0; for (const w of qs) if (tf[w]) s += Math.log(1 + (N - df[w] + .5) / (df[w] + .5)) * tf[w] * 2.2 / (tf[w] + 1.2 * (.25 + .75 * t.length / avg)); return s; }); };
}
const rank = scores => scores.map((s, i) => [s, i]).sort((a, b) => b[0] - a[0]).map(x => x[1]);
const rrf = (...lists) => { const sc = {}; lists.forEach(l => l.forEach((i, r) => sc[i] = (sc[i] || 0) + 1 / (60 + r))); return Object.keys(sc).sort((a, b) => sc[b] - sc[a]).map(Number); };

const MODELS = [['Xenova/all-MiniLM-L6-v2', ''], ['Xenova/bge-small-en-v1.5', 'Represent this sentence for searching relevant passages: ']];
const methods = ['truncation (first 6000 chars)', 'keyword (BM25)', 'MiniLM', 'bge-small', 'hybrid BM25 + MiniLM', 'hybrid BM25 + bge-small', 'random 3 chunks'];
const hit = Object.fromEntries(methods.map(m => [m, 0])); let total = 0; const misses = {}; const times = {};
const embedders = {};
for (const [name] of MODELS) { const t0 = Date.now(); embedders[name] = await pipeline('feature-extraction', name); times[name + ' load ms'] = Date.now() - t0; }
const vec = async (name, text) => Array.from((await embedders[name](text, { pooling: 'mean', normalize: true })).data);
const dot = (a, b) => { let s = 0; for (let i = 0; i < a.length; i++) s += a[i] * b[i]; return s; };
let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;

for (const [file, qs] of Object.entries(Q)) {
  const text = fs.readFileSync(file + '.txt', 'utf8'), cs = chunks(text), docs = cs.map(([a, b]) => text.slice(a, b));
  const score = bm25(docs);
  const V = {}; for (const [name] of MODELS) { const t0 = Date.now(); V[name] = []; for (const d of docs) V[name].push(await vec(name, d)); times[name + ' ms/chunk'] = ((Date.now() - t0) / docs.length).toFixed(1); }
  for (const [heading, q] of qs) {
    const sp = span(text, heading); total++;
    const ok = idx => idx.slice(0, K).some(i => overlap(cs[i], sp));
    const R = {};
    R['truncation (first 6000 chars)'] = overlap([0, CUT], sp);
    const kw = rank(score(q)); R['keyword (BM25)'] = ok(kw);
    const ranks = {};
    for (const [name, prefix] of MODELS) { const qv = await vec(name, prefix + q); ranks[name] = rank(V[name].map(v => dot(qv, v))); }
    R['MiniLM'] = ok(ranks[MODELS[0][0]]); R['bge-small'] = ok(ranks[MODELS[1][0]]);
    R['hybrid BM25 + MiniLM'] = ok(rrf(kw, ranks[MODELS[0][0]])); R['hybrid BM25 + bge-small'] = ok(rrf(kw, ranks[MODELS[1][0]]));
    R['random 3 chunks'] = [0, 1, 2].some(() => overlap(cs[Math.floor(rnd() * cs.length)], sp));
    for (const m of methods) { hit[m] += R[m] ? 1 : 0; if (!R[m]) (misses[m] ||= []).push(file + ': ' + heading); }
  }
  console.log('done', file, cs.length, 'chunks');
}
console.log('\nQuestions:', total, ' | top-' + K + ' chunks of ' + CHUNK + ' chars (about ' + K * CHUNK + ' chars sent) vs. first ' + CUT + ' chars');
for (const m of methods) console.log(m.padEnd(34), hit[m] + '/' + total, (100 * hit[m] / total).toFixed(0) + '%');
console.log('\nTimes (Node, WASM):', times);
fs.writeFileSync('misses.json', JSON.stringify(misses, null, 1));
