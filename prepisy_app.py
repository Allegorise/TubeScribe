"""
TubeScribe — malá Windows aplikace, která stáhne přepisy (titulky)
všech videí z YouTube playlistu do vybrané složky. Soubory pojmenuje podle
názvu videa a už stažená videa přeskočí. Rozhraní je ve více jazycích.
"""

import json
import os
import queue
import re
import sys
import textwrap
import threading
import tkinter as tk
import unicodedata
from pathlib import Path
from tkinter import filedialog, messagebox
from urllib.parse import parse_qs, urlparse

import customtkinter as ctk
import yt_dlp

from preklady import JAZYKY, TEXTY, jazyk_systemu

ZAKAZANE_ZNAKY = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
ID_Z_URL = re.compile(r"[?&]v=([\w-]{11})")


# ---------------------------------------------------------------- logika ----

def bezpecny_nazev(nazev: str) -> str:
    nazev = ZAKAZANE_ZNAKY.sub("_", nazev).strip().rstrip(".")
    return nazev[:180] or "bez_nazvu"


def zakladni_kod(kod: str) -> str:
    """'en-US' → 'en', 'ar-orig' → 'ar', 'zh-Hans' → 'zh'."""
    return (kod or "").split("-")[0].lower()


def puvodni_jazyk(info: dict):
    """Základní kód původního jazyka videa, nebo None.

    Videa s AI dabingem mají automatické titulky „-orig“ pro každou zvukovou stopu,
    proto nestačí vzít první „-orig“ — rozhoduje jazyk videa, případně původní zvuková stopa.
    """
    if info.get("language"):
        return zakladni_kod(info["language"])
    stopy = [f for f in info.get("formats") or []
             if f.get("language") and f.get("acodec") not in (None, "none")]
    if stopy:
        nejlepsi = max(stopy, key=lambda f: f.get("language_preference") or -1)
        if (nejlepsi.get("language_preference") or -1) > 0 or len({f["language"] for f in stopy}) == 1:
            return zakladni_kod(nejlepsi["language"])
    origy = [k for k in info.get("automatic_captions") or {} if k.endswith("-orig")]
    return zakladni_kod(origy[0]) if len(origy) == 1 else None


def vyber_titulky(info: dict, cilovy_jazyk: str = "orig"):
    """Vrátí (kód, seznam formátů, druh) nebo None. druh: 'manual' | 'auto' | 'dub'.

    cilovy_jazyk "orig" = původní jazyk videa; jinak kód jazyka (např. "cs", "de").
    Když zvolený jazyk není k dispozici, vrátí None (volající pak použije původní).
    Automatické překlady YouTube (URL s tlang=) se nepoužívají — YouTube jejich stažení
    blokuje (HTTP 429). K dispozici jsou jen ruční titulky a přepisy zvukových stop.
    """
    rucni = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    auto = info.get("automatic_captions") or {}
    puvodni = puvodni_jazyk(info)

    def najdi(slovnik, jazyk, bez_orig=False):
        if jazyk in slovnik:
            return jazyk
        for kod in slovnik:
            if bez_orig and kod.endswith("-orig"):
                continue
            if zakladni_kod(kod) == zakladni_kod(jazyk):
                return kod
        return None

    if cilovy_jazyk and cilovy_jazyk != "orig":
        kod = najdi(rucni, cilovy_jazyk)
        if kod:
            return kod, rucni[kod], "manual"
        zaklad = zakladni_kod(cilovy_jazyk)
        if f"{zaklad}-orig" in auto:  # původní zvuk, nebo přepis AI dabingu
            return f"{zaklad}-orig", auto[f"{zaklad}-orig"], ("auto" if zaklad == puvodni else "dub")
        if zaklad == puvodni:
            kod = najdi(auto, cilovy_jazyk, bez_orig=True)
            if kod:
                return kod, auto[kod], "auto"
        return None

    if puvodni:
        kod = najdi(rucni, puvodni)
        if kod:
            return kod, rucni[kod], "manual"
        if f"{puvodni}-orig" in auto:
            return f"{puvodni}-orig", auto[f"{puvodni}-orig"], "auto"
        kod = najdi(auto, puvodni, bez_orig=True)
        if kod:
            return kod, auto[kod], "auto"
    # původní jazyk neznámý nebo bez titulků → angličtina, pak jakékoli ruční
    kod = najdi(rucni, "en")
    if kod:
        return kod, rucni[kod], "manual"
    if "en-orig" in auto:
        return "en-orig", auto["en-orig"], "auto"
    if rucni:
        kod = next(iter(rucni))
        return kod, rucni[kod], "manual"
    origy = [k for k in auto if k.endswith("-orig")]
    if origy:
        return origy[0], auto[origy[0]], "auto"
    return None


# hezké (původní) názvy běžných jazyků; ostatní se berou z YouTube
BEZNE_JAZYKY = {
    "cs": "Čeština", "sk": "Slovenčina", "en": "English", "es": "Español", "de": "Deutsch",
    "fr": "Français", "it": "Italiano", "pt": "Português", "pl": "Polski", "nl": "Nederlands",
    "ru": "Русский", "uk": "Українська", "zh-Hans": "中文（简体）", "zh-Hant": "中文（繁體）",
    "ja": "日本語", "ko": "한국어", "hi": "हिन्दी",
}


