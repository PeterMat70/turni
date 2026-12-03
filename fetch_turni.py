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
    r"|Pag(?:ina|\.)?\s*\d+\s*(?:di|/)\s*\d+", re.I)
DATA_UMC = re.compile(r"(?=\b\d{2}/\d{2}/\d{4}\s+\S)")
FASCIA = re.compile(r"(?:[MP]{1,2}|M[./]P)\.?")
NOME = re.compile(r"[A-ZÀ-Ý][A-ZÀ-Ý'’\-]*")
VIE = r"(?:Via|Viale|Piazza|Piazzale|Corso|Strada|Largo|Vicolo|Borgo|Contrada|Frazione|Localit[aà])"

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
            fascia = re.sub(r"[./]", "", parole[0]); parole = parole[1:]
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
                i -= 1; resto = parole[i] + " " + resto
        funz = " ".join(parole[:i])
        if not funz:
            print("  ATTENZIONE, riga senza nome:", rec[:90]); continue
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
        righe.append({"data": data, "fascia": fascia, "funzionario": funz, "tipologia": tip,
                      "localita": loc, "cliente": cliente.rstrip(" -").strip(), "indirizzo": ind})
    attese = len(re.findall(r"\b\d{2}/\d{2}/\d{4}\s+\S", t))
    if attese != len(righe):
        print("  ATTENZIONE: date trovate", attese, "- righe lette", len(righe))
    return righe


# ---------- PDF "Ispettori autorizzati" ----------
REC_IA = re.compile(
    r"(\d{3,})\s+(\d{2}/\d{2}/\d{4})\s+(.+?)\s+\(([A-Z0-9]+)\)\s+(.
