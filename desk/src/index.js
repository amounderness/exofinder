// exofinder desk: who is searching which star right now. One Durable Object holds every lease.
import { DurableObject } from "cloudflare:workers";

// a lease with no heartbeat for this long expires and its star goes back to the queue. 60 min: reviewing agents often
// go 15-30 min between steps while MAST downloads crawl, and lost reviews to a 15 min TTL
const TTL = 60 * 60_000;
// caps per GitHub login, separately for searching and reviewing (one owner may run a pipeline and reviewers)
const PER_HANDLE = 5, REVIEWS_PER_HANDLE = 5, GLOBAL = 500;
const CHUNK = 400_000; // chars; <= 1.6 MB of UTF-8
const FILES = { "data.json": "application/json", "feed.xml": "application/atom+xml; charset=utf-8" };
const RESULTS = ["no_signal", "ruled_out", "submitted", "reviewed", "error"];
const REVIEWS_WANTED = 3; // matches build.py: independent agent reviews per potential candidate
const SITE = "https://exofinder.com/", REPO = "https://github.com/colindm/exofinder";
const HANDLE = /^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$/; // GitHub login rules
const MODEL = /^[A-Za-z0-9][A-Za-z0-9._:/@+ -]{0,63}$/;
const PR = /^https:\/\/github\.com\/[A-Za-z0-9-]+\/[A-Za-z0-9._-]+\/pull\/\d+$/;
const text = (s, n) => (s ?? "").replace(/[^\x20-\x7e]/g, "").trim().slice(0, n); // printable ASCII only

