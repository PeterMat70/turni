"""Scarica i PDF dei turni dal portale, li legge e scrive docs/turni.json."""
import json, re, tempfile, datetime, os
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup
from parse_pdf import parse

LISTA = "https://www.ilportaledellautomobilista.it/gms/turni/19"   # pagina "Turni operativi"
UA = {"User-Agent": "Mozilla/5.0 (turni-app; uso personale)"}

def main():
    s = requests.Session(); s.headers.update(UA)
    soup = BeautifulSoup(s.get(LISTA, timeout=30).text, "html.parser")
    giorni = {}
        for a in soup.find_all("a", href=re.compile(r"dettaglioturno/\d+/\d+")):
        data = a.get_text(strip=True)                     # es. 30/11/2026
        if not re.fullmatch(r"\d{2}/\d{2}/\d{4}", data):
            continue
        det = BeautifulSoup(s.get(urljoin(LISTA, a["href"]), timeout=30).text, "html.parser")
        link = det.find("a", string=re.compile("Scarica", re.I))
        if not link:
            print("Nessun PDF per", data); continue
        pdf = s.get(urljoin(LISTA, link["href"]), timeout=60)
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(pdf.content)
        righe = parse(f.name); os.unlink(f.name)
        giorni[data] = righe
        print(data, len(righe), "righe")
    if not giorni:
        raise SystemExit("Nessun turno trovato: non sovrascrivo turni.json")
    out = {"aggiornato": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="minutes"),
           "fonte": LISTA, "giorni": giorni}
    os.makedirs("docs", exist_ok=True)
    with open("docs/turni.json", "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
