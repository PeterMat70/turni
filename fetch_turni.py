"""Scarica i PDF dei turni di oggi e domani (UMC Bologna), li legge e scrive docs/turni.json."""
import json, re, subprocess, sys, tempfile, datetime, os
from zoneinfo import ZoneInfo
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

LISTA = "https://www.ilportaledellautomobilista.it/gms/turni/19"   # pagina "Turni operativi"
UA = {"User-Agent": "Mozilla/5.0 (turni-app; uso personale)"}
INCLUDI_ISPETTORI = False   # True = aggiunge anche gli ispettori autorizzati (PDF "IA-...")


# ---------- lettura del testo dal PDF ----------
def testo_pypdf(path):
    try:
        import pypdf
    except ImportError:
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "pypdf"], check=False)
        try:
            import pypdf
        except ImportError:
            return ""
    try:
        return "\n".join((p.extract_text() or "") for p in pypdf.PdfReader(path).pages)
    except Exception as e:
        print("  pypdf:", e)
        return ""

def testo_pdftotext(path):
    try:
        r = subprocess.run(["pdftotext", "-raw", path, "-"], capture_output=True, text=True, timeout=120)
        return r.stdout
    except Exception as e:
        print("  pdftotext:", e)
        return ""


# ---------- PDF "Assegnazione turni" (funzionari) ----------
HDR_UMC = re.compile(
    r"Assegnazione turni"
    r"|Data:\s*dal\s*\d{2}/\d{2}/\d{4}\s*al\s*\d{2}/\d{2}/\d{4}"
    r"|data\s+fascia\s+oraria\s+funzionario\s+tipologia\s+localit\S*\s+cliente\s+indirizzo", re.I)
REC_UMC = re.compile(r"(?=\b\d{2}/\d{2}/\d{4}\s+[MP]{1,2}\.?\s)")
VIE = r"(?:Via|Viale|Piazza|Piazzale|Corso|Strada|Largo|Vicolo|Borgo|Contrada|Frazione|Localit[aà])"

def parse_umc(testo):
    t = HDR_UMC.sub(" ", testo)
    t = re.sub(r"Pag(?:ina|\.)?\s*\d+\s*(?:di|/)\s*\d+", " ", t, flags=re.I)
    t = re.sub(r"\s+", " ", t).strip()
    righe = []
    for rec in REC_UMC.split(t):
        m = re.match(r"(\d{2}/\d{2}/\d{4})\s+([MP]{1,2})\.?\s+(.*)$", rec.strip())
        if not m:
            if re.search(r"\d{2}/\d{2}/\d{4}", rec):
                print("  ATTENZIONE, record non riconosciuto:", rec[:90])
            continue
        data, fascia, resto = m.groups()
        parole = resto.split(" ")
        i = 0
        while i < len(parole) and re.fullmatch(r"[A-ZÀ-Ý'’\-]+", parole[i]):
            i += 1
        funz, resto = " ".join(parole[:i]), " ".join(parole[i:])
        m2 = re.match(r"(.*?\(\d{4,}\))\s*(.*)$", resto)
        if not funz or not m2:
            print("  ATTENZIONE, riga scartata:", rec[:90])
            continue
        tip, resto = m2.groups()
        m3 = re.search(r"(?:^|\s)([A-Z0-9]{4}) - ", resto)
        if m3:
            loc, cl_ind = resto[:m3.start()].strip(), resto[m3.start(1):].strip()
        else:
            loc, cl_ind = resto.strip(), ""
        m4 = re.search(r"\s" + VIE + r"\b", cl_ind, re.I)
        if m4:
            cliente, ind = cl_ind[:m4.start()].strip(), cl_ind[m4.start():].strip()
        else:
            cliente, ind = cl_ind, ""
        ind = re.sub(r",?\s*tel\.?\s*$", "", ind).strip()
        tip = re.sub(r"\s*\(\d{4,}\)\s*$", "", tip).strip()
        cliente = cliente.rstrip(" -").strip()
        righe.append({"data": data, "fascia": fascia, "funzionario": funz, "tipologia": tip,
                      "localita": loc, "cliente": cliente, "indirizzo": ind})
    attese = len(re.findall(r"\b\d{2}/\d{2}/\d{4}\s+[MP]{1,2}\.?\s+[A-ZÀ-Ý]", t))
    if attese != len(righe):
        print("  ATTENZIONE: righe attese", attese, "- lette", len(righe))
    return righe


