#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
vdj2rekordbox - VirtualDJ adatbázis -> Pioneer Rekordbox XML konverter

Mit konvertál:
  * számok adatai (előadó, cím, album, műfaj, év, megjegyzés, kiadó, remixer ...)
  * BPM, hangnem (Camelot / Open Key / hagyományos jelölésből is), értékelés (csillagok)
  * beatgrid (fix tempójú)
  * hot cue-k (A-H), memory cue-k, mentett loopok, cue színek
  * lejátszási listák és mappák (.vdjfolder, .vdjplaylist, .m3u, .m3u8)

A kimenet egy rekordbox.xml, amit a Rekordbox hivatalosan be tud importálni
(a Rekordbox saját master.db adatbázisa titkosított, azt nem írjuk közvetlenül).

Csak Python 3.8+ standard könyvtárat használ. Paraméter nélkül indítva ablakos
felület nyílik, paraméterekkel parancssorból is használható.
"""

import argparse
import math
import ntpath
import posixpath
import datetime
import os
import re
import sys
import xml.etree.ElementTree as ET
from urllib.parse import quote, unquote

VERSION = "1.5"

# ----------------------------------------------------------------------------
# Segédfüggvények
# ----------------------------------------------------------------------------

AUDIO_KINDS = {
    ".mp3": "MP3 File", ".wav": "WAV File", ".flac": "FLAC File",
    ".m4a": "M4A File", ".aac": "AAC File", ".aif": "AIFF File",
    ".aiff": "AIFF File", ".ogg": "OGG File", ".wma": "WMA File",
    ".mp4": "MP4 File", ".alac": "ALAC File",
}

# Camelot -> Rekordbox hangnemnév
CAMELOT = {
    "1A": "G#m", "2A": "Ebm", "3A": "Bbm", "4A": "Fm", "5A": "Cm", "6A": "Gm",
    "7A": "Dm", "8A": "Am", "9A": "Em", "10A": "Bm", "11A": "F#m", "12A": "C#m",
    "1B": "B", "2B": "F#", "3B": "Db", "4B": "Ab", "5B": "Eb", "6B": "Bb",
    "7B": "F", "8B": "C", "9B": "G", "10B": "D", "11B": "A", "12B": "E",
}
# hangnevek egységesítése a Rekordbox írásmódjára
MAJOR_NORM = {"C#": "Db", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb", "Cb": "B"}
MINOR_NORM = {"Abm": "G#m", "Dbm": "C#m", "Gbm": "F#m", "A#m": "Bbm", "D#m": "Ebm"}

_INVALID_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def clean(s):
    """Érvénytelen XML karakterek eltávolítása."""
    if s is None:
        return ""
    return _INVALID_XML.sub("", str(s)).strip()


def to_float(x, default=None):
    try:
        f = float(str(x).replace(",", "."))
    except (TypeError, ValueError):
        return default
    return f if math.isfinite(f) else default


def to_int(x, default=None):
    f = to_float(x)
    if f is None:
        return default
    return int(round(f))


def normalize_key(raw):
    """VirtualDJ hangnem (Am / 8A / 1m / A#) -> Rekordbox 'Tonality'."""
    k = clean(raw)
    if not k:
        return ""
    m = re.fullmatch(r"(\d{1,2})\s*([ABab])", k)          # Camelot
    if m:
        return CAMELOT.get(f"{int(m.group(1))}{m.group(2).upper()}", "")
    m = re.fullmatch(r"(\d{1,2})\s*([dmDM])", k)           # Open Key
    if m:
        n = int(m.group(1))
        if 1 <= n <= 12:
            cam = ((n + 6) % 12) + 1
            return CAMELOT.get(f"{cam}{'B' if m.group(2).lower() == 'd' else 'A'}", "")
        return ""
    m = re.fullmatch(r"([A-Ga-g])([#b♯♭]?)\s*(m|min|minor|maj|major)?", k)
    if not m:
        return ""
    note = m.group(1).upper() + {"♯": "#", "♭": "b"}.get(m.group(2), m.group(2))
    minor = (m.group(3) or "").lower() in ("m", "min", "minor")
    if minor:
        name = note + "m"
        return MINOR_NORM.get(name, name)
    return MAJOR_NORM.get(note, note)


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    return AUDIO_KINDS.get(ext, (ext[1:].upper() + " File") if ext else "Audio File")


def is_virtual(path):
    """Streaming / netsearch / CD stb. - ezeket nem lehet átvinni."""
    p = path.strip()
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]+://", p) and not p.lower().startswith("file://"):
        return True
    return bool(re.match(r"^(netsearch|cdda|cd)\b", p, re.I)) and ("\\" not in p and "/" not in p)


def is_windows_path(p):
    return bool(re.match(r"^[A-Za-z]:[\\/]", p)) or p.startswith("\\\\")


def path_key(p):
    """Összehasonlításhoz használt egységes alak."""
    return p.replace("\\", "/").lower()


def resolve_path(p, db_path=None):
    """Relatív / meghajtó nélküli VirtualDJ útvonalak kiegészítése."""
    p = clean(p)
    if not p:
        return p
    if p.lower().startswith("file://"):
        p = uri_to_path(p)                     # %20, %C3%A9 stb. dekódolva
    if is_windows_path(p):
        return p
    if db_path:
        db_abs = os.path.abspath(db_path)
        drive = re.match(r"^([A-Za-z]:)", db_abs)
        vdj_dir = os.path.dirname(db_abs)
        root = os.path.dirname(vdj_dir) if os.path.basename(vdj_dir).lower() == "virtualdj" else vdj_dir
        if p.startswith("\\") and drive:
            return drive.group(1) + p
        if p.startswith("/"):
            cand = os.path.join(root, p.lstrip("/"))
            if root != "/" and not os.path.exists(p) and os.path.exists(cand):
                return cand
            return p
        if not drive and not os.path.isabs(p):
            return os.path.join(root, p)
        if drive and not p.startswith(("\\", "/")):
            return drive.group(1) + "\\" + p
    return p


def apply_path_map(p, mappings):
    pl = path_key(p)
    for src, dst in sorted(mappings, key=lambda m: -len(m[0].replace("\\", "/").rstrip("/"))):
        s = src.replace("\\", "/").rstrip("/")
        if pl == s.lower() or pl.startswith(s.lower() + "/"):
            rest = p.replace("\\", "/")[len(s):]
            new = dst.rstrip("\\/") + rest
            return new.replace("/", "\\") if is_windows_path(dst) else new
    return p


def to_location(p):
    """Útvonal -> Rekordbox 'file://localhost/...' URI."""
    q = p.replace("\\", "/")
    if q.startswith("//"):                         # UNC: \\szerver\megosztás
        return "file://localhost/" + quote(q.lstrip("/"), safe="/:@!$&'()*+,;=~")
    if not q.startswith("/"):
        q = "/" + q                                # C:/Zene -> /C:/Zene
    return "file://localhost" + quote(q, safe="/:@!$&'()*+,;=~")


def parse_xml(path):
    """XML beolvasás - hibatűrő (sérült karakterek, elveszett & jelek)."""
    try:
        return ET.parse(path).getroot()
    except ET.ParseError:
        with open(path, "rb") as fh:
            raw = fh.read()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
        text = text.lstrip("\ufeff")
        text = _INVALID_XML.sub("", text)
        text = re.sub(r"^\s*<\?xml[^>]*\?>", "", text)
        text = re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", text)
        return ET.fromstring(text)


def argb_to_rgb(v):
    c = to_int(v)
    if c is None or c <= 0:
        return None
    c &= 0xFFFFFFFF
    return ((c >> 16) & 255, (c >> 8) & 255, c & 255)


# ----------------------------------------------------------------------------
# VirtualDJ beolvasás
# ----------------------------------------------------------------------------

def bpm_from_vdj(value):
    """VDJ a tempót másodperc/ütésben tárolja (0.5 -> 120 BPM)."""
    v = to_float(value)
    if not v or v <= 0:
        return None
    bpm = 60.0 / v if v < 5 else v
    return bpm if 20 <= bpm <= 400 else None


def parse_song(song, db_path, opts, stats):
    raw_path = song.get("FilePath") or song.get("Path") or ""
    if not raw_path or is_virtual(raw_path):
        stats["virtual"] += 1
        return None
    path = resolve_path(raw_path, db_path)
    path = apply_path_map(path, opts["path_map"])
    if opts["skip_missing"] and not os.path.exists(path):
        stats["missing"] += 1
        return None

    tags = song.find("Tags")
    infos = song.find("Infos")
    scan = song.find("Scan")
    ta = tags.attrib if tags is not None else {}
    ia = infos.attrib if infos is not None else {}
    sa = scan.attrib if scan is not None else {}

    comment_el = song.find("Comment")
    comment = comment_el.text if comment_el is not None and comment_el.text else ta.get("Comment", "")

    bpm = bpm_from_vdj(sa.get("Bpm")) or bpm_from_vdj(ta.get("Bpm"))
    length = to_float(ia.get("SongLength"))
    fsize, kbps = to_float(song.get("FileSize")), to_float(ia.get("Bitrate"))
    if length is not None and length < 10 and fsize and kbps and kbps > 0:
        est = fsize * 8 / (kbps * 1000)             # a VirtualDJ néha hibás hosszt tárol
        if est > 60:
            length = est
            stats["fixed_length"] = stats.get("fixed_length", 0) + 1

    stars = to_int(ta.get("Stars") or ia.get("Stars"), 0) or 0
    rating = max(0, min(5, stars)) * 51

    added = ""
    fs = to_int(ia.get("FirstSeen"))
    if fs and fs > 0:
        try:
            added = datetime.datetime.fromtimestamp(fs).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            added = ""

    track = {
        "path": path,
        "Name": clean(ta.get("Title")) or os.path.splitext(os.path.basename(path.replace("\\", "/")))[0],
        "no_tags": not (ta.get("Title") or ta.get("Author")),
        "Artist": clean(ta.get("Author")),
        "Album": clean(ta.get("Album")),
        "Genre": clean(ta.get("Genre")),
        "Composer": clean(ta.get("Composer")),
        "Grouping": clean(ta.get("Grouping")),
        "Remixer": clean(ta.get("Remix")),
        "Label": clean(ta.get("Label")),
        "Year": clean(ta.get("Year")),
        "TrackNumber": clean(ta.get("TrackNumber")),
        "Comments": clean(comment),
        "Size": clean(song.get("FileSize")),
        "TotalTime": int(round(length)) if length else 0,
        "BitRate": clean(ia.get("Bitrate")),
        "PlayCount": clean(ia.get("PlayCount")),
        "DateAdded": added,
        "Rating": rating,
        "Tonality": normalize_key(ta.get("Key")) or normalize_key(sa.get("Key")),
        "bpm": bpm,
        "tempo": None,
        "marks": [],
    }

    # --- Beatgrid ---
    grid = None
    for poi in song.findall("Poi"):
        if (poi.get("Type") or "").lower() == "beatgrid":
            grid = to_float(poi.get("Pos"))
            break
    if bpm:
        period = 60.0 / bpm
        if grid is None:
            first = 0.0
        else:                                    # 0,5 ms tűrés: ne csússzon el egy teljes ütéssel lebegőpontos hiba miatt
            first = max(grid - math.floor((grid + 0.0005) / period) * period, 0.0)
        track["tempo"] = (round(first, 3), bpm)
    else:
        stats["no_bpm"] += 1

    # --- Cue-k, loopok ---
    seen_hot = set()
    for poi in song.findall("Poi"):
        typ = (poi.get("Type") or "").lower()
        if typ not in ("", "cue", "loop", "saved_loop", "savedloop"):
            continue                           # automix, action, remix, beatgrid ... kihagyva
        pos = to_float(poi.get("Pos"))
        if pos is None:
            continue
        if pos < 0:                              # a VirtualDJ az első cue-t gyakran picit negatívra teszi
            pos = 0.0
            stats["clamped_cues"] = stats.get("clamped_cues", 0) + 1
        num = to_int(poi.get("Num"), -1)
        name = clean(poi.get("Name"))
        rgb = argb_to_rgb(poi.get("Color"))
        is_loop = typ in ("loop", "saved_loop", "savedloop")
        end = None
        if is_loop:
            size = to_float(poi.get("Size"))
            if not size or size <= 0:
                stats["bad_loops"] += 1
                continue
            end = pos + size

        hot = None
        if 1 <= num <= 8 and num not in seen_hot:
            hot = num - 1
            seen_hot.add(num)
        if hot is None and num >= 1:
            stats["extra_cues"] += 1           # 9+. cue -> memory cue

        mark = {"Name": name, "Type": 4 if is_loop else 0, "Start": pos, "End": end,
                "Num": hot if hot is not None else -1, "rgb": rgb if hot is not None else None}
        track["marks"].append(mark)
        if hot is not None and opts["also_memory"]:
            track["marks"].append(dict(mark, Num=-1, rgb=None))
    return track


