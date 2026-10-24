# Ondertitels vertalen

Project om Engelse tekstondertitels uit MKV-bestanden naar het Nederlands te
vertalen. Werkwijze staat in de skill `/vertaal` (`.claude/skills/vertaal/SKILL.md`).

- Video's staan standaard in `/endflix/video` (aan te passen in
  `.claude/settings.json`, zie README).
- `tools/extract.sh` haalt het Engelse tekstspoor eruit (ffprobe/ffmpeg), of
  gebruikt een losse `<naam>.en.srt` naast de video als er geen spoor in zit.
- `tools/srt.js` deelt een SRT op in blokken en voegt de vertaling weer samen,
  met controle dat elke ondertitel vertaald is en de tijdcodes gelijk blijven.
- Tussenbestanden in `werk/` (staat niet in de video-map).
- `tools/runner.py` voert "Start vertalen" uit vanaf de wachtrijpagina (app
  `ondertitels` in de Docker-stack, subs.vanderend.eu): per aflevering een
  headless `claude -p "/vertaal <pad>"` op Sonnet, met stopvoorwaarde aantal,
  tijdstip of limiet. Log: `werk/runner.log`. Starten met de hand:
  `python3 tools/runner.py` (blijft draaien) of `--eenmaal`.

Uitgangspunten:
- Niet-destructief: standaard een `.nl.srt` naast de MKV. MKV's alleen
  aanpassen als de gebruiker daar expliciet om vraagt.
- Vertalen gebeurt door subagents op `sonnet`, niet in de hoofdsessie
  (lichtste model dat de kwaliteit haalt, scheelt tokens).
- Alleen tekstsporen (SRT/ASS). Beeldondertitels (PGS/VobSub) vallen buiten
  scope; meld ze en sla ze over.
