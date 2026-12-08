import argparse
import threading
import time
from urllib.parse import urlparse

from .crawler import Crawler, Scope, discover, names_for, read_hosts_file
from .index import Index
from .server import serve


def main():
    ap = argparse.ArgumentParser(prog="gargle", description="Search engine for sandboxed networks")
    ap.add_argument("--db", default="gargle.db")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def crawl_opts(p):
        p.add_argument("--allow", action="append", default=[],
                       help="allowed hostname, .suffix or CIDR (repeatable). Default: hosts of seeds")
        p.add_argument("--workers", type=int, default=8)
        p.add_argument("--max-depth", type=int, default=6)
        p.add_argument("--delay", type=float, default=1.0, help="seconds between requests to one host")
        p.add_argument("--recrawl-hours", type=float, default=24, help="0 = never re-fetch")
        p.add_argument("--ignore-robots", action="store_true")
        p.add_argument("--insecure-tls", action="store_true", help="accept self-signed certs (lab use)")

    c = sub.add_parser("crawl", help="crawl until the queue is empty, then exit")
    c.add_argument("seeds", nargs="*")
    crawl_opts(c)

    d = sub.add_parser("discover", help="scan CIDR ranges for web servers and queue them")
    d.add_argument("cidrs", nargs="+")
    d.add_argument("--ports", default="80,443,8000,8080,8443")

    r = sub.add_parser("run", help="daemon: crawl forever + re-crawl + serve the UI")
    r.add_argument("--seed", action="append", default=[])
    r.add_argument("--hosts-file", help="file of hostnames/URLs to crawl (one per line); re-read every 5 minutes")
    r.add_argument("--discover", action="append", default=[], help="CIDR to scan for web servers (repeatable)")
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8080)
    crawl_opts(r)

    s = sub.add_parser("serve", help="serve the search UI only")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8080)

    q = sub.add_parser("query", help="search from the command line")
    q.add_argument("terms", nargs="+")
    sub.add_parser("rank", help="recompute PageRank")
    sub.add_parser("stats", help="show index / queue stats")

    a = ap.parse_args()
    ix = Index(a.db)

    def build(a, seeds):
        allow = a.allow or [urlparse(u).hostname for u in seeds]
        if not allow:
            ap.error("give --allow (or seeds) so the crawler knows what it may touch")
        return Crawler(ix, Scope(allow), a.workers, a.max_depth, a.delay, a.recrawl_hours * 3600,
                       not a.ignore_robots, a.insecure_tls)

    if a.cmd == "crawl":
        ix.enqueue(a.seeds)
        build(a, a.seeds).run(until_idle=True)
        print(ix.stats())
    elif a.cmd == "discover":
        ix.enqueue(discover(a.cidrs, tuple(int(p) for p in a.ports.split(","))))
        print(ix.stats())
    elif a.cmd == "run":
        # Scope for discovered hosts: the CIDRs themselves plus any --allow entries.
        a.allow = a.allow + a.discover
        cr = build(a, a.seed)
        ix.enqueue(a.seed)

        def background():
            last_scan = 0
            while not cr.stop.is_set():
                if a.discover and time.time() - last_scan > 6 * 3600:
                    found = discover(a.discover, log=lambda *_: None)
                    ix.enqueue(found)
                    ix.enqueue(names_for(found, cr.scope))     # same servers, reached by name
                    last_scan = time.time()
                if a.hosts_file:
                    ix.enqueue(read_hosts_file(a.hosts_file))  # INSERT OR IGNORE: safe to repeat
                time.sleep(300)
                ix.compute_pagerank()

        threading.Thread(target=background, daemon=True).start()
        threading.Thread(target=serve, args=(ix, a.host, a.port, cr.scope), daemon=True).start()
        cr.run()
    elif a.cmd == "serve":
        serve(ix, a.host, a.port)
    elif a.cmd == "rank":
        ix.compute_pagerank()
    elif a.cmd == "stats":
        print(ix.stats())
    else:
        total, res = ix.search(" ".join(a.terms))
        print(f"{total} results")
        for r in res:
            print(f"- {r['title']}\n  {r['url']}\n  {r['snippet']}")


if __name__ == "__main__":
    main()
