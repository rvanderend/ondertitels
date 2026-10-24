# Ondertitels vertalen met Claude Code

Een [Claude Code](https://claude.com/claude-code)-skill die de Engelse
tekstondertitels uit MKV-bestanden haalt, naar het Nederlands vertaalt en als
`.nl.srt` naast de video zet. Plex, Jellyfin en VLC pakken die automatisch op.
De MKV zelf blijft onaangeroerd, tenzij je expliciet vraagt het spoor erin te
zetten.

## Vereisten

- Claude Code
- `ffmpeg` en `ffprobe`
- Node.js (voor `tools/srt.js`, geen npm-pakketten nodig)
- Optioneel `mkvmerge` (MKVToolNix), alleen om een spoor in de MKV te zetten

## Installatie

```bash
git clone https://github.com/rvanderend/ondertitels.git
cd ondertitels
```

Staan je video's niet in `/endflix/video`? Pas dan in `.claude/settings.json`
de map aan in `additionalDirectories` en in de regel
`Edit(//endflix/video/**/*.nl.srt)` (dubbele `/` = absoluut pad).

## Gebruik

Start Claude Code in de projectmap en geef een bestand of map op:

```
/vertaal /endflix/video/films/Voorbeeld (2024)/Voorbeeld (2024).mkv
/vertaal /endflix/video/series/Voorbeeld/Seizoen 01
```

Per film gebeurt dit:

1. `tools/extract.sh` haalt het Engelse tekstspoor eruit. Films die al een
   Nederlands spoor of `.nl.srt` hebben worden overgeslagen.
2. `tools/srt.js split` deelt de ondertitels op in blokken van 250.
3. Elk blok wordt parallel vertaald door een subagent op Sonnet.
4. `tools/srt.js merge` voegt alles samen en controleert dat elke ondertitel
   vertaald is en dat de tijdcodes gelijk blijven.
5. Het resultaat komt als `<film>.nl.srt` naast de MKV.

Alleen tekstondertitels (SRT/ASS) worden ondersteund. Beeldondertitels
(PGS/VobSub) worden gemeld en overgeslagen.

## Creditregel (optioneel)

Zet een regel tekst in `credit.txt` in de projectmap (staat in `.gitignore`),
bijvoorbeeld `<i>Vertaald door ...</i>`. `merge` voegt die dan als extra
ondertitel toe, 4 seconden aan het begin en 4 seconden na de laatste
ondertitel. Aan het begin staat hij in de stilte vóór de eerste ondertitel; is
daar geen ruimte, dan bovenin beeld (`{\an8}`) zodat hij de dialoog niet
bedekt. Voor bestaande bestanden:

```bash
node tools/srt.js credit "<film>.nl.srt"
```

Dit is veilig om vaker te draaien: staat de tekst er al in, dan gebeurt er niets.
