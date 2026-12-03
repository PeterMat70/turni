"""Scarica i PDF dei turni (UMC Bologna), li legge e scrive docs/turni.json."""
import json, re, subprocess, sys, tempfile, datetime, os
from zoneinfo import ZoneInfo
from urllib.parse import urljoin, unquote
import requests
from bs4 import BeautifulSoup

LISTA = "https://www.ilportaledellautomobilista.it/gms/turni/19"   # pagina "Turni operativi"
UA = {"User-Agent": "Mozilla/5.0 (turni-app; uso personale)"}
INCLUDI_ISPETTORI = False  # True = aggiunge anche gli ispettori autorizzati (PDF "IA-...")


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
    r"|data\s+fascia\s+oraria\s+funzionario\s+tipologia\s+localit\S*\s+cliente\s+indirizzo"
    r"|\d{2}\.\d{2}\.\d{4}\s+\d{2}:\d{2}:\d{2}\s+GMT[+-]\d{2}:\d{2}"
    r"|\+\d+\s+esperiment\w*(?:\s+di\s+guida)?"
    r"|Pag(?:ina|\.)?\s*\d+\s*(?:di|/)\s*\d+",
    re.I,
)
DATA_UMC = re.compile(r"(?=\b\d{2}/\d{2}/\d{4}\s+\S)")
FASCIA = re.compile(r"(?:[MP]{1,2}|M[./]P)\.?")
NOME = re.compile(r"[A-ZÀ-Ý][A-ZÀ-Ý'’\-]*")
VIE = (
    r"(?:Via|Viale|Piazza|Piazzale|Corso|Strada|Largo|"
    r"Vicolo|Borgo|Contrada|Frazione|Localit[aà])"
)

