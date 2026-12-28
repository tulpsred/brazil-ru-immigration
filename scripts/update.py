import csv, io, json, math, re, sys, unicodedata, zipfile, datetime, html
from html.parser import HTMLParser
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from pathlib import Path
from urllib.parse import urljoin
import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

PF = "https://" + "servicos.pf.gov.br/dadosabertos/SISMIGRA/"
UN = "https://" + "api.unhcr.org/population/v1/asylum-applications/"
OB = "https://" + "www.gov.br/mj/pt-br/assuntos/seus-direitos/migracoes/portal-de-imigracao-laboral/obmigra-1/microdados"
OUT = Path(__file__).resolve().parents[1] / "data" / "data.json"
MONTHS = "JAN FEV MAR ABR MAI JUN JUL AGO SET OUT NOV DEZ".split()

VALID_UF = set("AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO".split())

SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
})

def norm(s):
    return unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().upper().strip()

def get(url, **kw):
    r = SESSION.get(url, timeout=120, verify=False, **kw)
    r.raise_for_status()
    return r

def crawl(url, depth=0):
    html = get(url).text
    for h in re.findall(r"""href=["']([^"'?#]+)["']""", html, re.I):
        u = urljoin(url, h)
        if not u.startswith(url) or u == url: continue
        if u.endswith("/") and depth < 3: yield from crawl(u, depth + 1)
        elif u.lower().endswith((".csv", ".zip")): yield u

def period(text):
    t = norm(text)
    m = re.search(r"(20\d\d)[_\-. ]?(0[1-9]|1[0-2])(?!\d)", t)
    if m: return f"{m[1]}-{m[2]}"
    m = re.search(r"(?<!\d)(0[1-9]|1[0-2])[_\-. ]?(20\d\d)", t)
    if m: return f"{m[2]}-{m[1]}"
    y = re.search(r"20\d\d", t)
    for i, name in enumerate(MONTHS, 1):
        if y and re.search(rf"(?<![A-Z]){name}", t): return f"{y[0]}-{i:02d}"

def parse_int(val):
    s = re.sub(r"[^\d.,]", "", str(val or ""))
    if not s: return 0
    if "," in s and "." in s: s = s.replace(".", "").replace(",", ".")
    elif "," in s: s = s.replace(",", ".")
    return int(float(s))

def parse_pf(name, raw, months, states):
    try: text = raw.decode("utf-8-sig")
    except UnicodeDecodeError: text = raw.decode("latin-1")
    delim = max(";,\t|", key=text.split("\n", 1)[0].count)
    rows = csv.DictReader(io.StringIO(text), delimiter=delim)
    cols = {norm(c): c for c in rows.fieldnames or []}
    find = lambda *k: next((v for n, v in cols.items() if any(x in n for x in k)), None)
    country, uf = find("PAIS", "NACIONAL"), find("UF", "ESTADO")
    qty, year, month = find("QUANT", "QTD", "TOTAL"), find("ANO"), find("MES")
    if not country: return
    found = {}
    for r in rows:
        if not re.match(r"(RUSSIA|FEDERACAO RUSSA)", norm(r[country])): continue
        p = None
        if month:
            p = period(f"{r.get(year) or ''} {r[month]}") or period(r[month])
            if not p and year and str(r[month]).isdigit(): p = f"{r[year]}-{int(r[month]):02d}"
        p = p or period(name)
        if not p: return
        n = parse_int(r[qty]) if qty else 1
        found[p] = found.get(p, 0) + n
        if uf:
            st = str(r[uf]).strip().upper()
            if st in VALID_UF:
                states.setdefault(p, {})
                states[p][st] = states[p].get(st, 0) + n
    for p, n in found.items(): months[p] = n

def pf_data():
    urls = sorted(set(crawl(PF)))
    if not urls: raise RuntimeError(f"не найдено CSV/ZIP по ссылке {PF}")
    months, states = {}, {}
    for url in urls:
        raw = get(url).content
        if url.lower().endswith(".zip"):
            z = zipfile.ZipFile(io.BytesIO(raw))
            for n in z.namelist():
                if n.lower().endswith(".csv"): parse_pf(n, z.read(n), months, states)
        else: parse_pf(url.split("/")[-1], raw, months, states)
    if not months: raise RuntimeError("в файлах PF не найдено записей по России")
    last = max(months)
    last_states = states.get(last, {})
    uf = sorted(([k, v] for k, v in last_states.items() if v >= 5), key=lambda x: -x[1])
    return {"monthly": sorted(months.items(), reverse=True), "last": last, "latest_total": months[last], "states": uf}