# anglické názvy, aby šlo hledat i „czech“, „german“…
ANGLICKE_NAZVY = {
    "cs": "Czech", "sk": "Slovak", "en": "English", "es": "Spanish", "de": "German",
    "fr": "French", "it": "Italian", "pt": "Portuguese", "pl": "Polish", "nl": "Dutch",
    "ru": "Russian", "uk": "Ukrainian", "zh-Hans": "Chinese Simplified",
    "zh-Hant": "Chinese Traditional", "ja": "Japanese", "ko": "Korean", "hi": "Hindi",
}


def bez_diakritiky(text: str) -> str:
    return "".join(z for z in unicodedata.normalize("NFKD", text.lower())
                   if not unicodedata.combining(z))


def jazyky_videa(info: dict) -> list[tuple[str, str, str]]:
    """Jazyky, které jde opravdu stáhnout, jako [(kód, název, druh)].

    druh: 'manual' (ruční titulky), 'orig' (původní zvuk), 'dub' (přepis AI dabingu).
    """
    rucni = {k: v for k, v in (info.get("subtitles") or {}).items() if k != "live_chat"}
    auto = info.get("automatic_captions") or {}
    puvodni = puvodni_jazyk(info)

    def nazev(kod, formaty):
        if kod in BEZNE_JAZYKY:
            return BEZNE_JAZYKY[kod]
        jmeno = next((f.get("name") for f in formaty if f.get("name")), None) or kod
        return re.sub(r"\s*\((Original|auto-generated)\)$", "", jmeno)

    vysledek = [(kod, nazev(kod, formaty), "manual") for kod, formaty in rucni.items()]
    se_rucnimi = {zakladni_kod(kod) for kod in rucni}
    for kod, formaty in auto.items():
        if not kod.endswith("-orig"):
            continue
        zaklad = kod.removesuffix("-orig")
        if zaklad not in se_rucnimi:
            vysledek.append((zaklad, nazev(zaklad, formaty), "orig" if zaklad == puvodni else "dub"))
    if puvodni and puvodni not in se_rucnimi and not any(k == puvodni for k, _, _ in vysledek):
        kod = next((k for k in auto if zakladni_kod(k) == puvodni and not k.endswith("-orig")), None)
        if kod:  # starší videa mají automatické titulky bez přípony -orig
            vysledek.append((kod, nazev(kod, auto[kod]), "orig"))

    poradi = {"manual": 0, "orig": 1, "dub": 2}
    return sorted(vysledek, key=lambda p: (poradi[p[2]], bez_diakritiky(p[1])))


def nacti_prehled(url: str):
    """Načte název, počet videí a jazyky přepisu (podle prvního videa)."""
    ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                "logger": TichyLogger()}
    with yt_dlp.YoutubeDL({**ydl_opts, "extract_flat": "in_playlist"}) as ydl:
        prehled = ydl.extract_info(url, download=False)
    polozky = [p for p in (prehled.get("entries") or []) if p]
    if not polozky:  # jedno video
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
        return info.get("title") or "", 1, jazyky_videa(info), False
    prvni = polozky[0]
    url_prvniho = prvni.get("url") or f"https://www.youtube.com/watch?v={prvni.get('id')}"
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url_prvniho, download=False)
    return prehled.get("title") or "", len(polozky), jazyky_videa(info), True


def nactene_id(slozka: Path) -> set[str]:
    """ID videí, jejichž přepisy už ve složce jsou (čte se z odkazu v hlavičce souboru)."""
    ids = set()
    for soubor in slozka.glob("*.txt"):
        try:
            with soubor.open(encoding="utf-8") as f:
                for _ in range(3):
                    shoda = ID_Z_URL.search(f.readline())
                    if shoda:
                        ids.add(shoda.group(1))
                        break
        except (OSError, UnicodeDecodeError):
            continue
    return ids


def json3_na_text(data: dict, s_casy: bool) -> str:
    radky = []
    for udalost in data.get("events", []):
        segmenty = udalost.get("segs")
        if not segmenty:
            continue
        text = "".join(s.get("utf8", "") for s in segmenty).replace("\n", " ").strip()
        if not text:
            continue
        if s_casy:
            sekundy = udalost.get("tStartMs", 0) // 1000
            h, zbytek = divmod(sekundy, 3600)
            m, s = divmod(zbytek, 60)
            radky.append(f"[{h:02d}:{m:02d}:{s:02d}] {text}")
        else:
            radky.append(text)

    vysledek = []
    for r in radky:
        if not vysledek or vysledek[-1] != r:
            vysledek.append(r)
    return "\n".join(vysledek) + "\n"


def over_odkaz(url: str):
    """Vrátí None, pokud odkaz vypadá jako YouTube playlist/video, jinak (klíč textu, parametry)."""
    p = urlparse(url)
    host = (p.hostname or "").lower()
    for predpona in ("www.", "m.", "music."):
        host = host.removeprefix(predpona)
    if p.scheme not in ("http", "https") or host not in ("youtube.com", "youtu.be"):
        return "bad_url", {}

    dotaz = parse_qs(p.query)
    if "list" in dotaz:
        id_playlistu = dotaz["list"][0]
        # běžná ID mají 18–41 znaků (PL…, UU…, OLAK5uy_…); jen automatické mixy RD… bývají kratší
        min_delka = 13 if id_playlistu.startswith("RD") else 18
        if not re.fullmatch(r"[\w-]+", id_playlistu) or len(id_playlistu) < min_delka:
            return "short_id", {"n": len(id_playlistu)}
        return None
    if host == "youtu.be" and re.fullmatch(r"/[\w-]{11}/?", p.path):
        return None
    if re.fullmatch(r"[\w-]{11}", dotaz.get("v", [""])[0]):
        return None
    if re.match(r"/(shorts|live)/[\w-]{11}", p.path):
        return None
    return "bad_url", {}


