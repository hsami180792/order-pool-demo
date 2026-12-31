"""Finds open orders for knitwear, and the companies that win them, in official free records.

EU:  TED Search API          https://api.ted.europa.eu/v3/notices/search
UK:  Find a Tender (OCDS)    https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages
Company websites: public pages of recent winners, only where robots.txt allows it.
Web:  Brave Search API, only if the repository secret BRAVE_KEY is set.
No AI. Writes orders.json, which the website reads.
"""
import json, os, re, time, html, urllib.robotparser, datetime as dt, urllib.request, urllib.error, urllib.parse, pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "orders.json"
TODAY = dt.date.today()
CPV = {"18331000": "tshirt", "18330000": "tshirt", "18333000": "polo", "18235300": "sweat"}
WORDS = {"polo": r"\bpolo", "tshirt": r"\bt[- ]?shirt", "sweat": r"sweat ?shirt|\bhood(ie|ed)"}
CERT = {"OEKO-TEX": r"oeko[- ]?tex", "GOTS": r"\bgots\b", "ISO 9001": r"iso ?9001", "BSCI": r"\bbsci\b", "Fair trade": r"fair[- ]?trade|fairer handel|faire[rn]? (handel|beschaffung)|\bilo\b"}
SPEC = {"polypropylene or polyester fabric": r"polipropilen|polypropyl|polypropen|poliester|poly[eé]ster|polyamid", "protective clothing certificate": r"\bdpi\b|\bppe\b|2016/425|\bpsa\b|\boopp?\b|\bepi\b|personal protective|en iso 20471|warnschutz|hi[- ]?vis|high[- ]visib", "flame-resistant fabric": r"flame|flamm|ignifug|ignífug|trudnopal|fire[- ]resist|multinorm", "technical fabric": r"funktion|function(al)? shirt|merino|membran|antistat|technical fabric|tessuto tecnico|techni(que|cké)"}
# Winners without a company form may be private persons, so they are left out.
FORM = re.compile(r"\b(gmbh|mbh|ag|kg|kgaa|ohg|ug|e\.?k|ltd|limited|llp|plc|inc|corp|s\.?r\.?l\.?s?|s\.?p\.?a|s\.?a\.?s\.?u?|s\.?a\.?r\.?l|s\.?a|s\.?l\.?u?|s\.?n\.?c|b\.?v|n\.?v|a\.?b|a/?s|aps|oyj?|sp\.? ?z ?o\.? ?o|s\.?r\.?o|a\.?s|d\.?o\.?o|d\.?d|kft|zrt|bt|e?ood|ad|uab|sia|oü|ou|lda|eurl|group|company)\b\.?", re.I)
C3 = dict(AUT="Austria", BEL="Belgium", BGR="Bulgaria", HRV="Croatia", CYP="Cyprus", CZE="Czechia", DNK="Denmark", EST="Estonia", FIN="Finland", FRA="France", DEU="Germany", GRC="Greece", HUN="Hungary", IRL="Ireland", ITA="Italy", LVA="Latvia", LTU="Lithuania", LUX="Luxembourg", MLT="Malta", NLD="Netherlands", POL="Poland", PRT="Portugal", ROU="Romania", SVK="Slovakia", SVN="Slovenia", ESP="Spain", SWE="Sweden", NOR="Norway", CHE="Switzerland", ISL="Iceland", GBR="United Kingdom", LIE="Liechtenstein")
log = []

