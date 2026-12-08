"""Multi-threaded, politeness-aware crawler with a persistent queue. Never leaves the allowlist."""
import hashlib
import ipaddress
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from urllib.parse import urldefrag, urljoin, urlparse

MAX_BYTES = 2_000_000
UA = "Gargle/0.2 (+lab-internal)"


class _Extract(HTMLParser):
    SKIP = {"script", "style", "noscript", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.title, self.text, self.links = "", [], []
        self._skip, self._in_title = 0, False
        self.noindex = self.nofollow = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "a" and a.get("href") and "nofollow" not in (a.get("rel") or ""):
            self.links.append(a["href"])
        elif tag == "meta" and (a.get("name") or "").lower() == "robots":
            c = (a.get("content") or "").lower()
            self.noindex |= "noindex" in c
            self.nofollow |= "nofollow" in c

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, d):
        if self._in_title:
            self.title += d
        elif not self._skip:
            self.text.append(d)


def parse_html(html):
    p = _Extract()
    p.feed(html)
    return " ".join(p.title.split()), " ".join(" ".join(p.text).split()), p.links, p.noindex, p.nofollow


class Scope:
    """Allowlist: hostnames (exact or '.suffix') and CIDR ranges (checked against resolved IP)."""

    def __init__(self, entries):
        self.hosts, self.nets = [], []
        for e in entries:
            try:
                self.nets.append(ipaddress.ip_network(e, strict=False))
            except ValueError:
                self.hosts.append(e.lower())

    def allows(self, url):
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        h = u.hostname.lower()
        if any(h == a or (a.startswith(".") and h.endswith(a)) for a in self.hosts):
            return True
        try:
            ip = ipaddress.ip_address(h)
        except ValueError:
            try:
                ip = ipaddress.ip_address(socket.gethostbyname(h))
            except OSError:
                return False
        return any(ip in n for n in self.nets)


class Crawler:
    def __init__(self, index, scope, workers=8, max_depth=6, delay=1.0, recrawl=86400,
                 respect_robots=True, insecure_tls=False, log=print):
        self.ix, self.scope, self.workers = index, scope, workers
        self.max_depth, self.delay, self.recrawl = max_depth, delay, recrawl
        self.respect_robots, self.log = respect_robots, log
        self.ctx = ssl._create_unverified_context() if insecure_tls else None
        self.stop = threading.Event()
        self._hostnext, self._robots, self._lock = {}, {}, threading.Lock()

    # politeness: one request per host per `delay` seconds, across all workers
    def _ready(self, host):
        with self._lock:
            now = time.time()
            if self._hostnext.get(host, 0) > now:
                return False
            self._hostnext[host] = now + max(self.delay, self._crawl_delay(host))
            return True

    def _crawl_delay(self, host):
        rp = self._robots.get(host)
        return (rp.crawl_delay(UA) or 0) if rp else 0

    def _open(self, url):
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
        return urllib.request.urlopen(req, timeout=8, context=self.ctx)

    def _robots_ok(self, url):
        if not self.respect_robots:
            return True
        o = urlparse(url)
        if o.netloc not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                with self._open(f"{o.scheme}://{o.netloc}/robots.txt") as r:
                    rp.parse(r.read(500_000).decode("utf-8", "replace").splitlines())
            except Exception:
                rp.parse([])
            self._robots[o.netloc] = rp
        return self._robots[o.netloc].can_fetch(UA, url)

    def fetch_one(self, url, depth):
        """Returns True if the URL was handled (success or permanent skip), False to retry later."""
        if not self.scope.allows(url) or not self._robots_ok(url):
            self.ix.remove(url)
            return True
        try:
            with self._open(url) as r:
                final = r.geturl()
                if not self.scope.allows(final):
                    self.log(f"offsite {url} -> {final}")
                    return True
                if "html" not in (r.headers.get("Content-Type") or ""):
                    return True
                html = r.read(MAX_BYTES).decode(r.headers.get_content_charset() or "utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                self.ix.remove(url)
                return True
            self.log(f"http {e.code} {url}")
            return False
        except (urllib.error.URLError, OSError, ValueError) as e:
            self.log(f"fail   {url} ({e})")
            return False
        title, text, links, noindex, nofollow = parse_html(html)
        h = hashlib.sha1(text.encode()).hexdigest()
        out = [] if nofollow else sorted({urldefrag(urljoin(final, l))[0] for l in links})
        out = [l for l in out if self.scope.allows(l)]
        if noindex:
            self.ix.remove(final)
        elif self.ix.get_hash(final) == h:
            self.ix.touch(final)
        else:
            self.ix.upsert(final, urlparse(final).netloc, title, text, h, out)
            self.log(f"index  d{depth} {final}  {title[:50]}")
        if depth < self.max_depth:
            self.ix.enqueue(out, depth + 1)
        return True

    def _worker(self):
        while not self.stop.is_set():
            job = self.ix.claim(self._ready)
            if not job:
                self.stop.wait(0.5)
                continue
            try:
                ok = self.fetch_one(*job)
            except Exception as e:                       # never let one bad page kill a worker
                self.log(f"error  {job[0]} ({e!r})")
                ok = False
            self.ix.finish(job[0], ok, self.recrawl)

    def run(self, until_idle=False):
        """Crawl until stopped (daemon) or until the queue drains (until_idle)."""
        with ThreadPoolExecutor(self.workers) as ex:
            for _ in range(self.workers):
                ex.submit(self._worker)
            try:
                while not self.stop.is_set():
                    time.sleep(1)
                    if until_idle and self.ix.pending() == 0:
                        break
            except KeyboardInterrupt:
                pass
            self.stop.set()
        self.ix.compute_pagerank()


def discover(cidrs, ports=(80, 443, 8000, 8080, 8443), timeout=0.6, threads=128, log=print):
    """TCP-probe CIDR ranges for web servers; returns seed URLs."""
    targets = []
    for c in cidrs:
        net = ipaddress.ip_network(c, strict=False)
        if net.num_addresses > 65536:
            raise ValueError(f"{c} is too large to scan (max /16)")
        targets += [(str(ip), p) for ip in net.hosts() for p in ports]

    def probe(t):
        ip, p = t
        with socket.socket() as s:
            s.settimeout(timeout)
            if s.connect_ex((ip, p)) == 0:
                return f"{'https' if p in (443, 8443) else 'http'}://{ip}:{p}/".replace(":80/", "/").replace(":443/", "/")

    with ThreadPoolExecutor(threads) as ex:
        found = [u for u in ex.map(probe, targets) if u]
    for u in found:
        log(f"found  {u}")
    return found


def names_for(urls, scope, log=print):
    """Reverse-DNS (PTR) each discovered http(s)://ip[:port]/ URL; return same-port URLs by hostname
    for names the crawler is allowed to touch. Sites served by name (virtual hosts) are only
    visible this way."""
    out = []
    for u in urls:
        o = urlparse(u)
        try:
            name = socket.gethostbyaddr(o.hostname)[0].rstrip(".").lower()
        except OSError:
            continue
        port = f":{o.port}" if o.port else ""
        cand = f"{o.scheme}://{name}{port}/"
        if name != o.hostname and scope.allows(cand):
            log(f"name   {u} -> {cand}")
            out.append(cand)
    return out


def read_hosts_file(path):
    """One hostname (or URL) per line; '#' starts a comment. Returns seed URLs."""
    out = []
    try:
        with open(path) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if line:
                    out.append(line if "://" in line else f"http://{line}/")
    except OSError:
        pass
    return out
