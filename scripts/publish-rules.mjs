#!/usr/bin/env node
/**
 * Publishes firestore.rules (with the owners from firebase-app-config.json filled in) straight through Google's Rules API, using the service-account key in env FIREBASE_SERVICE_ACCOUNT.
 * (firebase-tools also wants to read the "Service Usage" API, which this key may not be allowed to do, so we skip it.)
 * Needs no packages. Usage: node scripts/publish-rules.mjs
 */
import crypto from 'node:crypto';
import fs from 'node:fs';

// The secret may hold the downloaded key file as it is, or the same file as base64 text.
const rawSecret = (process.env.FIREBASE_SERVICE_ACCOUNT || '').trim();
const sa = JSON.parse(rawSecret.startsWith('{') ? rawSecret : Buffer.from(rawSecret.replace(/\s+/g, ''), 'base64').toString('utf8') || '{}');
if (!sa.private_key || !sa.client_email) {
  const what = sa.project_info ? 'that is the google-services.json file; the service-account key file is a different download (Project settings -> Service accounts -> Generate new private key)'
    : 'it has these fields: ' + (Object.keys(sa).join(', ') || 'none');
  throw new Error('FIREBASE_SERVICE_ACCOUNT is not the service-account key file: ' + what + '.');
}
const cfg = JSON.parse(fs.readFileSync('firebase-app-config.json', 'utf8'));
const project = cfg.firebase && cfg.firebase.projectId;
if (!project) throw new Error('firebase-app-config.json has no firebase.projectId yet.');
const db = cfg.firestoreDatabaseId || '(default)';
// The owners listed in the config are the only addresses the rules treat as owners (tests/test_cloud_rules.py checks this substitution).
const owners = (cfg.owners || []).map((e) => String(e).trim().toLowerCase()).filter((e) => /^[^'"\\\s]+@[^'"\\\s]+$/.test(e));
if (!owners.length) throw new Error('firebase-app-config.json lists no owners; nobody could add testers.');
const rules = fs.readFileSync('firestore.rules', 'utf8').replace('/*OWNERS*/', owners.map((e) => `'${e}'`).join(', '));

const b64 = (v) => Buffer.from(typeof v === 'string' ? v : JSON.stringify(v)).toString('base64url');
async function token() {
  const now = Math.floor(Date.now() / 1000);
  const head = b64({ alg: 'RS256', typ: 'JWT' });
  const body = b64({ iss: sa.client_email, scope: 'https://www.googleapis.com/auth/cloud-platform', aud: 'https://oauth2.googleapis.com/token', iat: now, exp: now + 3000 });
  const sig = crypto.createSign('RSA-SHA256').update(`${head}.${body}`).sign(sa.private_key).toString('base64url');
  const r = await fetch('https://oauth2.googleapis.com/token', {
    method: 'POST',
    headers: { 'content-type': 'application/x-www-form-urlencoded' },
    body: new URLSearchParams({ grant_type: 'urn:ietf:params:oauth:grant-type:jwt-bearer', assertion: `${head}.${body}.${sig}` }),
  });
  const j = await r.json();
  if (!j.access_token) throw new Error('Could not sign in with the key: ' + JSON.stringify(j));
  return j.access_token;
}

const api = async (t, method, path, payload) => {
  const r = await fetch(`https://firebaserules.googleapis.com/v1/${path}`, {
    method,
    headers: { authorization: `Bearer ${t}`, 'content-type': 'application/json' },
    body: payload ? JSON.stringify(payload) : undefined,
  });
  const text = await r.text();
  let json; try { json = JSON.parse(text); } catch { json = { raw: text }; }
  return { status: r.status, json };
};

const t = await token();
console.log(`Signed in as ${sa.client_email}; project ${project}, database ${db}`);

const made = await api(t, 'POST', `projects/${project}/rulesets`, { source: { files: [{ name: 'firestore.rules', content: rules }] } });
if (made.status !== 200) {
  console.error('Could not upload the rules:', JSON.stringify(made.json));
  if (made.status === 403) console.error('This key may not edit rules. In Google Cloud console -> IAM, give the service account the role "Firebase Rules Admin".');
  process.exit(1);
}
const rulesetName = made.json.name;
console.log('Uploaded', rulesetName);

const releaseName = db === '(default)' ? `projects/${project}/releases/cloud.firestore` : `projects/${project}/releases/cloud.firestore/${db}`;
let rel = await api(t, 'PATCH', releaseName, { release: { name: releaseName, rulesetName } });
if (rel.status === 404) rel = await api(t, 'POST', `projects/${project}/releases`, { name: releaseName, rulesetName });
if (rel.status !== 200) {
  console.error('Could not publish the rules:', JSON.stringify(rel.json));
  process.exit(1);
}
console.log('Published to', releaseName);