def merge_trees(a, b):
    """Két lejátszási lista-fa egyesítése (azonos nevű mappák összevonva)."""
    if a is None:
        return b
    if b is None:
        return a
    a["lists"].extend(b["lists"])
    for f in b["folders"]:
        mine = next((x for x in a["folders"] if x["name"] == f["name"]), None)
        if mine is None:
            a["folders"].append(f)
        else:
            merge_trees(mine, f)
    return a


def _iter_songs(path):
    """Memóriabarát beolvasás: egyszerre csak egy <Song> van a memóriában."""
    root = None
    for ev, el in ET.iterparse(path, events=("start", "end")):
        if ev == "start":
            if root is None:
                root = el
            continue
        if el.tag == "Song":
            yield el
            root.clear()


def fill_missing_tags(t, opts, stats):
    """A VirtualDJ csak a szerkesztett címkéket tárolja az adatbázisban, a többit a fájlból olvassa.
    Itt a hiányzó adatokat a fájl ID3 címkéiből (MP3), végső esetben a fájlnévből pótoljuk."""
    if not t.get("no_tags"):
        return
    if opts.get("file_tags") and t["path"].lower().endswith(".mp3") and os.path.isfile(t["path"]):
        try:
            parsed = read_id3_head(t["path"])
        except Exception:
            parsed = None
        if parsed and parsed != "unsupported":
            names = {b"TIT2": "Name", b"TPE1": "Artist", b"TALB": "Album", b"TCON": "Genre",
                     b"TCOM": "Composer", b"TPUB": "Label", b"TIT1": "Grouping"}
            got = False
            for fid, _fl, body in parsed[1]:
                if fid in names:
                    v = _id3_text(body)
                    if v and (names[fid] == "Name" or not t.get(names[fid])):
                        if names[fid] == "Name":
                            t["Name"], got = v, True
                        else:
                            t[names[fid]] = v
                            got = got or names[fid] == "Artist"
                elif fid in (b"TDRC", b"TYER") and not t.get("Year"):
                    t["Year"] = _id3_text(body)[:4]
                elif fid == b"TRCK" and not t.get("TrackNumber"):
                    t["TrackNumber"] = _id3_text(body).split("/")[0]
            if got:
                stats["tags_from_file"] = stats.get("tags_from_file", 0) + 1
                return
    if opts.get("filename_parse") and not t.get("Artist"):
        m = re.match(r"^(.+?)\s+-\s+(.+)$", t["Name"])
        if m and not re.fullmatch(r"\d{1,3}", m.group(1).strip()):
            t["Artist"], t["Name"] = clean(m.group(1)), clean(m.group(2))
            stats["tags_from_name"] = stats.get("tags_from_name", 0) + 1


def load_vdj_database(path, opts, stats, log):
    log(f"VirtualDJ adatbázis beolvasása: {path}")
    snapshot = dict(stats)
    out = []
    try:
        for song in _iter_songs(path):
            t = parse_song(song, path, opts, stats)
            if t:
                out.append(t)
    except ET.ParseError:                        # sérült XML: a hibatűrő beolvasás a teljes fájlt javítja
        log("  ! Az XML hibás, javított beolvasás...")
        stats.clear()
        stats.update(snapshot)
        out = []
        for song in parse_xml(path).iter("Song"):
            t = parse_song(song, path, opts, stats)
            if t:
                out.append(t)
    log(f"  {len(out)} szám")
    if opts.get("file_tags") or opts.get("filename_parse"):
        need = sum(1 for t in out if t.get("no_tags"))
        log(f"  Hiányzó címkék pótlása ({need} szám)...")
        for i, t in enumerate(out, 1):
            fill_missing_tags(t, opts, stats)
            if need > 5000 and i % 20000 == 0:
                log(f"    {i}/{len(out)}")
    return out


# ----------------------------------------------------------------------------
# VirtualDJ lejátszási listák
# ----------------------------------------------------------------------------

PLAYLIST_EXT = (".vdjfolder", ".vdjplaylist", ".m3u", ".m3u8")


def _m3u_path(line, base):
    """Relatív M3U bejegyzés feloldása a lista mappájához képest."""
    if is_virtual(line):
        return line
    if line.lower().startswith("file://"):
        return uri_to_path(line)
    if is_windows_path(line) or line.startswith(("/", "\\")):
        return line
    if is_windows_path(base):
        return ntpath.normpath(ntpath.join(base, line.replace("/", "\\")))
    return posixpath.normpath(posixpath.join(base, line.replace("\\", "/")))


def read_playlist_file(path):
    """Visszaad: [(útvonal, {artist, title})]"""
    ext = os.path.splitext(path)[1].lower()
    items = []
    if ext in (".m3u", ".m3u8"):
        with open(path, "rb") as fh:
            raw = fh.read()
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", errors="replace")
        base = os.path.dirname(os.path.abspath(path))
        for line in text.splitlines():
            line = line.strip().lstrip("\ufeff")
            if line and not line.startswith("#"):
                items.append((_m3u_path(line, base), {}))
        return items
    root = parse_xml(path)
    for el in root.iter():
        if el.tag.lower() == "song":
            p = el.get("path") or el.get("FilePath") or el.get("Path")
            if p:
                items.append((p, {"artist": el.get("artist", ""), "title": el.get("title", ""),
                                  "length": el.get("songlength", "")}))
    return items


def load_playlist_tree(folder, log):
    """Mappaszerkezet -> {'name', 'children':[...], 'files':[...]}."""
    visited = set()

    def walk(d, name):
        node = {"name": name, "folders": [], "lists": []}
        real = os.path.realpath(d)
        if real in visited:                       # szimbolikus link hurok
            return node
        visited.add(real)
        for entry in sorted(os.listdir(d), key=str.lower):
            full = os.path.join(d, entry)
            if entry.startswith("."):
                continue
            if os.path.isdir(full):
                sub = walk(full, entry)
                if sub["folders"] or sub["lists"]:
                    node["folders"].append(sub)
            elif entry.lower().endswith(PLAYLIST_EXT):
                try:
                    items = read_playlist_file(full)
                except Exception as e:                 # sérült fájl ne állítsa le az egészet
                    log(f"  ! Nem olvasható lista: {entry} ({e})")
                    continue
                if items:
                    node["lists"].append({"name": os.path.splitext(entry)[0], "items": items})
                else:
                    log(f"  - Üres vagy okos (szűrő alapú) lista kihagyva: {entry}")
        return node
    return walk(folder, "ROOT")


# ----------------------------------------------------------------------------
# Rekordbox XML írás
# ----------------------------------------------------------------------------

def fmt_sec(x):
    return f"{x:.3f}"


def prepare_library(tracks, tree, opts, stats):
    index = {}                      # path_key -> track
    ordered = []
    for t in tracks:
        k = path_key(t["path"])
        if k not in index:
            index[k] = t
            ordered.append(t)
        else:
            stats["duplicates"] += 1

    def ensure_track(path, meta):
        p = apply_path_map(resolve_path(path), opts["path_map"])
        k = path_key(p)
        if k in index:
            t = index[k]
            if t.get("from_playlist"):                 # hiányzó adatok pótlása a listából
                if meta.get("title") and not t.get("has_meta"):
                    t["Name"], t["Artist"] = clean(meta["title"]), clean(meta.get("artist", ""))
                    t["TotalTime"] = to_int(meta.get("length"), 0) or t["TotalTime"]
                    t["has_meta"] = True
            return t
        if is_virtual(p) or (opts["skip_missing"] and not os.path.exists(p)):
            return None
        name = meta.get("title") or os.path.splitext(os.path.basename(p.replace("\\", "/")))[0]
        t = {"path": p, "Name": clean(name), "Artist": clean(meta.get("artist", "")),
             "TotalTime": to_int(meta.get("length"), 0) or 0, "marks": [], "tempo": None,
             "bpm": None, "Rating": 0, "Tonality": "", "from_playlist": True,
             "has_meta": bool(meta.get("title"))}
        index[k] = t
        ordered.append(t)
        stats["added_from_playlists"] += 1
        return t

    # TrackID-k kiosztása: előbb a playlistekből hiányzó számokat adjuk hozzá
    def collect(node):
        for pl in node["lists"]:
            pl["tracks"] = []
            for p, meta in pl["items"]:
                t = ensure_track(p, meta)
                if t is not None:
                    pl["tracks"].append(t)
        for sub in node["folders"]:
            collect(sub)
    if tree:
        collect(tree)

    for i, t in enumerate(ordered, 1):
        t["id"] = i
    return ordered