def un_data():
    j = get(UN, params={"limit": 1000, "coo": "RUS", "coa": "BRA", "yearFrom": 1991, "yearTo": datetime.date.today().year}).json()
    years = {}
    for i in j.get("items", []): years[int(i["year"])] = years.get(int(i["year"]), 0) + int(i.get("applied") or 0)
    if not years: raise RuntimeError("UNHCR вернул пустой ответ")
    return {"yearly": sorted(years.items(), reverse=True)}


NAT_PAGE = (
    "https://www.gov.br/mj/pt-br/assuntos/seus-direitos/migracoes/"
    "portal-de-imigracao-laboral/obmigra-1/microdados/"
    "naturalizacoes/Naturalizacoes"
)

class NatLinkParser(HTMLParser):
    """Collect public SharePoint download links exposed by the official MJSP page."""
    def __init__(self):
        super().__init__()
        self.links = []
        self._href = None
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            attrs = dict(attrs)
            self._href = attrs.get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self._href:
            label = " ".join(" ".join(self._text).split())
            href = html.unescape(self._href)
            if "sharepoint.com" in href.lower():
                self.links.append((label, urljoin(NAT_PAGE, href)))
            self._href = None
            self._text = []


def nat_public_links():
    page = get(NAT_PAGE, headers={"Referer": "https://www.gov.br/"}).text
    parser = NatLinkParser()
    parser.feed(page)

    # The Naturalizações page lists the current monthly releases and annual
    # archives. Keep only links whose visible labels identify those releases.
    links = []
    seen = set()
    for label, url in parser.links:
        label_norm = norm(label)
        is_release = (
            re.search(r"\b20(?:24|25|26)\b", label_norm) is not None
            or any(month in label_norm for month in
                   ("JANEIRO", "FEVEREIRO", "MARCO", "ABRIL", "MAIO",
                    "JUNHO", "JULHO", "AGOSTO", "SETEMBRO", "OUTUBRO",
                    "NOVEMBRO", "DEZEMBRO"))
        )
        if is_release and url not in seen:
            seen.add(url)
            links.append((label, url))

    if not links:
        raise RuntimeError(
            "на официальной странице MJSP не найдены публичные ссылки "
            "на месячные/годовые выгрузки SharePoint"
        )
    return links


def sharepoint_download_url(url):
    parts = urlsplit(url)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["download"] = "1"
    return urlunsplit((
        parts.scheme, parts.netloc, parts.path,
        urlencode(query), parts.fragment
    ))


def csv_rows(raw):
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")

    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        first = text.splitlines()[0] if text.splitlines() else ""
        delimiter = max(";,\t|", key=first.count)

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    all_rows = list(reader)
    header_idx = None
    for i, row in enumerate(all_rows[:20]):
        normalized = [norm(c).replace(" ", "_") for c in row]
        if "PAIS_NATURALIDADE" in normalized:
            header_idx = i
            break
    if header_idx is None:
        return

    headers = [str(c).strip() for c in all_rows[header_idx]]
    for values in all_rows[header_idx + 1:]:
        if not values or not any(str(v).strip() for v in values):
            continue
        if len(values) < len(headers):
            values += [""] * (len(headers) - len(values))
        yield dict(zip(headers, values))


def xlsx_rows(raw):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise RuntimeError(
            "для чтения XLSX установите зависимость openpyxl"
        ) from exc

    wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
    try:
        for ws in wb.worksheets:
            rows = ws.iter_rows(values_only=True)
            buffered = []
            header = None
            for _ in range(20):
                try:
                    row = next(rows)
                except StopIteration:
                    break
                buffered.append(row)
                normalized = [norm(c or "").replace(" ", "_") for c in row]
                if "PAIS_NATURALIDADE" in normalized:
                    header = [str(c or "").strip() for c in row]
                    break
            if header is None:
                continue
            for values in rows:
                if not values or not any(v is not None and str(v).strip() for v in values):
                    continue
                vals = list(values)
                if len(vals) < len(header):
                    vals += [None] * (len(header) - len(vals))
                yield dict(zip(header, vals))
    finally:
        wb.close()


