"""Search UI + JSON API (stdlib http.server; no external assets)."""
import html
import json
import os
import re
import time
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

PAGE = """<!doctype html><html lang=en><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>{title}</title>
<style>
:root{{color-scheme:light;--fg:#202124;--bg:#fff;--mut:#70757a;--acc:#1a0dab;--grn:#006621;--card:#fff;--ln:#dfe1e5}}
body{{margin:0;font:16px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg)}}
main{{max-width:46rem;margin:0 auto;padding:1.5rem 1rem}}
.home{{margin-top:22vh;text-align:center}}
h1{{margin:.2em 0;font-weight:500;letter-spacing:-.04em;font-family:'Product Sans','Trebuchet MS',Verdana,sans-serif}}h1.big{{font-size:5.5rem}}h1.sm{{font-size:1.9rem;margin:0 0 .8rem}}h1 a{{text-decoration:none}}.home form{{flex-direction:column;align-items:center}}.home input[type=search]{{width:100%;max-width:34rem;flex:none;box-sizing:border-box}}.bar{{display:flex;justify-content:center;gap:.7rem;margin-top:1.4rem}}.bar button{{background:#f8f9fa;color:#3c4043;border:1px solid #f8f9fa;border-radius:4px;padding:.6rem 1rem;font-size:.9rem}}.bar button:hover{{border-color:#dadce0;box-shadow:0 1px 1px rgba(0,0,0,.1)}}
form{{display:flex;gap:.5rem}}input[type=search]{{flex:1;padding:.8rem 1.3rem;font-size:1rem;border:1px solid var(--ln);
border-radius:2rem;background:var(--card);color:var(--fg)}}input[type=search]:hover,input[type=search]:focus{{box-shadow:0 1px 6px rgba(32,33,36,.28);border-color:transparent;outline:0}}button{{padding:.7rem 1.3rem;border:0;border-radius:2rem;background:#1a73e8;color:#fff;font-size:1rem;cursor:pointer}}
.r{{margin:1.4rem 0}}.r a.t{{font-size:1.15rem;color:var(--acc);text-decoration:none}}.r a.t:hover{{text-decoration:underline}}
.u{{color:var(--grn);font-size:.85rem;word-break:break-all}}.s{{margin:.2rem 0 0}}mark{{background:none;font-weight:700;color:inherit}}
.m{{color:var(--mut);font-size:.9rem}}nav a{{margin-right:1rem;color:var(--acc)}}footer a{{color:var(--mut)}}table{{border-collapse:collapse;width:100%}}td,th{{text-align:left;padding:.3rem .6rem;border-bottom:1px solid var(--ln)}}.f input[type=url]{{flex:1;padding:.7rem 1rem;border:1px solid var(--ln);border-radius:2rem;background:var(--card);color:var(--fg)}}footer{{color:var(--mut);font-size:.8rem;margin-top:3rem}}
</style><main class="{cls}">{body}<footer>Gargle · {npages} pages indexed · <a href=/status>Status</a> · <a href=/submit>Add a site</a></footer></main></html>"""

COLORS = ["#4285f4", "#ea4335", "#fbbc05", "#4285f4", "#34a853", "#ea4335"]


def logo(big=False):
    letters = "".join('<span style="color:%s">%s</span>' % (c, ch) for c, ch in zip(COLORS, "Gargle"))
    return '<h1 class="%s"><a href="/">%s</a></h1>' % ("big" if big else "sm", letters)


HOME_BUTTONS = ("<div class=bar><button>Gargle Search</button>"
                "<button formaction=/lucky>I'm Feeling Gurgly</button></div>")
BOX = ('<form action=/search><input type=search name=q value="{q}" placeholder="Search the lab" '
       'autofocus aria-label=Search><button>Search</button></form>')
BOX_HOME = ('<form action=/search><input type=search name=q placeholder="" autofocus aria-label=Search>'
            + HOME_BUTTONS + '</form>')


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
            return ('' + logo() + '<h2>Add a site</h2>'
                    "<p>Know a page Gargle is missing? Submit its address and it will be crawled soon.</p>"
                    '<form class=f method=post action=/submit><input type=url name=url required '
                    'placeholder="http://yoursite.beach/" aria-label="Page address"><button>Submit</button></form>'
                    + (f"<p>{msg}</p>" if msg else ""))

        def client_ip(self):
            if TRUST_PROXY and self.headers.get("X-Forwarded-For"):
                return self.headers["X-Forwarded-For"].split(",")[0].strip()
            return self.client_address[0]

        def do_HEAD(self):
            self.do_GET()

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
            if self.command != "HEAD":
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
                return self.render("Gargle", logo(True) + BOX_HOME, "home")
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
                return self.render(f"{q} – Gargle", '' + logo() + ''
                                   + BOX.format(q=html.escape(q, quote=True))
                                   + f'<p class=m>{total} result{"s" if total != 1 else ""}</p>' + items + f"<nav>{nav}</nav>")
            if u.path == "/lucky":
                # Not a 302: form-action 'self' blocks a form submission that redirects off-site.
                # A 200 page with a meta refresh is an ordinary navigation, so it is allowed.
                _, res = index.search(q, 1, 0, host)
                dest = res[0]["url"] if res else "/search?q=" + quote(q)
                d = html.escape(dest, quote=True)
                return self.send(200, '<!doctype html><meta charset=utf-8><title>Gargle</title>'
                                 '<meta http-equiv=refresh content="0;url=%s"><p>Taking you to '
                                 '<a href="%s">%s</a>…</p>' % (d, d, d))
            if u.path == "/status":
                st = index.stats()
                rows = "".join("<tr><td>%s</td><td>%d</td></tr>" % (html.escape(h["host"]), h["pages"])
                               for h in st["hosts"]) or "<tr><td colspan=2>Nothing indexed yet.</td></tr>"
                return self.render("Status – Gargle", '' + logo() + ''
                    "<h2>Crawler status</h2><p>Pages indexed: <b>%d</b> · To crawl now: <b>%d</b> · In progress: <b>%d</b> · Scheduled for re-crawl: <b>%d</b> · Gave up: <b>%d</b></p>"
                    "<table><tr><th>Site</th><th>Pages</th></tr>%s</table>" % (st["pages"], st["queued"], st["busy"], st["scheduled"], st["dead"], rows))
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