def build_rekordbox(tracks, tree, opts, stats, log):
    ordered = prepare_library(tracks, tree, opts, stats)
    opts["_ordered"], opts["_tree"] = ordered, tree

    root = ET.Element("DJ_PLAYLISTS", Version="1.0.0")
    ET.SubElement(root, "PRODUCT", Name="rekordbox", Version="6.0.0", Company="Pioneer DJ")
    coll = ET.SubElement(root, "COLLECTION", Entries=str(len(ordered)))

    for t in ordered:
        a = {
            "TrackID": str(t["id"]),
            "Name": t.get("Name", ""),
            "Artist": t.get("Artist", ""),
            "Composer": t.get("Composer", ""),
            "Album": t.get("Album", ""),
            "Grouping": t.get("Grouping", ""),
            "Genre": t.get("Genre", ""),
            "Kind": kind_of(t["path"]),
            "Size": str(t.get("Size", "") or ""),
            "TotalTime": str(t.get("TotalTime", 0)),
            "DiscNumber": "0",
            "TrackNumber": str(t.get("TrackNumber", "") or "0"),
            "Year": str(t.get("Year", "") or "0"),
            "AverageBpm": f"{t['bpm']:.2f}" if t.get("bpm") else "0.00",
            "DateAdded": t.get("DateAdded", ""),
            "BitRate": str(t.get("BitRate", "") or "0"),
            "SampleRate": "44100",
            "Comments": t.get("Comments", ""),
            "PlayCount": str(t.get("PlayCount", "") or "0"),
            "Rating": str(t.get("Rating", 0)),
            "Location": to_location(t["path"]),
            "Remixer": t.get("Remixer", ""),
            "Tonality": t.get("Tonality", ""),
            "Label": t.get("Label", ""),
            "Mix": "",
        }
        # üres, nem kötelező attribútumok elhagyása
        for k in ("Composer", "Grouping", "Genre", "Size", "DateAdded", "Remixer",
                  "Tonality", "Label", "Mix", "Comments", "Album", "Artist"):
            if not a[k]:
                del a[k]
        if a.get("BitRate") == "0":
            del a["BitRate"]
        el = ET.SubElement(coll, "TRACK", {k: clean(v) for k, v in a.items()})
        if t.get("tempo"):
            inizio, bpm = t["tempo"]
            ET.SubElement(el, "TEMPO", Inizio=fmt_sec(inizio), Bpm=f"{bpm:.2f}",
                          Metro="4/4", Battito="1")
        for m in sorted(t["marks"], key=lambda m: (m["Num"] < 0, m["Num"], m["Start"])):
            attrs = {"Name": m["Name"], "Type": str(m["Type"]), "Start": fmt_sec(m["Start"])}
            if m["End"] is not None:
                attrs["End"] = fmt_sec(m["End"])
            attrs["Num"] = str(m["Num"])
            if m.get("rgb"):
                attrs["Red"], attrs["Green"], attrs["Blue"] = (str(c) for c in m["rgb"])
            ET.SubElement(el, "POSITION_MARK", attrs)

    plroot = ET.SubElement(root, "PLAYLISTS")

    def emit(node, parent):
        for sub in node["folders"]:
            n = ET.SubElement(parent, "NODE", Type="0", Name=clean(sub["name"]), Count="0")
            emit(sub, n)
            n.set("Count", str(len(n)))
        for pl in node["lists"]:
            if not pl["tracks"]:
                continue
            n = ET.SubElement(parent, "NODE", Type="1", Name=clean(pl["name"]),
                              KeyType="0", Entries=str(len(pl["tracks"])))
            for t in pl["tracks"]:
                ET.SubElement(n, "TRACK", Key=str(t["id"]))
            stats["playlists"] += 1

    rootnode = ET.SubElement(plroot, "NODE", Type="0", Name="ROOT", Count="0")
    if tree:
        emit(tree, rootnode)
    rootnode.set("Count", str(len(rootnode)))
    return root, len(ordered)


def write_xml(root, out_path):
    tree = ET.ElementTree(root)
    if hasattr(ET, "indent"):
        ET.indent(tree, space="  ")
    with open(out_path, "wb") as fh:
        fh.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        tree.write(fh, encoding="utf-8", xml_declaration=False)



# ----------------------------------------------------------------------------
# Mentés és visszaállítás
# Minden futás előtt készül egy időbélyeges mentési mappa: a forrásfájlokról és
# mindenről, amit a program felülír vagy létrehoz. A visszaállítás ebből dolgozik.
# ----------------------------------------------------------------------------

import json
import shutil as _shutil


def default_backup_root():
    return os.path.join(os.path.expanduser("~"), "VDJ-Rekordbox-mentesek")


def _roles(e):
    return e.get("roles") or [e.get("role")]


class BackupSession:
    def __init__(self, root=None):
        self.root = root or default_backup_root()
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.dir = os.path.join(self.root, stamp)
        n = 1
        while os.path.exists(self.dir):
            n += 1
            self.dir = os.path.join(self.root, f"{stamp}_{n}")
        os.makedirs(os.path.join(self.dir, "files"))
        self.entries = []
        self._by_path = {}
        self._n = 0

    def save(self, path, role):
        """Írás/felülírás ELŐTT hívandó. role: 'source' vagy 'target'.
        Ha ugyanazt a fájlt forrásként és célként is mentjük, egy bejegyzés lesz mindkét szereppel."""
        key = os.path.abspath(path)
        old = self._by_path.get(key)
        if old is not None:
            if role not in _roles(old):
                old["roles"] = _roles(old) + [role]
            return
        if os.path.isfile(path):
            self._n += 1
            rel = os.path.join("files", f"{self._n:06d}_{os.path.basename(path)}")
            _shutil.copy2(path, os.path.join(self.dir, rel))
            e = {"role": role, "roles": [role], "path": key, "backup": rel}
        else:
            e = {"role": role, "roles": [role], "path": key, "backup": None}   # most jön létre
        self.entries.append(e)
        self._by_path[key] = e
        if len(self.entries) % 25 == 0:
            self.write()

    def save_tree(self, folder, role):
        for dp, _dn, fn in os.walk(folder):
            for f in fn:
                self.save(os.path.join(dp, f), role)

    def write(self):
        with open(os.path.join(self.dir, "manifest.json"), "w", encoding="utf-8") as fh:
            json.dump({"created": datetime.datetime.now().isoformat(timespec="seconds"),
                       "version": VERSION, "entries": self.entries}, fh, ensure_ascii=False, indent=1)


def list_backups(root=None):
    root = root or default_backup_root()
    out = []
    if os.path.isdir(root):
        for d in sorted(os.listdir(root), reverse=True):
            m = os.path.join(root, d, "manifest.json")
            if os.path.isfile(m):
                try:
                    with open(m, encoding="utf-8") as fh:
                        data = json.load(fh)
                    es = [e for e in data.get("entries", []) if isinstance(e, dict)]
                except (OSError, ValueError):
                    continue
                out.append({"dir": os.path.join(root, d), "name": d,
                            "source": sum(1 for e in es if "source" in _roles(e)),
                            "target": sum(1 for e in es if "target" in _roles(e))})
    return out


def restore_backup(session_dir, include_source=False, log=print):
    """Visszaállítja a célfájlokat (és kérésre a forrásfájlokat) a mentésből.
    Ami a futás előtt nem létezett, azt törli. A manifest bejegyzéseit ellenőrzi."""
    with open(os.path.join(session_dir, "manifest.json"), encoding="utf-8") as fh:
        entries = json.load(fh).get("entries", [])
    files_root = os.path.realpath(os.path.join(session_dir, "files"))
    done = dict(restored=0, removed=0, failed=0)
    for e in entries:
        if not isinstance(e, dict) or not isinstance(e.get("path"), str) or not os.path.isabs(e["path"]):
            log(f"  ! Érvénytelen bejegyzés a manifestben, kihagyva: {str(e)[:80]}")
            done["failed"] += 1
            continue
        roles = _roles(e)
        if "target" not in roles and not (include_source and "source" in roles):
            continue
        try:
            if e.get("backup"):
                src = os.path.realpath(os.path.join(session_dir, e["backup"]))
                if os.path.commonpath([src, files_root]) != files_root or not os.path.isfile(src):
                    raise ValueError("a mentett fájl nem a mentési mappában van")
                os.makedirs(os.path.dirname(e["path"]) or ".", exist_ok=True)
                _shutil.copy2(src, e["path"])
                done["restored"] += 1
            elif os.path.isfile(e["path"]) and not os.path.islink(e["path"]):
                os.remove(e["path"])
                done["removed"] += 1
        except Exception as ex:
            log(f"  ! Nem sikerült: {e['path']} ({ex})")
            done["failed"] += 1
    log(f"Visszaállítva: {done['restored']} fájl, törölve (újonnan létrehozott): {done['removed']}, "
        f"sikertelen: {done['failed']}")
    return done


# ----------------------------------------------------------------------------
# Serato export: crate-ek + (opcionálisan) cue-k / beatgrid az MP3 ID3 címkékbe
# A formátum közösségi reverse engineering alapján készült (Holzhaus serato-tags,
# triseratops) - Seratóval itt nem volt tesztelhető, ezért előbb másolatokon próbáld ki.
# ----------------------------------------------------------------------------

import base64
import shutil
import struct

SERATO_DEFAULT_COLORS = [(204, 0, 0), (204, 136, 0), (204, 204, 0), (136, 204, 0),
                         (0, 204, 0), (0, 204, 136), (0, 136, 204), (136, 0, 204)]


def _u16(s):
    return s.encode("utf-16-be")


def _tlv(tag, data):
    return tag.encode("ascii") + struct.pack(">I", len(data)) + data


def serato_rel_path(p):
    """Crate-beli útvonal: a meghajtó gyökeréhez viszonyítva, / jelekkel."""
    q = p.replace("\\", "/")
    q = re.sub(r"^[A-Za-z]:", "", q)
    m = re.match(r"^/Volumes/[^/]+/(.*)$", q)
    if m:
        q = m.group(1)
    return q.lstrip("/")


