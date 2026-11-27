# DJ könyvtár konverter (VirtualDJ ⇄ Rekordbox ⇄ Serato)

Egyetlen fájl (`vdj2rekordbox.py`), külső csomag nélkül, Python 3.8+ kell hozzá (python.org).

## Mit csinál?

A VirtualDJ adatbázisából (`VirtualDJ_Database.xml`) és lejátszási listáiból `rekordbox.xml`-t készít, amit a Rekordbox hivatalosan be tud importálni. (A Rekordbox saját `master.db` fájlja titkosított és nem dokumentált, ezért azt szándékosan nem írjuk közvetlenül, mert könnyen tönkretenné a könyvtáradat.)

Forrás és cél is lehet bármelyik a három program közül (VirtualDJ, Rekordbox, Serato), tehát mind a hat irány működik. Az Engine DJ a Rekordboxon keresztül érhető el (lásd lent).

Átvitt adatok: előadó, cím, album, műfaj, év, megjegyzés, kiadó, remixer, BPM, hangnem (Camelot, Open Key és hagyományos jelölésből is), csillagos értékelés, lejátszásszám, hozzáadás dátuma, fix tempójú beatgrid, hot cue-k (A–H, névvel és színnel), mentett loopok, lejátszási listák és mappák (`.vdjfolder`, `.vdjplaylist`, `.m3u`, `.m3u8`).

## Használat

**Ablakos felület:** indítsd paraméter nélkül (`python vdj2rekordbox.py`, vagy dupla kattintás). Az adatbázist, ha az alap helyen van, magától megtalálja.

**Parancssor:**

```
python vdj2rekordbox.py -i "C:\Users\Te\Documents\VirtualDJ\VirtualDJ_Database.xml" ^
    -p "C:\Users\Te\Documents\VirtualDJ\Folders" -o rekordbox.xml
```

Kapcsolók:

| Kapcsoló | Jelentés |
|---|---|
| `-i` | VirtualDJ adatbázis (többször is megadható, pl. külső meghajtók adatbázisaihoz) |
| `-p` | lejátszási listák mappája (alapból `Documents/VirtualDJ/Folders`) |
| `-o` | kimeneti fájl |
| `-m ELŐTAG=ÚJ` | útvonal átírása, ha a zene más helyen lesz, pl. `-m "C:\Zene=/Volumes/Zene"` |
| `--skip-missing` | nem létező fájlok kihagyása |
| `--also-memory-cues` | a hot cue-kat memory cue-ként is felveszi (CDJ-n így látszanak a hot cue gombok nélkül is) |

## Importálás a Rekordboxba

1. Rekordbox → Beállítások (Preferences) → **Advanced → Database → rekordbox xml** → *Imported Library*: add meg a kapott `rekordbox.xml`-t.
2. A bal oldali fában megjelenik a **rekordbox xml** ág (ha nem, a Beállítások → View → Layout alatt kapcsold be).
3. Jobb klikk a számokon vagy a lejátszási listákon → **Import to Collection** / **Import Playlist**.

Érdemes előbb biztonsági mentést készíteni a Rekordbox könyvtárról (File → Library → Backup Library).

## Fontos tudnivalók

- A fájlok **nem másolódnak**: a zene ugyanazon az útvonalon kell legyen (vagy használd a `-m` kapcsolót).
- A VirtualDJ beatgridjéből csak a fix tempójú rács kerül át (egy BPM + kezdőpont). A változó tempójú (fluid) rácsot a Rekordbox újraelemzi.
- Streaming (Tidal, Beatport stb.) és `netsearch://` bejegyzések kimaradnak.
- Okos (szűrő alapú) mappák és üres listák kimaradnak.
- Automix pontok, script akciók, VDJ-effekt és remix pontok nem kerülnek át (nincs Rekordbox megfelelőjük).
- Loopoknál a VirtualDJ `Size` értékét másodpercnek vettem. Ez a hivatalos dokumentációból nem derül ki egyértelműen, ezért az első importnál érdemes egy mentett loopot ellenőrizni.
- A VirtualDJ-t zárd be konvertálás előtt, hogy az adatbázis fájl biztosan frissen legyen lemezre mentve.

---

## Serato

```
python vdj2rekordbox.py -i VirtualDJ_Database.xml -p Folders -t serato -o serato_export --write-serato-tags
```

(Az ablakos felületen a "Serato" célprogramot válaszd.)

**Mit készít:**
- `serato_export\_Serato_\Subcrates\*.crate`: a lejátszási listák és mappák crate-ként (a mappák `Szülő%%Gyerek.crate` néven, a szülők üres crate-ként).
- `--write-serato-tags` esetén a hot cue-k (1–8, névvel és színnel) és a beatgrid beíródnak az **MP3 fájlok ID3 címkéibe**. Csak MP3-nál működik, az egyéb formátumokat kihagyja.