# ---------- PDF "Ispettori autorizzati" ----------
REC_IA = re.compile(
    r"(\d{3,})\s+(\d{2}/\d{2}/\d{4})\s+(.+?)\s+\(([A-Z0-9]+)\)\s+(.+?)(?=\s\d{3,}\s+\d{2}/\d{2}/\d{4}\s|$)")

def parse_ia(testo):
    t = re.sub(r"ISPETTORI AUTORIZZATI.*?Sede operativa", " ", testo, flags=re.S | re.I)
    t = re.sub(r"\s+", " ", t).strip()
    righe = []
    for m in REC_IA.finditer(t):
        _, data, nome, _, sede = m.groups()
        sede = re.sub(r"\s*\([A-Z0-9]{3,6}\)\s*$", "", sede.strip())
        seg = [x.strip() for x in sede.split(" - ")]
        righe.append({"data": data, "fascia": "", "funzionario": nome.strip(),
                      "tipologia": "Ispettore autorizzato",
                      "localita": seg[-1] if len(seg) > 1 else "",
                      "cliente": seg[0],
                      "indirizzo": " - ".join(seg[1:-1]) if len(seg) > 2 else ""})
    return righe


def parse_testo(testo):
    if re.search(r"ISPETTORI AUTORIZZATI", testo, re.I):
        return parse_ia(testo) if INCLUDI_ISPETTORI else []
    return parse_umc(testo)

def leggi_pdf(path):
    for nome, f in (("pypdf", testo_pypdf), ("pdftotext", testo_pdftotext)):
        t = f(path)
        if t.strip():
            righe = parse_testo(t)
            if righe:
                print("  letto con", nome)
                return righe
    print("  testo non leggibile o nessuna riga: provo con l'OCR")
    try:
        from parse_pdf import parse
        return parse(path)
    except Exception as e:
        print("  OCR non riuscito:", e)
        return []


def main():
    adesso = datetime.datetime.now(ZoneInfo("Europe/Rome"))
    oggi = adesso.date()
    richiesti = {oggi.strftime("%d/%m/%Y"), (oggi + datetime.timedelta(days=1)).strftime("%d/%m/%Y")}
    print("Giorni cercati:", ", ".join(sorted(richiesti)))

    s = requests.Session(); s.headers.update(UA)
    soup = BeautifulSoup(s.get(LISTA, timeout=30).text, "html.parser")
    giorni, visti = {}, set()
    for a in soup.find_all("a", href=re.compile(r"dettaglioturno/\d+/\d+")):
        data = a.get_text(strip=True)                      # es. 03/12/2026
        url = urljoin(LISTA, a["href"])
        if data not in richiesti or url in visti:
            continue
        visti.add(url)
        det = BeautifulSoup(s.get(url, timeout=30).text, "html.parser")
        link = det.find("a", string=re.compile("Scarica", re.I))
        if not link:
            print(data, "- nessun PDF allegato"); continue
        pdf = s.get(urljoin(url, link["href"]), timeout=60)
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(pdf.content)
        righe = leggi_pdf(f.name); os.unlink(f.name)
        print(data, "-", len(righe), "righe")
        if righe:
            lista = giorni.setdefault(data, [])
            for r in righe:
                if r not in lista:
                    lista.append(r)

    if not any(giorni.values()):
        raise SystemExit("Nessuna riga letta per oggi o domani: non sovrascrivo turni.json")

    out = {"aggiornato": adesso.isoformat(timespec="minutes"), "fonte": LISTA, "giorni": giorni}
    os.makedirs("docs", exist_ok=True)
    with open("docs/turni.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