def build_crate(paths):
    out = _tlv("vrsn", _u16("1.0/Serato ScratchLive Crate"))
    out += _tlv("osrt", _tlv("tvcn", _u16("song")) + _tlv("brev", b"\x00"))
    for col in ("song", "artist", "bpm", "key", "album", "length"):
        out += _tlv("ovct", _tlv("tvcn", _u16(col)) + _tlv("tvcw", _u16("0")))
    for p in paths:
        out += _tlv("otrk", _tlv("ptrk", _u16(p)))
    return out


def safe_crate_name(n):
    return re.sub(r'[\\/:*?"<>|%]', "_", clean(n)) or "crate"


def write_serato_crates(tree, out_dir, session, stats, log):
    sub = os.path.join(out_dir, "_Serato_", "Subcrates")
    os.makedirs(sub, exist_ok=True)
    written, used = [], set()

    def put(name, data):
        fp = os.path.join(sub, name + ".crate")
        session.save(fp, "target")
        with open(fp, "wb") as fh:
            fh.write(data)
        written.append(fp)
        stats["crates"] += 1

    def unique(prefix, base):
        """Ütközés-mentes crate-név (kis-nagybetű nélkül) a teljes fájlnévre."""
        n, cand = 1, base
        while "%%".join(prefix + [cand]).lower() in used:
            n += 1
            cand = f"{base} ({n})"
        used.add("%%".join(prefix + [cand]).lower())
        return cand

    def emit(node, prefix):
        lists = [dict(pl, _safe=safe_crate_name(pl["name"])) for pl in node["lists"] if pl.get("tracks")]
        folders = []
        for f in node["folders"]:
            folders.append((unique(prefix, safe_crate_name(f["name"])), f))
        # ha egy mappával azonos nevű lista is van, a mappa crate-je viszi a lista számait is
        taken = set()
        for nm, f in folders:
            same = next((pl for pl in lists if pl["_safe"].lower() == nm.lower() and id(pl) not in taken), None)
            tracks = []
            if same is not None:
                taken.add(id(same))
                tracks = same["tracks"]
            put("%%".join(prefix + [nm]), build_crate([serato_rel_path(t["path"]) for t in tracks]))
            emit(f, prefix + [nm])
        for pl in lists:
            if id(pl) in taken:
                continue
            nm = unique(prefix, pl["_safe"])
            put("%%".join(prefix + [nm]), build_crate([serato_rel_path(t["path"]) for t in pl["tracks"]]))

    if tree:
        emit(tree, [])
    log(f"  Serato crate-ek: {stats['crates']}  ->  {sub}")
    return written


# --- ID3v2 kezelés (csak standard könyvtár) ---------------------------------

def _syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _to_syncsafe(n):
    return bytes([(n >> 21) & 127, (n >> 14) & 127, (n >> 7) & 127, n & 127])


def read_id3v2(data):
    """Visszaad: (verzió, [(id, flags, body)], tag_teljes_hossz) / None ha nincs / 'unsupported'."""
    if data[:3] != b"ID3":
        return None
    if len(data) < 10:
        return "unsupported"                      # csonka fejléc
    ver, flags = data[3], data[5]
    if ver not in (3, 4) or flags & 0xC0:         # v2.2, unsynchronisation, ext. header
        return "unsupported"
    size = _syncsafe(data[6:10])
    if 10 + size > len(data):
        return "unsupported"                      # a fájl rövidebb, mint a címke
    total = 10 + size + (10 if flags & 0x10 else 0)
    frames, pos, end = [], 10, 10 + size
    while pos + 10 <= end and data[pos] != 0:
        fid = data[pos:pos + 4]
        if len(data) < pos + 10:
            return "unsupported"
        n = _syncsafe(data[pos + 4:pos + 8]) if ver == 4 else struct.unpack(">I", data[pos + 4:pos + 8])[0]
        if pos + 10 + n > end:
            return "unsupported"
        frames.append((fid, data[pos + 8:pos + 10], data[pos + 10:pos + 10 + n]))
        pos += 10 + n
    return ver, frames, total


def make_geob(desc, payload, ver):
    body = b"\x00" + b"application/octet-stream\x00" + b"\x00" + desc.encode("ascii") + b"\x00" + payload
    size = _to_syncsafe(len(body)) if ver == 4 else struct.pack(">I", len(body))
    return b"GEOB" + size + b"\x00\x00" + body


def serato_markers2(cues):
    """cues: [(index 0-7, ms, (r,g,b), név)]"""
    dec = b"\x01\x01"
    for idx, ms, rgb, name in cues:
        nm = name.encode("utf-8")
        payload = (b"\x00" + bytes([idx]) + struct.pack(">I", ms) + b"\x00" + bytes(rgb) + b"\x00\x00\x00")
        if nm:
            payload += nm + b"\x00"
        dec += b"CUE\x00" + struct.pack(">I", len(payload)) + payload
    dec += b"\x00"
    b64 = base64.b64encode(dec).rstrip(b"=")
    wrapped = b"\n".join(b64[i:i + 72] for i in range(0, len(b64), 72))
    return b"\x01\x01" + wrapped + b"\x00"


def serato_beatgrid(first, bpm):
    return b"\x01\x00" + struct.pack(">I", 1) + struct.pack(">ff", first, bpm) + b"\x00"


def track_serato_cues(t):
    cues = []
    for m in t["marks"]:
        if m["Type"] == 0 and 0 <= m["Num"] <= 7:
            rgb = m.get("rgb") or SERATO_DEFAULT_COLORS[m["Num"]]
            cues.append((m["Num"], int(round(m["Start"] * 1000)), rgb, m["Name"]))
    return sorted(cues)


def write_serato_tags(tracks, session, overwrite, stats, log):
    for t in tracks:
        path = t["path"]
        cues = track_serato_cues(t)
        grid = t.get("tempo")
        if not cues and not grid:
            continue
        if not path.lower().endswith(".mp3"):
            stats["tag_skipped_format"] += 1
            continue
        if not os.path.isfile(path):
            stats["tag_missing"] += 1
            continue
        tmp = path + ".vdj2rb.tmp"
        try:
            with open(path, "rb") as fh:                   # csak a fejléc + a címke kerül a memóriába
                hdr = fh.read(10)
                if hdr[:3] == b"ID3" and len(hdr) == 10:
                    size = _syncsafe(hdr[6:10])
                    if size > 64 * 1024 * 1024:
                        stats["tag_skipped_format"] += 1
                        continue
                    region = hdr + fh.read(size + 10)      # +10: esetleges lábléc
                else:
                    region = b""
            parsed = read_id3v2(region) if region else None
            if parsed == "unsupported":
                stats["tag_skipped_format"] += 1
                continue
            if parsed is None:
                ver, frames, old_total = 3, [], 0
            else:
                ver, frames, old_total = parsed
            is_serato = lambda f: f[0] == b"GEOB" and (b"Serato Markers2" in f[2][:120]
                                                       or b"Serato BeatGrid" in f[2][:120])
            if any(is_serato(f) for f in frames) and not overwrite:
                stats["tag_existing"] += 1
                continue
            keep = [f for f in frames if not is_serato(f)]
            body = b"".join(f[0] + (_to_syncsafe(len(f[2])) if ver == 4 else struct.pack(">I", len(f[2])))
                            + f[1] + f[2] for f in keep)
            if cues:
                body += make_geob("Serato Markers2", serato_markers2(cues), ver)
            if grid:
                body += make_geob("Serato BeatGrid", serato_beatgrid(grid[0], grid[1]), ver)
            body += b"\x00" * 512                                    # hely későbbi címkézéshez
            new_tag = b"ID3" + bytes([ver, 0, 0]) + _to_syncsafe(len(body)) + body

            session.save(path, "target")                              # eredeti mentése írás előtt
            with open(path, "rb") as src, open(tmp, "wb") as out:
                out.write(new_tag)
                src.seek(old_total)
                _shutil.copyfileobj(src, out, 1024 * 1024)            # a hang része darabokban másolódik
            os.replace(tmp, path)
            stats["tag_written"] += 1
        except Exception as e:
            log(f"  ! Címke írása sikertelen: {path} ({e})")
            stats["tag_failed"] += 1
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except OSError:
                pass


def install_serato_crates(crate_files, serato_dir, session, log):
    """A kész crate-ek bemásolása a Serato saját _Serato_/Subcrates mappájába."""
    base = serato_dir
    if os.path.basename(os.path.normpath(base)).lower() != "_serato_":
        base = os.path.join(base, "_Serato_")
    dest = os.path.join(base, "Subcrates")
    os.makedirs(dest, exist_ok=True)
    for f in crate_files:
        d = os.path.join(dest, os.path.basename(f))
        if os.path.normcase(os.path.abspath(f)) == os.path.normcase(os.path.abspath(d)):
            continue                                   # a kimenet maga a Serato mappa
        session.save(d, "target")
        _shutil.copy2(f, d)
    log(f"  Crate-ek telepítve a Seratóba: {dest}")


def export_serato(ordered, tree, out_dir, write_tags, serato_install, overwrite, session, stats, log):
    os.makedirs(out_dir, exist_ok=True)
    crates = write_serato_crates(tree, out_dir, session, stats, log)
    if serato_install:
        install_serato_crates(crates, serato_install, session, log)
    if write_tags:
        log("  MP3 címkék írása (az eredetiekről mentés készül) ...")
        write_serato_tags(ordered, session, overwrite, stats, log)



# ----------------------------------------------------------------------------
# Olvasók: Rekordbox XML és Serato  ->  közös belső modell
# ----------------------------------------------------------------------------

def uri_to_path(loc):
    loc = loc or ""
    if loc.lower().startswith("file://"):
        loc = re.sub(r"^file://(localhost)?", "", loc, flags=re.I)
    p = unquote(loc)
    if re.match(r"^/[A-Za-z]:/", p):                    # /C:/Zene -> C:\Zene
        p = p[1:].replace("/", "\\")
    elif p.startswith("//"):                            # //szerver/megosztas
        p = "\\\\" + p.lstrip("/").replace("/", "\\")
    return p


