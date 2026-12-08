"""SQLite store: pages, FTS5 index, link graph, persistent crawl frontier, PageRank."""
import re
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS pages(
  id INTEGER PRIMARY KEY, url TEXT UNIQUE NOT NULL, host TEXT NOT NULL, title TEXT,
  fetched REAL NOT NULL, status INTEGER, hash TEXT, rank REAL DEFAULT 0);
CREATE INDEX IF NOT EXISTS pages_host ON pages(host);
CREATE VIRTUAL TABLE IF NOT EXISTS fts USING fts5(title, body, tokenize='porter unicode61');
CREATE TABLE IF NOT EXISTS links(src INTEGER NOT NULL, dst TEXT NOT NULL, PRIMARY KEY(src,dst));
CREATE INDEX IF NOT EXISTS links_dst ON links(dst);
CREATE TABLE IF NOT EXISTS frontier(
  url TEXT PRIMARY KEY, depth INTEGER NOT NULL DEFAULT 0, due REAL NOT NULL DEFAULT 0,
  state INTEGER NOT NULL DEFAULT 0, fails INTEGER NOT NULL DEFAULT 0);   -- 0 queued 1 busy 2 done 3 dead
CREATE INDEX IF NOT EXISTS frontier_q ON frontier(state, due);
"""


def to_fts_query(q):
    parts = re.findall(r'"([^"]+)"|(\S+)', q)
    out = []
    for i, (phrase, word) in enumerate(parts):
        if phrase:
            out.append('"%s"' % phrase.replace('"', ""))
        else:
            w = re.sub(r"[^\w]", "", word)
            if w:
                out.append('"%s"%s' % (w, "*" if i == len(parts) - 1 else ""))
    return " ".join(out)


def snippet(body, terms, width=220):
    low = body.lower()
    pos = min((p for p in (low.find(t) for t in terms) if p >= 0), default=0)
    start = max(0, pos - width // 3)
    return ("…" if start else "") + body[start:start + width] + ("…" if start + width < len(body) else "")


class Index:
    def __init__(self, path="gargle.db"):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.lock = threading.RLock()
        with self.lock:   # crash recovery: anything left "busy" goes back in the queue
            self.db.execute("UPDATE frontier SET state=0 WHERE state=1")
            self.db.commit()

    # ---- frontier -------------------------------------------------------
    def enqueue(self, urls, depth=0):
        with self.lock:
            self.db.executemany("INSERT OR IGNORE INTO frontier(url,depth) VALUES(?,?)",
                                [(u, depth) for u in urls])
            self.db.commit()

    def claim(self, ready, n=64):
        """Next due URL whose host passes ready(host). Marks it busy."""
        from urllib.parse import urlparse
        with self.lock:
            rows = self.db.execute(
                "SELECT url, depth FROM frontier WHERE state=0 AND due<=? ORDER BY depth, due LIMIT ?",
                (time.time(), n)).fetchall()
            for url, depth in rows:
                if ready(urlparse(url).netloc):
                    self.db.execute("UPDATE frontier SET state=1 WHERE url=?", (url,))
                    self.db.commit()
                    return url, depth
        return None

    def finish(self, url, ok, recrawl):
        with self.lock:
            if ok:
                self.db.execute("UPDATE frontier SET state=?, due=?, fails=0 WHERE url=?",
                                (0 if recrawl else 2, time.time() + recrawl, url))
            else:
                f = self.db.execute("SELECT fails FROM frontier WHERE url=?", (url,)).fetchone()[0] + 1
                # exponential backoff: 5m, 10m, 20m ... then give up after 5 failures
                self.db.execute("UPDATE frontier SET state=?, due=?, fails=? WHERE url=?",
                                (3 if f >= 5 else 0, time.time() + 300 * 2 ** (f - 1), f, url))
            self.db.commit()

    def pending(self):
        with self.lock:
            return self.db.execute("SELECT count(*) FROM frontier WHERE state=1 OR (state=0 AND due<=?)",
                (time.time(),)).fetchone()[0]

    # ---- pages ----------------------------------------------------------
    def get_hash(self, url):
        with self.lock:
            r = self.db.execute("SELECT hash FROM pages WHERE url=?", (url,)).fetchone()
        return r[0] if r else None

    def upsert(self, url, host, title, body, h, links, status=200):
        with self.lock:
            row = self.db.execute("SELECT id FROM pages WHERE url=?", (url,)).fetchone()
            if row:
                pid = row[0]
                self.db.execute("UPDATE pages SET title=?,fetched=?,status=?,host=?,hash=? WHERE id=?",
                                (title, time.time(), status, host, h, pid))
                self.db.execute("DELETE FROM fts WHERE rowid=?", (pid,))
                self.db.execute("DELETE FROM links WHERE src=?", (pid,))
            else:
                pid = self.db.execute(
                    "INSERT INTO pages(url,host,title,fetched,status,hash) VALUES(?,?,?,?,?,?)",
                    (url, host, title, time.time(), status, h)).lastrowid
            self.db.execute("INSERT INTO fts(rowid,title,body) VALUES(?,?,?)", (pid, title, body))
            self.db.executemany("INSERT OR IGNORE INTO links VALUES(?,?)", [(pid, l) for l in links])
            self.db.commit()

    def touch(self, url):
        with self.lock:
            self.db.execute("UPDATE pages SET fetched=? WHERE url=?", (time.time(), url))
            self.db.commit()

    def remove(self, url):
        with self.lock:
            r = self.db.execute("SELECT id FROM pages WHERE url=?", (url,)).fetchone()
            if r:
                for sql in ("DELETE FROM fts WHERE rowid=?", "DELETE FROM links WHERE src=?",
                            "DELETE FROM pages WHERE id=?"):
                    self.db.execute(sql, (r[0],))
                self.db.commit()

    # ---- ranking --------------------------------------------------------
    def compute_pagerank(self, d=0.85, iters=30):
        with self.lock:
            ids = dict(self.db.execute("SELECT url,id FROM pages").fetchall())
            edges = [(s, ids[dst]) for s, dst in self.db.execute("SELECT src,dst FROM links") if dst in ids]
        n = len(ids)
        if not n:
            return
        out = {}
        for s, t in edges:
            out.setdefault(s, []).append(t)
        pr = {i: 1.0 / n for i in ids.values()}
        for _ in range(iters):
            dangling = sum(pr[i] for i in pr if i not in out)
            new = {i: (1 - d) / n + d * dangling / n for i in pr}
            for s, ts in out.items():
                share = d * pr[s] / len(ts)
                for t in ts:
                    new[t] += share
            pr = new
        top = max(pr.values())
        with self.lock:
            self.db.executemany("UPDATE pages SET rank=? WHERE id=?", [(v / top, i) for i, v in pr.items()])
            self.db.commit()

    # ---- search ---------------------------------------------------------
    def search(self, q, limit=10, offset=0, host=None):
        fq = to_fts_query(q)
        if not fq:
            return 0, []
        where, args = "fts MATCH ?", [fq]
        if host:
            where += " AND p.host = ?"
            args.append(host)
        with self.lock:
            total = self.db.execute(
                "SELECT count(*) FROM fts JOIN pages p ON p.id=fts.rowid WHERE " + where, args).fetchone()[0]
            # bm25 is negative (lower = better); link rank pulls important pages up
            rows = self.db.execute(
                "SELECT p.url,p.host,p.title,fts.body FROM fts JOIN pages p ON p.id=fts.rowid WHERE " + where +
                " ORDER BY bm25(fts,5.0,1.0) - 3.0*p.rank LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
        terms = [t.lower() for t in re.findall(r"\w+", q)]
        return total, [dict(url=u, host=h, title=t or u, snippet=snippet(b, terms)) for u, h, t, b in rows]

    def stats(self):
        now = time.time()
        with self.lock:
            n = self.db.execute("SELECT count(*) FROM pages").fetchone()[0]
            hosts = self.db.execute("SELECT host,count(*) FROM pages GROUP BY host ORDER BY 2 DESC").fetchall()
            fr = dict(self.db.execute("SELECT state,count(*) FROM frontier GROUP BY state").fetchall())
            due = self.db.execute("SELECT count(*) FROM frontier WHERE state=0 AND due<=?", (now,)).fetchone()[0]
        waiting = fr.get(0, 0)
        return dict(pages=n, hosts=[dict(host=h, pages=c) for h, c in hosts],
                    queued=due,                  # ready to fetch right now (the backlog)
                    scheduled=waiting - due,     # already crawled / backing off; due later
                    busy=fr.get(1, 0), dead=fr.get(3, 0))
