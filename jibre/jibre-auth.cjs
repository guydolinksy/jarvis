'use strict';

// LibreChat v0.8.9 only. NODE_OPTIONS also reaches npm and workers.
const { isMainThread } = require('node:worker_threads');
if (isMainThread && /\/api\/server\/index\.js$/.test(process.argv[1] || '')) {
  const crypto = require('node:crypto');
  const mongoose = require('mongoose');
  const passport = require('passport');
  const root = '00000000-0000-0000-0000-000000000000';
  const endpoint = 'LiteLLM';
  const uuid = /^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/i;
  const admissions = new WeakMap();

  async function authorizeOwner(db, grant) {
    const users = await db.collection('users').find(
      { provider: 'openid', openidId: grant.subject },
      { projection: { tenantId: 1, banned: 1, disabled: 1, expiresAt: 1 } },
    ).limit(2).toArray();
    const [user] = users;
    if (users.length !== 1 || String(user._id) !== grant.owner_id || user.banned || user.disabled ||
        String(user.tenantId ?? '') !== String(grant.tenantId ?? '') ||
        (user.expiresAt != null && !(user.expiresAt > new Date()))) throw Error('owner');
    return user;
  }

  async function restrictChat(db, user, body) {
    const { conversationId, parentMessageId, overrideUserMessageId: id, text } = body;
    if (typeof conversationId !== 'string' || !uuid.test(conversationId) ||
        typeof id !== 'string' || !uuid.test(id) || id !== body.clientRequestId ||
        typeof parentMessageId !== 'string' || typeof text !== 'string' || !text.trim() ||
        text.length > 101000) throw Error('turn');
    const scope = { user: String(user._id), conversationId, tenantId: user.tenantId ?? null };
    const chats = await db.collection('conversations').find(scope).limit(2).toArray();
    const [chat] = chats;
    if (chats.length !== 1 || chat.isArchived || chat.endpoint !== endpoint ||
        chat.endpointType !== 'custom' || !chat.model || !chat.promptPrefix) throw Error('conversation');
    const keys = await db.collection('keys').find(
      { userId: user._id, name: chat.endpoint, tenantId: scope.tenantId },
      { projection: { expiresAt: 1 } },
    ).limit(2).toArray();
    if (keys.length !== 1 || (keys[0].expiresAt && keys[0].expiresAt <= new Date())) throw Error('key');
    const messages = db.collection('messages');
    if (await messages.findOne({ messageId: id }, { projection: { _id: 1 } })) {
      throw Error('existing');
    }
    const parents = new Map();
    for await (const row of messages.find(scope, { projection: { messageId: 1, parentMessageId: 1 } })) {
      if (!row.messageId || parents.has(row.messageId)) throw Error('duplicate');
      parents.set(row.messageId, row.parentMessageId);
    }
    // The supplied leaf must cover exactly one complete, acyclic history.
    let cursor = parentMessageId;
    while (cursor !== root) {
      if (!parents.has(cursor)) throw Error('parent');
      const next = parents.get(cursor);
      parents.delete(cursor);
      cursor = next;
    }
    if (parents.size) throw Error('branch');
    // Never forward client-selected agents, tools, attachments or model overrides.
    return {
      conversationId, parentMessageId, overrideUserMessageId: id, messageId: id,
      clientRequestId: id, text, sender: 'User', isCreatedByUser: true,
      endpoint, endpointType: 'custom', model: chat.model, promptPrefix: chat.promptPrefix,
      ephemeralAgent: { mcp: ['workspace-inbound'] }, clientTimestamp: new Date().toISOString(),
    };
  }

  function restrictKey(body) {
    if (body?.name !== endpoint || body.expiresAt !== null ||
        typeof body.value !== 'string') throw Error('key');
    const { apiKey } = JSON.parse(body.value);
    if (typeof apiKey !== 'string' || !apiKey.trim() || apiKey.length > 8192) throw Error('key');
    return { name: endpoint, value: JSON.stringify({ apiKey }), expiresAt: null };
  }

  const purposes = new Map([
    ['GET /api/keys?name=LiteLLM', 'keys'],
    ['PUT /api/keys', 'keys'],
    ['DELETE /api/keys/LiteLLM', 'keys'],
    ['POST /api/agents/chat/LiteLLM', 'chat'],
  ]);

  async function admit(req, res, next) {
    res.set('Cache-Control', 'no-store');
    const purpose = purposes.get(req.method + ' ' + req.originalUrl);
    if (!purpose) return res.sendStatus(403);
    const match = /^Bearer ([A-Za-z0-9_-]{43})$/.exec(req.headers.authorization || '');
    if (!match || req.headers.cookie) return res.sendStatus(401);
    try {
      const db = mongoose.connection.db;
      const grant = await db.collection('jibre_grants').findOneAndDelete({
        _id: crypto.createHash('sha256').update(match[1]).digest('hex'),
        purpose, expiresAt: { $gt: new Date() },
      }, { includeResultMetadata: false, writeConcern: { w: 'majority' } });
      if (!grant) return res.sendStatus(401);
      const user = await authorizeOwner(db, grant);
      if (purpose === 'chat') req.body = await restrictChat(db, user, req.body);
      else if (req.method === 'PUT') req.body = restrictKey(req.body);
      else req.body = {};
      delete req.headers.authorization;
      req.cookies = {};
      admissions.set(req, grant);
      next();
    } catch (err) {
      res.sendStatus(err.name?.startsWith('Mongo') ? 503 : 409);
    }
  }

  async function purgeStorage(req, res) {
    res.set('Cache-Control', 'no-store');
    const match = /^Bearer ([A-Za-z0-9_-]{43})$/.exec(req.headers.authorization || '');
    if (!match || req.headers.cookie || req.originalUrl !== '/internal/owner-storage') {
      return res.sendStatus(401);
    }
    try {
      const fs = require('node:fs/promises');
      const user = await mongoose.connection.db.collection('users').findOneAndUpdate({
        provider: 'openid', disabled: true, banned: true,
        jibrePurgeDigest: crypto.createHash('sha256').update(match[1]).digest('hex'),
        jibrePurgeUntil: { $gt: new Date() },
      }, { $unset: { jibrePurgeDigest: '', jibrePurgeUntil: '' } }, {
        projection: { _id: 1 }, includeResultMetadata: false, writeConcern: { w: 'majority' },
      });
      if (!user || !(user._id instanceof mongoose.Types.ObjectId)) return res.sendStatus(401);
      const owner = user._id.toHexString();
      if (!/^[0-9a-f]{24}$/.test(owner)) return res.sendStatus(409);
      // Only server-derived owner directories on the two shared volumes.
      // Never use filenames, URLs or paths from the request or file metadata.
      const mounts = new Set((await fs.readFile('/proc/self/mountinfo', 'utf8'))
        .split('\n').map(line => line.split(' ')[4]).filter(Boolean));
      const roots = ['/app/uploads', '/app/client/public/images'];
      for (const root of roots) {
        if (!mounts.has(root) || await fs.realpath(root) !== root ||
            !(await fs.lstat(root)).isDirectory()) return res.sendStatus(503);
        const target = root + '/' + owner;
        if ([...mounts].some(path => path === target || path.startsWith(target + '/'))) {
          return res.sendStatus(503);
        }
      }
      for (const root of roots) {
        const target = root + '/' + owner;
        const entry = await fs.lstat(target).catch(err => {
          if (err.code !== 'ENOENT') throw err;
        });
        if (!entry) continue;
        if (!entry.isDirectory() || await fs.realpath(target) !== target) return res.sendStatus(503);
        await fs.rm(target, { recursive: true, force: true });
      }
      return res.status(204).end();
    } catch {
      return res.sendStatus(503);
    }
  }

  function start() {
    const jwt = passport._strategy('jwt');
    if (mongoose.connection.readyState !== 1 || !jwt ||
        !require.cache[require.resolve('./server/routes/agents')]?.loaded ||
        !require.cache[require.resolve('./server/routes/keys')]?.loaded) {
      setTimeout(start, 1000).unref();
      return;
    }
    // Route-local requireJwtAuth uses Passport's jwt strategy. Only the private
    // server can attach a redeemed grant to the actual IncomingMessage object.
    // Delegate account lookup, deletion and retirement checks to LibreChat's
    // own verifier. Its normal middleware still runs MFA, tenant and terms gates.
    const authenticate = jwt.authenticate;
    if (typeof jwt._verify !== 'function' || !jwt._passReqToCallback) throw Error('Unsupported JWT strategy');
    jwt.authenticate = function (req, options) {
      const grant = admissions.get(req);
      if (!grant) return authenticate.call(this, req, options);
      admissions.delete(req);
      if (!(grant.expiresAt > new Date())) return this.fail(401);
      const issuedAtMs = grant.issuedAt.getTime();
      this._verify(req, { id: grant.owner_id, issuedAtMs, iat: Math.floor(issuedAtMs / 1000) },
        (err, user, info) => {
          if (err) return this.error(err);
          if (!user || user.id !== grant.owner_id || user.provider !== 'openid' ||
              user.openidId !== grant.subject ||
              String(user.tenantId ?? '') !== String(grant.tenantId ?? '')) return this.fail(info, 401);
          // The account may have been disabled during chat or key validation.
          authorizeOwner(mongoose.connection.db, grant).then(
            () => grant.expiresAt > new Date() ? this.success(user, info) : this.fail(401),
            () => this.fail(401),
          );
        });
    };
    const express = require('express');
    const app = express();
    app.disable('x-powered-by');
    app.delete('/internal/owner-storage', purgeStorage);
    app.use(express.json({ limit: '1mb', inflate: false }), admit, passport.initialize());
    app.use('/api/keys', require('./server/routes/keys'));
    app.use('/api/agents', require('./server/routes/agents'));
    app.use((_err, _req, res, _next) => {
      if (res.headersSent) res.end();
      else res.sendStatus(500);
    });
    app.listen(3091, '0.0.0.0');
  }
  setTimeout(start, 1000).unref();
}