def load_rekordbox_xml(path, opts, stats, log):
    log(f"Rekordbox XML beolvasása: {path}")
    root = parse_xml(path)
    coll = root.find("COLLECTION")
    tracks, by_id = [], {}
    for el in (coll if coll is not None else []):
        if el.tag != "TRACK":
            continue
        p = apply_path_map(uri_to_path(el.get("Location")), opts["path_map"])
        if not p or is_virtual(p):
            stats["virtual"] += 1
            continue
        if opts["skip_missing"] and not os.path.exists(p):
            stats["missing"] += 1
            continue
        a = el.attrib
        bpm = to_float(a.get("AverageBpm"))
        tempo_el = el.find("TEMPO")
        tempo = None
        if tempo_el is not None:
            tb = to_float(tempo_el.get("Bpm"))
            if tb:
                tempo = (to_float(tempo_el.get("Inizio"), 0.0), tb)
                bpm = bpm or tb
        if not tempo and bpm and bpm > 0:
            tempo = (0.0, bpm)
        if not bpm or bpm <= 0:
            bpm = None
            stats["no_bpm"] += 1
        marks = []
        for pm in el.findall("POSITION_MARK"):
            typ = to_int(pm.get("Type"), 0)
            if typ not in (0, 4):                       # fade/load pontok kihagyva
                continue
            start = to_float(pm.get("Start"))
            if start is None:
                continue
            end = to_float(pm.get("End"))
            if typ == 4 and (end is None or end <= start):
                stats["bad_loops"] += 1
                continue
            num = to_int(pm.get("Num"), -1)
            rgb = None
            if pm.get("Red") is not None:
                rgb = (to_int(pm.get("Red"), 0), to_int(pm.get("Green"), 0), to_int(pm.get("Blue"), 0))
            marks.append({"Name": clean(pm.get("Name")), "Type": typ, "Start": start, "End": end,
                          "Num": num if 0 <= num <= 7 else -1, "rgb": rgb if 0 <= num <= 7 else None})
        t = {"path": p, "Name": clean(a.get("Name")) or os.path.splitext(os.path.basename(p.replace("\\", "/")))[0],
             "Artist": clean(a.get("Artist")), "Album": clean(a.get("Album")), "Genre": clean(a.get("Genre")),
             "Composer": clean(a.get("Composer")), "Grouping": clean(a.get("Grouping")),
             "Remixer": clean(a.get("Remixer")), "Label": clean(a.get("Label")),
             "Year": clean(a.get("Year")) if a.get("Year") not in (None, "0") else "",
             "TrackNumber": clean(a.get("TrackNumber")) if a.get("TrackNumber") not in (None, "0") else "",
             "Comments": clean(a.get("Comments")), "Size": clean(a.get("Size")),
             "TotalTime": to_int(a.get("TotalTime"), 0) or 0,
             "BitRate": clean(a.get("BitRate")) if a.get("BitRate") not in (None, "0") else "",
             "PlayCount": clean(a.get("PlayCount")) if a.get("PlayCount") not in (None, "0") else "",
             "DateAdded": clean(a.get("DateAdded")), "Rating": to_int(a.get("Rating"), 0) or 0,
             "Tonality": clean(a.get("Tonality")), "bpm": bpm, "tempo": tempo, "marks": marks}
        tracks.append(t)
        by_id[a.get("TrackID")] = t
    log(f"  {len(tracks)} szám")

    def walk(node, name):
        out = {"name": name, "folders": [], "lists": []}
        for n in node.findall("NODE"):
            if n.get("Type") == "0":
                sub = walk(n, n.get("Name", ""))
                if sub["folders"] or sub["lists"]:
                    out["folders"].append(sub)
            else:
                items = []
                for tr in n.findall("TRACK"):
                    if n.get("KeyType") == "1":
                        items.append((apply_path_map(uri_to_path(tr.get("Key")), opts["path_map"]), {}))
                    elif tr.get("Key") in by_id:
                        items.append((by_id[tr.get("Key")]["path"], {}))
                if items:
                    out["lists"].append({"name": n.get("Name", ""), "items": items})
        return out
    tree = None
    pl = root.find("PLAYLISTS")
    if pl is not None:
        rn = pl.find("NODE")
        tree = walk(rn if rn is not None else pl, "ROOT")
    return tracks, tree


def _id3_text(body):
    if not body:
        return ""
    enc, raw = body[0], body[1:]
    try:
        if enc == 0:
            txt = raw.decode("latin-1")
        elif enc == 1:
            txt = raw.decode("utf-16")
        elif enc == 2:
            txt = raw.decode("utf-16-be")
        else:
            txt = raw.decode("utf-8")
    except UnicodeDecodeError:
        txt = raw.decode("latin-1", errors="replace")
    return clean(txt.split("\x00")[0].lstrip("\ufeff"))


def read_id3_head(path):
    """Csak a fejlécet és a címkét olvassa; sérült fájlnál None / 'unsupported'."""
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(10)
            if hdr[:3] != b"ID3" or len(hdr) < 10:
                return None
            size = _syncsafe(hdr[6:10])
            if size > 64 * 1024 * 1024:
                return "unsupported"
            return read_id3v2(hdr + fh.read(size))
    except (OSError, IndexError, struct.error, ValueError):
        return None


def _geob_payload(frames, desc):
    key = desc.encode("ascii") + b"\x00"
    for fid, _fl, body in frames:
        if fid == b"GEOB":
            i = body[:120].find(key)
            if i >= 0:
                return body[i + len(key):]
    return None


def parse_serato_markers2(data):
    """-> [(index, ms, (r,g,b), név)]"""
    if not data or data[:2] != b"\x01\x01":
        return []
    b64 = data[2:].split(b"\x00")[0].replace(b"\n", b"").replace(b"\r", b"")
    if len(b64) % 4 == 1:
        b64 = b64[:-1]
    b64 += b"=" * (-len(b64) % 4)
    try:
        dec = base64.b64decode(b64)
    except Exception:
        return []
    cues, pos = [], 2
    while pos < len(dec):
        end = dec.find(b"\x00", pos)
        if end <= pos or end + 5 > len(dec):
            break
        name = dec[pos:end].decode("ascii", errors="replace")
        ln = struct.unpack(">I", dec[end + 1:end + 5])[0]
        pl = dec[end + 5:end + 5 + ln]
        pos = end + 5 + ln
        if name == "CUE" and len(pl) >= 13:
            idx = pl[1]
            ms = struct.unpack(">I", pl[2:6])[0]
            cues.append((idx, ms, (pl[7], pl[8], pl[9]), pl[13:].split(b"\x00")[0].decode("utf-8", errors="replace")))
    return cues


def parse_serato_beatgrid(data):
    """-> (első ütés mp-ben, bpm) vagy None"""
    try:
        if not data or len(data) < 15:
            return None
        n = struct.unpack(">I", data[2:6])[0]
        if n < 1 or 6 + 8 * n > len(data):
            return None
        first = struct.unpack(">f", data[6:10])[0]
        bpm = struct.unpack(">f", data[6 + 8 * (n - 1) + 4:6 + 8 * (n - 1) + 8])[0]
        return (max(first, 0.0), bpm) if 20 <= bpm <= 400 else None
    except struct.error:
        return None


def read_serato_track(path, stats):
    t = {"path": path, "Name": os.path.splitext(os.path.basename(path.replace("\\", "/")))[0],
         "Artist": "", "Album": "", "Genre": "", "Composer": "", "Grouping": "", "Remixer": "",
         "Label": "", "Year": "", "TrackNumber": "", "Comments": "", "Size": "", "TotalTime": 0,
         "BitRate": "", "PlayCount": "", "DateAdded": "", "Rating": 0, "Tonality": "",
         "bpm": None, "tempo": None, "marks": []}
    try:
        t["Size"] = str(os.path.getsize(path))
    except OSError:
        pass
    if not path.lower().endswith(".mp3"):
        stats["tag_skipped_format"] += 1               # nem MP3: címkék/cue-k nem olvashatók
        return t
    parsed = read_id3_head(path)
    if not parsed or parsed == "unsupported":
        return t
    _ver, frames, _tot = parsed
    names = {b"TIT2": "Name", b"TPE1": "Artist", b"TALB": "Album", b"TCON": "Genre",
             b"TCOM": "Composer", b"TPUB": "Label", b"TIT1": "Grouping", b"TPE4": "Remixer"}
    for fid, _fl, body in frames:
        if fid in names:
            v = _id3_text(body)
            if v:
                t[names[fid]] = v
        elif fid in (b"TDRC", b"TYER"):
            t["Year"] = _id3_text(body)[:4]
        elif fid == b"TRCK":
            t["TrackNumber"] = _id3_text(body).split("/")[0]
        elif fid == b"TKEY":
            t["Tonality"] = normalize_key(_id3_text(body))
        elif fid == b"TBPM":
            t["bpm"] = to_float(_id3_text(body))
        elif fid == b"COMM" and len(body) > 4:
            c = _id3_text(b"\x00" + body[4:]) if body[0] == 0 else ""
            if not c:
                try:
                    txt = body[4:].decode({1: "utf-16", 2: "utf-16-be"}.get(body[0], "utf-8"), errors="replace")
                    c = clean(txt.split("\x00", 1)[-1].lstrip("\ufeff"))
                except Exception:
                    c = ""
            t["Comments"] = c
    grid = parse_serato_beatgrid(_geob_payload(frames, "Serato BeatGrid"))
    if grid:
        t["tempo"], t["bpm"] = grid, grid[1]
        stats["tag_read"] += 1
    elif t["bpm"] and t["bpm"] > 0:
        t["tempo"] = (0.0, t["bpm"])
    for idx, ms, rgb, name in parse_serato_markers2(_geob_payload(frames, "Serato Markers2")):
        if 0 <= idx <= 7:
            t["marks"].append({"Name": clean(name), "Type": 0, "Start": ms / 1000.0, "End": None,
                               "Num": idx, "rgb": rgb})
    return t


def serato_root_for(serato_dir):
    ap = os.path.abspath(serato_dir)
    drive = os.path.splitdrive(ap)[0]
    if drive:
        return drive + "\\"
    m = re.match(r"^(/Volumes/[^/]+)/", ap)
    return m.group(1) if m else "/"


def read_crate(path):
    with open(path, "rb") as fh:
        data = fh.read()
    out, pos = [], 0
    while pos + 8 <= len(data):
        tag = data[pos:pos + 4]
        ln = struct.unpack(">I", data[pos + 4:pos + 8])[0]
        if pos + 8 + ln > len(data):
            break                                       # csonka bejegyzés
        body = data[pos + 8:pos + 8 + ln]
        pos += 8 + ln
        if tag == b"otrk":
            q = 0
            while q + 8 <= len(body):
                t2 = body[q:q + 4]
                l2 = struct.unpack(">I", body[q + 4:q + 8])[0]
                if q + 8 + l2 > len(body):
                    break
                if t2 == b"ptrk":
                    ptrk = body[q + 8:q + 8 + l2].decode("utf-16-be", errors="replace")
                    if ptrk:
                        out.append(ptrk)
                q += 8 + l2
    return out


