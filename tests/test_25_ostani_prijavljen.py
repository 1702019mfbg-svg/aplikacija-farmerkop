#!/usr/bin/env python3
"""Administrator ostaje prijavljen na svom telefonu ("Ostani prijavljen na ovom telefonu", nadogradnja v13):
uređaj dobija kolačić sa tajnim ključem (u bazi je samo heš), pa ga aplikacija prepoznaje i posle isteka sesije
i posle gašenja telefona. Odjava, "Odjavi uređaj" i promena šifre ga brišu. Radnici se i dalje prijavljuju PIN-om."""
import copy
import hashlib
import html as htmllib
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fk import *  # noqa

R = Rezultat()
reset_db()
KOLACIC = "FKTRAJNO"
ISTEK = 3.2        # sesija administratora u ovom testu ističe posle ~2 s neaktivnosti


def tekst(h):
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def poruke(o):
    return " | ".join(tekst(m) for m in re.findall(r'<div class="poruka[^>]*>(.*?)</div>', o.text, re.S))


def prijava(site, zapamti=True, ua=None, sifra=ADMIN_PASS):
    """Prijava administratora. Vraća (klijent, odgovor na prijavu bez praćenja preusmerenja)."""
    c = Client(site.base)
    if ua:
        c.opener.addheaders = [("User-Agent", ua)]
    c.get("/login.php?admin=1")
    podaci = {"tip": "admin", "korisnicko_ime": ADMIN_USER, "sifra": sifra}
    if zapamti:
        podaci["zapamti"] = "1"
    o = c.post("/login.php", podaci, slediti=False)
    if o.status == 302:
        c.get("/admin/podesavanja.php")       # novi žeton forme (posle prijave je sesija nova)
    return c, o


def redova():
    return sql_int("SELECT COUNT(*) FROM trajne_prijave")


def samo_trajni(c):
    """Isti uređaj posle gašenja telefona: nema kolačića sesije, ostao je samo trajni."""
    n = Client(c.base)
    n.cj.set_cookie(copy.copy(c.cookie(KOLACIC)))       # kopija: izmena u testu ne dira pravi uređaj
    return n