def parse_umc(testo):
    t = HDR_UMC.sub(" ", testo)
    t = re.sub(r"(?m)^\s*L\s?\d\s*$", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    righe = []
    for rec in DATA_UMC.split(t):
        rec = rec.strip()
        m = re.match(r"(\d{2}/\d{2}/\d{4})\s+(.*)$", rec)
        if not m:
            continue
        data, resto = m.groups()
        parole = resto.split(" ")
        fascia = ""
        if parole and FASCIA.fullmatch(parole[0]):
            fascia = re.sub(r"[./]", "", parole[0])
            parole = parole[1:]
        i = 0
        while i < len(parole) and NOME.fullmatch(parole[i]):
            i += 1
        resto = " ".join(parole[i:])
        m2 = re.match(r"(.*?\(\d{4,}\))\s*(.*)$", resto)
        if m2 and not re.search(r"\([A-Z]{2}\)", m2.group(1)):
            tip, resto = m2.group(1), m2.group(2)
        else:
            tip = ""
            # senza tipologia un nome di citta' tutto maiuscolo puo' finire nel nome
            if i >= 3 and re.match(r"\([A-Z]{2}\)", resto):
                i -= 1
                resto = parole[i] + " " + resto
        funz = " ".join(parole[:i])
        if not funz:
            print("  ATTENZIONE, riga senza nome:", rec[:90])
            continue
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
        ind = re.sub(r",?\s*tel\.?_?\s*$", "", ind).strip()
        tip = re.sub(r"\s*\(\d{4,}\)\s*$", "", tip).strip()
        righe.append({
            "data": data,
            "fascia": fascia,
            "funzionario": funz,
            "tipologia": tip,
            "localita": loc,
            "cliente": cliente.rstrip(" -").strip(),
            "indirizzo": ind,
        })
    attese = len(re.findall(r"\b\d{2}/\d{2}/\d{4}\s+\S", t))
    if attese != len(righe):
        print("  ATTENZIONE: date trovate", attese, "- righe lette", len(righe))
    return righe


# ---------- PDF "Ispettori autorizzati" ----------
REC_IA = re.compile(
    r"(\d{3,})\s+(\d{2}/\d{2}/\d{4})\s+(.+?)\s+"
    r"\(([A-Z0-9]+)\)\s+(.+?)(?=\s\d{3,}\s+\d{2}/\d{2}/\d{4}\s|$)"
)

def parse_ia(testo):
    t = re.sub(r"ISPETTORI AUTORIZZATI.*?Sede operativa", " ", testo, flags=re.S | re.I)
    t = re.sub(r"\s+", " ", t).strip()
    righe = []
    for m in REC_IA.finditer(t):
        _, data, nome, _, sede = m.groups()
        sede = re.sub(r"\s*\([A-Z0-9]{3,6}\)\s*$", "", sede.strip())
        seg = [x.strip() for x in sede.split(" - ")]
        righe.append({
            "data": data,
            "fascia": "",
            "funzionario": nome.strip(),
            "tipologia": "Ispettore autorizzato",
            "localita": seg[-1] if len(seg) > 1 else "",
            "cliente": seg[0],
            "indirizzo": " - ".join(seg[1:-1]) if len(seg) > 2 else "",
        })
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


def nome_allegato(a):
    h = a.get("href", "").split("?")[0].split(";")[0]
    return unquote(h.rsplit("/", 1)[-1]).replace("$0020", " ")

def scegli_allegato(links):
    """Un solo file: quello. Piu' file: quello con AGG e il progressivo piu' alto
    (AGG senza numero vale 0); se nessuno ha AGG, il primo."""
    visti, lista = set(), []
    for a in links:
        n = nome_allegato(a)
        if n and n not in visti:
            visti.add(n)
            lista.append((n, a))
    if not lista:
        return None
    if len(lista) == 1:
        return lista[0]
    agg = []
    for pos, (n, a) in enumerate(lista):
        if re.search(r"AGG", n, re.I):
            m = re.search(r"AGG[\s_\-.]*(\d{1,3})(?!\d|[\-/.]\d)", n, re.I)
            agg.append((int(m.group(1)) if m else 0, pos, n, a))
    if agg:
        _, _, n, a = max(agg, key=lambda x: (x[0], x[1]))
        return n, a
    return lista[0]


def main():
    adesso = datetime.datetime.now(ZoneInfo("Europe/Rome"))
    oggi = adesso.date()
    wd = oggi.weekday()  # 0=Lun ... 4=Ven, 5=Sab, 6=Dom
    if wd == 4:
        offsets = (0, 1, 2, 3)   # Venerdi': Ven, Sab, (Dom), Lun
    elif wd == 5:
        offsets = (0, 1, 2)      # Sabato: Sab, (Dom), Lun
    elif wd == 6:
        offsets = (-1, 0, 1)     # Domenica: Sab, (Dom), Lun
    else:
        offsets = (0, 1)         # Lun-Gio: giorno corrente e successivo
    richiesti = {(oggi + datetime.timedelta(days=d)).strftime("%d/%m/%Y") for d in offsets}
    print("Giorni cercati:", ", ".join(sorted(richiesti)))

    s = requests.Session()
    s.headers.update(UA)
    soup = BeautifulSoup(s.get(LISTA, timeout=30).text, "html.parser")
    giorni, visti, pdf_trovati = {}, set(), 0
    for a in soup.find_all("a", href=re.compile(r"dettaglioturno/\d+/\d+")):
        data = a.get_text(strip=True)                      # es. 03/12/2026
        url = urljoin(LISTA, a["href"])
        if data not in richiesti or url in visti:
            continue
        visti.add(url)
        det = BeautifulSoup(s.get(url, timeout=30).text, "html.parser")
        scelto = scegli_allegato(det.find_all("a", string=re.compile("Scarica", re.I)))
        if not scelto:
            print(data, "- nessun PDF allegato")
            continue
        tutti = [nome_allegato(x) for x in det.find_all("a", string=re.compile("Scarica", re.I))]
        print(data, "- allegati:", ", ".join(dict.fromkeys(tutti)), "-> scelto:", scelto[0])
        link = scelto[1]
        pdf_trovati += 1
        pdf = s.get(urljoin(url, link["href"]), timeout=60)
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(pdf.content)
        righe = leggi_pdf(f.name)
        os.unlink(f.name)
        print(data, "-", len(righe), "righe")
        if righe:
            lista = giorni.setdefault(data, [])
            for r in righe:
                if r not in lista:
                    lista.append(r)

    if not any(giorni.values()):
        if pdf_trovati == 0:
            print("Nessun turno ancora pubblicato per i giorni cercati: nessuna modifica.")
            return
        raise SystemExit("PDF trovati ma nessuna riga letta: non sovrascrivo turni.json")

    try:
        with open("docs/turni.json", encoding="utf-8") as f:
            vecchi = json.load(f).get("giorni", {})
    except Exception:
        vecchi = {}
    for d in richiesti:                      # se un giorno non si e' riusciti a leggere, si tiene il vecchio
        if d not in giorni and vecchi.get(d):
            giorni[d] = vecchi[d]
    giorni = {d: giorni[d] for d in sorted(giorni, key=lambda x: x[6:] + x[3:5] + x[:2])}

    if giorni == vecchi:
        print("Nessuna variazione: turni.json resta invariato.")
        return

    out = {"aggiornato": adesso.isoformat(timespec="minutes"), "fonte": LISTA, "giorni": giorni}
    os.makedirs("docs", exist_ok=True)
    with open("docs/turni.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print("turni.json aggiornato.")

if __name__ == "__main__":
    main()