def load_serato(path, opts, stats, log):
    sd = path
    if os.path.basename(os.path.normpath(sd)).lower() != "_serato_":
        sd = os.path.join(sd, "_Serato_")
    sub = os.path.join(sd, "Subcrates")
    if not os.path.isdir(sub):
        raise FileNotFoundError(f"Nem találom a Serato crate mappát: {sub}")
    log(f"Serato crate-ek beolvasása: {sub}")
    root = serato_root_for(sd)
    tree = {"name": "ROOT", "folders": [], "lists": []}
    tracks, seen = [], {}

    def full(rel):
        if is_windows_path(rel) or rel.startswith("/"):
            return rel
        if re.match(r"^[A-Za-z]:", root):
            return root + rel.replace("/", "\\")
        return root.rstrip("/") + "/" + rel

    def folder(parts):
        node = tree
        for nm in parts:
            nxt = next((f for f in node["folders"] if f["name"] == nm), None)
            if nxt is None:
                nxt = {"name": nm, "folders": [], "lists": []}
                node["folders"].append(nxt)
            node = nxt
        return node

    for fn in sorted(os.listdir(sub), key=str.lower):
        if not fn.lower().endswith(".crate"):
            continue
        try:
            rels = read_crate(os.path.join(sub, fn))
        except Exception as e:
            log(f"  ! Nem olvasható crate: {fn} ({e})")
            continue
        items = []
        for rel in rels:
            p = apply_path_map(full(rel), opts["path_map"])
            k = path_key(p)
            if k not in seen:
                if opts["skip_missing"] and not os.path.exists(p):
                    stats["missing"] += 1
                    continue
                try:
                    seen[k] = read_serato_track(p, stats)
                except Exception as e:                  # egy sérült fájl ne állítsa le az egészet
                    log(f"  ! Nem olvasható fájl: {p} ({e})")
                    continue
                tracks.append(seen[k])
            items.append((p, {}))
        parts = [x for x in fn[:-6].split("%%") if x]
        if items and parts:
            folder(parts[:-1])["lists"].append({"name": parts[-1], "items": items})
        elif parts:
            folder(parts)                               # üres szülő crate -> mappa
    for t in tracks:
        if not t["bpm"]:
            stats["no_bpm"] += 1

    def prune(n):
        n["folders"] = [f for f in n["folders"] if prune(f)]
        return bool(n["folders"] or n["lists"])
    prune(tree)
    log(f"  {len(tracks)} szám")
    return tracks, tree


# ----------------------------------------------------------------------------
# Író: VirtualDJ (adatbázis összefésülése + lejátszási listák)
# ----------------------------------------------------------------------------

def safe_fs_name(n):
    return re.sub(r'[\\/:*?"<>|]', "_", clean(n)).strip(" .") or "lista"


def vdj_song(t):
    song = ET.Element("Song", FilePath=t["path"], FileSize=str(t.get("Size") or "0"))
    tg = {"Author": t.get("Artist"), "Title": t.get("Name"), "Album": t.get("Album"),
          "Genre": t.get("Genre"), "Year": t.get("Year"), "Composer": t.get("Composer"),
          "Grouping": t.get("Grouping"), "Remix": t.get("Remixer"), "Label": t.get("Label"),
          "TrackNumber": t.get("TrackNumber"), "Key": t.get("Tonality")}
    stars = int(round((t.get("Rating") or 0) / 51.0))
    if stars:
        tg["Stars"] = str(stars)
    ET.SubElement(song, "Tags", {k: clean(v) for k, v in tg.items() if v})
    info = {"SongLength": str(t["TotalTime"]) if t.get("TotalTime") else "",
            "Bitrate": t.get("BitRate") or "", "PlayCount": t.get("PlayCount") or ""}
    try:
        info["FirstSeen"] = str(int(datetime.datetime.strptime(t["DateAdded"][:10], "%Y-%m-%d").timestamp()))
    except (ValueError, KeyError, OverflowError, OSError):
        pass
    info = {k: clean(v) for k, v in info.items() if v}
    if info:
        ET.SubElement(song, "Infos", info)
    if t.get("Comments"):
        ET.SubElement(song, "Comment").text = clean(t["Comments"])
    scan = {"Version": "801"}
    if t.get("bpm"):
        scan["Bpm"] = f"{60.0 / t['bpm']:.6f}"
    if t.get("Tonality"):
        scan["Key"] = t["Tonality"]
    ET.SubElement(song, "Scan", scan)
    if t.get("tempo"):
        ET.SubElement(song, "Poi", Pos=f"{t['tempo'][0]:.6f}", Type="beatgrid")
    used, extra = set(), 9
    for m in sorted(t["marks"], key=lambda m: (m["Num"] < 0, m["Num"], m["Start"])):
        num = m["Num"] + 1 if m["Num"] >= 0 else -1
        if num < 0 or num in used:
            while extra in used:
                extra += 1
            num = extra
        used.add(num)
        a = {"Pos": f"{m['Start']:.6f}", "Num": str(num)}
        if m["Name"]:
            a["Name"] = m["Name"]
        if m["Type"] == 4 and m["End"] is not None:
            a["Type"] = "loop"
            a["Size"] = f"{m['End'] - m['Start']:.6f}"
        else:
            a["Type"] = "cue"
        if m.get("rgb"):
            r, g, b = m["rgb"]
            a["Color"] = str((255 << 24) | (r << 16) | (g << 8) | b)
        ET.SubElement(song, "Poi", a)
    return song


def export_virtualdj(ordered, tree, out_dir, session, stats, log):
    os.makedirs(out_dir, exist_ok=True)
    dbp = next((os.path.join(out_dir, n) for n in ("VirtualDJ_Database.xml", "database.xml")
                if os.path.isfile(os.path.join(out_dir, n))), os.path.join(out_dir, "VirtualDJ_Database.xml"))
    existing = set()
    if os.path.isfile(dbp):
        root = parse_xml(dbp)
        for sg in root.iter("Song"):
            existing.add(path_key(sg.get("FilePath") or ""))
        log(f"  Meglévő VirtualDJ adatbázis összefésülése: {dbp} ({len(existing)} szám)")
    else:
        root = ET.Element("VirtualDJ_Database", Version="8.1")
    added = 0
    for t in ordered:
        if path_key(t["path"]) in existing:
            stats["vdj_existing"] += 1
            continue
        root.append(vdj_song(t))
        added += 1
    session.save(dbp, "target")
    tr = ET.ElementTree(root)
    if hasattr(ET, "indent"):
        ET.indent(tr, space="  ")
    with open(dbp, "wb") as fh:
        fh.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
        tr.write(fh, encoding="utf-8", xml_declaration=False)
    stats["vdj_added"] = added
    log(f"  VirtualDJ adatbázis: {added} új szám  ->  {dbp}")

    fdir = os.path.join(out_dir, "Folders")
    used_files = set()

    def free_name(d, base):
        n, cand = 1, os.path.join(d, base + ".vdjfolder")
        while os.path.exists(cand) or cand.lower() in used_files:
            n += 1
            cand = os.path.join(d, base + (" (import)" if n == 2 else f" (import {n - 1})") + ".vdjfolder")
        used_files.add(cand.lower())
        return cand

    def emit(node, d):
        for pl in node["lists"]:
            if not pl.get("tracks"):
                continue
            os.makedirs(d, exist_ok=True)
            fp = free_name(d, safe_fs_name(pl["name"]))
            session.save(fp, "target")
            vf = ET.Element("VirtualFolder", NoDuplicates="no")
            for i, t in enumerate(pl["tracks"]):
                ET.SubElement(vf, "song", path=t["path"], idx=str(i), artist=t.get("Artist", ""),
                              title=t.get("Name", ""), songlength=str(t.get("TotalTime", 0)))
            ft = ET.ElementTree(vf)
            if hasattr(ET, "indent"):
                ET.indent(ft, space="  ")
            with open(fp, "wb") as fh:
                fh.write(b'<?xml version="1.0" encoding="UTF-8"?>\n')
                ft.write(fh, encoding="utf-8", xml_declaration=False)
            stats["vdj_lists"] += 1
        for f in node["folders"]:
            emit(f, os.path.join(d, safe_fs_name(f["name"])))
    if tree:
        emit(tree, fdir)
    log(f"  VirtualDJ lejátszási listák: {stats['vdj_lists']}  ->  {fdir}")


# ----------------------------------------------------------------------------
# Fő folyamat
# ----------------------------------------------------------------------------

def default_vdj_databases():
    home = os.path.expanduser("~")
    dirs = [os.path.join(home, "Documents", "VirtualDJ"),
            os.path.join(home, "Library", "Application Support", "VirtualDJ"),
            os.path.join(home, "OneDrive", "Documents", "VirtualDJ"),
            os.path.join(home, "Dokumentumok", "VirtualDJ")]
    found = []
    for d in dirs:
        for n in ("VirtualDJ_Database.xml", "database.xml"):
            p = os.path.join(d, n)
            if os.path.isfile(p):
                found.append(p)
                break
    return found


SOURCES = ("virtualdj", "rekordbox", "serato")
TARGETS = ("virtualdj", "rekordbox", "serato")
DEFAULT_OUT = {"rekordbox": "rekordbox.xml", "serato": "serato_export", "virtualdj": "vdj_export"}