**Biztonság:** minden módosított MP3-ról másolat készül az `eredeti_mp3_mentes` mappába (a `backup_manifest.tsv` mutatja, melyik fájl honnan való). Ha a fájlban már van Serato cue/beatgrid adat, a program alapból nem írja felül (`--overwrite-serato-tags` kapcsolóval igen).

**Használat:**
1. Zárd be a Seratót.
2. Másold a `_Serato_\Subcrates` mappa tartalmát a Serato saját `_Serato_\Subcrates` mappájába (Windowson alapból a `Zene\_Serato_`, külső meghajtónál a meghajtó gyökerében). Meglévő azonos nevű crate-et felülír.
3. Indítsd a Seratót. Ha a zenék nincsenek a könyvtárban, húzd be a mappájukat a Serato könyvtárába.

**Fontos, kipróbálatlan részek:** a Serato formátuma nem hivatalos, közösségi reverse engineering alapján írtam, és Seratóval itt nem tudtam kipróbálni. A kimenetet visszaolvastam és a zenei rész változatlansága ellenőrzött, de azt nem, hogy a Serato elfogadja-e. **Először 2-3 számról készült másolattal próbáld ki.** Nem kerülnek át: loopok, memory cue-k (Serato csak 8 hot cue-t használ), a változó tempójú beatgrid.

## Engine DJ

Az Engine DJ-hez szándékosan nem írok saját adatbázist: a gyártó a külső programok általi írást hivatalosan nem támogatja, és az Engine adatbázisát módosító külső eszköz sérülést okozhat. Ehelyett az **Engine DJ Desktop saját importját** érdemes használni, ami a gyártó leírása szerint közvetlenül tud importálni Rekordbox és Serato adatbázisból (zene, lejátszási listák, hot cue-k, loopok).

Javasolt útvonal: VirtualDJ → (ez a program) → Rekordbox XML → Rekordboxba importálás → Engine DJ Desktopban import a Rekordboxból. Az Engine DJ pontos menüpontjait nem tudtam ellenőrizni, azokat a program súgójában találod.

## Mentés és visszaállítás

**Minden futás előtt automatikus mentés készül**, kikapcsolni nem lehet. A mentések alapból a `Felhasználó\VDJ-Rekordbox-mentesek\<dátum_idő>` mappába kerülnek (a helyük állítható).

Mit ment a program:
- **Forrás:** a VirtualDJ adatbázis(ok) és a lejátszási listák fájljai. Ezeket a program csak olvassa, de lemásolja.
- **Cél:** minden fájl, amit a program felülír vagy létrehoz: a kimeneti `rekordbox.xml` (ha már létezett), a Serato crate-ek (a kimeneti mappában és a Serato mappában is), valamint az MP3 fájlok, amelyeknek a címkéjét módosítja.

Amit a program nem módosít, azt nem is menti: a Rekordbox és az Engine DJ saját adatbázisához nem nyúl (a Rekordbox csak a kapott XML-ből importál). Ha a Rekordbox könyvtáradról is biztonsági mentést szeretnél, használd a Rekordbox saját funkcióját (File → Library → Backup Library).

**Visszaállítás:**
- Ablakos felületen: *Visszaállítás mentésből…* gomb, kijelölöd a mentést, és megerősíted. Alapból csak a célfájlok állnak vissza: a felülírtak a régi tartalmukkal, a futás során újonnan létrehozottak törlődnek. A forrásfájlok (VirtualDJ) visszaállítása külön jelölőnégyzet, mert az felülírná a VirtualDJ azóta történt változásait.
- Parancssorból: `--list-backups` listázza a mentéseket, `--restore "<mentés mappa>"` visszaállít (`--restore-source` a forrásfájlokat is).

Visszaállítás előtt zárd be a VirtualDJ-t, a Seratót és a Rekordboxot. A mentések helyet foglalnak (az MP3 mentés teljes fájlmásolat), ezért a régieket időnként töröld.


---

## Minden irány: forrás és cél

Parancssorban `-s` a forrás, `-t` a cél (alap: `-s virtualdj -t rekordbox`). Az ablakos felületen a két sorban kell kiválasztani.

| Forrás (`-i`) | Mit adj meg |
|---|---|
| VirtualDJ | `VirtualDJ_Database.xml` (több is lehet), a listákhoz `-p Folders` |
| Rekordbox | a Rekordbox exportált XML-je (*File → Export Collection in xml format*) |
| Serato | a `_Serato_` mappa (vagy a mappa, amelyben van): a crate-ekből és az MP3 címkékből olvas |

