"""Search UI + JSON API (stdlib http.server; no external assets)."""
import html
import json
import os
import re
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PAGE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>{title}</title>
<style>
:root{{color-scheme:light dark;--fg:#1d2330;--bg:#fafaf7;--mut:#5d6677;--acc:#0b7a5b;--card:#fff;--ln:#dfe2e8}}
@media(prefers-color-scheme:dark){{:root{{--fg:#e6e9ef;--bg:#14171d;--mut:#98a1b3;--acc:#3ecf9f;--card:#1b1f27;--ln:#2b313c}}}}
body{{margin:0;font:16px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg)}}
main{{max-width:46rem;margin:0 auto;padding:1.5rem 1rem}}
.home{{margin-top:22vh;text-align:center}}
h1{{font-size:3.2rem;margin:.2em 0;letter-spacing:-.03em;color:var(--acc)}}h1 a{{color:inherit;text-decoration:none}}
form{{display:flex;gap:.5rem}}input[type=search]{{flex:1;padding:.7rem 1rem;font-size:1rem;border:1px solid var(--ln);
border-radius:2rem;background:var(--card);color:var(--fg)}}button{{padding:.7rem 1.3rem;border:0;border-radius:2rem;
background:var(--acc);color:#fff;font-size:1rem;cursor:pointer}}
.r{{margin:1.4rem 0}}.r a.t{{font-size:1.15rem;color:var(--acc);text-decoration:none}}.r a.t:hover{{text-decoration:underline}}
.u{{color:var(--mut);font-size:.85rem;word-break:break-all}}.s{{margin:.2rem 0 0}}mark{{background:#ffe27a55;color:inherit;border-radius:2px}}
.m{{color:var(--mut);font-size:.9rem}}nav a{{margin-right:1rem;color:var(--acc)}}footer a{{color:var(--acc)}}table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;padding:.3rem .6rem;border-bottom:1px solid var(--ln)}}.f input[type=url]{{flex:1;padding:.7rem 1rem;border:1px solid var(--ln);border-radius:2rem;background:var(--card);color:var(--fg)}}footer{{color:var(--mut);font-size:.8rem;margin-top:3rem}}
</style><main class="{cls}">{body}<footer>Gargle · {npages} pages indexed · <a href=/status>Status</a> · <a href=/submit>Add a site</a></footer></main></html>"""

BOX = ('<form action=/search><input type=search name=q value="{q}" placeholder="Search the lab" '
       'autofocus aria-label=Search><button>Search</button></form>')


def mark(text, terms):
    t = html.escape(text)
    for w in sorted(set(terms), key=len, reverse=True):
        if w:
            t = re.sub("(?i)(%s)" % re.escape(html.escape(w)), r"<mark>\1</mark>", t)
    return t


TRUST_PROXY = os.environ.get("GARGLE_TRUST_PROXY") == "1"
_hits = defaultdict(list)


def rate_ok(ip, limit=10, window=3600):
    now = time.time()
    _hits[ip] = [t for t in _hits[ip] if now - t < window]
    if len(_hits[ip]) >= limit:
        return False
    _hits[ip].append(now)
    return True


def make_handler(index, page_size=10, scope=None):
    class H(BaseHTTPRequestHandler):
        server_version = "Gargle"

        def submit_form(self, msg):
            return ('<h1 style="font-size:1.6rem"><a href="/">Gargle</a></h1><h2>Add a site</h2>'
                    "<p>Know a page Gargle is missing? Submit its address and it will be crawled soon.</p>"
                    '<form class=f method=post action=/submit><input type=url name=url required '
                    'placeholder="http://yoursite.beach/" aria-label="Page address"><button>Submit</button></form>'
                    + (f"<p>{msg}</p>" if msg else ""))

        def client_ip(self):
            if TRUST_PROXY and self.headers.get("X-Forwarded-For"):
                return self.headers["X-Forwarded-For"].split(",")[0].strip()
            return self.client_address[0]

        def do_POST(self):
            if urlparse(self.path).path != "/submit":
                return self.send(404, "not found", "text/plain")
            n = min(int(self.headers.get("Content-Length") or 0), 2048)
            url = parse_qs(self.rfile.read(n).decode("utf-8", "replace")).get("url", [""])[0].strip()
            if not rate_ok(self.client_ip()):
                msg = "Too many submissions. Try again later."
            elif scope is None or not scope.allows(url):
                msg = "Sorry, that address is outside the network Gargle is allowed to crawl."
            else:
                index.enqueue([url])
                msg = "Thanks! Queued for crawling."
            self.render("Add a site – Gargle", self.submit_form(html.escape(msg)))

        def log_message(self, *a):
            pass

        def send(self, code, body, ctype="text/html; charset=utf-8"):
            b = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.end_headers()
            self.wfile.write(b)

        def render(self, title, body, cls=""):
            self.send(200, PAGE.format(title=html.escape(title), body=body, cls=cls,
                                       npages=index.stats()["pages"]))

        def do_GET(self):
            u = urlparse(self.path)
            qs = parse_qs(u.query)
            q = (qs.get("q", [""])[0])[:300].strip()
            try:
                page = max(1, int(qs.get("page", ["1"])[0]))
            except ValueError:
                page = 1
            host = qs.get("host", [None])[0]
            if u.path == "/":
                return self.render("Gargle", "<h1>Gargle</h1>" + BOX.format(q=""), "home")
            if u.path == "/search":
                total, res = index.search(q, page_size, (page - 1) * page_size, host)
                items = "".join(
                    '<div class=r><a class=t href="{u}">{t}</a><div class=u>{u}</div><p class=s>{s}</p></div>'.format(
                        u=html.escape(r["url"], quote=True), t=html.escape(r["title"]),
                        s=mark(r["snippet"], re.findall(r"\w+", q))) for r in res)
                if not res:
                    items = "<p>No results.</p>"
                nav = ""
                if page > 1:
                    nav += '<a href="/search?q=%s&page=%d">← Prev</a>' % (html.escape(q, quote=True).replace(" ", "+"), page - 1)
                if page * page_size < total:
                    nav += '<a href="/search?q=%s&page=%d">Next →</a>' % (html.escape(q, quote=True).replace(" ", "+"), page + 1)
                return self.render(f"{q} – Gargle", '<h1 style="font-size:1.6rem"><a href="/">Gargle</a></h1>'
                                   + BOX.format(q=html.escape(q, quote=True))
                                   + f'<p class=m>{total} result{"s" if total != 1 else ""}</p>' + items + f"<nav>{nav}</nav>")
            if u.path == "/status":
                st = index.stats()
                rows = "".join("<tr><td>%s</td><td>%d</td></tr>" % (html.escape(h["host"]), h["pages"])
                               for h in st["hosts"]) or "<tr><td colspan=2>Nothing indexed yet.</td></tr>"
                return self.render("Status – Gargle", '<h1 style="font-size:1.6rem"><a href="/">Gargle</a></h1>'
                    "<h2>Crawler status</h2><p>Pages indexed: <b>%d</b> · Queued: <b>%d</b> · In progress: <b>%d</b> · Gave up: <b>%d</b></p>"
                    "<table><tr><th>Site</th><th>Pages</th></tr>%s</table>" % (st["pages"], st["queued"], st["busy"], st["dead"], rows))
            if u.path == "/submit":
                return self.render("Add a site – Gargle", self.submit_form(""))
            if u.path == "/api/search":
                total, res = index.search(q, page_size, (page - 1) * page_size, host)
                return self.send(200, json.dumps(dict(query=q, total=total, results=res)), "application/json")
            if u.path == "/api/stats":
                return self.send(200, json.dumps(index.stats()), "application/json")
            if u.path == "/healthz":
                return self.send(200, "ok", "text/plain")
            self.send(404, "not found", "text/plain")

    return H


def serve(index, host="127.0.0.1", port=8080, scope=None):
    srv = ThreadingHTTPServer((host, port), make_handler(index, scope=scope))
    print(f"Gargle listening on http://{host}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