def convert(databases, output, playlists_dir=None, path_map=(), skip_missing=False,
            also_memory=False, log=print, target="rekordbox", write_tags=False,
            serato_install=None, overwrite_tags=False, backup_root=None, source="virtualdj",
            file_tags=True, filename_parse=True):
    if source == target:
        raise ValueError("A forrás és a cél program nem lehet ugyanaz.")
    if not databases:
        raise ValueError("Nincs megadva forrás.")
    opts = {"path_map": list(path_map), "skip_missing": skip_missing, "also_memory": also_memory,
            "file_tags": file_tags, "filename_parse": filename_parse}
    stats = dict(virtual=0, missing=0, no_bpm=0, bad_loops=0, extra_cues=0,
                 duplicates=0, added_from_playlists=0, playlists=0, crates=0,
                 tag_written=0, tag_existing=0, tag_skipped_format=0, tag_missing=0, tag_failed=0,
                 tag_read=0, vdj_added=0, vdj_existing=0, vdj_lists=0)

    session = BackupSession(backup_root)
    stats["backup_dir"] = session.dir
    log(f"Mentési mappa: {session.dir}")
    try:
        # --- mentés: forrás (még bármi írás előtt) ---
        for src in databases:
            if source == "serato":
                sd = src if os.path.basename(os.path.normpath(src)).lower() == "_serato_" \
                    else os.path.join(src, "_Serato_")
                if os.path.isdir(os.path.join(sd, "Subcrates")):
                    session.save_tree(os.path.join(sd, "Subcrates"), "source")
            elif os.path.isfile(src):
                session.save(src, "source")
        if source == "virtualdj" and playlists_dir and os.path.isdir(playlists_dir):
            session.save_tree(playlists_dir, "source")
        session.write()

        # --- beolvasás ---
        tracks, tree = [], None
        for src in databases:
            if source == "virtualdj":
                tracks += load_vdj_database(src, opts, stats, log)
            elif source == "rekordbox":
                tr, tre = load_rekordbox_xml(src, opts, stats, log)
                tracks += tr
                tree = merge_trees(tree, tre)
            else:
                tr, tre = load_serato(src, opts, stats, log)
                tracks += tr
                tree = merge_trees(tree, tre)
        if source == "virtualdj" and playlists_dir:
            log(f"Lejátszási listák beolvasása: {playlists_dir}")
            tree = load_playlist_tree(playlists_dir, log)

        # --- írás ---
        if target == "rekordbox":
            root, n = build_rekordbox(tracks, tree, opts, stats, log)
            session.save(output, "target")                      # meglévő kimenet mentése felülírás előtt
            write_xml(root, output)
        else:
            ordered = prepare_library(tracks, tree, opts, stats)
            n = len(ordered)
            if target == "serato":
                export_serato(ordered, tree, output, write_tags, serato_install,
                              overwrite_tags, session, stats, log)
            else:
                export_virtualdj(ordered, tree, output, session, stats, log)
    finally:
        session.write()

    lists = stats["playlists"] or stats["crates"] or stats["vdj_lists"]
    log("")
    log(f"KÉSZ: {output}")
    log(f"  Számok: {n}   Lejátszási listák: {lists}")
    log(f"  Mentés (visszaállításhoz): {session.dir}")
    if target == "serato" and write_tags:
        log(f"  MP3 címke kiírva (cue + beatgrid): {stats['tag_written']}")
        if stats["tag_existing"]:
            log(f"  Kihagyva (már van Serato adat, nem írtam felül): {stats['tag_existing']}")
        if stats["tag_failed"]:
            log(f"  Sikertelen címkeírás: {stats['tag_failed']}")
    if target == "virtualdj" and stats["vdj_existing"]:
        log(f"  Már szereplő szám a VirtualDJ adatbázisban (nem módosítva): {stats['vdj_existing']}")
    if source == "serato":
        log(f"  Serato címkéből beolvasott beatgrid: {stats['tag_read']}")
        if stats["tag_skipped_format"]:
            log(f"  Nem MP3 szám (cue-k és címkék nem olvashatók): {stats['tag_skipped_format']}")
    elif stats["tag_skipped_format"] and target == "serato" and write_tags:
        log(f"  Kihagyva (nem MP3 vagy nem támogatott ID3 címke): {stats['tag_skipped_format']}")
    if stats["tag_missing"]:
        log(f"  Kihagyva (a fájl nem található): {stats['tag_missing']}")
    if stats["virtual"]:
        log(f"  Kihagyva (streaming / nem fájl): {stats['virtual']}")
    if stats["missing"]:
        log(f"  Kihagyva (hiányzó fájl): {stats['missing']}")
    if stats["duplicates"]:
        log(f"  Duplikált bejegyzés összevonva: {stats['duplicates']}")
    if stats["no_bpm"]:
        log(f"  BPM nélküli szám: {stats['no_bpm']}")
    if stats.get("tags_from_file"):
        log(f"  Címke pótolva a fájl ID3 adataiból: {stats['tags_from_file']}")
    if stats.get("tags_from_name"):
        log(f"  Előadó/cím pótolva a fájlnévből (\"Előadó - Cím\"): {stats['tags_from_name']}")
    if stats.get("clamped_cues"):
        log(f"  Negatív pozíciójú cue a track elejére igazítva: {stats['clamped_cues']}")
    if stats.get("fixed_length"):
        log(f"  Hibás hossz javítva a fájlméretből: {stats['fixed_length']}")
    if stats["extra_cues"]:
        log(f"  8-nál magasabb sorszámú cue: {stats['extra_cues']}")
    if stats["bad_loops"]:
        log(f"  Hibás loop kihagyva: {stats['bad_loops']}")
    if stats["added_from_playlists"]:
        log(f"  Csak listában szereplő, forrásban nem lévő szám hozzáadva: {stats['added_from_playlists']}")
    return stats


def parse_path_maps(items):
    out = []
    for it in items or []:
        if "=" not in it:
            raise ValueError(f"Hibás útvonal-leképezés (várt forma: ELŐTAG=ÚJ_ELŐTAG): {it}")
        a, b = it.split("=", 1)
        out.append((a.strip(), b.strip()))
    return out


# ----------------------------------------------------------------------------
# Ablakos felület
# ----------------------------------------------------------------------------

