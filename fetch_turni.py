"""Scarica i PDF dei turni (UMC Bologna), li legge e scrive docs/turni.json."""
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urljoin
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

LISTA = "https://www.ilportaledellautomobilista.it/gms/turni/19"   # pagina "Turni operativi"
UA = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/pdf,*/*;q=0.8",
    "Accept-Language": "it-IT,it;q=0.9",
    "Connection": "close",
}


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


def leggi_pdf(path):
    for nome, f in (("pypdf", testo_pypdf), ("pdftotext", testo_pdftotext)):
        t = f(path)
        if t.strip():
            if re.search(r"ISPETTORI AUTORIZZATI", t, re.I):
                print("  saltato (ispettori autorizzati)")
                return []
            righe = parse_umc(t)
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


def scarica_giorno(s, data_str, urls, giorni):
    """Scarica e legge i PDF associati a una singola data. Restituisce il numero di PDF trovati."""
    trovati = 0
    for url in urls:
        time.sleep(1)
        try:
            r_det = s.get(url, headers={"Referer": LISTA}, timeout=30)
            r_det.raise_for_status()
        except Exception as e:
            print(data_str, "- errore apertura pagina dettaglio:", e)
            continue

        det = BeautifulSoup(r_det.text, "html.parser")
        links = det.find_all("a", string=re.compile("Scarica", re.I))
        scelto = scegli_allegato(links)
        if not scelto:
            print(data_str, "- nessun PDF allegato")
            continue
        if re.match(r"IA[\s_\-]", scelto[0], re.I):
            print(data_str, "- saltato (file IA escluso):", scelto[0])
            continue

        tutti = [nome_allegato(x) for x in links]
        print(data_str, "- allegati:", ", ".join(dict.fromkeys(tutti)), "-> scelto:", scelto[0])
        link = scelto[1]
        trovati += 1

        time.sleep(2)
        try:
            pdf = s.get(urljoin(url, link["href"]), headers={"Referer": url}, timeout=60)
            pdf.raise_for_status()
        except Exception as e:
            print(data_str, "- errore download PDF:", e)
            continue

        if not pdf.content.startswith(b"%PDF"):
            print(data_str, "- risposta non valida (non e' un PDF):", scelto[0])
            continue

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(pdf.content)
            tmp_path = f.name
        try:
            righe = leggi_pdf(tmp_path)
        finally:
            if os.path.exists(tmp_path):
                os.unlink(tmp_path)

        print(data_str, "-", len(righe), "righe")
        if righe:
            lista = giorni.setdefault(data_str, [])
            for r in righe:
                if r not in lista:
                    lista.append(r)
    return trovati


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

    richiesti_dates = {oggi + datetime.timedelta(days=d) for d in offsets}
    ultimo = max(richiesti_dates)
    print("Giorni cercati (base):", ", ".join(d.strftime("%d/%m/%Y") for d in sorted(richiesti_dates)))

    retry = Retry(total=3, backoff_factor=1.5, status_forcelist=(500, 502, 503, 504))
    adapter = HTTPAdapter(max_retries=retry)
    s = requests.Session()
    s.mount("https://", adapter)
    s.mount("http://", adapter)
    s.headers.update(UA)

    r_lista = s.get(LISTA, timeout=30)
    r_lista.raise_for_status()
    soup = BeautifulSoup(r_lista.text, "html.parser")

    # Raccoglie tutte le date disponibili sul portale
    disponibili = {}
    for a in soup.find_all("a", href=re.compile(r"dettaglioturno/\d+/\d+")):
        data_str = a.get_text(strip=True)
        try:
            d_obj = datetime.datetime.strptime(data_str, "%d/%m/%Y").date()
        except ValueError:
            continue
        url = urljoin(LISTA, a["href"])
        disponibili.setdefault(d_obj, [])
        if url not in disponibili[d_obj]:
            disponibili[d_obj].append(url)

    giorni, pdf_trovati = {}, 0
    for d_obj in sorted(richiesti_dates):
        if d_obj in disponibili:
            pdf_trovati += scarica_giorno(s, d_obj.strftime("%d/%m/%Y"), disponibili[d_obj], giorni)

    # Se l'ultimo giorno atteso manca (es. festivita' infrasettimanale o lunedi' festivo),
    # cerca la prima giornata utile successiva pubblicata sul portale
    if ultimo.strftime("%d/%m/%Y") not in giorni:
        for d_next in sorted(d for d in disponibili if d > ultimo):
            data_next = d_next.strftime("%d/%m/%Y")
            print("Giorno successivo mancante: provo prima data utile", data_next)
            pdf_trovati += scarica_giorno(s, data_next, disponibili[d_next], giorni)
            if data_next in giorni:
                richiesti_dates.add(d_next)
                break

    richiesti = {d.strftime("%d/%m/%Y") for d in richiesti_dates}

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
