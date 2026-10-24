#!/usr/bin/env python3
"""Voert "Start vertalen" uit vanaf de wachtrijpagina (app ondertitels, subs.vanderend.eu).

Draait in de claude-code-container en wordt gestart vanuit compose. Kijkt elke
30 s via `docker exec ondertitels python /app/app.py opdracht` of er een
opdracht klaarstaat. Is dat zo, dan vertaalt hij de wachtrij aflevering voor
aflevering, elk in een eigen headless Claude Code-sessie (`claude -p "/vertaal
<pad>"`) op het abonnement van deze container. Een nieuwe sessie per aflevering
houdt de context klein, en tussen twee afleveringen kan hij stoppen.

Stopvoorwaarden (gekozen op de pagina): een aantal afleveringen, een tijdstip,
of "tot de limiet": dan wacht hij de 5-uurslimiet uit en stopt hij bij de
weeklimiet. Voortgang (blok x van y) leest hij uit werk/<naam>/.

  tools/runner.py           blijft draaien (zoals vanuit compose)
  tools/runner.py --eenmaal  verwerkt een klaarstaande opdracht en stopt dan
"""

import fcntl
import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta

PROJECT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WERK = os.path.join(PROJECT, "werk")
MEDIA = "/endflix/video"
APP = ["docker", "exec", "ondertitels", "python", "/app/app.py"]
MODEL = "sonnet"  # sturing; de skill vertaalt zelf ook met Sonnet-subagents
CLAUDE = ["claude", "--model", MODEL, "--permission-mode", "acceptEdits", "--output-format", "json",
          "--allowedTools", "Bash(tools/extract.sh:*)", "Bash(node tools/srt.js:*)", "Bash(ffprobe:*)",
          "Bash(ffmpeg:*)", "Bash(mkdir:*)", "Bash(find /endflix/video:*)", "Bash(ls:*)",
          "Agent", "Read", "Write", "Edit", "Glob", "Grep"]
MAX_FOUTEN_OP_RIJ = 3
OPDRACHT_TEKST = """/vertaal {pad}

Dit draait onbewaakt via tools/runner.py: stel geen vragen en wacht niet op bevestiging.
- Stap 1 en 2 heeft de runner al gedaan: werk/{naam}/ bevat en.srt en de blokken. Begin bij stap 3.
- Bevat werk/{naam}/ al vertaalde blokken (blok_NNN.nl.txt) van een eerdere poging, vertaal dan
  alleen de blokken die nog ontbreken.
- Elk Bash-commando apart, met de paden letterlijk tussen dubbele aanhalingstekens. Geen
  variabelen, cd, ;, &&, | of $?: zulke commando's worden hier zonder vraag geweigerd. Bestanden
  lezen (ook voor de steekproef) gaat met Read, niet met cat, awk of sed.
- Ruim werk/{naam}/ niet op; dat doet de runner.
- Eindig met één regel: RESULTAAT: gelukt | overgeslagen | mislukt - <korte reden>"""


def log(*a):
    print(datetime.now().strftime("%F %T"), *a, flush=True)


