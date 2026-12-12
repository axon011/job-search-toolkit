"""Bodyread: read the JD of every triage survivor, gate it, and log one verdict per URL.

Where the JD text comes from, first hit wins:
  1. the JD cache (`<data_dir>/jd-cache/<jobid>.txt`),
  2. the description column of a scan CSV (`--scan-csv`, or the `--csv` input itself) - Arbeitnow,
     the Bundesagentur API and JobSpy deliver the full text at scan time,
  3. a polite web fetch (skipped with `--offline`; needs the `web` extra).
A failed fetch is logged as FETCH-FAILED, never as a clean read.

On top of the gate (gate.check + the outlier pass) bodyread adds what only a live posting shows:
a CLOSED posting, the applicant count on the top card (lottery threshold), the JD language, the
exact posting already in the ledger, and ledger companies the JD text names when the feed had no
company name. Results are ordered by lane_rank and appended to the evaluated log.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from datetime import date
from pathlib import Path

from . import agency, evallog, gate, lane_rank, model_gate, outliers, repost
from .companies import normalize
from .filters import STUDENT, THESIS
from .store import Store
from .urls import jobid

csv.field_size_limit(2**31 - 1)

ORDER = {"GENERATE": 0, "REVIEW": 1, "BLOCK": 2, "CLOSED": 3, "FETCH-FAILED": 4}
APPLICANTS_RE = re.compile(r"(over\s+\d{3}|mehr als\s+\d{3}|\d{1,4})\s+(?:applicants|bewerbungen|bewerber:?innen|"
                           r"bewerber)", re.I)
AGE_RE = re.compile(r"(\d+)\s+(hour|day|week|month)s?\s+ago|vor\s+(\d+)\s+(stunde|tag|woche|monat)", re.I)
DE_WORDS = re.compile(r"\b(und|der|die|das|mit|f(?:ü|ue)r|wir|sie|nicht|eine[rn]?|bei|auf|oder|werden|deine?|"
                      r"ihre?)\b", re.I)
EN_WORDS = re.compile(r"\b(and|the|with|for|we|you|our|your|not|will|are|is|or|to|of)\b", re.I)
MIN_BODY = 600


# --- input parsing -------------------------------------------------------------------------------
def parse_triage_output(text: str) -> list[tuple[str, str, str]]:
    """[(url, company, title)] from the survivor block `jobkit triage` prints:

        - Acme GmbH | AI Engineer
            Berlin | 2026-01-05 | title-flag: ... | https://...
    """
    out, prev = [], None
    for line in text.splitlines():
        if line.startswith("- ") and " | " in line:
            c, _, t = line[2:].strip().partition(" | ")
            prev = (c.strip(), t.strip())
        elif prev and line.startswith("    ") and "http" in line:
            out.append((line.strip().split(" | ")[-1].strip(), prev[0], prev[1]))
            prev = None
    return out


def parse_csv(path: str | Path) -> list[dict]:
    rows = []
    with io.open(path, encoding="utf-8", errors="replace", newline="") as fh:
        for r in csv.DictReader(fh):
            low = {(k or "").strip().lower(): (v or "") for k, v in r.items()}
            u = (low.get("url") or low.get("job_url") or "").strip()
            if u.startswith("http"):
                rows.append({"url": u, "company": low.get("company", "").strip(),
                             "title": low.get("title", "").strip(), "description": low.get("description", "")})
    return rows


def signals(text: str) -> tuple[str, int | None, str]:
    """(language 'de'|'en', applicant count or None, age like '3d')."""
    lang = "de" if len(DE_WORDS.findall(text)) > len(EN_WORDS.findall(text)) else "en"
    m = APPLICANTS_RE.search(text)
    applicants = int(re.sub(r"\D", "", m.group(1))) if m else None
    a = AGE_RE.search(text)
    age = ""
    if a:
        n, unit = (a.group(1), a.group(2)) if a.group(1) else (a.group(3), a.group(4))
        age = f"{n}{unit[0].lower()}"
    return lang, applicants, age


# --- company name from the JD text ----------------------------------------------------------------
_CO_WORD = r"[A-ZÄÖÜ0-9][\w.&+'’-]*"
_SP = r"[ \t]+"  # names never span a line break
_CO_LABEL = re.compile(rf"^(?:company|unternehmen|arbeitgeber|employer)[ \t]*[:\-][ \t]*"
                       rf"({_CO_WORD}(?:{_SP}{_CO_WORD}){{0,4}})", re.M | re.I)
_CO_ABOUT = re.compile(rf"^\W*(?:[Aa]bout|[Üü]ber){_SP}({_CO_WORD}(?:{_SP}{_CO_WORD}){{0,3}})[ \t]*:?[ \t]*$", re.M)
_CO_LEGAL = re.compile(rf"\b({_CO_WORD}(?:{_SP}{_CO_WORD}){{0,3}}{_SP}(?:GmbH|AG|SE|KG|UG|Inc\.?|Ltd\.?|LLC|B\.V\.))"
                       r"(?:\s*&\s*Co\.?\s*KG)?\b")
_CO_AT = re.compile(rf"\bAt{_SP}({_CO_WORD}(?:{_SP}{_CO_WORD}){{0,2}}),\s+(?:we|our)\b")
_CO_STOP = {"us", "uns", "you", "the", "this", "our", "your", "role", "job", "team", "position", "company",
            "the role", "the team", "the job", "the position", "das team", "die rolle", "dich", "ihnen"}
# Capitalised words a sentence can open with before the name ("Join Acme GmbH", "Bei Acme GmbH").
_CO_LEAD_IN = {"join", "at", "about", "bei", "the", "die", "der", "das", "welcome", "with", "for", "über",
               "werde", "teil", "apply", "work", "we", "wir"}


def _trim_name(c: str) -> str:
    words = c.split()
    # A word ending in '.' that is not the last one closes a sentence: the name starts after it.
    cut = max((i + 1 for i, w in enumerate(words[:-1]) if w.endswith(".") and len(w) > 3), default=0)
    words = words[cut:]
    while len(words) > 1 and words[0].lower() in _CO_LEAD_IN:
        words = words[1:]
    return " ".join(words)


def company_from_text(text: str) -> str:
    """Best guess at the employer named in a JD body, or ''. Strongest evidence kind wins."""
    for pat in (_CO_LABEL, _CO_ABOUT, _CO_LEGAL, _CO_AT):
        seen: Counter = Counter()
        first: dict = {}
        for m in pat.finditer(text or ""):
            c = _trim_name(re.sub(r"\s+", " ", m.group(1)).strip(" .,:;-"))
            if 2 <= len(c) <= 60 and c.lower() not in _CO_STOP:
                seen[c] += 1
                first.setdefault(c, m.start())
        if seen:
            return sorted(seen, key=lambda c: (-seen[c], first[c]))[0]
    return ""


def ledger_mentions(text: str, dedup, max_age: int, limit: int = 3) -> list[tuple[str, str]]:
    """SOFT flags for recent ledger companies the JD text names (a one-word name must appear twice)."""
    if dedup is None:
        return []
    body = " " + re.sub(r"\s+", " ", re.sub(r"[^a-z0-9+&. ]+", " ", normalize(text))) + " "
    out, seen = [], set()
    for r in dedup.records:
        if r.status not in ("applied", "drafted", "rejected", "interviewed") or r.id in seen:
            continue
        age = dedup.age_days(r.rejected_date or r.date)
        if age is None or age > max_age:
            continue
        for key in r.aliases:
            if len(key) < 5 or key[0].isdigit() or dedup.is_agency(key):
                continue
            n = body.count(" " + key + " ")
            if n >= 2 or (n == 1 and " " in key):
                seen.add(r.id)
                out.append((f"JD text names a ledger company ({r.company[:40]}, #{r.id}, {r.status}, {age}d ago): "
                            "check it is not the employer", key[:60]))
                break
        if len(out) >= limit:
            break
    return out


# --- cache ---------------------------------------------------------------------------------------
def cache_path(settings, url: str) -> Path:
    return settings.jd_cache / (jobid(url) + ".txt")


def read_cache(path: Path) -> tuple[str, dict] | None:
    if not path.exists() or path.stat().st_size < 50:
        return None
    raw = path.read_text(encoding="utf-8", errors="replace")
    head, _, body = raw.partition("\n\n")
    meta = dict(re.findall(r"^# (\w+): (.*)$", head, re.M))
    return body, meta


def write_cache(path: Path, text: str, meta: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    keep = {k: v for k, v in meta.items() if k != "top" and v is not None}
    path.write_text("\n".join(f"# {k}: {v}" for k, v in keep.items()) + "\n\n" + text, encoding="utf-8")


def get_text(url: str, settings, body_hint: str = "", offline: bool = False, delay: float = 2.0,
             fetcher=None) -> tuple[str, dict, str]:
    """(text, meta, error). `fetcher(url, delay)` is injectable for tests."""
    path = cache_path(settings, url)
    cached = read_cache(path)
    if cached and (len(cached[0]) >= MIN_BODY or cached[1].get("closed") == "1"):
        return cached[0], cached[1], ""
    if body_hint and len(body_hint) >= MIN_BODY:
        meta = {"url": url, "source": "scan-csv"}
        write_cache(path, body_hint, meta)
        return body_hint, meta, ""
    if offline:
        return "", {}, "offline and not cached (no description in the scan row)"
    if fetcher is None:
        from .fetch import fetch_page as fetcher
    try:
        text, meta = fetcher(url, delay)
    except Exception as e:  # a failed fetch is a verdict, not a crash
        return "", {}, f"{type(e).__name__}: {str(e)[:90]}"
    _, applicants, age = signals(meta.get("top", ""))
    meta.update({"applicants": "" if applicants is None else str(applicants), "age": age,
                 "fetched": date.today().isoformat()})
    write_cache(path, text, meta)
    return text, meta, ""


def detect_track(title: str, text: str) -> str:
    if STUDENT.search(title or "") or THESIS.search(title or ""):
        return "student"
    if not (title or "").strip() and STUDENT.search((text or "")[:400]):
        return "student"
    return "fulltime"


def read_one(url: str, settings, dedup=None, patterns=None, company: str = "", title: str = "",
             body: str = "", offline: bool = False, delay: float = 2.0, fetcher=None, city: str = "",
             store=None, today: date | None = None, record: bool = True, complete=None) -> dict:
    text, meta, err = get_text(url, settings, body, offline, delay, fetcher)
    title = title or meta.get("title", "")
    company = "" if (company or "").strip().lower() in ("nan", "none") else (company or "")
    res = dict(url=url, title=title, company=company, lang="", applicants=None, age="", track="",
               hard=[], soft=[], outliers=[], company_src="feed" if company else "", cache="")
    if err:
        res.update(verdict="FETCH-FAILED", reason=err, evidence="")
        return res
    res["cache"] = str(cache_path(settings, url))
    if not company:
        company = company_from_text(text)
        res["company"] = company
        res["company_src"] = "jd-text" if company else "unknown"
    lang, _, _ = signals(text)
    m = re.search(r"\d+", str(meta.get("applicants") or ""))
    applicants = int(m.group()) if m else None
    track = detect_track(title, text)
    res.update(lang=lang, applicants=applicants, age=meta.get("age", ""), track=track)
    if meta.get("closed") == "1":
        res.update(verdict="CLOSED", reason="posting says it is no longer accepting applications", evidence="")
        return res
    g = gate.check(text, settings, company=company or None, title=title or None, track=track, dedup=dedup)
    hard, soft = list(g.hard), list(g.soft)
    if track not in settings.candidate["tracks"]:
        hard.insert(0, (f"{track} posting; your settings search {', '.join(settings.candidate['tracks'])}",
                        (title or "student role")[:60]))
    if dedup is not None:
        already = dedup.applied_url(url)
        if already:
            hard.insert(0, ("Already applied to this exact posting", already))
        elif company and title:
            st, note = dedup.posting_status(company, title)
            if st == "drop" and "same role" in note:
                hard.insert(0, ("Already applied: same role at this company", note[:80]))
        if res["company_src"] != "feed":
            soft = ledger_mentions(text, dedup, settings.dedup["mention_max_age_days"]) + soft
    if dedup is not None and company and dedup.is_agency(company):
        client = agency.find_client(text)
        if client:
            c_hard, c_soft = dedup._check_one(client)
            soft = [x for x in soft if not x[0].startswith("Agency posting: the end client is hidden")]
            soft.insert(0, (f"Agency posting: the text names the end client {client!r}; checked against the ledger",
                            client))
            hard.extend(c_hard)
            soft.extend(c_soft)
            res["client"] = client
    if store is not None and company and title:
        obs = repost.observe(store, company, title, city, text, today or date.today(), url=url, record=record)
        res["true_age_days"] = obs.true_age_days
        if obs.is_repost:
            soft.insert(0, (obs.note(), obs.previous_url or "repost"))
    if res["company_src"] == "unknown":
        soft.insert(0, ("Company unknown: dedup did not run; find the employer and run `jobkit dedup`", "?"))
    if applicants is not None and applicants >= settings.gate["lottery_applicants"]:
        hard.insert(0, (f"{applicants}+ applicants on the top card (lottery)", f"{applicants} applicants"))
    if lang == "de" and not hard:
        soft.append(("JD written in German: check whether German is the working language", "jd language: de"))
    flags = outliers.scan(text, patterns or [], company, title)
    res["outliers"] = flags
    gv = "BLOCK" if hard else "REVIEW" if soft else "GENERATE"
    verdict = outliers.suggest(gv, flags)
    if verdict != gv and flags:
        f = max(flags, key=lambda x: outliers.RANK[x["verdict"]])
        (hard if verdict == "BLOCK" else soft).insert(0, (f"outlier {f['id']}: {f['reason']}", f["hit"]))
    if settings.model_gate["enabled"] and verdict != "BLOCK":
        mg = model_gate.second_opinion(text, verdict, settings, track, complete=complete)
        res["model_calls"] = mg["calls"]
        if mg["verdict"] != verdict:
            verdict = mg["verdict"]
            (hard if verdict == "BLOCK" else soft).insert(0, (f"model gate: {mg['reason']}", mg["evidence"]))
    res.update(hard=hard, soft=soft, verdict=verdict)
    first = hard[0] if hard else soft[0] if soft else ("no gate fired", "")
    res["reason"], res["evidence"] = first[0], first[1]
    return res


def fmt_line(r: dict) -> str:
    ap = "" if r["applicants"] is None else f"{r['applicants']} appl."
    src = {"jd-text": "company read from jd text", "unknown": "company unknown"}.get(r.get("company_src"), "")
    meta = ", ".join(x for x in (r["lang"], r["age"], ap, src) if x)
    ev = f': "{r["evidence"]}"' if r["evidence"] else ""
    reason = r["reason"][:70].replace("|", "/")
    return (f"- {r['verdict']} ({reason}{ev}) {(r['company'] or '?')[:36]} | {r['title'][:80]} | "
            f"{r['url']} | {meta} | {r['track']}")


def run(items: list[dict], settings, dedup, label: str, offline: bool = False, delay: float = 2.0,
        dry_run: bool = False, fetcher=None, out=print, today: date | None = None, store=None,
        complete=None) -> list[dict]:
    patterns = outliers.load(settings.outliers_path)
    own_store = store is None and not offline
    if own_store:
        store = Store(settings.store_path)
    results = []
    for i, it in enumerate(items, 1):
        r = read_one(it["url"], settings, dedup, patterns, it.get("company", ""), it.get("title", ""),
                     it.get("description", ""), offline, delay, fetcher, city=it.get("location", ""),
                     store=store, today=today, record=not dry_run, complete=complete)
        results.append(r)
        out(f"  [{i}/{len(items)}] {r['verdict']:12} {(r['company'] or '?')[:24]:24} | {r['title'][:48]:48} | "
            f"{r['reason'][:50]}")
    if own_store:
        store.close()
    results.sort(key=lambda r: (ORDER[r["verdict"]], r["lang"] == "de", (r["company"] or "").lower()))
    rates = lane_rank.load_rates(settings, dedup.records if dedup else [])
    results = lane_rank.order(results, rates, settings, label=label)
    counts = Counter(r["verdict"] for r in results)
    out("=" * 80)
    out("VERDICTS: " + "  ".join(f"{k} {counts[k]}" for k in ORDER if counts[k]))
    out("=" * 80)
    for r in results:
        if r["verdict"] in ("GENERATE", "REVIEW"):
            out(fmt_line(r))
            if r.get("lane_note"):
                out(f"      {r['lane_note']}")
            for why, ev in r["soft"][:3]:
                out(f"      soft: {why[:80]} <- \"{ev}\"")
            out(f"      jd file: {r['cache']}")
    for r in results:
        if r["verdict"] == "BLOCK":
            out(f"   BLOCK {(r['company'] or '?')[:26]:26} | {r['title'][:44]:44} | {r['reason'][:50]}")
    for r in results:
        if r["verdict"] in ("CLOSED", "FETCH-FAILED"):
            out(f"   {r['verdict']:12} {r['url']}  {r['reason'][:60]}")
    if not dry_run and results:
        today = today or date.today()
        lines = ["", f"### {today.isoformat()} BODY-READ - {label}", ""] + [fmt_line(r) for r in results]
        evallog.append(settings.evaluated_log, lines)
        out(f"\nlogged {len(results)} verdict(s) to {settings.evaluated_log}")
    return results