site = Site(config_extra="define('SESIJA_ADMIN_MIN', 0.03);")
try:
    ids = pripremi_sajt(site)
    verzija = lambda: sql("SELECT vrednost FROM podesavanja WHERE kljuc='schema_verzija'")  # noqa: E731

    R.odeljak("Nadogradnja na verziju 13")
    R.provera(verzija() == "13" and sql("SHOW TABLES LIKE 'trajne_prijave'") == "trajne_prijave", "nova instalacija: verzija 13, tabela trajne_prijave")
    sql("DROP TABLE trajne_prijave")
    sql("UPDATE podesavanja SET vrednost='12' WHERE kljuc='schema_verzija'")
    Client(site.base).get("/login.php")
    R.provera(verzija() == "13" and sql("SHOW TABLES LIKE 'trajne_prijave'") == "trajne_prijave" and site.log().count("nadogradnja baze na verziju 13") == 1,
              "sa verzije 12: napravljena tabela trajne_prijave")

    R.odeljak("Stranica za prijavu")
    o = Client(site.base).get("/login.php?admin=1")
    R.provera(re.search(r'<input type="checkbox" name="zapamti" value="1" checked>', o.text) is not None and "Ostani prijavljen na ovom telefonu" in o.text
              and "Skinite kvačicu ako uređaj nije vaš" in o.text, "administrator: „Ostani prijavljen na ovom telefonu“ (uključeno)")
    R.provera("zapamti" not in Client(site.base).get("/login.php").text, "radnik: nema te mogućnosti")

    R.odeljak("Bez „Ostani prijavljen“: kao do sada")
    c, o = prijava(site, zapamti=False)
    R.provera(o.status == 302 and c.cookie(KOLACIC) is None and redova() == 0, "nema trajnog kolačića ni zapisa")
    R.provera(c.get("/admin/stanje.php").status == 200 and "Stanje" in c.get("/admin/stanje.php").text, "prijavljen je")
    time.sleep(ISTEK)
    o = c.get("/admin/stanje.php")
    R.provera(o.url.endswith("/login.php") and "Odjavljeni ste zbog neaktivnosti" in poruke(o), "posle isteka sesije: odjavljen, traži šifru", o.url)
    c, o = prijava(site, zapamti=True, sifra="pogresna-sifra")
    R.provera(o.status == 200 and c.cookie(KOLACIC) is None and redova() == 0 and re.search(r'name="zapamti" value="1" checked', o.text) is not None,
              "pogrešna šifra: ništa se ne pamti (kvačica ostaje)")

    R.odeljak("Sa „Ostani prijavljen“")
    ua_telefon = "Mozilla/5.0 (Linux; Android 14; SM-A546B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Mobile Safari/537.36"
    tel, o = prijava(site, ua=ua_telefon)
    zag = [z for z in o.headers.get_all("Set-Cookie") or [] if z.startswith(KOLACIC + "=")]
    k = tel.cookie(KOLACIC)
    R.provera(o.status == 302 and k is not None and len(zag) == 1 and "httponly" in zag[0].lower() and "samesite=lax" in zag[0].lower() and "path=/" in zag[0].lower(),
              "prijava: trajni kolačić (HttpOnly, SameSite=Lax)", zag)
    dana = (k.expires - time.time()) / 86400 if k and k.expires else 0
    R.provera(179 < dana <= 180, "važi 180 dana", dana)
    m = re.fullmatch(r"([0-9a-f]{24})\.([0-9a-f]{64})", k.value if k else "")
    red = sql("SELECT selektor, hes, uredjaj, korisnik_id FROM trajne_prijave").split("\t")
    R.provera(bool(m) and redova() == 1 and red[0] == m.group(1) and red[1] == hashlib.sha256(m.group(2).encode()).hexdigest() and m.group(2) not in "".join(red),
              "u bazi je samo heš tajnog dela (ko vidi bazu, ne može da se prijavi)", red)
    R.provera(red[2] == "Android · Chrome", "zapisan je uređaj: Android · Chrome", red[2])
    o = tel.get("/admin/obavestenja.php")
    zeton = tel.token
    time.sleep(ISTEK)
    o = tel.get("/admin/stanje.php")
    R.provera(o.status == 200 and o.url.endswith("/admin/stanje.php") and "Odjavljeni" not in poruke(o), "posle isteka sesije: i dalje prijavljen, bez poruke", o.url)
    time.sleep(ISTEK)
    o = tel.post("/admin/obavestenja.php", {"akcija": "sat", "sat": "21", "csrf": zeton})
    R.provera("svako veče u 21h" in poruke(o), "forma otvorena duže od isteka sesije i dalje se čuva (bez „Sesija je istekla“)", poruke(o) or tekst(o.text)[:200])
    ugasen = samo_trajni(tel)
    o = ugasen.get("/index.php")
    R.provera(o.url.endswith("/admin/stanje.php") and "Stanje" in o.text and ugasen.cookie("FKSESIJA") is not None, "posle gašenja telefona (nema sesije): otvara se odmah početna administratora", o.url)
    R.provera(ugasen.get("/login.php").url.endswith("/admin/stanje.php"), "i stranica za prijavu ga vodi pravo u aplikaciju")
    istice = sql("SELECT TIMESTAMPDIFF(DAY, NOW(), istice) FROM trajne_prijave")
    R.provera(istice in ("179", "180") and redova() == 1, "svako otvaranje produžava rok (180 dana od poslednjeg otvaranja)", istice)

    R.odeljak("Zaštite")
    lazni = samo_trajni(tel)
    lazni.cookie(KOLACIC).value = m.group(1) + "." + "0" * 64
    o = lazni.get("/admin/stanje.php")
    R.provera(o.url.endswith("/login.php") and redova() == 0, "pogrešan tajni deo: nije prijavljen, a uređaj se briše sa spiska (mogući pokušaj krađe)", o.url)
    tel, o = prijava(site, ua=ua_telefon)
    for vrednost, opis in [("x", "besmislen kolačić"), ("a" * 24 + "." + "b" * 64, "nepostojeći uređaj")]:
        l = samo_trajni(tel)
        l.cookie(KOLACIC).value = vrednost
        R.provera(l.get("/admin/stanje.php").url.endswith("/login.php") and redova() == 1, opis + ": nije prijavljen")
    sql("UPDATE trajne_prijave SET istice = NOW() - INTERVAL 1 MINUTE")
    o = samo_trajni(tel).get("/admin/stanje.php")
    R.provera(o.url.endswith("/login.php") and redova() == 0, "istekao rok: traži šifru, zapis se briše")
    tel, o = prijava(site, ua=ua_telefon)
    sql("UPDATE korisnici SET aktivan = 0 WHERE uloga = 'admin'")
    o = samo_trajni(tel).get("/admin/stanje.php")
    R.provera(o.url.endswith("/login.php") and redova() == 0, "isključen nalog: nije prijavljen")
    sql("UPDATE korisnici SET aktivan = 1 WHERE uloga = 'admin'")
    r = Client(site.base)
    r.get("/login.php")
    o = r.post("/login.php", {"tip": "radnik", "radnik_id": ids["Marko"], "pin": "1234", "zapamti": "1"}, slediti=False)
    R.provera(o.status == 302 and r.cookie(KOLACIC) is None and redova() == 0, "radnik ne može da „ostane prijavljen“ (PIN svaki put)")
    time.sleep(ISTEK)
    R.provera(r.get("/radnik/index.php").status == 200, "radnik: sesija važi kao i do sada (60 min)")

    R.odeljak("Odjava")
    tel, o = prijava(site, ua=ua_telefon)
    stari = samo_trajni(tel)
    o = tel.post("/logout.php", {})
    R.provera(o.url.endswith("/login.php") and redova() == 0 and tel.cookie(KOLACIC) is None, "odjava briše i trajni kolačić i zapis", o.url)
    R.provera(tel.get("/admin/stanje.php").url.endswith("/login.php") and stari.get("/admin/stanje.php").url.endswith("/login.php"), "posle odjave traži šifru (i sa starim kolačićem)")

    R.odeljak("Uređaji na kojima ostajete prijavljeni")
    tel, o = prijava(site, ua=ua_telefon)
    komp, o = prijava(site, ua="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36")
    o = tel.get("/admin/sifra.php")
    t = tekst(o.text)
    R.provera("Uređaji na kojima ostajete prijavljeni (2)" in t and "Android · Chrome · ovaj uređaj" in t and "Windows · Chrome" in t and "Windows · Chrome · ovaj uređaj" not in t,
              "spisak: oba uređaja, označen „ovaj uređaj“", t[:600])
    R.provera("Promena administratorske šifre" in tel.get("/admin/podesavanja.php").text and "uređaji na kojima ostajete prijavljeni" in tel.get("/admin/podesavanja.php").text, "Podešavanja: opis stavke")
    id_komp = sql("SELECT id FROM trajne_prijave WHERE uredjaj = 'Windows · Chrome'")
    o = Client(site.base).post("/admin/sifra.php", {"akcija": "odjavi_uredjaj", "id": id_komp})
    marko = prijavi_radnika(site, ids["Marko"], "1234")
    marko.post("/admin/sifra.php", {"akcija": "odjavi_uredjaj", "id": id_komp})
    R.provera(redova() == 2, "neprijavljen i radnik ne mogu da odjave uređaj")
    o = tel.post("/admin/sifra.php", {"akcija": "odjavi_uredjaj", "id": id_komp})
    R.provera("Uređaj je odjavljen" in poruke(o) and redova() == 1 and "Uređaji na kojima ostajete prijavljeni (1)" in tekst(o.text), "„Odjavi“ drugi uređaj", poruke(o))
    time.sleep(ISTEK)
    R.provera(komp.get("/admin/stanje.php").url.endswith("/login.php") and tel.get("/admin/stanje.php").status == 200, "odjavljeni uređaj traži šifru; telefon ostaje prijavljen")
    o = tel.post("/admin/sifra.php", {"akcija": "odjavi_uredjaj", "id": sql("SELECT id FROM trajne_prijave")})
    R.provera("Ovaj uređaj vas više ne pamti" in poruke(o) and redova() == 0 and tel.cookie(KOLACIC) is None and "Nijedan." in tekst(o.text), "„Odjavi“ ovaj uređaj: više se ne pamti", poruke(o))

    R.odeljak("Promena šifre odjavljuje ostale uređaje")
    tel, o = prijava(site, ua=ua_telefon)
    komp, o = prijava(site, ua="Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.5 Safari/605.1.15")
    nova = "Nova-lozinka-22"
    o = tel.post("/admin/sifra.php", {"trenutna": ADMIN_PASS, "nova": nova, "potvrda": nova})
    R.provera("Šifra je promenjena" in poruke(o) and redova() == 1 and sql("SELECT uredjaj FROM trajne_prijave") == "Android · Chrome", "ostaje samo uređaj na kom je šifra promenjena", poruke(o))
    time.sleep(ISTEK)
    R.provera(tel.get("/admin/stanje.php").status == 200 and komp.get("/admin/stanje.php").url.endswith("/login.php"), "telefon ostaje prijavljen, drugi uređaj traži (novu) šifru")
    c, o = prijava(site, sifra=nova, ua=ua_telefon)
    R.provera(o.status == 302 and c.cookie(KOLACIC) is not None, "prijava novom šifrom")

    R.odeljak("Najviše 10 uređaja")
    for i in range(11):
        prijava(site, sifra=nova, ua="Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 Version/17.5 Mobile/15E148 Safari/604.1")
    R.provera(redova() == 10, "najstariji uređaji se odjavljuju sami", redova())

    R.provera(not site.php_problemi(), "PHP nije prijavio upozorenja ni greške", site.php_problemi()[:3])
finally:
    site.stop()

sys.exit(R.kraj())