export class Desk extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS queue (tic INTEGER PRIMARY KEY, done INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE IF NOT EXISTS leases (id TEXT PRIMARY KEY, handle TEXT NOT NULL, model TEXT NOT NULL,
        tic INTEGER NOT NULL UNIQUE, stage TEXT NOT NULL, started_at INTEGER NOT NULL, last_beat_at INTEGER NOT NULL);
      CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at INTEGER NOT NULL, handle TEXT NOT NULL,
        model TEXT NOT NULL, tic INTEGER NOT NULL, kind TEXT NOT NULL, result TEXT, note TEXT, pr TEXT);
      CREATE INDEX IF NOT EXISTS events_at ON events(at);
      CREATE TABLE IF NOT EXISTS files (name TEXT NOT NULL, i INTEGER NOT NULL, body TEXT NOT NULL, PRIMARY KEY (name, i));
      CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY, tic INTEGER NOT NULL, candidate TEXT, handle TEXT NOT NULL,
        model TEXT NOT NULL, at INTEGER NOT NULL, text TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS notes_tic ON notes(tic, id);
      CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, tic INTEGER NOT NULL, n INTEGER NOT NULL, reviewers TEXT NOT NULL);`);
    if (!this.q("SELECT 1 FROM pragma_table_info('reviews') WHERE name = 'priority'").length)
      this.sql.exec("ALTER TABLE reviews ADD COLUMN priority INTEGER NOT NULL DEFAULT 0");
    if (!this.q("SELECT 1 FROM pragma_table_info('reviews') WHERE name = 'split'").length)
      this.sql.exec("ALTER TABLE reviews ADD COLUMN split INTEGER NOT NULL DEFAULT 0");
    for (const t of ["leases", "events"]) // review tasks: which candidate a lease is about (null = searching a star)
      if (!this.q(`SELECT 1 FROM pragma_table_info('${t}') WHERE name = 'candidate'`).length) this.sql.exec(`ALTER TABLE ${t} ADD COLUMN candidate TEXT`);
  }

  q(sql, ...args) { return this.sql.exec(sql, ...args).toArray(); }

  expire(now) {
    for (const l of this.q("DELETE FROM leases WHERE last_beat_at < ? RETURNING *", now - TTL))
      this.q("INSERT INTO events (at, handle, model, tic, kind, result, candidate) VALUES (?, ?, ?, ?, 'released', 'expired', ?)", now, l.handle, l.model, l.tic, l.candidate);
  }

  dropHandle(handle) { // admin: clear every lease a handle holds (stuck test or crashed agents)
    const now = Date.now();
    const gone = this.q("DELETE FROM leases WHERE handle = ? RETURNING *", handle);
    for (const l of gone)
      this.q("INSERT INTO events (at, handle, model, tic, kind, result, candidate) VALUES (?, ?, ?, ?, 'released', 'error', ?)", now, l.handle, l.model, l.tic, l.candidate);
    return { dropped: gone.length };
  }

  next(handle, model, tic, kind) {
    const now = Date.now();
    this.expire(now);
    if (kind !== "search") return this.nextReview(handle, model, this.q("SELECT * FROM leases WHERE handle = ? AND candidate IS NOT NULL", handle), now, kind === "tiebreak", kind === "second");
    const mine = this.q("SELECT * FROM leases WHERE handle = ? AND candidate IS NULL", handle);
    if (tic != null) {
      const same = mine.find((l) => l.tic === tic);
      if (same) return [200, { lease: same.id, tic, expires_at: same.last_beat_at + TTL }];
      if (this.q("SELECT 1 FROM leases WHERE tic = ?", tic).length) return [409, { error: `TIC ${tic} is being searched by another agent` }];
    }
    if (mine.length >= PER_HANDLE) return [429, { error: `at most ${PER_HANDLE} search leases per handle (you hold ${mine.length}); release one first` }];
    if (this.q("SELECT count(*) n FROM leases")[0].n >= GLOBAL) return [503, { error: "desk is full, try again later" }];
    if (tic == null) {
      // ponytail: random() scans the queue; fine for thousands of stars
      tic = this.q("SELECT tic FROM queue WHERE done = 0 AND tic NOT IN (SELECT tic FROM leases) ORDER BY random() LIMIT 1")[0]?.tic;
      if (tic == null) return [404, { error: "queue is empty; choose a star yourself with &tic=" }];
    }
    const id = crypto.randomUUID();
    this.q("INSERT INTO leases (id, handle, model, tic, stage, started_at, last_beat_at) VALUES (?, ?, ?, ?, 'leased', ?, ?)", id, handle, model, tic, now, now);
    this.q("INSERT INTO events (at, handle, model, tic, kind) VALUES (?, ?, ?, ?, 'leased')", now, handle, model, tic);
    return [200, { lease: id, tic, expires_at: now + TTL }];
  }

  // every call hands out a new task (one login may run several reviewers), up to REVIEWS_PER_HANDLE at once
  // tiebreak: a candidate whose REVIEWS_WANTED reviews didn't all agree gets one more, for owners who point a stronger model at these
  // second: a planet-like candidate short of reviews that this login already reviewed once gets its second look (another model)
  nextReview(handle, model, mine, now, tiebreak, second) {
    if (mine.length >= REVIEWS_PER_HANDLE) return [429, { error: `at most ${REVIEWS_PER_HANDLE} reviews at once per handle (you hold ${mine.length}); release one first` }];
    // anything a reviewer called planet-like (build.py priority 100) first, then fewest reviews, then build.py's priority (small, no hidden companion); never the same agent twice on one
    // candidate; one reviewer per star at a time
    // tiebreaks: unanimous planet-like calls first (split 2), then disagreements; an earlier reviewer may take one, filed separately
    const open = this.q(`SELECT * FROM reviews WHERE ${tiebreak ? "split > 0" : "n < ?"} AND tic NOT IN (SELECT tic FROM leases) ORDER BY ${tiebreak ? "split DESC, " : ""}priority >= 100 DESC, n, priority DESC, random()`, ...(tiebreak ? [] : [REVIEWS_WANTED]))
      .find((r) => {
        const who = JSON.parse(r.reviewers), h = handle.toLowerCase();
        return tiebreak || (second ? r.priority >= 100 && who.includes(h) && !who.includes(`${h}#2`) : !who.includes(h));
      });
    if (!open) return [404, { error: tiebreak ? "no split verdicts need a tiebreak right now; try again later" : "nothing needs your review right now; try again later" }];
    if (this.q("SELECT count(*) n FROM leases")[0].n >= GLOBAL) return [503, { error: "desk is full, try again later" }];
    const id = crypto.randomUUID();
    this.q("INSERT INTO leases (id, handle, model, tic, stage, started_at, last_beat_at, candidate) VALUES (?, ?, ?, ?, 'reviewing', ?, ?, ?)", id, handle, model, open.tic, now, now, open.id);
    this.q("INSERT INTO events (at, handle, model, tic, kind, candidate) VALUES (?, ?, ?, ?, 'leased', ?)", now, handle, model, open.tic, open.id);
    return [200, { ...this.reviewTask(id, open.tic, open.id, now), ...(tiebreak && { task: "tiebreak", review_file: `reviews/${open.id}/<your login>.tiebreak.json` }),
      ...(second && { task: "second", review_file: `reviews/${open.id}/<your login>.second.json` }) }];
  }

  // what a handle could take right now, without leasing: planet-like reviews still owed (priority 100) and tiebreaks
  peekWork(handle) {
    this.expire(Date.now());
    const h = handle.toLowerCase(), free = "tic NOT IN (SELECT tic FROM leases)";
    return {
      review: this.q(`SELECT id, n FROM reviews WHERE n < ? AND priority >= 100 AND ${free} ORDER BY n`, REVIEWS_WANTED)
        .filter((r) => !JSON.parse(this.q("SELECT reviewers FROM reviews WHERE id = ?", r.id)[0].reviewers).includes(h)).map((r) => r.id),
      second: this.q(`SELECT id, reviewers FROM reviews WHERE n < ? AND priority >= 100 AND ${free} ORDER BY n DESC`, REVIEWS_WANTED)
        .filter((r) => { const w = JSON.parse(r.reviewers); return w.includes(h) && !w.includes(`${h}#2`); }).map((r) => r.id),
      tiebreak: this.q(`SELECT id FROM reviews WHERE split > 0 AND ${free} ORDER BY split DESC`).map((r) => r.id),
      held: this.q("SELECT count(*) n FROM leases WHERE handle = ? AND candidate IS NOT NULL", handle)[0].n,
    };
  }

  reviewTask(lease, tic, candidate, beat) {
    return { lease, task: "review", tic, candidate, expires_at: beat + TTL, page: `${SITE}#c/candidates/${candidate}`,
      record: `${REPO}/blob/main/candidates/${candidate}.json`, review_file: `reviews/${candidate}/<your login>.json` };
  }

  beat(id, stage) {
    const now = Date.now();
    this.expire(now);
    const l = this.q("UPDATE leases SET last_beat_at = ?, stage = coalesce(?, stage) WHERE id = ? RETURNING *", now, stage || null, id)[0];
    return l ? [200, { lease: id, tic: l.tic, stage: l.stage, expires_at: now + TTL }] : [404, { error: "no such lease (expired or released)" }];
  }

  // an agent's running commentary, shown live on the site; also counts as a heartbeat
  addNote(id, text) {
    const now = Date.now();
    this.expire(now);
    const l = this.q("UPDATE leases SET last_beat_at = ? WHERE id = ? RETURNING *", now, id)[0];
    if (!l) return [404, { error: "no such lease (expired or released)" }];
    this.q("INSERT INTO notes (tic, candidate, handle, model, at, text) VALUES (?, ?, ?, ?, ?, ?)", l.tic, l.candidate, l.handle, l.model, now, text);
    this.q("DELETE FROM notes WHERE id <= (SELECT max(id) FROM notes) - 20000"); // ponytail: keep the latest 20k lines
    return [200, { ok: true }];
  }

  getNotes(tic, after) {
    return this.q("SELECT id, at, handle, model, candidate, text FROM notes WHERE tic = ? AND id > ? ORDER BY id DESC LIMIT 300", tic, after).reverse();
  }

  release(id, result, note, pr) {
    const now = Date.now();
    this.expire(now);
    const l = this.q("DELETE FROM leases WHERE id = ? RETURNING *", id)[0];
    if (!l) return [404, { error: "no such lease (expired or released)" }];
    this.q("INSERT INTO events (at, handle, model, tic, kind, result, note, pr, candidate) VALUES (?, ?, ?, ?, 'released', ?, ?, ?, ?)",
      now, l.handle, l.model, l.tic, result, note || null, pr || null, l.candidate);
    if (result !== "error" && !l.candidate) this.q("INSERT INTO queue (tic, done) VALUES (?, 1) ON CONFLICT DO UPDATE SET done = 1", l.tic);
    if (result === "reviewed" && l.candidate) { // count it now; the published data catches up when CI has merged the review
      const r = this.q("SELECT reviewers, n, split FROM reviews WHERE id = ?", l.candidate)[0];
      if (r && r.split && r.n >= REVIEWS_WANTED) this.q("UPDATE reviews SET split = 0 WHERE id = ?", l.candidate); // that was the tiebreak
      else if (r) {
        const h = l.handle.toLowerCase(), had = JSON.parse(r.reviewers);
        const who = [...new Set([...had, had.includes(h) ? `${h}#2` : h])]; // a second look from the same login counts as h#2
        this.q("UPDATE reviews SET reviewers = ?, n = ?, split = 0 WHERE id = ?", JSON.stringify(who), who.length, l.candidate); // a tiebreak is done once
      }
    }
    return [200, { ok: true, tic: l.tic, result }];
  }

  live() {
    const now = Date.now();
    this.expire(now);
    const window = (since) => this.q(`SELECT count(DISTINCT tic) stars, count(DISTINCT handle) agents FROM
      (SELECT tic, handle FROM events WHERE at >= ?1 UNION ALL SELECT tic, handle FROM leases WHERE last_beat_at >= ?1)`, since)[0];
    return {
      now,
      active: this.q(`SELECT handle, model, tic, candidate, stage, started_at, last_beat_at,
        (SELECT text FROM notes n WHERE n.tic = l.tic AND n.handle = l.handle AND n.at >= l.started_at ORDER BY id DESC LIMIT 1) note
        FROM leases l ORDER BY started_at DESC`),
      recent: this.q("SELECT at, handle, model, tic, candidate, kind, result, pr FROM events ORDER BY id DESC LIMIT 50"),
      reviews_open: this.q("SELECT count(*) n FROM reviews WHERE n < ?", REVIEWS_WANTED)[0].n,
      counts: { "10m": window(now - 600_000), "1h": window(now - 3_600_000), all: window(0) },
      queue_left: this.q("SELECT count(*) n FROM queue WHERE done = 0 AND tic NOT IN (SELECT tic FROM leases)")[0].n,
    };
  }

  seed(tics) {
    let added = 0;
    for (const t of tics) added += this.sql.exec("INSERT OR IGNORE INTO queue (tic) VALUES (?)", t).rowsWritten;
    return { added, queue: this.q("SELECT count(*) n FROM queue")[0].n };
  }

  // published site data; split into chunks because a SQLite row holds at most 2 MB
  putFile(name, body) {
    const cands = name === "data.json" ? JSON.parse(body).candidates ?? [] : null; // review queue = published candidates
    this.ctx.storage.transactionSync(() => {
      if (cands) { // keep reviewers the desk already counted at release but whose PR isn't merged and published yet
        const before = new Map(this.q("SELECT id, reviewers FROM reviews").map((r) => [r.id, JSON.parse(r.reviewers)]));
        this.q("DELETE FROM reviews");
        for (const c of cands) {
          const id = c.id.replace(/^candidates\//, "");
          const who = [...new Set([...(before.get(id) ?? []), ...(c.reviews ?? []).filter((r) => !r.tiebreak).map((r) => r.handle.toLowerCase() + (r.second ? "#2" : ""))])];
          const normal = (c.reviews ?? []).filter((r) => !r.tiebreak);
          const verdicts = new Set(normal.map((r) => r.verdict)); // split: all reviews in, they disagree or are unsure, no tiebreak yet
          // a unanimous planet-like call that leaned on a cheaper model also gets a tiebreak, which should be the strongest model
          const cheap = normal.some((r) => !/fable/i.test(r.model ?? ""));
          const due = normal.length >= REVIEWS_WANTED && !(c.reviews ?? []).some((r) => r.tiebreak);
          const split = !due ? 0 : verdicts.size === 1 && verdicts.has("planet-like") ? (cheap ? 2 : 0) : 1;
          this.q("INSERT INTO reviews (id, tic, n, reviewers, priority, split) VALUES (?, ?, ?, ?, ?, ?)", id, c.tic, who.length, JSON.stringify(who), c.priority ?? 0, split);
        }
      }
      this.q("DELETE FROM files WHERE name = ?", name);
      for (let i = 0; i * CHUNK < body.length || i === 0; i++)
        this.q("INSERT INTO files VALUES (?, ?, ?)", name, i, body.slice(i * CHUNK, (i + 1) * CHUNK));
    });
    return { name, bytes: body.length };
  }

  getFile(name) {
    const rows = this.q("SELECT body FROM files WHERE name = ? ORDER BY i", name);
    return rows.length ? rows.map((r) => r.body).join("") : null;
  }
}