# (hledané fráze v chybě od yt-dlp, klíč srozumitelné hlášky) — na pořadí záleží
PRAVIDLA_CHYB = [
    (("getaddrinfo", "urlopen error", "timed out", "network is unreachable",
      "connection", "name resolution", "ssl"), "err_network"),
    (("confirm your age", "age-restricted", "inappropriate for some users"), "vid_age"),
    (("not a bot", "http error 429", "too many requests"), "err_bot"),
    (("members-only", "members only", "join this channel"), "vid_members"),
    (("private video", "video is private"), "vid_private"),
    (("unsupported url",), "bad_url"),
    (("does not exist", "http error 400", "http error 404"), "err_playlist"),
    (("unavailable", "not available", "has been removed", "blocked"), "vid_unavailable"),
]


def popis_chyby(e: Exception, t, u_videa=False) -> str:
    """Převede chybu na srozumitelnou hlášku v jazyce rozhraní."""
    puvodni = str(e).replace("ERROR: ", "").strip()
    if not isinstance(e, yt_dlp.utils.YoutubeDLError) and isinstance(e, RuntimeError):
        return puvodni  # naše vlastní, už přeložená hláška
    mala = puvodni.lower()
    for fraze, klic in PRAVIDLA_CHYB:
        if u_videa and klic == "err_playlist":
            continue
        if any(f in mala for f in fraze):
            return t(klic)
    return puvodni if u_videa else f"{t('err_unknown')}\n\n{puvodni}"


class TichyLogger:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def stahni_playlist(url_playlistu, slozka: Path, s_casy, prepsat, log, prubeh, zastavit, t,
                    cilovy_jazyk="orig"):
    """t(klíč, **parametry) vrací text v jazyce rozhraní."""
    ydl_opts = {"quiet": True, "no_warnings": True, "skip_download": True,
                "logger": TichyLogger()}

    log(t("log_loading"))
    with yt_dlp.YoutubeDL({**ydl_opts, "extract_flat": "in_playlist"}) as ydl:
        playlist = ydl.extract_info(url_playlistu, download=False)

    polozky = [p for p in (playlist.get("entries") or [playlist]) if p]
    slozka.mkdir(parents=True, exist_ok=True)
    hotova_id = set() if prepsat else nactene_id(slozka)

    log(t("log_playlist", title=playlist.get("title"), n=len(polozky)))
    log(t("log_saving", folder=slozka))
    log(t("log_existing", n=len(hotova_id)) + "\n")
    prubeh(0, len(polozky))

    ok, preskoceno, chyby = 0, 0, []
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        for i, polozka in enumerate(polozky, 1):
            if zastavit.is_set():
                log("\n" + t("log_stopped"))
                break
            url = polozka.get("url") or polozka.get("webpage_url") or \
                f"https://www.youtube.com/watch?v={polozka.get('id')}"
            nazev = polozka.get("title") or polozka.get("id")
            prefix = f"[{i}/{len(polozky)}]"

            cil = slozka / f"{bezpecny_nazev(nazev)}.txt"
            if polozka.get("id") in hotova_id or (cil.exists() and not prepsat):
                log(f"{prefix} {t('log_skipped')}: {nazev}")
                preskoceno += 1
                prubeh(i, len(polozky))
                continue

            try:
                info = ydl.extract_info(url, download=False)
                nazev = info.get("title") or nazev
                cil = slozka / f"{bezpecny_nazev(nazev)}.txt"

                vyber = vyber_titulky(info, cilovy_jazyk)
                if not vyber and cilovy_jazyk != "orig":
                    vyber = vyber_titulky(info, "orig")
                    if vyber:
                        log(f"{prefix} {t('log_fallback', lang=cilovy_jazyk)}")
                if not vyber:
                    raise RuntimeError(t("err_no_subs"))
                kod, formaty, druh = vyber
                popisek = {"manual": "", "auto": t("auto"), "dub": t("dubbed")}[druh]

                fmt = next((f for f in formaty if f.get("ext") == "json3"), None)
                if not fmt:
                    raise RuntimeError(t("err_no_json3"))

                data = json.loads(ydl.urlopen(fmt["url"]).read().decode("utf-8"))
                text = json3_na_text(data, s_casy)

                hlavicka = (f"{nazev}\n{info.get('webpage_url', url)}\n"
                            f"{t('hdr_lang')}: {kod}{f' ({popisek})' if popisek else ''}\n\n")
                cil.write_text(hlavicka + text, encoding="utf-8")
                log(f"{prefix} OK [{kod}{f', {popisek}' if popisek else ''}]: {nazev}")
                ok += 1
            except Exception as e:
                zprava = popis_chyby(e, t, u_videa=True)
                log(f"{prefix} {t('log_error')}: {nazev} — {zprava}")
                chyby.append(f"{nazev} ({url}): {zprava}")
            prubeh(i, len(polozky))

    log("\n" + t("log_done", ok=ok, skip=preskoceno, err=len(chyby)))
    if chyby:
        (slozka / "_chyby.txt").write_text("\n".join(chyby) + "\n", encoding="utf-8")
        log(t("log_errfile", path=slozka / "_chyby.txt"))
    return ok, preskoceno, len(chyby)