def approved_decision(row, cols):
    """Apply the MJSP rule: final outcome combines initial and appeal decisions."""
    initial_col = cols.get("TXT_TIPO_DECISAO")
    appeal_col = cols.get("TXT_DECISAO_RECURSO")

    def status(value):
        value = norm(value)
        if not value:
            return None
        # Test INDEFER before DEFER because the former contains the latter.
        if any(x in value for x in ("INDEFER", "NEGAD", "DENEG", "NAO CONCED")):
            return False
        if any(x in value for x in ("DEFER", "CONCED", "APROV")):
            return True
        return None

    # Older/reduced extracts can already contain only deferment rows. The
    # official layout defines ANO as "Ano de deferimento".
    if not initial_col and not appeal_col:
        return True

    initial = status(row.get(initial_col)) if initial_col else None
    appeal_value = row.get(appeal_col) if appeal_col else None
    appeal_text = norm(appeal_value)
    no_appeal = (
        not appeal_text
        or appeal_text in ("NAO SE APLICA", "SEM RECURSO", "NAO HOUVE RECURSO", "N/A", "NAN")
        or "SEM RECURSO" in appeal_text
    )
    appeal = None if no_appeal else status(appeal_value)

    if appeal is not None:
        return appeal
    if initial is not None:
        return initial
    return False


def add_nat_rows(rows, years, source_name):
    rows = iter(rows)
    try:
        first = next(rows)
    except StopIteration:
        return 0

    cols = {norm(k).replace(" ", "_"): k for k in first.keys()}
    country_col = cols.get("PAIS_NATURALIDADE")
    year_col = cols.get("ANO")
    if not country_col or not year_col:
        return 0

    decision_cols = {
        "TXT_TIPO_DECISAO": cols.get("TXT_TIPO_DECISAO"),
        "TXT_DECISAO_RECURSO": cols.get("TXT_DECISAO_RECURSO"),
    }
    count = 0

    def consume(row):
        nonlocal count
        country = norm(row.get(country_col, ""))
        if not any(token in country for token in
                   ("RUSSIA", "FEDERACAO RUSSA", "RUSSIAN FEDERATION")):
            return
        if not approved_decision(row, decision_cols):
            return

        raw_year = row.get(year_col)
        match = re.search(r"(?:19|20)\d{2}", str(raw_year or ""))
        if not match:
            try:
                y = int(float(raw_year))
                if 1900 <= y <= 2100:
                    match_year = y
                else:
                    return
            except (TypeError, ValueError):
                return
        else:
            match_year = int(match.group(0))

        qty_col = next((v for k, v in cols.items()
                        if k in ("QUANTIDADE", "QUANT", "QTD", "TOTAL")), None)
        qty = parse_int(row.get(qty_col)) if qty_col else 1
        if qty <= 0:
            qty = 1
        years[match_year] = years.get(match_year, 0) + qty
        count += qty

    consume(first)
    for row in rows:
        consume(row)
    return count


def process_nat_payload(raw, years, source_name, depth=0):
    if depth > 3:
        return 0
    bio = io.BytesIO(raw)

    if zipfile.is_zipfile(bio):
        bio.seek(0)
        with zipfile.ZipFile(bio) as archive:
            names = archive.namelist()
            # XLSX is also a ZIP container; distinguish it from a ZIP of data files.
            if "[Content_Types].xml" in names and any(n.startswith("xl/") for n in names):
                return add_nat_rows(xlsx_rows(raw), years, source_name)
            total = 0
            for name in names:
                lower = name.lower()
                if lower.endswith((".csv", ".xlsx", ".xlsm", ".zip")):
                    try:
                        total += process_nat_payload(
                            archive.read(name), years, name, depth + 1
                        )
                    except Exception as exc:
                        print("NAT: arquivo ignorado", name, repr(exc))
            return total

    if raw[:2] in (b"PK",):
        return 0

    if source_name.lower().endswith((".xlsx", ".xlsm")):
        return add_nat_rows(xlsx_rows(raw), years, source_name)

    return add_nat_rows(csv_rows(raw), years, source_name)



def load_historical_nat(years):
    """
    Optional, manually curated historical annual totals.
    File schema: year,count,measure,source,source_url,notes
    Only enter figures confirmed by an official response/publication.
    These rows are kept distinct from the 2024+ OBMigra microdata.
    """
    path = OUT.parent / "nat_historical.csv"
    if not path.exists():
        return [], []
    accepted, warnings = [], []
    with path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        required = {"year", "count", "measure", "source", "source_url"}
        if not required.issubset(set(reader.fieldnames or [])):
            return [], ["nat_historical.csv: неверная структура заголовков"]
        for row in reader:
            try:
                year = int(row["year"])
                count = int(row["count"])
                if year < 1900 or year > 2100 or count < 0:
                    raise ValueError("год или количество вне допустимого диапазона")
                measure = (row.get("measure") or "").strip()
                source = (row.get("source") or "").strip()
                source_url = (row.get("source_url") or "").strip()
                if measure != "birth_country_deferred_naturalizations":
                    raise ValueError(
                        "measure должен быть birth_country_deferred_naturalizations; "
                        "другие показатели (например, прежнее гражданство) нельзя смешивать в этом ряду"
                    )
                if not source or not source_url.startswith("http"):
                    raise ValueError("не заполнены источник/URL")
                if year in years:
                    warnings.append(
                        f"{year}: историческое значение пропущено — год уже есть в публичной базе"
                    )
                    continue
                years[year] = count
                accepted.append({
                    "year": year,
                    "count": count,
                    "measure": measure,
                    "source": source,
                    "source_url": source_url,
                    "notes": (row.get("notes") or "").strip()
                })
            except Exception as exc:
                warnings.append(f"строка {reader.line_num}: {exc}")
    return accepted, warnings