def call(url, body=None):
    for go in range(4):
        req = urllib.request.Request(url, json.dumps(body).encode() if body else None, {"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "order-pool-demo"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r: return json.load(r)
        except urllib.error.HTTPError as e:
            text = e.read().decode("utf8", "replace")
            if e.code in (429, 503) and go < 3: time.sleep(min(int(e.headers.get("Retry-After") or 20), 120)); continue
            raise RuntimeError(f"{e.code} {text}")

def flat(v):
    if isinstance(v, dict): v = v.get("eng") or next(iter(v.values()), [])
    if v is None: return []
    return [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x).strip()]

def ted(kind, query, fields, extra):
    out, page = [], 1
    for x in list(extra):                      # keep only the optional fields TED accepts
        try: call("https://api.ted.europa.eu/v3/notices/search", {"query": query, "fields": ["publication-number", x], "limit": 1, "page": 1})
        except RuntimeError as e: extra.remove(x); log.append(f"TED has no field {x}")
    while page <= 8:
        d = call("https://api.ted.europa.eu/v3/notices/search", {"query": query, "fields": fields + extra, "limit": 250, "page": page})
        out += d.get("notices", [])
        if len(out) >= d.get("totalNoticeCount", 0) or not d.get("notices"): break
        page += 1
    log.append(f"TED {kind}: {len(out)} notices"); return out

def prods(codes, text):
    p = {CPV[c] for c in codes if c in CPV and c != "18330000"} | {k for k, w in WORDS.items() if re.search(w, text, re.I)}
    return sorted(p or ({"tshirt"} if "18330000" in codes else set()))
def pieces(t):
    m = [int(re.sub(r"\D", "", x)) for x in re.findall(r"(\d{1,3}(?:[.  ]\d{3})+|\d{3,7})\s*(?:pz|pezzi|szt|st[üu]ck|pieces|pcs|items|garments|magliette|capi|ks\b|kusů|unidades|prendas|vnt|бр|buc|polo|t-shirt)", t, re.I)]
    return max((x for x in m if 100 <= x <= 5_000_000), default=None)
def page(u, limit=400_000):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "order-pool-demo (+https://github.com/hsami180792/order-pool-demo)"}), timeout=12) as r:
        if "html" not in r.headers.get("Content-Type", ""): return "", u
        return r.read(limit).decode(r.headers.get_content_charset() or "utf8", "replace"), r.url
SUP = re.compile(r"supplier|sourcing|procurement|vendor|lieferant|fournisseur|fornitori|dostawc|dodavatel|furnizor|dobavlja|toimittaj|leverant|proveedor|supply chain", re.I)
def sites(win, old):
    known = {w["name"]: w.get("page") for w in old.get("winners", []) if "page" in w}; read = found = 0; t0 = time.time()
    for w in win:
        if not w["web"]: continue
        if w["name"] in known: w["page"] = known[w["name"]]; continue
        if read >= 60 or time.time() - t0 > 400: continue
        u = w["web"].strip(); u = u if u.startswith("http") else "https://" + u; read += 1; w["page"] = None
        try:
            b = urllib.parse.urlsplit(u); rp = urllib.robotparser.RobotFileParser(); rp.parse([])
            try: rp.parse(page(f"{b.scheme}://{b.netloc}/robots.txt")[0].splitlines())
            except Exception: pass
            if not rp.can_fetch("order-pool-demo", u): continue
            t, at = page(u); best = None
            for h, x in re.findall(r"<a[^>]+href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", t, re.I | re.S):
                x = html.unescape(re.sub(r"<[^>]+>|\s+", " ", x)).strip()
                full = urllib.parse.urljoin(at, h)
                if SUP.search(x + " " + h) and full.startswith("http") and len(x) < 80: best = dict(url=full, text=x or "Supplier page"); break
            w["page"] = best; found += bool(best); time.sleep(.3)
        except Exception: pass
    log.append(f"Company websites: {read} read, {found} have a supplier or sourcing page")
