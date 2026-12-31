"""Finds open orders for knitwear, and the companies that win them, in official free records.

EU:  TED Search API          https://api.ted.europa.eu/v3/notices/search
UK:  Find a Tender (OCDS)    https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages
No key and no AI. Writes orders.json, which the website reads.
"""
import json, re, time, datetime as dt, urllib.request, urllib.error, urllib.parse, pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "orders.json"
TODAY = dt.date.today()
CPV = {"18331000": "tshirt", "18330000": "tshirt", "18333000": "polo", "18235300": "sweat"}
WORDS = {"polo": r"\bpolo", "tshirt": r"\bt[- ]?shirt", "sweat": r"sweat ?shirt|\bhood(ie|ed)"}
CERT = {"OEKO-TEX": r"oeko[- ]?tex", "GOTS": r"\bgots\b", "ISO 9001": r"iso ?9001", "BSCI": r"\bbsci\b", "Fair trade": r"fair[- ]?trade|fairer handel|faire[rn]? (handel|beschaffung)|\bilo\b"}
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
            p = prods(codes, text)
            if p and (codes & set(CPV) or any(c.startswith("18") for c in codes)): hits.append((r, t, p, text))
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
            vals = [v for v in map(num, flat(n.get("estimated-value-lot"))) if v]
            if dl: orders[link(n)] = dict(title=title[:200], buyer=" ".join(flat(n.get("buyer-name"))[:1])[:120], country=C3.get(c, c), products=prods(flat(n.get("classification-cpv")), title + " " + desc), deadline=dl[0], date=str(n.get("publication-date", ""))[:10], value=sum(vals) or None, currency=(flat(n.get("estimated-value-cur-lot")) or [""])[0], text=desc[:500], certs=certs(desc), source="EU TED", url=link(n))
    except Exception as e: log.append(f"TED orders failed: {str(e)[:600]}")
    try:
        for r, t, p, text in uk("tender", 75, 600):
            dl = str((t.get("tenderPeriod") or {}).get("endDate") or "")[:10]; u = f"https://www.find-tender.service.gov.uk/Notice/{r.get('id', '')}"; v = t.get("value") or {}
            if dl >= TODAY.isoformat(): orders[u] = dict(title=(t.get("title") or "")[:200], buyer=((r.get("buyer") or {}).get("name") or "")[:120], country="United Kingdom", products=p, deadline=dl, date=str(r.get("date", ""))[:10], value=num(v.get("amount")), currency=v.get("currency") or "", text=(t.get("description") or "")[:500], certs=certs(text), source="UK Find a Tender", url=u)
    except Exception as e: log.append(f"UK orders failed: {str(e)[:300]}")
    ukw = {(r["name"], r["url"]): r for r in old.get("ukWins", [])}; rows = []
    try:
        for n in ted("awards", q + f"notice-type IN (can-standard) AND publication-date>={TODAY - dt.timedelta(days=540):%Y%m%d} SORT BY publication-date DESC", base + ["winner-name", "winner-country"], ["winner-internet-address"]):
            title = " ".join(flat(n.get("notice-title"))[:1]); names, ct, web = flat(n.get("winner-name")), flat(n.get("winner-country")), flat(n.get("winner-internet-address"))
            for w in dict.fromkeys(names):
                i = names.index(w); c = ct[i] if len(ct) == len(names) else (ct[0] if len(set(ct)) == 1 else "")
                rows.append(dict(name=w, country=C3.get(c, c), products=prods(flat(n.get("classification-cpv")), title), date=str(n.get("publication-date", ""))[:10], title=title[:180], buyer=" ".join(flat(n.get("buyer-name"))[:1])[:120], web=web[i] if len(web) == len(names) else "", url=link(n)))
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
    O = sorted((o for o in orders.values() if o["products"]), key=lambda o: o["deadline"])
    if not O: O = [o for o in old.get("orders", []) if o["deadline"] >= TODAY.isoformat()]
    if not win: win = old.get("winners", [])
    OUT.write_text(json.dumps(dict(updated=dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), log=log, orders=O, winners=win[:400], ukWins=keep), ensure_ascii=False, indent=1), "utf8")
    print("\n".join(log))

main()
