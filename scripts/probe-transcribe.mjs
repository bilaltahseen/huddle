#!/usr/bin/env node
// One-off probe: is gemini-3.5-transcribe reachable on this API key, and does
// the request/response shape in docs/provider-notes.md match reality?
//
//   node scripts/probe-transcribe.mjs [path/to/audio.wav]
//
// Throwaway diagnostic, not app code. Nothing here should end up imported by
// src/server/transcribe/ — copy over only what the output proves.

import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { basename, extname } from 'node:path';

const API = 'https://generativelanguage.googleapis.com';
const AUDIO = process.argv[2] ?? 'fixtures/audio/probe.wav';
const OUT = 'docs/probe-output';

const MIME = {
  '.wav': 'audio/wav',
  '.mp3': 'audio/mp3',
  '.m4a': 'audio/m4a',
  '.aiff': 'audio/aiff',
  '.flac': 'audio/flac',
  '.ogg': 'audio/ogg',
  '.webm': 'audio/webm',
};

process.loadEnvFile('.env');
await mkdir(OUT, { recursive: true });
const KEY = process.env.GEMINI_API_KEY;
if (!KEY) {
  console.error('No GEMINI_API_KEY in .env');
  process.exit(1);
}

const auth = { 'x-goog-api-key': KEY };
const ms = (t) => `${Math.round(performance.now() - t)}ms`;

// Every failure mode we care about here (quota, preview access, wrong field
// name) arrives as a non-2xx with a JSON body worth reading in full, so keep
// the body no matter what and let each step decide.
async function call(url, init = {}) {
  const started = performance.now();
  const res = await fetch(url, init);
  const text = await res.text();
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return { ok: res.ok, status: res.status, headers: res.headers, json, text, took: ms(started) };
}

function fail(step, res) {
  console.error(`\n✗ ${step} — HTTP ${res.status} (${res.took})`);
  console.error(res.text.slice(0, 2000));
  const status = res.json?.error?.status;
  if (res.status === 429) console.error('\n→ Quota. Free tier may exclude this model, or the daily cap is spent.');
  if (status === 'PERMISSION_DENIED') console.error('\n→ Key lacks access to this model (preview allowlist?).');
  if (status === 'NOT_FOUND') console.error('\n→ Model ID or endpoint does not exist on this API version.');
  process.exit(1);
}

// 1. Which transcribe models does this key actually see?
console.log('1. Listing models visible to this key...');
const models = await call(`${API}/v1beta/models?pageSize=1000`, { headers: auth });
if (!models.ok) fail('model list', models);

const names = (models.json.models ?? []).map((m) => m.name.replace('models/', ''));
for (const id of ['gemini-3.5-transcribe', 'gemini-3.5-transcribe-live']) {
  console.log(`   ${names.includes(id) ? '✓' : '✗'} ${id}`);
}
const transcribers = names.filter((n) => n.includes('transcribe'));
console.log(`   all transcribe-ish IDs: ${transcribers.join(', ') || '(none)'}`);

// 2. Upload the audio (resumable protocol — the only path for interactions).
const bytes = await readFile(AUDIO);
const mime = MIME[extname(AUDIO).toLowerCase()];
if (!mime) throw new Error(`Unknown audio extension: ${extname(AUDIO)}`);
console.log(`\n2. Uploading ${AUDIO} (${(bytes.length / 1024).toFixed(0)} KB, ${mime})...`);

const start = await call(`${API}/upload/v1beta/files`, {
  method: 'POST',
  headers: {
    ...auth,
    'X-Goog-Upload-Protocol': 'resumable',
    'X-Goog-Upload-Command': 'start',
    'X-Goog-Upload-Header-Content-Length': String(bytes.length),
    'X-Goog-Upload-Header-Content-Type': mime,
    'Content-Type': 'application/json',
  },
  body: JSON.stringify({ file: { display_name: basename(AUDIO) } }),
});
if (!start.ok) fail('upload start', start);

const uploadUrl = start.headers.get('x-goog-upload-url');
if (!uploadUrl) fail('upload start (no X-Goog-Upload-URL header)', start);

const uploaded = await call(uploadUrl, {
  method: 'POST',
  headers: { 'Content-Length': String(bytes.length), 'X-Goog-Upload-Offset': '0', 'X-Goog-Upload-Command': 'upload, finalize' },
  body: bytes,
});
if (!uploaded.ok) fail('upload finalize', uploaded);

const file = uploaded.json.file;
console.log(`   ✓ ${file.name} state=${file.state} uri=${file.uri} (${uploaded.took})`);

// Files land in PROCESSING; interactions reject anything not ACTIVE.
for (let i = 0; file.state === 'PROCESSING' && i < 30; i++) {
  await new Promise((r) => setTimeout(r, 1000));
  const check = await call(`${API}/v1beta/${file.name}`, { headers: auth });
  if (!check.ok) fail('file state poll', check);
  file.state = check.json.state;
  process.stdout.write(`   state=${file.state}\r`);
}
console.log(`   state=${file.state}`);

// 3. The pass we actually need: verbatim + speakers + word timings.
async function transcribe(label, mode, { vocab = true } = {}) {
  console.log(`\n${label}`);
  console.log(`   mode: ${JSON.stringify(mode)}  vocab: ${vocab}`);
  const config = { language_codes: ['en-US'], mode };
  if (vocab) config.custom_vocabulary = ['Bilal', 'Huddle'];
  const res = await call(`${API}/v1beta/interactions`, {
    method: 'POST',
    headers: { ...auth, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      model: 'gemini-3.5-transcribe',
      input: [{ type: 'audio', uri: file.uri, mime_type: mime }],
      generation_config: { transcription_config: config },
    }),
  });
  if (!res.ok) {
    console.log(`   ✗ HTTP ${res.status} (${res.took})`);
    console.log(`   ${res.text.slice(0, 900).replace(/\n/g, '\n   ')}`);
    return null;
  }
  console.log(`   ✓ HTTP 200 (${res.took}) status=${res.json.status}`);
  console.log(`   top-level keys: ${Object.keys(res.json).join(', ')}`);
  const slug = label.split('.')[0];
  await writeFile(`${OUT}/response-${slug}.json`, JSON.stringify(res.json, null, 2));
  console.log(`   raw → ${OUT}/response-${slug}.json`);

  const annotations = res.json.steps?.flatMap((s) => s.content?.flatMap((c) => c.annotations ?? []) ?? []) ?? [];
  if (annotations.length) {
    const speakers = [...new Set(annotations.map((a) => a.speaker).filter(Boolean))];
    console.log(`   annotations: ${annotations.length}, speakers: ${speakers.join(', ') || '(none)'}`);
    console.log(`   first: ${JSON.stringify(annotations[0])}`);
  }
  return res.json;
}

// Each combination is a separate question; the docs answer none of them.
await transcribe('3. Verbatim + diarization + timestamps, no vocab',
  { type: 'verbatim', diarization_mode: 'speaker', timestamp_granularities: ['word'] }, { vocab: false });
await transcribe('4. Verbatim + diarization + vocab, no timestamps',
  { type: 'verbatim', diarization_mode: 'speaker' });
await transcribe('5. Verbatim only', { type: 'verbatim' });
await transcribe('6. Smart (cleaned)', 'smart');
await transcribe('7. Smart + diarization (expected reject)', { type: 'smart', diarization_mode: 'speaker' });

console.log('\nDone.');