def brave(old):
    k = os.environ.get("BRAVE_KEY")
    if not k: log.append("Web search: off (no BRAVE_KEY secret)"); return []
    out = {}
    for q in ["looking for manufacturer polo shirts bulk order", "request for quotation t-shirts sweatshirts knitwear supplier 2027", "looking for new garment suppliers Bangladesh knitwear brand", "uniform supplier contract awarded polo shirts 2026", "become a supplier clothing brand knitwear factory application"]:
        try:
            req = urllib.request.Request("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode(dict(q=q, count=20, freshness="py")), headers={"X-Subscription-Token": k, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                for x in (json.load(r).get("web") or {}).get("results", []): out[x["url"]] = dict(title=re.sub(r"<[^>]+>", "", x.get("title", ""))[:160], text=re.sub(r"<[^>]+>", "", x.get("description", ""))[:300], url=x["url"], age=str(x.get("page_age") or "")[:10])
            time.sleep(1.2)
        except Exception as e: log.append(f"Web search failed: {type(e).__name__}"); break
    log.append(f"Web search: {len(out)} results"); return list(out.values()) or old.get("webResults", [])
def special(t): return [c for c, w in SPEC.items() if re.search(w, t, re.I)]
def certs(t): return [c for c, w in CERT.items() if re.search(w, t, re.I)]
def num(v):
    try: return round(float(v))
    except (TypeError, ValueError): return None
def key(n): return re.sub(r"[^\w]", "", FORM.sub("", n.lower()))

def uk(stage, days, budget):
    url = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages?" + urllib.parse.urlencode(dict(stages=stage, limit=100, updatedFrom=f"{TODAY - dt.timedelta(days=days)}T00:00:00"))
    seen, hits, t0 = 0, [], time.time()
    while url and time.time() - t0 < budget:
        d = call(url)
        for r in d.get("releases", []):
            seen += 1; t = r.get("tender") or {}
            codes = {str((c or {}).get("id")) for c in [t.get("classification")] + [a for i in t.get("items") or [] for a in [i.get("classification")] + (i.get("additionalClassifications") or [])]}
            text = f"{t.get('title', '')} {t.get('description', '')} " + " ".join(l.get("description") or "" for l in t.get("lots") or [])
            p = prods(codes, text); wear = any(c.startswith(("181", "182", "183", "3581")) for c in codes)
            if wear and not p and re.search(r"uniform|workwear|clothing", text, re.I): p = ["mixed"]
            if p and (wear or codes & set(CPV)): hits.append((r, t, p, text))
        url = (d.get("links") or {}).get("next")
    log.append(f"UK {stage}: {seen} releases read, {len(hits)} match{'' if not url else ' (time limit reached)'}"); return hits

def main():
    q = f"classification-cpv IN ({' '.join(CPV)}) AND "
    base = ["publication-number", "notice-title", "buyer-name", "buyer-country", "publication-date", "classification-cpv"]
    old = json.loads(OUT.read_text("utf8")) if OUT.exists() else {}
    orders, wins = {}, {}
    link = lambda n: f"https://ted.europa.eu/en/notice/-/detail/{n.get('publication-number', '')}"
    try:
        for n in ted("open orders", q + f"notice-type IN (cn-standard) AND deadline-receipt-tender-date-lot>={TODAY:%Y%m%d} SORT BY publication-date DESC", base + ["deadline-receipt-tender-date-lot"], ["description-lot", "description-proc", "estimated-value-lot", "estimated-value-cur-lot", "total-value", "quantity-lot"]):
            title = " ".join(flat(n.get("notice-title"))[:1]); desc = " ".join(flat(n.get("description-proc"))[:1] + flat(n.get("description-lot")))
            dl = sorted(x[:10] for x in flat(n.get("deadline-receipt-tender-date-lot")) if x[:10] >= TODAY.isoformat()); c = (flat(n.get("buyer-country")) or [""])[0]
            vals = [v for v in map(num, flat(n.get("estimated-value-lot"))) if v and v >= 1000]
            if dl: orders[link(n)] = dict(title=title[:200], buyer=" ".join(flat(n.get("buyer-name"))[:1])[:120], country=C3.get(c, c), products=prods(flat(n.get("classification-cpv")), title + " " + desc), deadline=dl[0], date=str(n.get("publication-date", ""))[:10], value=sum(vals) or None, currency=(flat(n.get("estimated-value-cur-lot")) or [""])[0], text=desc[:500], pieces=pieces(title + " " + desc), certs=certs(desc), special=special(title + " " + desc), source="EU TED", url=link(n))
    except Exception as e: log.append(f"TED orders failed: {str(e)[:600]}")
    try:
        for r, t, p, text in uk("tender", 75, 600):
            dl = str((t.get("tenderPeriod") or {}).get("endDate") or "")[:10]; u = f"https://www.find-tender.service.gov.uk/Notice/{r.get('id', '')}"; v = t.get("value") or {}
            if dl >= TODAY.isoformat(): orders[u] = dict(title=(t.get("title") or "")[:200], buyer=((r.get("buyer") or {}).get("name") or "")[:120], country="United Kingdom", products=p, deadline=dl, date=str(r.get("date", ""))[:10], value=num(v.get("amount")), currency=v.get("currency") or "", text=(t.get("description") or "")[:500], pieces=pieces(text), certs=certs(text), special=special(text), source="UK Find a Tender", url=u)
    except Exception as e: log.append(f"UK orders failed: {str(e)[:300]}")
    ukw = {(r["name"], r["url"]): r for r in old.get("ukWins", [])}; rows = []
    try:
        for n in ted("awards", q + f"notice-type IN (can-standard) AND publication-date>={TODAY - dt.timedelta(days=540):%Y%m%d} SORT BY publication-date DESC", base + ["winner-name", "winner-country"], ["winner-internet-address"]):
            title = " ".join(flat(n.get("notice-title"))[:1]); names, ct, web = flat(n.get("winner-name")), flat(n.get("winner-country")), flat(n.get("winner-internet-address"))
            for w in dict.fromkeys(names):
                i = names.index(w); c = ct[i] if len(ct) == len(names) else (ct[0] if len(set(ct)) == 1 else "")
                rows.append(dict(name=w, country=C3.get(c, c), products=prods(flat(n.get("classification-cpv")), title), date=str(n.get("publication-date", ""))[:10], title=title[:180], buyer=" ".join(flat(n.get("buyer-name"))[:1])[:120], web=web[0] if len(set(names)) == 1 and len(set(web)) == 1 else "", url=link(n)))
    except Exception as e: log.append(f"TED awards failed: {str(e)[:600]}")
    try:
        for r, t, p, text in uk("award", 10 if ukw else 100, 600):
            for s in r.get("parties") or []:
                if "supplier" in (s.get("roles") or []):
                    u = f"https://www.find-tender.service.gov.uk/Notice/{r.get('id', '')}"
                    ukw[(s.get("name", ""), u)] = dict(name=s.get("name", ""), country=(s.get("address") or {}).get("countryName") or "United Kingdom", products=p, date=str(r.get("date", ""))[:10], title=(t.get("title") or "")[:180], buyer=((r.get("buyer") or {}).get("name") or "")[:120], web=(s.get("details") or {}).get("url") or "", url=u)
    except Exception as e: log.append(f"UK awards failed: {str(e)[:300]}")
    lim = (TODAY - dt.timedelta(days=540)).isoformat(); keep = [r for r in ukw.values() if r["date"] >= lim]; drop = 0
    for r in sorted(rows + keep, key=lambda r: r["date"], reverse=True):
        k = key(r["name"])
        if len(k) < 3 or not r["products"]: continue
        if not FORM.search(r["name"]): drop += 1; continue
        w = wins.setdefault(k, {**r, "name": r["name"][:90], "products": [], "wins": 0, "_u": set()})
        if r["url"] in w["_u"]: continue
        w["_u"].add(r["url"]); w["wins"] += 1; w["products"] = sorted(set(w["products"]) | set(r["products"])); w["country"] = w["country"] or r["country"]; w["web"] = w["web"] or r["web"]
    win = sorted(wins.values(), key=lambda w: (-w["wins"], -len(w["products"]), w["name"]))
    for w in win: del w["_u"]
    log.append(f"{len(win)} winning companies; {drop} rows without a company form left out")
    one = {}                                   # a corrected notice replaces the earlier one
    for o in sorted(orders.values(), key=lambda o: (o["date"], o["deadline"])): one[(o["buyer"], re.sub(r"\W", "", o["title"].lower()))] = o
    O = sorted((o for o in one.values() if o["products"]), key=lambda o: o["deadline"])
    if not O: O = [o for o in old.get("orders", []) if o["deadline"] >= TODAY.isoformat()]
    if not win: win = old.get("winners", [])
    win = win[:400]; sites(win, old); web = brave(old)
    OUT.write_text(json.dumps(dict(updated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), log=log, orders=O, winners=win, ukWins=keep, webResults=web), ensure_ascii=False, indent=1), "utf8")
    print("\n".join(log))

main()
