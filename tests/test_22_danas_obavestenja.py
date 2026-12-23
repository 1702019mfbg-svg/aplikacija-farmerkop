#!/usr/bin/env python3
"""Kartica "Danas" na početnoj (po artiklu: urađeno = proizvodnja, otišlo = utovar + prodaja + kućna prodaja − povrat,
u paletama) i obaveštenje na telefon uveče (Web Push, nadogradnja v12). Umesto pravog servisa za obaveštenja radi
lažni server na ovom računaru, a poruka se dešifruje NEZAVISNO, u Pythonu (RFC 8291 aes128gcm) i proverava se
potpis servera (VAPID, RFC 8292, ES256) – tako se vidi da će telefon razumeti poruku."""
import base64
import html as htmllib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from cryptography.hazmat.primitives import hashes, hmac, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fk import *  # noqa

R = Rezultat()
reset_db()
OB = "/admin/obavestenja.php"


def tekst(h):
    return re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", " ", h))).strip()


def poruke(o):
    return " | ".join(tekst(m) for m in re.findall(r'<div class="poruka[^>]*>(.*?)</div>', o.text, re.S))


def kartica(o):
    m = re.search(r'<details class="kartica danas-kartica".*?</details>', o.text, re.S)
    return tekst(m.group(0)) if m else ""


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def b64u_dek(t):
    return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4))


# ── "telefon": ključ pretplate kao u pregledaču ──
ua_priv = ec.generate_private_key(ec.SECP256R1())
ua_pub = ua_priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
ua_auth = os.urandom(16)


def hm(kljuc, podaci):
    h = hmac.HMAC(kljuc, hashes.SHA256())
    h.update(podaci)
    return h.finalize()


