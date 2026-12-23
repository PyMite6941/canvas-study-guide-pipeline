// cdp-cookie.js - read a cookie from CDP Tunnel (or a direct CDP endpoint)
// usage: node cdp-cookie.js <port> <cookieName> <domainHint>
const port = process.argv[2] || '9221';
const want = (process.argv[3] || 'canvas_session').toLowerCase();
const hint = (process.argv[4] || '').toLowerCase();
function fail(code, msg) { console.error(code + (msg ? ' ' + msg : '')); process.exit(1); }
async function rpc(wsUrl) {
  const ws = new WebSocket(wsUrl);
  let seq = 0; const waiters = new Map();
  ws.addEventListener('message', (ev) => {
    let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
    if (m && m.id && waiters.has(m.id)) { const f = waiters.get(m.id); waiters.delete(m.id); f(m); }
  });
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', () => reject(new Error('WS_ERROR')), { once: true });
    setTimeout(() => reject(new Error('WS_TIMEOUT')), 6000);
  });
  const send = (method, params, sessionId) => new Promise((resolve, reject) => {
    const id = ++seq; waiters.set(id, resolve);
    const msg = { id: id, method: method, params: params || {} };
    if (sessionId) msg.sessionId = sessionId;
    ws.send(JSON.stringify(msg));
    setTimeout(() => { if (waiters.has(id)) { waiters.delete(id); reject(new Error('TIMEOUT:' + method)); } }, 6000);
  });
  let cookies = null;
  try { const r = await send('Storage.getCookies', {}); if (r.result && r.result.cookies && r.result.cookies.length) cookies = r.result.cookies; } catch (e) {}
  if (!cookies) { try { const r = await send('Network.getAllCookies', {}); if (r.result && r.result.cookies && r.result.cookies.length) cookies = r.result.cookies; } catch (e) {} }
  if (!cookies) {
    try {
      const t = await send('Target.getTargets', {});
      const infos = (t.result && t.result.targetInfos) || [];
      let match = null;
      for (const x of infos) { if ((x.url || '').toLowerCase().indexOf('instructure') !== -1) { match = x; break; } }
      if (!match) { for (const x of infos) { if (x.type === 'page') { match = x; break; } } }
      if (match) {
        const a = await send('Target.attachToTarget', { targetId: match.targetId, flatten: true });
        const sid = a.result && a.result.sessionId;
        if (sid) { const r = await send('Network.getAllCookies', {}, sid); if (r.result && r.result.cookies && r.result.cookies.length) cookies = r.result.cookies; }
      }
    } catch (e) {}
  }
  try { ws.close(); } catch (e) {}
  return cookies;
}
(async () => {
  let wsUrl = null;
  try {
    const res = await fetch('http://127.0.0.1:' + port + '/json/version');
    const v = await res.json();
    if (v && v.webSocketDebuggerUrl) wsUrl = v.webSocketDebuggerUrl;
  } catch (e) {}
  if (!wsUrl) wsUrl = 'ws://127.0.0.1:' + port + '/client';
  let cookies = null;
  try { cookies = await rpc(wsUrl); } catch (e) { fail('WS_FAIL', String(e && e.message || e)); }
  if (!cookies || !cookies.length) fail('NO_COOKIES');
  const matches = cookies.filter((c) => String(c.name).toLowerCase() === want && (!hint || String(c.domain || '').toLowerCase().indexOf(hint) !== -1));
  if (!matches.length) fail('COOKIE_NOT_FOUND', 'names=' + cookies.map((c) => c.name).join(','));
  matches.sort((a, b) => (b.expires || 0) - (a.expires || 0));
  const c = matches[0];
  process.stdout.write(JSON.stringify({ name: c.name, domain: c.domain, expires: c.expires, value: c.value }));
  process.exit(0);
})().catch((e) => fail('ERR', String(e && e.message || e)));