# --------------------------------------------------------------- nastavení ----

def slozka_aplikace() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).parent


def nastav_ikonu(okno):
    """Ikona okna — v .exe je přibalená v dočasné složce PyInstalleru (sys._MEIPASS)."""
    ikona = Path(getattr(sys, "_MEIPASS", Path(__file__).parent)) / "ikona.ico"
    if ikona.exists():
        # CustomTkinter po ~200 ms nastaví vlastní ikonu → naši nastavíme až po něm
        okno.after(300, lambda: okno.iconbitmap(str(ikona)))


SOUBOR_NASTAVENI = slozka_aplikace() / "TubeScribe_config.json"
# dřívější názvy souboru s nastavením — při prvním spuštění se převezmou
STARE_SOUBORY_NASTAVENI = [slozka_aplikace() / "YoutubeTranscribe_config.json",
                           slozka_aplikace() / "YouTubePrepisy_nastaveni.json"]


def nacti_nastaveni() -> dict:
    for stary in STARE_SOUBORY_NASTAVENI:
        try:
            if stary.exists() and not SOUBOR_NASTAVENI.exists():
                stary.rename(SOUBOR_NASTAVENI)
        except OSError:
            pass
    try:
        return json.loads(SOUBOR_NASTAVENI.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def uloz_nastaveni(data: dict):
    try:
        SOUBOR_NASTAVENI.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    except OSError:
        pass  # např. aplikace běží z místa bez práva zápisu — nevadí


def vychozi_slozka() -> str:
    stazene = Path.home() / "Downloads"
    for nazev in ("Transcipts", "Transcripts"):
        if (stazene / nazev).is_dir():
            return str(stazene / nazev)
    return str(stazene / "Transcripts")


# --------------------------------------------------------------------- GUI ----

ACCENT = ("#E0313B", "#E5484D")
ACCENT_HOVER = ("#C42630", "#C93A40")
POZADI = ("#F3F3F6", "#161618")
KARTA = ("#FFFFFF", "#212124")
OKRAJ = ("#E3E3E8", "#2D2D32")
TLUMENA = ("#6B6B76", "#9D9DA8")
SEKUNDARNI = ("#EDEDF1", "#2C2C31")
SEKUNDARNI_HOVER = ("#E0E0E6", "#37373D")
TEXT = ("#18181B", "#F2F2F4")


class VyberJazyka(ctk.CTkToplevel):
    """Okénko s vyhledáváním pro výběr jazyka přepisu (jazyků bývá i přes 150)."""

    def __init__(self, master, polozky, aktualni, pri_vyberu, nadpis, hledat, pismo):
        super().__init__(master, fg_color=KARTA)
        self.title(nadpis)
        self.geometry(f"400x520+{master.winfo_rootx() + 190}+{master.winfo_rooty() + 120}")
        self.resizable(False, True)
        self.transient(master)
        nastav_ikonu(self)
        self.pri_vyberu = pri_vyberu
        self.polozky = polozky  # [(kód, popisek)]

        self.hledani = ctk.CTkEntry(self, placeholder_text=hledat, height=38, corner_radius=10,
                                    border_width=1, border_color=OKRAJ, fg_color=POZADI,
                                    text_color=TEXT, font=pismo)
        self.hledani.pack(fill="x", padx=14, pady=(14, 8))
        self.hledani.bind("<KeyRelease>", lambda e: self._filtruj())
        self.hledani.bind("<Return>", lambda e: self._prvni())
        self.bind("<Escape>", lambda e: self.destroy())

        self.seznam = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.seznam.pack(fill="both", expand=True, padx=8, pady=(0, 12))
        self.tlacitka = []
        for kod, popisek in polozky:
            tl = ctk.CTkButton(self.seznam, text=popisek, anchor="w", height=32, corner_radius=8,
                               fg_color=SEKUNDARNI if kod == aktualni else "transparent",
                               hover_color=SEKUNDARNI_HOVER,
                               text_color=ACCENT if kod == aktualni else TEXT, font=pismo,
                               command=lambda k=kod: self._vyber(k))
            tl.pack(fill="x", padx=4, pady=1)
            hledany = bez_diakritiky(f"{popisek} {ANGLICKE_NAZVY.get(kod, '')}")
            self.tlacitka.append((kod, hledany, tl))

        self.after(150, self._aktivuj)

    def _aktivuj(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass
        self.hledani.focus_set()

    def _viditelne(self):
        dotaz = bez_diakritiky(self.hledani.get().strip())
        return [(k, tl) for k, text, tl in self.tlacitka
                if not dotaz or dotaz in text or dotaz == k.lower()]

    def _filtruj(self):
        for _, _, tl in self.tlacitka:
            tl.pack_forget()
        for _, tl in self._viditelne():
            tl.pack(fill="x", padx=4, pady=1)

    def _prvni(self):
        viditelne = self._viditelne()
        if viditelne:
            self._vyber(viditelne[0][0])

    def _vyber(self, kod):
        self.destroy()
        self.pri_vyberu(kod)


class Aplikace(ctk.CTk):
    def __init__(self):
        ctk.set_appearance_mode("system")
        super().__init__(fg_color=POZADI)
        self.geometry("780x820")
        self.minsize(680, 640)
        nastav_ikonu(self)

        self.nastaveni = nacti_nastaveni()
        self.fronta = queue.Queue()
        self.zastavit = threading.Event()
        self.vlakno = None

        jazyk = self.nastaveni.get("jazyk")
        self.jazyk = jazyk if jazyk in TEXTY else jazyk_systemu()

        self.var_url = tk.StringVar(value=self.nastaveni.get("posledni_url", ""))
        self.var_slozka = tk.StringVar(value=self.nastaveni.get("slozka") or vychozi_slozka())
        self.var_casy = tk.BooleanVar(value=self.nastaveni.get("casy", False))
        self.var_prepsat = tk.BooleanVar(value=False)
        self.navod_videt = self.nastaveni.get("navod_videt", True)

        # jazyk přepisu: "orig" = původní jazyk videa, jinak kód (cs, en, zh-Hans…)
        # před načtením jen „původní jazyk“ — ostatní nabídka závisí na konkrétním videu
        self.kod_prepisu = "orig"
        self.jazyky_prepisu = []
        self.nacteno = None  # (název, počet videí, je_playlist) po kliknutí na Načíst
        self.var_url.trace_add("write", lambda *_: self._url_zmenen())

        self._postav_okno()
        self.after(100, self._zpracuj_frontu)
        self.protocol("WM_DELETE_WINDOW", self._zavrit)

    # --- jazyk ---

    def t(self, klic, **parametry):
        text = TEXTY[self.jazyk].get(klic) or TEXTY["en"][klic]
        return text.format(**parametry) if parametry else text

    def _pismo(self, velikost, tucne=False):
        _, normalni, tucne_pismo = JAZYKY[self.jazyk]
        if tucne and tucne_pismo == normalni:
            return ctk.CTkFont(normalni, velikost, weight="bold")
        return ctk.CTkFont(tucne_pismo if tucne else normalni, velikost)

    def _zalom(self, text):
        # Tk kreslí dlouhé řádky po kouscích (~75 znaků) a na hranici rozbije skládání
        # znaků dévanágarí → hindské texty ručně zalomíme na kratší řádky
        return "\n".join(textwrap.wrap(text, 70)) if self.jazyk == "hi" else text

    def _zmen_jazyk(self, nazev):
        kod = next(k for k, v in JAZYKY.items() if v[0] == nazev)
        if kod == self.jazyk:
            return
        self.jazyk = kod
        self.nastaveni["jazyk"] = kod
        uloz_nastaveni(self.nastaveni)
        self.hlavni.destroy()
        self._postav_okno()

    # --- stavební prvky ---

    def _karta(self, cislo, nadpis):
        karta = ctk.CTkFrame(self.hlavni, fg_color=KARTA, corner_radius=14,
                             border_width=1, border_color=OKRAJ)
        karta.pack(fill="x", pady=(0, 12))
        hlava = ctk.CTkFrame(karta, fg_color="transparent")
        hlava.pack(fill="x", padx=18, pady=(14, 8))
        if cislo:
            ctk.CTkLabel(hlava, text=str(cislo), width=24, height=24, corner_radius=12,
                         fg_color=ACCENT, text_color="#FFFFFF",
                         font=ctk.CTkFont("Segoe UI Semibold", 12)).pack(side="left", padx=(0, 10))
        ctk.CTkLabel(hlava, text=nadpis, font=self.f_karta, text_color=TEXT).pack(side="left")
        telo = ctk.CTkFrame(karta, fg_color="transparent")
        telo.pack(fill="x", padx=18, pady=(0, 16))
        return hlava, telo

    def _tl_sekundarni(self, rodic, text, prikaz, sirka=110):
        return ctk.CTkButton(rodic, text=text, command=prikaz, width=sirka, height=38,
                             corner_radius=10, fg_color=SEKUNDARNI, hover_color=SEKUNDARNI_HOVER,
                             text_color=TEXT, font=self.f_text)

    def _pole(self, rodic, promenna):
        return ctk.CTkEntry(rodic, textvariable=promenna, height=38, corner_radius=10,
                            border_width=1, border_color=OKRAJ, fg_color=POZADI,
                            text_color=TEXT, font=ctk.CTkFont("Segoe UI", 13))

    def _postav_okno(self):
        t = self.t
        self.title(t("title"))
        self.f_nadpis = self._pismo(24, tucne=True)
        self.f_karta = self._pismo(14, tucne=True)
        self.f_text = self._pismo(13)
        self.f_maly = self._pismo(12)
        self.f_tlacitko = self._pismo(15, tucne=True)

        self.hlavni = ctk.CTkFrame(self, fg_color="transparent")
        self.hlavni.pack(fill="both", expand=True, padx=26, pady=22)

        # hlavička + výběr jazyka
        hlavicka = ctk.CTkFrame(self.hlavni, fg_color="transparent")
        hlavicka.pack(fill="x", pady=(0, 18))
        ctk.CTkLabel(hlavicka, text="▶", width=46, height=46, corner_radius=12,
                     fg_color=ACCENT, text_color="#FFFFFF",
                     font=ctk.CTkFont("Segoe UI", 20)).pack(side="left", padx=(0, 14))

        self.menu_jazyk = ctk.CTkOptionMenu(
            hlavicka, values=[v[0] for v in JAZYKY.values()], command=self._zmen_jazyk,
            width=130, height=32, corner_radius=10, fg_color=SEKUNDARNI,
            button_color=SEKUNDARNI, button_hover_color=SEKUNDARNI_HOVER, text_color=TEXT,
            font=ctk.CTkFont("Segoe UI", 13), dropdown_font=ctk.CTkFont("Segoe UI", 13))
        self.menu_jazyk.set(JAZYKY[self.jazyk][0])
        self.menu_jazyk.pack(side="right", anchor="n")

        texty = ctk.CTkFrame(hlavicka, fg_color="transparent")
        texty.pack(side="left", fill="x", expand=True)
        ctk.CTkLabel(texty, text=t("title"), font=self.f_nadpis,
                     text_color=TEXT, anchor="w").pack(anchor="w")
        ctk.CTkLabel(texty, text=self._zalom(t("subtitle")), font=self.f_text, text_color=TLUMENA,
                     anchor="w", justify="left", wraplength=520).pack(anchor="w")

        # 1 — odkaz + návod
        hlava, telo = self._karta(1, t("card_url"))
        self.tl_navod = ctk.CTkButton(hlava, text="", width=10, height=24, fg_color="transparent",
                                      hover_color=SEKUNDARNI, text_color=ACCENT,
                                      font=self.f_maly, command=self._prepni_navod)
        self.tl_navod.pack(side="right")

        self.ram_navod = ctk.CTkFrame(telo, fg_color=POZADI, corner_radius=10)
        kroky = t("steps")
        for i, krok in enumerate(kroky, 1):
            radek = ctk.CTkFrame(self.ram_navod, fg_color="transparent")
            radek.pack(fill="x", padx=14, pady=(10 if i == 1 else 2, 10 if i == len(kroky) else 2))
            ctk.CTkLabel(radek, text=f"{i}.", width=18, anchor="w", font=self.f_maly,
                         text_color=ACCENT).pack(side="left")
            ctk.CTkLabel(radek, text=self._zalom(krok), anchor="w", justify="left", wraplength=620,
                         font=self.f_maly, text_color=TLUMENA).pack(side="left", fill="x")

        self.ram_url = ctk.CTkFrame(telo, fg_color="transparent")
        self.ram_url.pack(fill="x")
        self._pole(self.ram_url, self.var_url).pack(side="left", fill="x", expand=True)
        self._tl_sekundarni(self.ram_url, t("paste"), self._vloz_ze_schranky, 90) \
            .pack(side="left", padx=(8, 0))
        self.tl_nacist = self._tl_sekundarni(self.ram_url, t("load"), self._nacti, 110)
        self.tl_nacist.pack(side="left", padx=(8, 0))
        self._ukaz_navod(self.navod_videt)

        ram_jazyk = ctk.CTkFrame(telo, fg_color="transparent")
        ram_jazyk.pack(fill="x", pady=(12, 0))
        ctk.CTkLabel(ram_jazyk, text=t("lang_label"), font=self.f_text,
                     text_color=TEXT).pack(side="left", padx=(0, 10))
        self.tl_jazyk_prepisu = ctk.CTkButton(
            ram_jazyk, text="", anchor="w", width=330, height=34, corner_radius=10,
            fg_color=SEKUNDARNI, hover_color=SEKUNDARNI_HOVER, text_color=TEXT,
            font=ctk.CTkFont("Segoe UI", 13), command=self._otevri_vyber_jazyka)
        self.tl_jazyk_prepisu.pack(side="left")
        self.lbl_nacteno = ctk.CTkLabel(telo, text="", font=self.f_maly, text_color=TLUMENA,
                                        anchor="w", justify="left", wraplength=680)
        self.lbl_nacteno.pack(fill="x", pady=(6, 0))
        self._obnov_jazyk_prepisu()

        # 2 — složka
        _, telo = self._karta(2, t("card_folder"))
        radek = ctk.CTkFrame(telo, fg_color="transparent")
        radek.pack(fill="x")
        self._pole(radek, self.var_slozka).pack(side="left", fill="x", expand=True)
        self._tl_sekundarni(radek, t("browse"), self._vyber_slozku).pack(side="left", padx=(8, 0))
        self._tl_sekundarni(radek, t("open"), self._otevri_slozku, 90).pack(side="left", padx=(8, 0))

        volby = ctk.CTkFrame(telo, fg_color="transparent")
        volby.pack(fill="x", pady=(14, 0))
        for text, promenna in ((t("opt_times"), self.var_casy),
                               (t("opt_overwrite"), self.var_prepsat)):
            ctk.CTkSwitch(volby, text=text, variable=promenna, font=self.f_text,
                          text_color=TEXT, progress_color=ACCENT, switch_width=40,
                          switch_height=20).pack(side="left", padx=(0, 24))

        # akce
        akce = ctk.CTkFrame(self.hlavni, fg_color="transparent")
        akce.pack(fill="x", pady=(4, 12))
        self.tl_start = ctk.CTkButton(akce, text=t("start"), height=46, corner_radius=12,
                                      fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                      font=self.f_tlacitko, command=self._start)
        self.tl_start.pack(side="left", fill="x", expand=True)
        self.tl_stop = self._tl_sekundarni(akce, t("stop"), self._stop)
        self.tl_stop.configure(height=46, corner_radius=12)

        # průběh + log
        karta = ctk.CTkFrame(self.hlavni, fg_color=KARTA, corner_radius=14,
                             border_width=1, border_color=OKRAJ)
        karta.pack(fill="both", expand=True)
        stav = ctk.CTkFrame(karta, fg_color="transparent")
        stav.pack(fill="x", padx=18, pady=(14, 8))
        self.lbl_stav = ctk.CTkLabel(stav, text=t("ready"), font=self.f_karta, text_color=TEXT)
        self.lbl_stav.pack(side="left")
        self.lbl_pocet = ctk.CTkLabel(stav, text="", font=self.f_maly, text_color=TLUMENA)
        self.lbl_pocet.pack(side="right")
        self.prubeh = ctk.CTkProgressBar(karta, height=8, corner_radius=4,
                                         progress_color=ACCENT, fg_color=SEKUNDARNI)
        self.prubeh.set(0)
        self.prubeh.pack(fill="x", padx=18)
        pismo_logu = (ctk.CTkFont("Cascadia Mono", 12) if JAZYKY[self.jazyk][1] == "Segoe UI"
                      else self._pismo(12))
        self.log_text = ctk.CTkTextbox(karta, fg_color=POZADI, corner_radius=10, text_color=TLUMENA,
                                       font=pismo_logu, wrap="word", border_width=0,
                                       state="disabled")
        self.log_text.pack(fill="both", expand=True, padx=18, pady=(12, 16))

    # --- akce ---

    def _ukaz_navod(self, videt):
        self.navod_videt = videt
        if videt:
            self.ram_navod.pack(fill="x", pady=(0, 12), before=self.ram_url)
            self.tl_navod.configure(text=self.t("guide_hide"))
        else:
            self.ram_navod.pack_forget()
            self.tl_navod.configure(text=self.t("guide_show"))

    def _prepni_navod(self):
        self._ukaz_navod(not self.navod_videt)
        self.nastaveni["navod_videt"] = self.navod_videt
        uloz_nastaveni(self.nastaveni)

    # --- jazyk přepisu ---

    def _popisky_jazyku(self):
        """[(kód, popisek)] pro výběr — první vždy „původní jazyk videa“."""
        polozky = [("orig", self.t("lang_orig"))]
        poznamky = {"manual": self.t("manual"), "orig": self.t("auto"), "dub": self.t("dubbed")}
        for kod, nazev, druh in self.jazyky_prepisu:
            polozky.append((kod, f"{nazev}  ({kod})  —  {poznamky[druh]}"))
        return polozky

    def _obnov_jazyk_prepisu(self):
        popisky = dict(self._popisky_jazyku())
        if self.kod_prepisu not in popisky:
            self.kod_prepisu = "orig"
        self.tl_jazyk_prepisu.configure(text=f"{popisky[self.kod_prepisu]}   ▾")
        if self.nacteno:
            nazev, pocet, je_playlist = self.nacteno
            nazev = nazev if len(nazev) <= 60 else nazev[:57] + "…"
            if je_playlist:
                text = self.t("loaded", title=nazev, n=pocet)
                if pocet > 1:
                    text += f"  ({self.t('langs_first')})"
            else:
                text = self.t("loaded_one", title=nazev)
        else:
            text = self.t("load_hint")
        self.lbl_nacteno.configure(text=self._zalom(text))

    def _otevri_vyber_jazyka(self):
        VyberJazyka(self, self._popisky_jazyku(), self.kod_prepisu, self._nastav_jazyk_prepisu,
                    self.t("lang_label"), self.t("search"), ctk.CTkFont("Segoe UI", 13))

    def _nastav_jazyk_prepisu(self, kod):
        self.kod_prepisu = kod
        self._obnov_jazyk_prepisu()

    def _url_zmenen(self):
        if self.nacteno and hasattr(self, "lbl_nacteno"):
            self.nacteno = None
            self.jazyky_prepisu = []
            self._obnov_jazyk_prepisu()

    def _over_url(self):
        """Zkontroluje odkaz v poli; vrátí ho (doplněný o https://), nebo None."""
        t = self.t
        url = self.var_url.get().strip()
        if not url:
            messagebox.showwarning(t("no_url_t"), t("no_url"))
            return None
        if not re.match(r"https?://", url, re.I):
            url = "https://" + url
            self.var_url.set(url)
        problem = over_odkaz(url)
        if problem:
            klic, parametry = problem
            messagebox.showwarning(t("bad_url_t"), t(klic, **parametry))
            return None
        return url

    def _nacti(self):
        url = self._over_url()
        if not url:
            return
        self.tl_nacist.configure(state="disabled", text=self.t("loading_btn"))
        self.tl_start.configure(state="disabled")

        def prace():
            try:
                self.fronta.put(("nacteno", (url, nacti_prehled(url))))
            except Exception as e:
                self.fronta.put(("chyba_nacteni", popis_chyby(e, self.t)))

        threading.Thread(target=prace, daemon=True).start()

    def _vloz_ze_schranky(self):
        try:
            self.var_url.set(self.clipboard_get().strip())
        except tk.TclError:
            messagebox.showinfo(self.t("clip_t"), self.t("clip"))

    def _vyber_slozku(self):
        start = self.var_slozka.get()
        slozka = filedialog.askdirectory(
            title=self.t("dlg_folder"),
            initialdir=start if Path(start).is_dir() else str(Path.home()))
        if slozka:
            self.var_slozka.set(str(Path(slozka)))

    def _otevri_slozku(self):
        slozka = Path(self.var_slozka.get())
        if slozka.is_dir():
            os.startfile(slozka)
        else:
            messagebox.showinfo(self.t("folder_t"), self.t("folder"))

    def _priprav_slozku(self, text):
        """Ověří (případně po dotazu vytvoří) cílovou složku. Vrátí Path, nebo None."""
        t = self.t
        slozka = Path(os.path.expandvars(text)).expanduser()
        try:
            if not slozka.is_absolute() or not Path(slozka.anchor).exists():
                raise OSError  # relativní cesta nebo neexistující disk
            if not slozka.exists():
                if not messagebox.askyesno(t("mkdir_t"), t("mkdir", path=slozka)):
                    return None
                slozka.mkdir(parents=True, exist_ok=True)
            if not slozka.is_dir():
                raise OSError
            zkouska = slozka / ".yt_prepisy_test"
            zkouska.write_text("ok", encoding="utf-8")
            zkouska.unlink()
        except (OSError, ValueError):
            messagebox.showerror(t("folder_bad_t"), t("folder_bad", path=slozka))
            return None
        return slozka

    def _start(self):
        t = self.t
        url = self._over_url()
        if not url:
            return
        if not self.var_slozka.get().strip():
            messagebox.showwarning(t("no_folder_t"), t("no_folder"))
            return
        slozka = self._priprav_slozku(self.var_slozka.get().strip())
        if not slozka:
            return
        slozka = str(slozka)
        self.var_slozka.set(slozka)

        self.nastaveni.update(posledni_url=url, slozka=slozka, casy=self.var_casy.get())
        uloz_nastaveni(self.nastaveni)

        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        self.zastavit.clear()
        self.prubeh.set(0)
        self.lbl_pocet.configure(text="")
        self.lbl_stav.configure(text=t("running"))
        self.tl_start.configure(state="disabled", text=t("running"))
        self.tl_stop.configure(state="normal")
        self.tl_stop.pack(side="left", padx=(8, 0))
        self._zamkni_ovladani(True)

        self.vlakno = threading.Thread(
            target=self._pracuj,
            args=(url, Path(slozka), self.var_casy.get(), self.var_prepsat.get(), self.kod_prepisu),
            daemon=True)
        self.vlakno.start()

    def _zamkni_ovladani(self, zamknout):
        stav = "disabled" if zamknout else "normal"
        for prvek in (self.menu_jazyk, self.tl_nacist, self.tl_jazyk_prepisu):
            prvek.configure(state=stav)

    def _pracuj(self, url, slozka, casy, prepsat, kod_prepisu):
        log = lambda text: self.fronta.put(("log", text))
        prubeh = lambda hotovo, celkem: self.fronta.put(("prubeh", (hotovo, celkem)))
        try:
            vysledek = stahni_playlist(url, slozka, casy, prepsat, log, prubeh,
                                       self.zastavit, self.t, kod_prepisu)
            self.fronta.put(("hotovo", vysledek))
        except Exception as e:
            self.fronta.put(("chyba", popis_chyby(e, self.t)))

    def _stop(self):
        self.zastavit.set()
        self.tl_stop.configure(state="disabled")
        self.lbl_stav.configure(text=self.t("stopping"))
        self._pis(self.t("log_stop_wait"))

    def _pis(self, text):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", text + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _zpracuj_frontu(self):
        t = self.t
        try:
            while True:
                druh, data = self.fronta.get_nowait()
                if druh == "log":
                    self._pis(data)
                elif druh == "prubeh":
                    hotovo, celkem = data
                    self.prubeh.set(hotovo / max(celkem, 1))
                    self.lbl_pocet.configure(text=t("count", hotovo=hotovo, celkem=celkem))
                elif druh == "hotovo":
                    ok, preskoceno, chyb = data
                    self._konec(t("stopped") if self.zastavit.is_set() else t("done"))
                    messagebox.showinfo(t("done"), t("summary", ok=ok, skip=preskoceno, err=chyb))
                elif druh == "chyba":
                    self._konec(t("error"))
                    self._pis(f"{t('log_error')}: {data}")
                    messagebox.showerror(t("error"), data)
                elif druh == "nacteno":
                    url, (nazev, pocet, jazyky, je_playlist) = data
                    self._konec_nacitani()
                    if url == self.var_url.get().strip():  # odkaz se mezitím nezměnil
                        self.jazyky_prepisu = jazyky
                        self.nacteno = (nazev, pocet, je_playlist)
                        self._obnov_jazyk_prepisu()
                elif druh == "chyba_nacteni":
                    self._konec_nacitani()
                    messagebox.showerror(t("error"), data)
        except queue.Empty:
            pass
        self.after(100, self._zpracuj_frontu)

    def _konec(self, stav):
        self.lbl_stav.configure(text=stav)
        self.tl_start.configure(state="normal", text=self.t("start"))
        self.tl_stop.pack_forget()
        self._zamkni_ovladani(False)

    def _konec_nacitani(self):
        self.tl_nacist.configure(state="normal", text=self.t("load"))
        if not (self.vlakno and self.vlakno.is_alive()):
            self.tl_start.configure(state="normal")

    def _zavrit(self):
        if self.vlakno and self.vlakno.is_alive():
            if not messagebox.askyesno(self.t("quit_t"), self.t("quit")):
                return
        self.destroy()


if __name__ == "__main__":
    Aplikace().mainloop()