def desifruj(telo):
    """RFC 8291 / RFC 8188 (aes128gcm), kako to radi pregledač na telefonu."""
    so, rs, idlen = telo[:16], int.from_bytes(telo[16:20], "big"), telo[20]
    as_pub = telo[21:21 + idlen]
    sifrovano = telo[21 + idlen:]
    ecdh = ua_priv.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_pub))
    ikm = hm(hm(ua_auth, ecdh), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    prk = hm(so, ikm)
    cek = hm(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = hm(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    otvoreno = AESGCM(cek).decrypt(nonce, sifrovano, None).rstrip(b"\x00")
    assert otvoreno[-1] == 2 and rs >= len(sifrovano) and idlen == 65, "zapis/dopuna"
    return otvoreno[:-1]


def proveri_vapid(zaglavlje):
    """Potpis servera: JWT ES256 proveren javnim ključem iz zaglavlja. Vraća (zaglavlje JWT, tvrdnje, ključ)."""
    m = re.fullmatch(r"vapid t=([\w-]+)\.([\w-]+)\.([\w-]+), k=([\w-]+)", zaglavlje)
    h, c, s, k = m.groups()
    javni = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), b64u_dek(k))
    potpis = b64u_dek(s)
    javni.verify(encode_dss_signature(int.from_bytes(potpis[:32], "big"), int.from_bytes(potpis[32:], "big")),
                 (h + "." + c).encode(), ec.ECDSA(hashes.SHA256()))
    return json.loads(b64u_dek(h)), json.loads(b64u_dek(c)), k


# ── lažni servis za obaveštenja ──
servis_stanje = {"kod": 201, "zahtevi": []}


class Servis(BaseHTTPRequestHandler):
    def do_POST(self):
        telo = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        servis_stanje["zahtevi"].append({"putanja": self.path, "zaglavlja": {k.lower(): v for k, v in self.headers.items()}, "telo": telo})
        self.send_response(servis_stanje["kod"])
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


servis = HTTPServer(("127.0.0.1", 0), Servis)
threading.Thread(target=servis.serve_forever, daemon=True).start()
ENDPOINT = "http://127.0.0.1:%d/push/telefon-1" % servis.server_address[1]

# ova strana: zbir šalje samo cron (kao do sada); slanje iz same aplikacije se proverava niže, na drugoj strani
site = Site(config_extra="define('PUSH_DOZVOLI_LOKALNO', true); define('ZBIR_IZ_APLIKACIJE', false);")
try:
    ids = pripremi_sajt(site)
    adm = prijavi_admina(site)
    marko = prijavi_radnika(site, ids["Marko"], "1234")
    jelena = prijavi_radnika(site, ids["Jelena"], "4321")
    for k in (marko, jelena):
        k.get("/radnik/index.php")
    h10, h50 = sku_id("Humovit", 10), sku_id("Humovit", 50)

    R.odeljak("Nadogradnja (tabela push_pretplate)")
    verzija = lambda: sql("SELECT vrednost FROM podesavanja WHERE kljuc='schema_verzija'")  # noqa: E731
    R.provera(verzija() == "13" and sql("SHOW TABLES LIKE 'push_pretplate'") == "push_pretplate", "nova instalacija: verzija 13, tabela push_pretplate")
    sql("DROP TABLE push_pretplate")
    sql("UPDATE podesavanja SET vrednost='11' WHERE kljuc='schema_verzija'")
    Client(site.base).get("/login.php")
    R.provera(verzija() == "13" and sql("SHOW TABLES LIKE 'push_pretplate'") == "push_pretplate" and site.log().count("nadogradnja baze na verziju 12") == 1,
              "sa verzije 11: napravljena tabela push_pretplate")

    R.odeljak("Kartica „Danas“ na početnoj")
    o = adm.get("/admin/stanje.php")
    R.provera("Danas još nema ni proizvodnje ni robe koja je otišla" in kartica(o) and "urađeno 0 pal · otišlo 0 pal" in kartica(o), "prazan dan: poruka")
    marko.post("/radnik/index.php", {"akcija": "dodaj", "sku_id": h50, "kolicina": "2", "nacin": "palete", "kljuc": nov_kljuc()})
    marko.post("/radnik/index.php", {"akcija": "dodaj", "sku_id": h10, "kolicina": "1", "nacin": "palete", "kljuc": nov_kljuc()})
    jelena.get("/radnik/prodaja.php")
    o = jelena.post("/radnik/prodaja.php", {"akcija": "dodaj", "sku_id": h10, "kolicina": "5", "nacin": "komadi", "kljuc": nov_kljuc()})
    adm.get("/admin/prodaja.php")
    adm.post("/admin/prodaja.php", {"kupac": "Agrocentar", "sku_id": h50, "kolicina": "1", "nacin": "palete", "kljuc": nov_kljuc()})
    for tip in ("utovar", "povrat"):          # utovar pa otkazan istog dana: ne računa se
        sql("INSERT INTO unosi (tip, sku_id, kolicina, korisnik_id, nastalo, uneto) VALUES ('%s', %d, 40, 1, NOW(), NOW())" % (tip, h50))
    sql("INSERT INTO unosi (tip, sku_id, kolicina, korisnik_id, nastalo, uneto, obrisan) VALUES ('proizvodnja', %d, 40, 1, NOW(), NOW(), 1)" % h50)
    o = adm.get("/admin/stanje.php")
    k = kartica(o)
    R.provera("Danas" in k and "urađeno 3 pal · otišlo 1 pal" in k, "gore: urađeno 3 pal · otišlo 1 pal", k[:200])
    R.provera("Artikal Urađeno Otišlo Humovit · 10 l 1 pal 5 kom Humovit · 50 l 2 pal 1 pal Ukupno 3 pal 350 kom 1 pal 45 kom" in k,
              "po artiklu (redom kao u katalogu): Humovit 10 l 1 pal / 5 kom, Humovit 50 l 2 pal / 1 pal; ukupno", k)
    R.provera(o.text.index('class="kartica danas-kartica"') < o.text.index('class="kat-naslov"') and "danas.js" in o.text,
              "kartica je iznad stanja i osvežava se sama (danas.js)")
    R.provera('href="/admin/proizvodnja.php"' in o.text and 'href="/admin/obavestenja.php"' in o.text and "Uključi obaveštenje u 20h" in k, "veze: ko je šta uradio; dok nijedan telefon nije prijavljen: „Uključi obaveštenje u 20h“")
    R.provera("danas-kartica" not in adm.get("/admin/stanje.php?nisko=1").text, "filter „ispod minimuma“: bez kartice")
    o = adm.get("/admin/danas.php")
    R.provera(o.header("X-Farmerkop-Deo") == "danas" and kartica(o) == k, "deo za osvežavanje vraća istu karticu")
    o = marko.get("/admin/danas.php")
    R.provera(o.header("X-Farmerkop-Deo") != "danas" and o.url.endswith("/radnik/index.php") and "danas-kartica" not in o.text, "radnik ne dobija karticu")

    R.odeljak("Obaveštenja: stranica i pretplata telefona")
    o = adm.get(OB)
    vapid = re.search(r'data-vapid="([\w-]+)"', o.text).group(1)
    cron_url = htmllib.unescape(re.search(r'wget -q -O /dev/null "([^"]+)"', o.text).group(1))
    R.provera(len(b64u_dek(vapid)) == 65 and b64u_dek(vapid)[0] == 4, "javni ključ servera (VAPID): 65 bajtova")
    R.provera(cron_url.startswith(site.base + "/cron.php?kljuc=") and "Nijedan telefon nije prijavljen – zato obaveštenje ne stiže" in tekst(o.text) and "Stiže čim bilo ko otvori aplikaciju posle 20h" in tekst(o.text) and "Once Per Hour" in o.text,
              "„Da li radi?“: nema telefona, stiže kad neko otvori aplikaciju; uputstvo za cPanel sa tačnom komandom", cron_url)
    R.provera('href="/admin/obavestenja.php"' in o.text and "🔔 Obaveštenja na telefon" in o.text, "meni ☰: Obaveštenja na telefon")
    for podaci, poruka, opis in [
        ({"endpoint": "https://zli.example.com/x", "p256dh": b64u(ua_pub), "auth": b64u(ua_auth)}, "Nepoznat servis", "tuđ server se ne prihvata"),
        ({"endpoint": ENDPOINT, "p256dh": b64u(ua_pub[:30]), "auth": b64u(ua_auth)}, "Neispravni ključevi", "neispravan ključ"),
    ]:
        o = adm.post(OB, dict(podaci, akcija="pretplata"))
        R.provera(poruka in poruke(o) and sql_int("SELECT COUNT(*) FROM push_pretplate") == 0, "odbijeno: " + opis, poruke(o))
    o = jelena.post(OB, {"akcija": "pretplata", "endpoint": ENDPOINT, "p256dh": b64u(ua_pub), "auth": b64u(ua_auth)})
    R.provera(sql_int("SELECT COUNT(*) FROM push_pretplate") == 0, "radnik ne može da se prijavi")
    o = adm.post(OB, {"akcija": "pretplata", "endpoint": ENDPOINT, "p256dh": b64u(ua_pub), "auth": b64u(ua_auth)})
    R.provera("uključena na ovom telefonu" in poruke(o) and "Upravo vam je stigla potvrda" in poruke(o) and sql_int("SELECT COUNT(*) FROM push_pretplate") == 1, "telefon je prijavljen", poruke(o))
    potvrda = json.loads(desifruj(servis_stanje["zahtevi"][-1]["telo"])) if servis_stanje["zahtevi"] else {}
    R.provera(len(servis_stanje["zahtevi"]) == 1 and potvrda.get("naslov") == "Farmerkop – obaveštenja rade ✓" and "Svako veče u 20h" in potvrda.get("tekst", ""),
              "na telefon odmah stiže potvrda da obaveštenja rade", potvrda)
    R.provera("Obaveštenje u 20h" in kartica(adm.get("/admin/stanje.php")) and "Uključi obaveštenje" not in kartica(adm.get("/admin/stanje.php")), "početna: sada „Obaveštenje u 20h“")
    adm.post(OB, {"akcija": "pretplata", "endpoint": ENDPOINT, "p256dh": b64u(ua_pub), "auth": b64u(ua_auth)})
    R.provera(sql_int("SELECT COUNT(*) FROM push_pretplate") == 1, "isti telefon ponovo: ne pravi duplikat")
    o = adm.get(OB)
    poznati = json.loads(htmllib.unescape(re.search(r'<script type="application/json" id="push-poznati">(.*?)</script>', o.text, re.S).group(1)))
    R.provera(poznati == [ENDPOINT] and "Prijavljeni telefoni (1)" in tekst(o.text), "telefon je na spisku (i stranica zna da je ovaj telefon prijavljen)", poznati)

    R.odeljak("Probno obaveštenje: šifrovano i potpisano po standardu")
    n = len(servis_stanje["zahtevi"])
    o = adm.post(OB, {"akcija": "probno"})
    R.provera("Probno obaveštenje je poslato na 1 od 1" in poruke(o) and len(servis_stanje["zahtevi"]) == n + 1, "poslato servisu", poruke(o))
    z = servis_stanje["zahtevi"][-1]
    zg = z["zaglavlja"]
    R.provera(z["putanja"] == "/push/telefon-1" and zg.get("content-encoding") == "aes128gcm" and zg.get("ttl") == "43200" and zg.get("topic") == "dnevnizbir" and zg.get("urgency") == "high",
              "zaglavlja: aes128gcm, TTL 12 h, tema, hitnost visoka (stiže i kad telefon miruje)", zg)
    poruka = json.loads(desifruj(z["telo"]))
    R.provera(poruka == {"naslov": "Probno – Danas urađeno 3 pal · otišlo 1 pal", "tekst": "Urađeno: Humovit · 50 l 2 pal, Humovit · 10 l 1 pal\nOtišlo: Humovit · 50 l 1 pal, Humovit · 10 l 5 kom",
                         "url": "admin/stanje.php#danas", "oznaka": "probno"}, "poruka se dešifruje (nezavisno, u Pythonu): zbir dana", poruka)
    jwt_z, tvrdnje, k = proveri_vapid(zg["authorization"])
    R.provera(jwt_z == {"typ": "JWT", "alg": "ES256"} and k == vapid, "potpis servera (ES256) je ispravan, ključ je isti kao na stranici")
    R.provera(tvrdnje["aud"] == "http://127.0.0.1:%d" % servis.server_address[1] and time.time() < tvrdnje["exp"] <= time.time() + 24 * 3600
              and tvrdnje["sub"] == site.base + "/", "JWT: aud = servis, rok ≤ 24 h, sub = adresa aplikacije", tvrdnje)

    R.odeljak("Zakazano slanje (cron.php)")
    o = Client(site.base).get("/cron.php")
    R.provera(o.status == 403, "bez ključa: zabranjeno")
    o = Client(site.base).get("/cron.php?kljuc=pogresan")
    R.provera(o.status == 403, "pogrešan ključ: zabranjeno")
    putanja_cron = cron_url[len(site.base):]
    sql("REPLACE INTO podesavanja (kljuc, vrednost) VALUES ('obavestenje_sat', '24')")
    n = len(servis_stanje["zahtevi"])
    o = Client(site.base).get(putanja_cron)
    R.provera(o.status == 200 and "Još nije 24h" in o.text and len(servis_stanje["zahtevi"]) == n, "pre zadatog sata: ništa se ne šalje", o.text)
    R.provera("Stiže tačno u 24h (zakazano slanje radi" in tekst(adm.get(OB).text) and "Zakazano slanje radi" in tekst(adm.get(OB).text)
              and "Podesi da stiže tačno" not in tekst(re.sub(r"<details.*?</details>", "", adm.get(OB).text, flags=re.S)), "stranica vidi da cron radi (nema dugmeta za podešavanje)")
    sql("REPLACE INTO podesavanja (kljuc, vrednost) VALUES ('obavestenje_sat', '0')")
    o = Client(site.base).get(putanja_cron)
    R.provera("Dnevni zbir poslat na 1 od 1" in o.text and len(servis_stanje["zahtevi"]) == n + 1, "posle zadatog sata: dnevni zbir poslat", o.text)
    dn = json.loads(desifruj(servis_stanje["zahtevi"][-1]["telo"]))
    R.provera(dn["naslov"] == "Danas urađeno 3 pal · otišlo 1 pal" and dn["oznaka"] == "dnevni-zbir-" + danas_bg(), "dnevni zbir: naslov i oznaka dana", dn)
    o = Client(site.base).get(putanja_cron)
    R.provera("već poslat" in o.text and len(servis_stanje["zahtevi"]) == n + 1, "drugi put istog dana: ne šalje se ponovo", o.text)
    r = subprocess.run(["php", str(site.dir / "cron.php")], capture_output=True, text=True, timeout=60)
    R.provera(r.returncode == 0 and "već poslat" in r.stdout, "radi i iz komandne linije (php …/cron.php), bez ključa", r.stdout + r.stderr)

    R.odeljak("Greške servisa")
    sql("DELETE FROM podesavanja WHERE kljuc IN ('dnevni_zbir_poslat', 'dnevni_zbir_obradjen')")
    servis_stanje["kod"] = 500
    o = Client(site.base).get(putanja_cron)
    R.provera("poslat na 0 od 1" in o.text and "500" in o.text and sql("SELECT COUNT(*) FROM podesavanja WHERE kljuc='dnevni_zbir_poslat'") == "0",
              "servis ne radi (500): nije označeno kao poslato – pokušaće ponovo za sat", o.text)
    R.provera("servis je odgovorio 500" in tekst(adm.get(OB).text) and "Poslednje slanje:" in tekst(adm.get(OB).text) and "poslat na 0 od 1" in tekst(adm.get(OB).text),
              "greška piše uz telefon i pod „Poslednje slanje“")
    servis_stanje["kod"] = 410
    o = Client(site.base).get(putanja_cron)
    R.provera("više nije prijavljen" in o.text and sql_int("SELECT COUNT(*) FROM push_pretplate") == 0, "telefon odjavljen kod servisa (410): uklanja se", o.text)
    servis_stanje["kod"] = 201
    o = Client(site.base).get(putanja_cron)
    R.provera("Nijedan telefon nije prijavljen" in o.text, "bez telefona: ništa se ne šalje", o.text)

    R.odeljak("Podešavanja i odjava")
    o = adm.post(OB, {"akcija": "sat", "sat": "21"})
    R.provera("svako veče u 21h" in poruke(o) and sql("SELECT vrednost FROM podesavanja WHERE kljuc='obavestenje_sat'") == "21", "sat dnevnog zbira: 21h", poruke(o))
    R.provera("bavestenje u 21h" in kartica(adm.get("/admin/stanje.php")).replace("š", "s"), "kartica na početnoj pokazuje sat")
    o = adm.post(OB, {"akcija": "sat", "sat": "5"})
    R.provera("od 12 do 23" in poruke(o), "neispravan sat: odbijeno")
    adm.post(OB, {"akcija": "pretplata", "endpoint": ENDPOINT, "p256dh": b64u(ua_pub), "auth": b64u(ua_auth)})
    o = adm.post(OB, {"akcija": "odjava", "endpoint": ENDPOINT})
    R.provera("isključena na ovom telefonu" in poruke(o) and sql_int("SELECT COUNT(*) FROM push_pretplate") == 0, "odjava ovog telefona")
    o = marko.get(OB)
    R.provera(o.url.endswith("/radnik/index.php"), "radnik ne vidi stranicu obaveštenja")

    R.provera(not site.php_problemi(), "PHP nije prijavio upozorenja ni greške", site.php_problemi()[:3])

    # ════ Druga strana: kao na pravom hostingu – zbir šalje i sama aplikacija, a zakazano slanje podešava sama ════
    import tempfile
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    alat = Path(tempfile.mkdtemp(prefix="fk_cron_"))
    (alat / "crontab").write_text("#!/bin/sh\n# lažni crontab za test: sadržaj je u fajlu poslovi.txt\nD=%s\n"
                                  "if [ -f \"$D/kvar\" ]; then echo 'must be privileged to use crontab' >&2; exit 2; fi\n"
                                  "if [ \"$1\" = \"-l\" ]; then if [ -f \"$D/poslovi.txt\" ]; then cat \"$D/poslovi.txt\"; else echo 'no crontab for test' >&2; exit 1; fi\n"
                                  "elif [ \"$1\" = \"-\" ]; then cat > \"$D/poslovi.txt\"; fi\n" % alat)
    (alat / "crontab").chmod(0o755)
    poslovi = alat / "poslovi.txt"
    site2 = Site(config_extra="define('PUSH_DOZVOLI_LOKALNO', true); define('CRONTAB_KOMANDA', '%s/crontab');" % alat)
    try:
        adm2 = prijavi_admina(site2)
        marko2 = prijavi_radnika(site2, ids["Marko"], "1234")
        zahteva = lambda: len(servis_stanje["zahtevi"])  # noqa: E731
        poslednja = lambda: json.loads(desifruj(servis_stanje["zahtevi"][-1]["telo"]))  # noqa: E731
        pod = lambda k: sql("SELECT vrednost FROM podesavanja WHERE kljuc='%s'" % k)  # noqa: E731
        juce = (datetime.now(ZoneInfo("Europe/Belgrade")) - timedelta(days=1)).strftime("%Y-%m-%d")
        prekjuce = (datetime.now(ZoneInfo("Europe/Belgrade")) - timedelta(days=2)).strftime("%Y-%m-%d")

        def stanje_zbira(sat, obradjen=None):
            """Sat dnevnog zbira (0 = današnji je na redu, 24 = na redu je jučerašnji) i dokle je zbir obrađen."""
            sql("DELETE FROM podesavanja WHERE kljuc IN ('dnevni_zbir_poslat', 'dnevni_zbir_obradjen', 'dnevni_zbir_pokusaj', 'dnevni_zbir_rezultat')")
            sql("REPLACE INTO podesavanja (kljuc, vrednost) VALUES ('obavestenje_sat', '%d')" % sat)
            if obradjen:
                sql("REPLACE INTO podesavanja (kljuc, vrednost) VALUES ('dnevni_zbir_obradjen', '%s')" % obradjen)

        R.odeljak("Zakazano slanje se podešava samo (pri uključivanju telefona)")
        sql("DELETE FROM podesavanja WHERE kljuc IN ('cron_poslednji', 'cron_zakazan')")
        poslovi.write_text("5 4 * * * /usr/bin/php /home/neko/drugi_posao.php\n")
        stanje_zbira(24, juce)
        n = zahteva()
        o = adm2.get("/admin/stanje.php")
        R.provera(zahteva() == n and 'data-push-kartica hidden' in o.text and "data-push-tiho" in o.text and "obavestenja.js" in o.text,
                  "početna: sakrivena kartica „Uključi obaveštenja“ (pojavi se samo na telefonu gde još nisu uključena)")
        R.provera("data-push-kartica" not in adm2.get("/admin/stanje.php?nisko=1").text, "filter „ispod minimuma“: bez te kartice")
        o = adm2.post(OB, {"akcija": "pretplata", "endpoint": ENDPOINT, "p256dh": b64u(ua_pub), "auth": b64u(ua_auth)})
        R.provera(zahteva() == n + 1 and poslednja()["naslov"] == "Farmerkop – obaveštenja rade ✓", "uključivanje: stiže samo potvrda (zbir nije na redu)", zahteva() - n)
        redovi = poslovi.read_text().splitlines()
        nas = [l for l in redovi if "Farmerkop" in l]
        R.provera(redovi[0] == "5 4 * * * /usr/bin/php /home/neko/drugi_posao.php" and len(redovi) == 2 and len(nas) == 1, "postojeći zakazani posao je ostao, dodat je jedan red aplikacije", redovi)
        m = re.match(r"0 \* \* \* \* (?:wget -q -O /dev/null|curl -s -o /dev/null) '(http://[^']+/cron\.php\?kljuc=[0-9a-f]{32})' # Farmerkop: dnevni zbir na telefon$", nas[0] if nas else "")
        R.provera(bool(m), "red: jednom na sat otvara cron.php sa ključem", nas)
        t = tekst(adm2.get(OB).text)
        R.provera("Slanje je zakazano – od sledećeg punog sata stiže tačno u 24h" in t, "stranica: slanje je zakazano", t[:400])
        o = Client(site2.base).get(m.group(1)[len(site2.base):]) if m else None
        R.provera(o is not None and o.status == 200 and "Još nije 24h" in o.text, "zakazana adresa radi", o.text if o else "")
        R.provera("Stiže tačno u 24h (zakazano slanje radi" in tekst(adm2.get(OB).text), "posle prvog pokretanja: „Stiže tačno u 24h“")

        R.odeljak("Zakazano slanje: dugme, ponavljanje, hosting koji ne dozvoljava")
        sql("DELETE FROM podesavanja WHERE kljuc IN ('cron_poslednji', 'cron_zakazan')")
        o = adm2.get(OB)
        R.provera("Podesi da stiže tačno u 24h" in tekst(o.text) and "Stiže čim bilo ko otvori aplikaciju posle 24h" in tekst(o.text), "bez zakazanog slanja: objašnjenje i dugme")
        o = adm2.post(OB, {"akcija": "cron"})
        R.provera("Slanje je zakazano" in poruke(o) and len([l for l in poslovi.read_text().splitlines() if "Farmerkop" in l]) == 1 and len(poslovi.read_text().splitlines()) == 2,
                  "dugme: zakazano; ponovljeno podešavanje ne pravi drugi red", poslovi.read_text())
        poslovi.unlink()
        sql("DELETE FROM podesavanja WHERE kljuc = 'cron_zakazan'")
        o = adm2.post(OB, {"akcija": "cron"})
        R.provera("Slanje je zakazano" in poruke(o) and len(poslovi.read_text().splitlines()) == 1, "nalog bez ijednog zakazanog posla: upisan samo red aplikacije", poslovi.read_text())
        (alat / "kvar").write_text("")
        pre = poslovi.read_text()
        sql("DELETE FROM podesavanja WHERE kljuc = 'cron_zakazan'")
        o = adm2.post(OB, {"akcija": "cron"})
        R.provera("Hosting ne dozvoljava" in poruke(o) and "Obaveštenje i dalje stiže" in poruke(o) and poslovi.read_text() == pre and pod("cron_zakazan") == "",
                  "hosting ne dozvoljava: jasna poruka, ništa nije promenjeno", poruke(o))
        (alat / "kvar").unlink()
        o = marko2.post(OB, {"akcija": "cron"})
        R.provera(o.url.endswith("/radnik/index.php") and pod("cron_zakazan") == "", "radnik ne može da zakazuje")

        R.odeljak("Bez zakazanog slanja: zbir šalje sama aplikacija kad je neko otvori")
        stanje_zbira(0)
        n = zahteva()
        o = marko2.get("/radnik/index.php")
        R.provera(o.status == 200 and "Proizvodnja" in o.text and zahteva() == n + 1, "radnik otvori stranicu posle zadatog sata: zbir je poslat (stranica je cela)", zahteva() - n)
        dn = poslednja()
        R.provera(dn["naslov"] == "Danas urađeno 3 pal · otišlo 1 pal" and dn["oznaka"] == "dnevni-zbir-" + danas_bg() and dn["url"] == "admin/stanje.php#danas", "poruka: današnji zbir", dn)
        R.provera(pod("dnevni_zbir_poslat") == danas_bg() and pod("cron_poslednji") == "", "zabeleženo kao poslato; ne računa se kao zakazano slanje")
        t = tekst(adm2.get(OB).text)
        R.provera(zahteva() == n + 1 and "Poslednje slanje:" in t and "Dnevni zbir poslat na 1 od 1" in t, "sledeće otvaranje ne šalje ponovo; stranica piše poslednje slanje", t[:500])
        stanje_zbira(0)
        n = zahteva()
        o = Client(site2.base).get("/login.php")
        R.provera(zahteva() == n + 1 and "Ko si ti?" in o.text, "dovoljno je i da neko otvori stranicu za prijavu")

        R.odeljak("Servis ne radi: aplikacija pokušava ponovo, ali ne pri svakom otvaranju")
        stanje_zbira(0)
        servis_stanje["kod"] = 500
        n = zahteva()
        marko2.get("/radnik/index.php")
        R.provera(zahteva() == n + 1 and pod("dnevni_zbir_poslat") == "" and pod("dnevni_zbir_pokusaj") != "", "neuspeh: nije označeno kao poslato, zabeležen pokušaj")
        marko2.get("/radnik/index.php")
        adm2.get("/admin/stanje.php")
        R.provera(zahteva() == n + 1, "sledećih 15 minuta: bez novih pokušaja (stranice se ne usporavaju)", zahteva() - n)
        sql("UPDATE podesavanja SET vrednost = DATE_FORMAT(NOW() - INTERVAL 20 MINUTE, '%Y-%m-%d %H:%i:%s') WHERE kljuc = 'dnevni_zbir_pokusaj'")
        servis_stanje["kod"] = 201
        marko2.get("/radnik/index.php")
        R.provera(zahteva() == n + 2 and pod("dnevni_zbir_poslat") == danas_bg() and pod("dnevni_zbir_pokusaj") == "", "posle 15 minuta: novi pokušaj, poslato")

        R.odeljak("Sinoć niko nije otvorio aplikaciju: zbir stiže ujutru kao „Juče …“")
        sql("INSERT INTO unosi (tip, sku_id, kolicina, korisnik_id, nastalo, uneto) VALUES ('proizvodnja', %d, 5, 1, '%s 10:00:00', '%s 10:00:00')" % (h10, juce, juce))
        stanje_zbira(24, prekjuce)
        n = zahteva()
        marko2.get("/radnik/index.php")
        dn = poslednja() if zahteva() == n + 1 else {}
        R.provera(dn.get("naslov", "").startswith("Juče urađeno ") and dn.get("oznaka") == "dnevni-zbir-" + juce and "Humovit · 10 l 5 kom" in dn.get("tekst", "")
                  and dn.get("url") == "admin/istorija.php?od=%s&do=%s" % (juce, juce), "jutarnje otvaranje: jučerašnji zbir („Juče urađeno …“), dodir otvara jučerašnje unose", dn)
        t = tekst(adm2.get(OB).text)
        R.provera(zahteva() == n + 1 and pod("dnevni_zbir_poslat") == juce and "Jučerašnji zbir poslat na 1 od 1" in t, "poslat jednom; stranica: jučerašnji zbir poslat")
        sql("UPDATE unosi SET obrisan = 1 WHERE nastalo < '%s 00:00:00'" % danas_bg())
        stanje_zbira(24, prekjuce)
        marko2.get("/radnik/index.php")
        R.provera(zahteva() == n + 1 and pod("dnevni_zbir_obradjen") == juce and pod("dnevni_zbir_poslat") == "", "juče nije bilo ničega: ujutru se ne šalje ništa")

        R.odeljak("Dan bez ičega: stiže kratka poruka (može da se isključi)")
        sql("UPDATE unosi SET obrisan = 1")
        sql("DELETE FROM podesavanja WHERE kljuc = 'obavestenje_prazno'")      # kao na strani koja ovo još nije podešavala
        stanje_zbira(0)
        n = zahteva()
        o = adm2.get(OB)
        R.provera(re.search(r'name="prazno" value="1" checked', o.text) is not None, "podrazumevano: šalje se i kad nije bilo ničega")
        dn = poslednja() if zahteva() == n + 1 else {}
        R.provera(dn.get("naslov") == "Danas nije bilo ni proizvodnje ni utovara" and "Nije upisana proizvodnja" in dn.get("tekst", ""), "prazan dan: „Danas nije bilo ni proizvodnje ni utovara“", dn)
        o = adm2.post(OB, {"akcija": "sat", "sat": "20"})
        R.provera(pod("obavestenje_prazno") == "0" and re.search(r'name="prazno" value="1" checked', o.text) is None, "isključeno (kvačica skinuta)")
        stanje_zbira(0)
        n = zahteva()
        adm2.get("/admin/stanje.php")
        R.provera(zahteva() == n and pod("dnevni_zbir_obradjen") == danas_bg() and pod("dnevni_zbir_poslat") == "", "isključeno: prazan dan se preskače")
        adm2.post(OB, {"akcija": "sat", "sat": "20", "prazno": "1"})
        R.provera(pod("obavestenje_prazno") == "1", "ponovo uključeno")

        R.odeljak("Telefon se sam vraća na spisak (tiho osvežavanje pretplate)")
        stanje_zbira(24, juce)
        o = adm2.get("/admin/stanje.php")
        R.provera(re.search(r'<script src="/assets/js/push_sinhro\.js[^"]*" defer data-adresa="/admin/obavestenja\.php">', o.text) is not None, "stranice administratora učitavaju push_sinhro.js")
        R.provera("push_sinhro.js" not in marko2.get("/radnik/index.php").text and "push_sinhro.js" not in Client(site2.base).get("/login.php?admin=1").text,
                  "radnik i stranica za prijavu ga ne učitavaju")
        o = adm2.get(OB + "?stanje=1")
        R.provera(o.header("Content-Type").startswith("application/json") and json.loads(o.text) == {"vapid": vapid}, "stanje za skriptu: ključ servera", o.text[:120])
        o = marko2.get(OB + "?stanje=1")
        R.provera(o.url.endswith("/radnik/index.php") and vapid not in o.text[:200], "radnik ga ne dobija")
        sql("DELETE FROM push_pretplate")
        n = zahteva()
        pretplata = {"endpoint": ENDPOINT, "p256dh": b64u(ua_pub), "auth": b64u(ua_auth)}
        o = adm2.post(OB, dict(pretplata, akcija="osvezi"))
        R.provera(json.loads(o.text) == {"stanje": "ok"} and sql_int("SELECT COUNT(*) FROM push_pretplate") == 1 and zahteva() == n, "pretplata koju je server izgubio se vraća sama (bez poruke na telefon)", o.text[:120])
        o = adm2.post(OB, dict(pretplata, akcija="osvezi", endpoint="https://zli.example.com/x"))
        R.provera(json.loads(o.text) == {"stanje": "greska"} and sql_int("SELECT COUNT(*) FROM push_pretplate") == 1, "tuđ server se ne prihvata ni ovde")
        o = marko2.post(OB, dict(pretplata, akcija="osvezi", endpoint=ENDPOINT + "-radnik"))
        R.provera(sql_int("SELECT COUNT(*) FROM push_pretplate") == 1, "radnik ne može da prijavi telefon")
        o = Client(site2.base).post(OB, dict(pretplata, akcija="osvezi", csrf="0" * 64))
        R.provera(sql_int("SELECT COUNT(*) FROM push_pretplate") == 1 and "stanje" not in o.text[:50], "bez prijave: ništa")
        adm2.post(OB, {"akcija": "ukloni", "id": sql("SELECT id FROM push_pretplate")})
        o = adm2.post(OB, dict(pretplata, akcija="osvezi"))
        R.provera(json.loads(o.text) == {"stanje": "uklonjen"} and sql_int("SELECT COUNT(*) FROM push_pretplate") == 0, "telefon koji je vlasnik uklonio se NE vraća sam", o.text[:120])
        adm2.post(OB, dict(pretplata, akcija="pretplata"))
        adm2.post(OB, dict(pretplata, akcija="odjava"))
        o = adm2.post(OB, dict(pretplata, akcija="osvezi"))
        R.provera(json.loads(o.text) == {"stanje": "uklonjen"} and sql_int("SELECT COUNT(*) FROM push_pretplate") == 0, "ni telefon na kom su obaveštenja isključena")
        o = adm2.post(OB, dict(pretplata, akcija="pretplata"))
        o2 = adm2.post(OB, dict(pretplata, akcija="osvezi"))
        R.provera("uključena na ovom telefonu" in poruke(o) and json.loads(o2.text) == {"stanje": "ok"} and sql_int("SELECT COUNT(*) FROM push_pretplate") == 1, "„Uključi“ ga vraća")

        R.provera(not site2.php_problemi(), "PHP nije prijavio upozorenja ni greške (druga strana)", site2.php_problemi()[:3])
    finally:
        site2.stop()
        shutil.rmtree(alat, ignore_errors=True)
finally:
    site.stop()
    servis.shutdown()

sys.exit(R.kraj())