def run_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, scrolledtext, ttk

    win = tk.Tk()
    win.title(f"DJ könyvtár konverter {VERSION}")
    win.geometry("820x980")
    try:                                   # ablak/tálca ikon (exe-ben a becsomagolt .ico)
        base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        win.iconbitmap(os.path.join(base, "vdj2rekordbox.ico"))
    except Exception:
        pass
    pad = {"padx": 8, "pady": 4}

    dbs = list(default_vdj_databases())

    LABEL = {"virtualdj": "VirtualDJ", "rekordbox": "Rekordbox", "serato": "Serato"}
    home = os.path.expanduser("~")

    sf0 = ttk.LabelFrame(win, text="1. Forrásprogram (ahonnan konvertálsz)")
    sf0.pack(fill="x", **pad)
    source_var = tk.StringVar(value="virtualdj")
    for v in SOURCES:
        ttk.Radiobutton(sf0, text=LABEL[v], variable=source_var, value=v).pack(side="left", padx=10, pady=2)

    frm = ttk.LabelFrame(win, text="2. Forrás")
    frm.pack(fill="x", **pad)
    hint = tk.StringVar()
    ttk.Label(frm, textvariable=hint).pack(anchor="w", padx=6)
    inner = ttk.Frame(frm)
    inner.pack(fill="x")
    lb = tk.Listbox(inner, height=3)
    lb.pack(side="left", fill="x", expand=True, padx=6, pady=6)
    for d in default_vdj_databases():
        lb.insert("end", d)
    bf = ttk.Frame(inner)
    bf.pack(side="right", padx=6)

    def add_db():
        src = source_var.get()
        if src == "serato":
            d = filedialog.askdirectory(title="A _Serato_ mappa (vagy a szülőmappája)")
            if d:
                lb.insert("end", d)
        else:
            ft = [("XML", "*.xml"), ("Minden fájl", "*.*")]
            for p in filedialog.askopenfilenames(title=f"{LABEL[src]} fájl kiválasztása", filetypes=ft):
                lb.insert("end", p)

    def del_db():
        for i in reversed(lb.curselection()):
            lb.delete(i)
    ttk.Button(bf, text="Hozzáad…", command=add_db).pack(fill="x", pady=2)
    ttk.Button(bf, text="Eltávolít", command=del_db).pack(fill="x", pady=2)

    pf = ttk.LabelFrame(win, text="3. Lejátszási listák mappája (csak VirtualDJ forrásnál; pl. Documents/VirtualDJ/Folders)")
    pf.pack(fill="x", **pad)
    pl_var = tk.StringVar()
    d0 = os.path.join(home, "Documents", "VirtualDJ", "Folders")
    if os.path.isdir(d0):
        pl_var.set(d0)
    ttk.Entry(pf, textvariable=pl_var).pack(side="left", fill="x", expand=True, padx=6, pady=6)
    ttk.Button(pf, text="Tallózás…",
               command=lambda: pl_var.set(filedialog.askdirectory() or pl_var.get())).pack(side="right", padx=6)

    tf = ttk.LabelFrame(win, text="4. Célprogram (ahová konvertálsz)")
    tf.pack(fill="x", **pad)
    target_var = tk.StringVar(value="rekordbox")
    for v in TARGETS:
        ttk.Radiobutton(tf, text=LABEL[v], variable=target_var, value=v).pack(side="left", padx=10, pady=2)

    of = ttk.LabelFrame(win, text="5. Kimenet")
    of.pack(fill="x", **pad)
    out_hint = tk.StringVar()
    ttk.Label(of, textvariable=out_hint).pack(anchor="w", padx=6)
    orow = ttk.Frame(of)
    orow.pack(fill="x")
    out_var = tk.StringVar(value=os.path.join(home, DEFAULT_OUT["rekordbox"]))

    last_src = [source_var.get()]

    def refresh(*_):
        src, tgt = source_var.get(), target_var.get()
        if src != last_src[0]:                          # másik forrásprogram: a régi lista nem érvényes
            lb.delete(0, "end")
            if src == "virtualdj":
                for d in default_vdj_databases():
                    lb.insert("end", d)
            last_src[0] = src
        hint.set({"virtualdj": "VirtualDJ_Database.xml (több is lehet, pl. külső meghajtókról)",
                  "rekordbox": "A Rekordbox által exportált XML (File → Export Collection in xml format)",
                  "serato": "A _Serato_ mappa (vagy az a mappa, amelyben van)"}[src])
        out_hint.set({"rekordbox": "Kimeneti XML fájl",
                      "serato": "Kimeneti mappa (a crate-ek ide kerülnek; MP3 címkék a helyükön módosulnak)",
                      "virtualdj": "A VirtualDJ mappa (pl. Documents\\VirtualDJ): a meglévő adatbázisba összefésül"}[tgt])
        cur = out_var.get()
        names = set(DEFAULT_OUT.values())
        if os.path.basename(cur) in names or cur == "":
            out_var.set(os.path.join(home, DEFAULT_OUT[tgt]))
    source_var.trace_add("write", refresh)
    target_var.trace_add("write", refresh)
    refresh()

    def pick_out():
        if target_var.get() == "rekordbox":
            out_var.set(filedialog.asksaveasfilename(
                defaultextension=".xml", initialfile="rekordbox.xml",
                filetypes=[("XML", "*.xml")]) or out_var.get())
        else:
            out_var.set(filedialog.askdirectory() or out_var.get())
    ttk.Entry(orow, textvariable=out_var).pack(side="left", fill="x", expand=True, padx=6, pady=6)
    ttk.Button(orow, text="Tallózás…", command=pick_out).pack(side="right", padx=6)

    xf = ttk.LabelFrame(win, text="Beállítások")
    xf.pack(fill="x", **pad)
    mem_var = tk.BooleanVar(value=False)
    miss_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(xf, text="A hot cue-kat memory cue-ként is mentse",
                    variable=mem_var).pack(anchor="w", padx=6)
    ttk.Checkbutton(xf, text="Hiányzó (nem létező) fájlok kihagyása",
                    variable=miss_var).pack(anchor="w", padx=6)
    tag_var = tk.BooleanVar(value=True)
    ow_var = tk.BooleanVar(value=False)
    ft_var = tk.BooleanVar(value=True)
    fn_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(xf, text="Serato cél: cue-k és beatgrid beírása az MP3 fájlokba (az eredetiről mentés készül)",
                    variable=tag_var).pack(anchor="w", padx=6)
    ttk.Checkbutton(xf, text="Serato cél: meglévő Serato cue/beatgrid adat felülírása",
                    variable=ow_var).pack(anchor="w", padx=6)
    ttk.Checkbutton(xf, text="VirtualDJ forrás: hiányzó címkék pótlása a fájlok ID3 adataiból",
                    variable=ft_var).pack(anchor="w", padx=6)
    ttk.Checkbutton(xf, text="VirtualDJ forrás: előadó/cím kinyerése a fájlnévből (\"Előadó - Cím\"), ha nincs címke",
                    variable=fn_var).pack(anchor="w", padx=6)
    ttk.Label(xf, text="Útvonal-átírás (ha más gépen/meghajtón lesz a zene), pl. C:\\Zene=D:\\Zene ; több: pontosvesszővel"
              ).pack(anchor="w", padx=6)
    map_var = tk.StringVar()
    ttk.Entry(xf, textvariable=map_var).pack(fill="x", padx=6, pady=(0, 6))

    sf = ttk.LabelFrame(win, text="Serato mappa (nem kötelező): a crate-ek közvetlen telepítése, pl. Zene\\_Serato_")
    sf.pack(fill="x", **pad)
    sin_var = tk.StringVar()
    ttk.Entry(sf, textvariable=sin_var).pack(side="left", fill="x", expand=True, padx=6, pady=6)
    ttk.Button(sf, text="Tallózás…",
               command=lambda: sin_var.set(filedialog.askdirectory() or sin_var.get())).pack(side="right", padx=6)

    bf2 = ttk.LabelFrame(win, text="Mentések helye (minden futás előtt automatikus mentés készül)")
    bf2.pack(fill="x", **pad)
    bk_var = tk.StringVar(value=default_backup_root())
    ttk.Entry(bf2, textvariable=bk_var).pack(side="left", fill="x", expand=True, padx=6, pady=6)
    ttk.Button(bf2, text="Tallózás…",
               command=lambda: bk_var.set(filedialog.askdirectory() or bk_var.get())).pack(side="right", padx=6)

    log_box = scrolledtext.ScrolledText(win, height=10, state="disabled")
    log_box.pack(fill="both", expand=True, **pad)

    def log(msg):
        log_box.configure(state="normal")
        log_box.insert("end", msg + "\n")
        log_box.see("end")
        log_box.configure(state="disabled")
        win.update_idletasks()

    def go():
        databases = list(lb.get(0, "end"))
        if not databases:
            messagebox.showwarning("Hiányzó adat", "Adj meg legalább egy VirtualDJ adatbázist.")
            return
        try:
            maps = parse_path_maps([s for s in map_var.get().split(";") if s.strip()])
            if source_var.get() == target_var.get():
                messagebox.showwarning("Hibás választás", "A forrás és a cél program nem lehet ugyanaz.")
                return
            convert(databases, out_var.get(), pl_var.get() or None, maps,
                    miss_var.get(), mem_var.get(), log, target_var.get(),
                    tag_var.get(), sin_var.get() or None, ow_var.get(), bk_var.get() or None,
                    source_var.get(), ft_var.get(), fn_var.get())
            messagebox.showinfo("Kész", "A konvertálás sikeres.\nA további lépéseket lásd a README-ben.")
        except Exception as e:
            log(f"HIBA: {e}")
            messagebox.showerror("Hiba", str(e))

    def open_restore():
        dlg = tk.Toplevel(win)
        dlg.title("Visszaállítás mentésből")
        dlg.geometry("640x380")
        dlg.transient(win)
        ttk.Label(dlg, text="Válaszd ki a mentést (legfrissebb elöl):").pack(anchor="w", padx=8, pady=(8, 2))
        box = tk.Listbox(dlg, height=10, exportselection=False)
        box.pack(fill="both", expand=True, padx=8)
        items = list_backups(bk_var.get() or None)
        for b in items:
            box.insert("end", f"{b['name']}   |  cél: {b['target']} fájl, forrás: {b['source']} fájl")
        if not items:
            box.insert("end", "(nincs mentés ebben a mappában)")
        src_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(dlg, text="A forrásfájlokat is állítsa vissza (VirtualDJ adatbázis, listák)",
                        variable=src_var).pack(anchor="w", padx=8, pady=4)

        def do_restore():
            sel = box.curselection()
            if not sel or not items:
                messagebox.showwarning("Nincs kijelölés", "Jelölj ki egy mentést.", parent=dlg)
                return
            b = items[sel[0]]
            if not messagebox.askyesno(
                    "Biztosan visszaállítod?",
                    "A cél fájlok visszakerülnek a mentés előtti állapotukba, az akkor még nem létezők törlődnek."
                    + ("\nA forrásfájlok (VirtualDJ) is felülíródnak a mentésbeli állapottal." if src_var.get() else "")
                    + "\n\nZárd be a VirtualDJ-t, a Seratót és a Rekordboxot.", parent=dlg):
                return
            try:
                restore_backup(b["dir"], src_var.get(), log)
                messagebox.showinfo("Kész", "A visszaállítás megtörtént.", parent=dlg)
            except Exception as e:
                log(f"HIBA: {e}")
                messagebox.showerror("Hiba", str(e), parent=dlg)
        ttk.Button(dlg, text="Visszaállítás", command=do_restore).pack(pady=8)

    bar = ttk.Frame(win)
    bar.pack(pady=8)
    ttk.Button(bar, text="Konvertálás", command=go).pack(side="left", padx=6)
    ttk.Button(bar, text="Visszaállítás mentésből…", command=open_restore).pack(side="left", padx=6)
    win.mainloop()


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="VirtualDJ adatbázis -> Rekordbox XML konverter",
        epilog="Paraméter nélkül ablakos felület indul.")
    ap.add_argument("-i", "--input", action="append", metavar="VirtualDJ_Database.xml",
                    help="VirtualDJ adatbázis (többször is megadható, pl. több meghajtóhoz)")
    ap.add_argument("-o", "--output", default="rekordbox.xml", help="kimeneti XML (alap: rekordbox.xml)")
    ap.add_argument("-p", "--playlists", metavar="MAPPA",
                    help="VirtualDJ lejátszási listák mappája (.vdjfolder/.vdjplaylist/.m3u)")
    ap.add_argument("-m", "--path-map", action="append", metavar="ELŐTAG=ÚJ",
                    help="útvonalelőtag átírása, pl. -m 'C:\\Zene=/Volumes/Zene'")
    ap.add_argument("--skip-missing", action="store_true", help="nem létező fájlok kihagyása")
    ap.add_argument("--also-memory-cues", action="store_true",
                    help="a hot cue-kat memory cue-ként is felveszi")
    ap.add_argument("-s", "--source", choices=SOURCES, default="virtualdj",
                    help="forrásprogram (alap: virtualdj). Rekordbox: -i rekordbox.xml, Serato: -i a _Serato_ mappa vagy szülője")
    ap.add_argument("-t", "--target", choices=TARGETS, default="rekordbox",
                    help="célprogram (alap: rekordbox). Serato és VirtualDJ esetén -o egy KIMENETI MAPPA")
    ap.add_argument("--write-serato-tags", action="store_true",
                    help="Serato: a cue-kat és a beatgridet az MP3 fájlok címkéibe is beírja (mentéssel)")
    ap.add_argument("--serato-install", metavar="MAPPA",
                    help="a kész crate-ek közvetlen telepítése a Serato _Serato_ mappájába (előtte mentés készül)")
    ap.add_argument("--backup-root", metavar="MAPPA",
                    help="a mentések helye (alap: Felhasználó/VDJ-Rekordbox-mentesek)")
    ap.add_argument("--no-file-tags", action="store_true",
                    help="VirtualDJ forrás: ne olvassa be a hiányzó címkéket a fájlok ID3 adataiból")
    ap.add_argument("--no-filename-parse", action="store_true",
                    help="VirtualDJ forrás: ne vegye ki az előadót/címet a fájlnévből ('Előadó - Cím')")
    ap.add_argument("--list-backups", action="store_true", help="a meglévő mentések listázása")
    ap.add_argument("--restore", metavar="MENTÉS_MAPPA",
                    help="visszaállítás egy korábbi mentésből (a célfájlokat; a mentés mappájának teljes útvonala)")
    ap.add_argument("--restore-source", action="store_true",
                    help="--restore mellett a forrásfájlokat (VirtualDJ adatbázis, listák) is visszaállítja")
    ap.add_argument("--overwrite-serato-tags", action="store_true",
                    help="a már meglévő Serato cue/beatgrid adatot is felülírja")
    args = ap.parse_args(argv)
    if args.list_backups:
        for b in list_backups(args.backup_root):
            print(f"{b['name']}   cél: {b['target']} fájl, forrás: {b['source']} fájl   {b['dir']}")
        return 0
    if args.restore:
        try:
            restore_backup(args.restore, args.restore_source)
        except Exception as e:
            print(f"HIBA: {e}", file=sys.stderr)
            return 1
        return 0
    if args.output == "rekordbox.xml" and args.target != "rekordbox":
        args.output = DEFAULT_OUT[args.target]
    if args.source == args.target:
        ap.error("a forrás és a cél program nem lehet ugyanaz")

    if not args.input:
        defaults = default_vdj_databases() if args.source == "virtualdj" else []
        if len(sys.argv) <= 1:
            try:
                run_gui()
                return 0
            except Exception as e:
                print(f"Az ablakos felület nem indítható ({e}). Használd a parancssort, lásd --help.")
                return 1
        if not defaults:
            ap.error("add meg a forrást: -i útvonal (VirtualDJ_Database.xml / rekordbox.xml / _Serato_ mappa)")
        args.input = defaults
    try:
        convert(args.input, args.output, args.playlists, parse_path_maps(args.path_map),
                args.skip_missing, args.also_memory_cues, print, args.target,
                args.write_serato_tags, args.serato_install, args.overwrite_serato_tags, args.backup_root,
                args.source, not args.no_file_tags, not args.no_filename_parse)
    except Exception as e:
        print(f"HIBA: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