def nat_data():
    years = {}
    downloaded = []
    errors = []

    # SharePoint may redirect to Microsoft authentication. Treat that as a
    # source-availability problem, not as an empty naturalization series.
    try:
        links = nat_public_links()
    except Exception as exc:
        links = []
        errors.append(f"official page: {exc!r}")

    for label, share_url in links:
        try:
            url = sharepoint_download_url(share_url)
            response = get(
                url,
                headers={
                    "Referer": NAT_PAGE,
                    "Accept": "application/octet-stream,*/*",
                },
            )
            content_type = response.headers.get("Content-Type", "").lower()
            if "text/html" in content_type or "login.microsoftonline.com" in response.url:
                raise RuntimeError(
                    "instead of a data file, Microsoft authentication HTML was returned"
                )
            if not response.content:
                raise RuntimeError("empty response")

            before = sum(years.values())
            added = process_nat_payload(
                response.content, years, label or response.url
            )
            after = sum(years.values())
            if added or after > before:
                downloaded.append(label)
            else:
                errors.append(f"{label}: downloaded file but PAIS_NATURALIDADE rows were not found")
        except Exception as exc:
            errors.append(f"{label}: {exc!r}")

    public_years = dict(years)
    historical, historical_warnings = load_historical_nat(years)

    if not years:
        raise RuntimeError(
            "no usable Russian-born naturalization records were obtained from MJSP; "
            f"downloaded: {downloaded}; errors: {errors[:4]}"
        )

    return {
        "yearly": sorted(years.items(), reverse=True),
        "total": sum(years.values()),
        "source": "MJSP / OBMigra — Naturalizações (CG-PMIG)",
        "source_url": NAT_PAGE,
        "measure": "people naturalized, country of birth Russia (PAIS_NATURALIDADE)",
        "files": downloaded,
        "coverage_start": min(years),
        "coverage_end": max(years),
        "public_microdata_start": min(public_years) if public_years else None,
        "historical_supplement": historical,
        "historical_warnings": historical_warnings,
        "download_warnings": errors,
        "methodology_url": "https://www.gov.br/mj/pt-br/assuntos/seus-direitos/migracoes/portal-de-imigracao-laboral/obmigra-1/microdados/naturalizacoes/FichaMetodolgica_Naturalizaes.pdf",
    }

def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
    failed = []
    for key, fn in (("pf", pf_data), ("unhcr", un_data), ("nat", nat_data)):
        try:
            data[key] = {**fn(), "updated": str(datetime.date.today())}
            data["source_status"] = data.get("source_status", {})
            data["source_status"][key] = {
                "status": "ok", "checked": str(datetime.datetime.now(datetime.timezone.utc).isoformat())
            }
            if key == "nat":
                data.pop("nat_debug", None)
        except Exception as e:
            print("ПРЕДУПРЕЖДЕНИЕ", key, repr(e))
            # Keep the last known-good dataset untouched when a source fails.
            if key == "nat":
                data["source_status"] = data.get("source_status", {})
                data["source_status"]["nat"] = {
                    "status": "error", "checked": str(datetime.datetime.now(datetime.timezone.utc).isoformat()),
                    "message": str(e)[:700]
                }
            else:
                failed.append(key)
                data["source_status"] = data.get("source_status", {})
                data["source_status"][key] = {
                    "status": "error", "checked": str(datetime.datetime.now(datetime.timezone.utc).isoformat()),
                    "message": str(e)[:700]
                }
    data["project_metadata"] = {
        "updated_at_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "pipeline_version": "2.0",
        "note": "A source error never replaces the last successful dataset. Stock and flow measures remain separate."
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(1 if failed else 0)

if __name__ == "__main__":
    main()