| Cél (`-o`) | Mit kapsz |
|---|---|
| Rekordbox | egy XML fájl, amit a Rekordbox importál |
| Serato | mappa a crate-ekkel, opcionálisan MP3 címkeírással (lásd feljebb) |
| VirtualDJ | mappa (`VirtualDJ_Database.xml` + `Folders`). Ha a meglévő VirtualDJ mappát adod meg (pl. `Documents\VirtualDJ`), a program **összefésül**: a már szereplő számokat nem módosítja, csak az újakat adja hozzá. Azonos nevű lejátszási lista mellé `(import)` nevű kerül. |

Példák:

```
python vdj2rekordbox.py -s rekordbox -i rekordbox.xml -t virtualdj -o "C:\Users\Te\Documents\VirtualDJ"
python vdj2rekordbox.py -s serato -i "C:\Users\Te\Music" -t rekordbox -o rekordbox.xml
python vdj2rekordbox.py -s rekordbox -i rekordbox.xml -t serato -o serato_export --write-serato-tags
```

**Mi vihető át melyik irányban:**
- Ami mindenhol átmegy: számok, műfaj/év/kiadó stb., BPM, fix tempójú beatgrid, hot cue-k névvel és színnel, lejátszási listák és mappák.
- Serato forrásból a címkék, a BPM, a beatgrid és a hot cue-k csak **MP3** fájloknál olvashatók (a Serato máshová teszi az egyéb formátumok adatait). Nem MP3 fájloknál csak a crate-ek és a fájlnév kerül át.
- Serato forrásból nincs hossz (a Rekordbox/VirtualDJ újraelemzéskor kitölti), értékelés és lejátszásszám sem.
- Loopok és memory cue-k csak VirtualDJ ⇄ Rekordbox között mennek át, a Serato nem fogadja őket.
- A VirtualDJ-be írt lejátszási listák felépítése (`Folders` mappák, `.vdjfolder` fájlok) a program saját olvasójával egyező, de **VirtualDJ-ben itt nem tudtam kipróbálni**. Az első alkalommal érdemes külön mappába exportálni, megnézni, és csak utána a valódi VirtualDJ mappába.
- Az Engine DJ-t továbbra is a Rekordboxon keresztül érd el (lásd feljebb).

Az ellenőrzés mind a hat irányban hamis adatokkal történt: oda-vissza átalakítás után a BPM, az első ütés, a cue-k, a nevek és a listák egyeztek. Valódi VirtualDJ-vel, Rekordboxszal és Seratóval nem teszteltem.

## Névütközések és relatív útvonalak

- **Azonos nevű lejátszási listák/crate-ek** soha nem írják felül egymást: a második `(import)`, `(import 2)`…, illetve Seratónál ` (2)`, ` (3)`… utótagot kap. Ha egy crate-nek számai és almappái is vannak, a számok az azonos nevű szülő crate-ben maradnak.
- **M3U listák relatív útvonalai** a lista saját mappájához képest oldódnak fel (`..\House\szam.mp3` is).
- **Visszaállítás:** a program ellenőrzi a mentés `manifest.json` fájlját, és érvénytelen (nem abszolút útvonalú vagy a mentési mappán kívülre mutató) bejegyzést nem hajt végre.

## VirtualDJ adatbázis sajátosságai (valós, ~110 000 számos könyvtáron ellenőrizve)

- **Hiányzó címkék:** a VirtualDJ az adatbázisba csak a szerkesztett címkéket menti, a többit a fájlból olvassa. Ezért a program a hiányzó előadót, címet, albumot, műfajt, évet a **fájlok ID3 címkéiből** pótolja (MP3, ha a fájl elérhető), és ha ott sincs adat, a **fájlnévből** (`Előadó - Cím`). Kikapcsolható: `--no-file-tags`, `--no-filename-parse` (az ablakos felületen jelölőnégyzetek). A zenék meghajtójának a konvertáláskor csatlakoztatva kell lennie, hogy a címkék beolvashatók legyenek.
- **Cue a track elején:** a VirtualDJ az első cue-t gyakran picit negatív pozícióra teszi (pl. −0,015 mp). Ezeket a program 0-ra igazítja, így nem vesznek el.
- **Hossz:** ha az adatbázisban a hossz nyilvánvalóan hibás (10 mp alatti, de a fájlméret/bitráta nagyot mutat), a program a fájlméretből becsli. Ahol egyáltalán nincs hossz (nem elemzett számok), azt a Rekordbox számolja ki az első betöltéskor.
- **Nem átvitt adatok:** automix pontok és a "remix" jelölők (pl. "Break 1") nincsenek Rekordbox megfelelővel.
- **Memória:** a nagy adatbázisokat a program darabonként olvassa, 110 000 számnál kb. 370 MB-ot használ.