def app(*args):
    r = subprocess.run([*APP, *map(str, args)], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError(f"app {args[0]}: {r.stderr.strip() or r.stdout.strip()}")
    return r.stdout


def opdracht():
    return json.loads(app("opdracht") or "null")


def zet(**velden):
    app("opdracht-zet", *(f"{k}={'' if v is None else v}" for k, v in velden.items()))


def volgende(overslaan):
    for regel in app("volgende").splitlines():
        if "\t" not in regel:
            continue  # geen wachtrijregel (bijv. een logmelding van de app)
        id_, pad, *naam = regel.split("\t")
        if int(id_) not in overslaan:
            return int(id_), pad, (naam[0] if naam else pad)
    return None


def werkmap(pad):
    return os.path.join(WERK, os.path.splitext(os.path.basename(pad))[0])


def voortgang(pad):
    try:
        bestanden = os.listdir(werkmap(pad))
    except OSError:
        return "voorbereiden"
    blokken = [f for f in bestanden if re.fullmatch(r"blok_\d+\.txt", f)]
    klaar = [f for f in bestanden if re.fullmatch(r"blok_\d+\.nl\.txt", f)]
    return f"blok {len(klaar)} van {len(blokken)}" if blokken else "voorbereiden"


def heeft_nl(pad):
    return os.path.exists(os.path.splitext(os.path.join(MEDIA, pad))[0] + ".nl.srt")


def limiet(tekst):
    """None, of (soort, hervatten) met soort 'week' of 'sessie'."""
    if not re.search(r"(usage limit|hit your (?:\w+ )?limit|limit reached|limit will reset|rate.?limit)", tekst, re.I):
        return None
    soort = "week" if re.search(r"week", tekst, re.I) else "sessie"
    hervat = None
    m = re.search(r"\|(\d{10})\b", tekst)  # "Claude AI usage limit reached|1760000000"
    if m:
        hervat = datetime.fromtimestamp(int(m.group(1)))
    else:
        m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", tekst, re.I)
        if m:
            uur, minuut = int(m.group(1)) % 12 if m.group(3) else int(m.group(1)), int(m.group(2) or 0)
            if (m.group(3) or "").lower() == "pm":
                uur += 12
            hervat = datetime.now().replace(hour=uur % 24, minute=minuut, second=0, microsecond=0)
            if hervat <= datetime.now():
                hervat += timedelta(days=1)
    return soort, hervat or datetime.now() + timedelta(minutes=30)


def voorbereiden(pad):
    """Stap 1 en 2 van /vertaal (spoor eruit, opdelen) zonder shell, zodat tekens als & in de
    bestandsnaam de headless sessie niet in de weg zitten. Geeft None of (uitkomst, tekst)."""
    map_ = werkmap(pad)
    if os.path.isdir(map_) and any(re.fullmatch(r"blok_\d+\.txt", f) for f in os.listdir(map_)):
        return None  # eerdere poging, blokken staan er al
    en = os.path.join(map_, "en.srt")
    if not os.path.exists(en):
        r = subprocess.run(["tools/extract.sh", os.path.join(MEDIA, pad), en], cwd=PROJECT,
                           capture_output=True, text=True)
        if r.returncode in (2, 3):
            return "overgeslagen", r.stderr.strip()
        if r.returncode != 0:
            return "mislukt", f"extract.sh: {(r.stderr or r.stdout).strip()[-200:]}"
    r = subprocess.run(["node", "tools/srt.js", "split", en, map_], cwd=PROJECT,
                       capture_output=True, text=True)
    if r.returncode != 0:
        return "mislukt", f"srt.js split: {(r.stderr or r.stdout).strip()[-200:]}"
    return None


def vertaal(id_, pad, opd_id):
    """Eén aflevering. Geeft (uitkomst, tekst) met uitkomst gelukt/overgeslagen/mislukt/limiet."""
    if fout := voorbereiden(pad):
        return fout
    naam = os.path.splitext(os.path.basename(pad))[0]
    prompt = OPDRACHT_TEKST.format(pad=os.path.join(MEDIA, pad), naam=naam)
    proc = subprocess.Popen([*CLAUDE, "-p", prompt], cwd=PROJECT, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    uit = []
    lezer = threading.Thread(target=lambda: uit.extend(proc.stdout), daemon=True)
    lezer.start()
    while proc.poll() is None:
        try:
            zet(voortgang=voortgang(pad))
        except Exception as e:
            log("voortgang bijwerken mislukt:", e)
        time.sleep(15)
    lezer.join(timeout=10)
    tekst = "".join(uit)
    with open(os.path.join(WERK, "runner-laatste.json"), "w") as f:
        f.write(tekst)
    try:
        resultaat, _ = json.JSONDecoder().raw_decode(tekst[tekst.index("{"):])
        antwoord = resultaat.get("result") or ""
        fout = resultaat.get("is_error")
    except ValueError:
        antwoord, fout = tekst, proc.returncode != 0
    m = re.search(r"RESULTAAT:\s*(gelukt|overgeslagen|mislukt)\s*-?\s*(.*)", antwoord, re.I)
    if heeft_nl(pad):
        return "gelukt", (m.group(2) if m else "")
    if limiet(antwoord or tekst):
        return "limiet", antwoord or tekst
    if m and m.group(1).lower() == "overgeslagen":
        return "overgeslagen", m.group(2)
    return "mislukt", (m.group(2) if m else (antwoord or tekst)[-300:].strip()) or ("fout" if fout else "geen .nl.srt")


def voer_uit(o):
    modus, waarde = o["modus"], o["waarde"]
    gemaakt = datetime.fromisoformat(o["gemaakt"])
    eind = None
    if modus == "tijd":
        u, m = map(int, waarde.split(":"))
        eind = gemaakt.replace(hour=u, minute=m, second=0, microsecond=0)
        if eind <= gemaakt:
            eind += timedelta(days=1)
    gedaan, mislukt, fouten_op_rij, geprobeerd = o["gedaan"], o["mislukt"], 0, set()
    zet(status="bezig", melding="")
    log(f"opdracht {o['id']}: {modus} {waarde}")

    def gestopt_gevraagd():
        return opdracht()["status"] == "stoppen"

    while True:
        if gestopt_gevraagd():
            return zet(status="gestopt", item_id=None, voortgang=None, melding="gestopt op verzoek")
        if modus == "aantal" and gedaan >= int(waarde):
            return zet(status="klaar", item_id=None, voortgang=None, melding=f"{waarde} {'aflevering' if waarde == '1' else 'afleveringen'} gedaan")
        if eind and datetime.now() >= eind:
            return zet(status="klaar", item_id=None, voortgang=None, melding=f"tijd ({waarde}) bereikt")
        item = volgende(geprobeerd)
        if not item:
            return zet(status="klaar", item_id=None, voortgang=None, melding="wachtrij leeg")
        id_, pad, naam = item
        log("start", naam)
        zet(item_id=id_, voortgang="voorbereiden", melding="")
        uitkomst, tekst = vertaal(id_, pad, o["id"])
        log("uitkomst", uitkomst, tekst[:200].replace("\n", " "))

        if uitkomst == "limiet":
            soort, hervat = limiet(tekst)
            if modus != "limiet" or soort == "week":
                return zet(status="gestopt", item_id=None, voortgang=None,
                           melding=f"{'weeklimiet' if soort == 'week' else 'limiet'} bereikt")
            zet(status="pauze", item_id=None, voortgang=None, melding=f"limiet, verder om {hervat:%H:%M}")
            while datetime.now() < hervat + timedelta(minutes=2):
                time.sleep(30)
                if gestopt_gevraagd():
                    return zet(status="gestopt", melding="gestopt op verzoek")
            zet(status="bezig", melding="")
            continue  # dezelfde aflevering opnieuw (nog niet geprobeerd)

        geprobeerd.add(id_)
        if uitkomst in ("gelukt", "overgeslagen"):
            app("klaar", id_)
            if uitkomst == "gelukt":
                gedaan += 1
                subprocess.run(["rm", "-rf", "--", werkmap(pad)])
            fouten_op_rij = 0
        else:
            app("mislukt", id_, tekst[:200])
            mislukt += 1
            fouten_op_rij += 1
        zet(gedaan=gedaan, mislukt=mislukt, item_id=None, voortgang=None)
        if fouten_op_rij >= MAX_FOUTEN_OP_RIJ:
            return zet(status="fout", melding=f"{MAX_FOUTEN_OP_RIJ} keer achter elkaar mislukt: {tekst[:150]}")


def main():
    os.makedirs(WERK, exist_ok=True)
    slot = open(os.path.join(WERK, "runner.lock"), "w")
    try:
        fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        sys.exit("runner draait al")
    eenmaal = "--eenmaal" in sys.argv
    log("runner gestart")
    while True:
        try:
            o = opdracht()
            if o and o["status"] == "stoppen":
                zet(status="gestopt", item_id=None, voortgang=None, melding="gestopt (runner was herstart)")
            elif o and o["status"] in ("wacht", "bezig", "pauze"):  # bezig/pauze: na een herstart verder
                voer_uit(o)
                if eenmaal:
                    return
        except Exception as e:
            log("fout:", repr(e))
            try:
                zet(status="fout", item_id=None, voortgang=None, melding=str(e)[:200])
            except Exception:
                pass
        if eenmaal:
            return
        time.sleep(30)


if __name__ == "__main__":
    main()