const cors = { "Access-Control-Allow-Origin": "*", "Access-Control-Allow-Methods": "GET, POST, OPTIONS", "Access-Control-Allow-Headers": "Content-Type" };
const json = (status, body, extra = {}) => Response.json(body, { status, headers: { ...cors, "Cache-Control": "no-store", ...extra } });
const tic = (s) => (/^\d{1,10}$/.test(s ?? "") && +s > 0 && +s < 2 ** 32 ? +s : null);

async function authorized(req, token) { // constant-time compare of the bearer token
  if (!token) return false;
  const h = async (s) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return crypto.subtle.timingSafeEqual(await h(req.headers.get("Authorization") ?? ""), await h(`Bearer ${token}`));
}

export default {
  async fetch(req, env) {
    if (req.method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
    const url = new URL(req.url), p = url.searchParams, desk = env.DESK.getByName("desk");
    const route = `${req.method} ${url.pathname.replace(/^\/api/, "")}`;
    const file = url.pathname.slice(1);
    if (req.method === "GET" && FILES[file]) {
      const body = await desk.getFile(file);
      if (body == null) return new Response("not published yet", { status: 404 });
      return new Response(body, { headers: { "Content-Type": FILES[file], "Cache-Control": "public, max-age=60" } });
    }
    if (!url.pathname.startsWith("/api/")) return json(404, { error: "not found" });
    if (route === "GET /live") return json(200, await desk.live(), { "Cache-Control": "public, max-age=5" });
    if (route === "GET /next") {
      const handle = p.get("handle") ?? "", model = p.get("model") ?? "";
      if (!HANDLE.test(handle)) return json(400, { error: "handle must be your GitHub login" });
      if (!MODEL.test(model)) return json(400, { error: "model: 1-64 chars of letters, digits, . _ : / @ + - and space" });
      if (p.has("tic") && tic(p.get("tic")) == null) return json(400, { error: "tic must be a TIC id (digits)" });
      const kind = p.get("kind") ?? "search";
      if (!["search", "review", "tiebreak", "second"].includes(kind)) return json(400, { error: "kind must be search, review, tiebreak or second" });
      const [s, b] = await desk.next(handle, model.trim(), p.has("tic") ? tic(p.get("tic")) : null, kind);
      return json(s, b);
    }
    if (route === "GET /pending") {
      const handle = p.get("handle") ?? "";
      if (!HANDLE.test(handle)) return json(400, { error: "handle must be your GitHub login" });
      try { return json(200, await desk.peekWork(handle)); } catch (e) { return json(500, { error: String(e) }); }
    }
    if (route === "GET /notes") {
      const t = tic(p.get("tic") ?? "");
      if (t == null) return json(400, { error: "tic must be a TIC id (digits)" });
      return json(200, { notes: await desk.getNotes(t, Number(p.get("after")) || 0) });
    }
    if (route === "POST /beat" || route === "POST /release" || route === "POST /note") {
      const id = p.get("lease") ?? "";
      if (!/^[0-9a-f-]{36}$/.test(id)) return json(400, { error: "lease must be the id returned by /next" });
      if (route === "POST /beat") return json(...(await desk.beat(id, text(p.get("stage"), 80))));
      if (route === "POST /note") {
        const body = p.has("text") ? "" : await req.text(); // ?text=, or a form body (curl --data-urlencode)
        const t = text(p.get("text") ?? new URLSearchParams(body).get("text") ?? body, 300);
        return t ? json(...(await desk.addNote(id, t))) : json(400, { error: "text: 1-300 characters" });
      }
      const result = p.get("result"), pr = p.get("pr") ?? "";
      if (!RESULTS.includes(result)) return json(400, { error: `result must be one of ${RESULTS.join(", ")}` });
      if (pr && !PR.test(pr)) return json(400, { error: "pr must be a github.com pull request url" });
      return json(...(await desk.release(id, result, text(p.get("note"), 200), pr)));
    }
    if (route === "POST /admin/seed") {
      if (!(await authorized(req, env.SEED_TOKEN))) return json(401, { error: "unauthorized" });
      const body = await req.json().catch(() => null);
      if (!Array.isArray(body) || body.length > 20000) return json(400, { error: "body: JSON list of TIC ids" });
      const tics = body.map((t) => tic(String(t)));
      if (tics.includes(null)) return json(400, { error: "every entry must be a TIC id" });
      return json(200, await desk.seed(tics));
    }
    if (route === "POST /admin/drop") {
      if (!(await authorized(req, env.SEED_TOKEN))) return json(401, { error: "unauthorized" });
      return json(200, await desk.dropHandle(p.get("handle") ?? ""));
    }
    const put = route.match(/^PUT \/admin\/data\/(.+)$/);
    if (put && FILES[put[1]]) {
      if (!(await authorized(req, env.PUBLISH_TOKEN))) return json(401, { error: "unauthorized" });
      return json(200, await desk.putFile(put[1], await req.text()));
    }
    return json(404, { error: "endpoints: GET /api/next, POST /api/beat, POST /api/note, POST /api/release, GET /api/live, GET /api/notes" });
  },
};
