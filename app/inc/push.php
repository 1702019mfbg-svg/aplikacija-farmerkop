<?php
/**
 * Obaveštenja na telefon (Web Push): pretplata telefona administratora, šifrovanje poruke (RFC 8291, aes128gcm),
 * potpis servera (VAPID, RFC 8292) i slanje servisu za obaveštenja (Google, Apple, Mozilla, Microsoft) preko
 * curl-a – bez dodatnih biblioteka.
 *
 * Dnevni zbir se šalje jednom dnevno, posle zadatog sata, čim se ukaže prilika: tačno na vreme ako radi zakazano
 * slanje (cron.php jednom na sat – aplikacija ume i sama da ga zakaže, cron_podesi_sam), a inače čim bilo ko
 * otvori bilo koju stranicu aplikacije posle tog sata (inc/zakazano.php). Ako do ponoći niko ne otvori
 * aplikaciju, zbir stiže sutradan ujutru kao "Juče …".
 */
declare(strict_types=1);

/** Servisi za obaveštenja kojima se šalje (adresa pretplate mora biti na jednom od njih). */
const PUSH_SERVISI = ['fcm.googleapis.com', 'android.googleapis.com', 'push.services.mozilla.com', 'push.apple.com', 'notify.windows.com'];

function b64u(string $b): string
{
    return rtrim(strtr(base64_encode($b), '+/', '-_'), '=');
}

function b64u_dekod(string $t): string
{
    return (string)base64_decode(strtr($t, '-_', '+/'), true);
}

/** Ključ EC P-256 (za VAPID i za šifrovanje svake poruke). */
function push_novi_kljuc(): OpenSSLAsymmetricKey
{
    $k = openssl_pkey_new(['curve_name' => 'prime256v1', 'private_key_type' => OPENSSL_KEYTYPE_EC]);
    if ($k === false) {
        throw new RuntimeException('OpenSSL ne može da napravi EC ključ (prime256v1).');
    }
    return $k;
}

/** Javni ključ kao nekompresovana tačka (65 bajtova: 0x04 || X || Y). */
function push_tacka(OpenSSLAsymmetricKey $k): string
{
    $d = openssl_pkey_get_details($k)['ec'];
    return "\x04" . str_pad($d['x'], 32, "\0", STR_PAD_LEFT) . str_pad($d['y'], 32, "\0", STR_PAD_LEFT);
}

/** Nekompresovana tačka (65 bajtova) → javni ključ za OpenSSL. */
function push_javni_kljuc(string $tacka): OpenSSLAsymmetricKey
{
    $der = hex2bin('3059301306072a8648ce3d020106082a8648ce3d030107034200') . $tacka;
    $k = openssl_pkey_get_public("-----BEGIN PUBLIC KEY-----\n" . chunk_split(base64_encode($der), 64, "\n") . "-----END PUBLIC KEY-----\n");
    if ($k === false) {
        throw new RuntimeException('Neispravan ključ pretplate.');
    }
    return $k;
}

/** VAPID ključevi servera, prave se jednom i čuvaju u bazi: ['javni' => base64url tačke, 'privatni' => PEM]. */
function push_vapid(): array
{
    $v = json_decode((string)podesavanje('vapid'), true);
    if (is_array($v) && isset($v['javni'], $v['privatni'])) {
        return $v;
    }
    $k = push_novi_kljuc();
    openssl_pkey_export($k, $pem);
    // INSERT IGNORE: ako je drugi zahtev istovremeno upisao svoje ključeve, važe njegovi
    db_run('INSERT IGNORE INTO podesavanja (kljuc, vrednost) VALUES (?, ?)', ['vapid', json_encode(['javni' => b64u(push_tacka($k)), 'privatni' => $pem])]);
    return json_decode((string)podesavanje('vapid'), true);
}

/**
 * Šifrovana poruka za jedan telefon (RFC 8291 sa RFC 8188 aes128gcm, jedan zapis):
 * so (16) || veličina zapisa (4) || dužina ključa (1) || privremeni javni ključ (65) || šifrovano || oznaka (16).
 */
function push_sifruj(string $poruka, string $p256dh, string $auth): string
{
    $ua_javni = b64u_dekod($p256dh);
    $tajna = b64u_dekod($auth);
    $privremeni = push_novi_kljuc();
    $as_javni = push_tacka($privremeni);
    $ecdh = openssl_pkey_derive(push_javni_kljuc($ua_javni), $privremeni);
    if ($ecdh === false) {
        throw new RuntimeException('Šifrovanje obaveštenja nije uspelo (ECDH).');
    }
    $ikm = hash_hkdf('sha256', $ecdh, 32, "WebPush: info\0" . $ua_javni . $as_javni, $tajna);
    $so = random_bytes(16);
    $cek = hash_hkdf('sha256', $ikm, 16, "Content-Encoding: aes128gcm\0", $so);
    $nonce = hash_hkdf('sha256', $ikm, 12, "Content-Encoding: nonce\0", $so);
    $tag = '';
    $sifrovano = openssl_encrypt($poruka . "\x02", 'aes-128-gcm', $cek, OPENSSL_RAW_DATA, $nonce, $tag);
    return $so . pack('N', 4096) . chr(strlen($as_javni)) . $as_javni . $sifrovano . $tag;
}

/** ECDSA potpis iz DER oblika (SEQUENCE { r, s }) u 64 bajta r || s, kako traži JWT (ES256). */
function push_der_u_rs(string $der): string
{
    $i = 2;
    $rs = '';
    for ($n = 0; $n < 2; $n++) {
        $duzina = ord($der[$i + 1]);
        $rs .= str_pad(ltrim(substr($der, $i + 2, $duzina), "\0"), 32, "\0", STR_PAD_LEFT);
        $i += 2 + $duzina;
    }
    return $rs;
}

/** Zaglavlje Authorization (VAPID): potpisan JWT za servis na adresi $endpoint i javni ključ servera. */
function push_vapid_zaglavlje(string $endpoint, string $kontakt): string
{
    $v = push_vapid();
    $u = parse_url($endpoint);
    $aud = $u['scheme'] . '://' . $u['host'] . (isset($u['port']) ? ':' . $u['port'] : '');
    $podaci = b64u(json_encode(['typ' => 'JWT', 'alg' => 'ES256'])) . '.'
        . b64u(json_encode(['aud' => $aud, 'exp' => time() + 12 * 3600, 'sub' => $kontakt], JSON_UNESCAPED_SLASHES));
    if (!openssl_sign($podaci, $der, $v['privatni'], OPENSSL_ALGO_SHA256)) {
        throw new RuntimeException('Potpis obaveštenja nije uspeo.');
    }
    return 'vapid t=' . $podaci . '.' . b64u(push_der_u_rs($der)) . ', k=' . $v['javni'];
}

/** Da li je adresa pretplate na pravom servisu za obaveštenja (https). Za testove: PUSH_DOZVOLI_LOKALNO u config.php. */
function push_adresa_ispravna(string $endpoint): bool
{
    $u = parse_url($endpoint);
    if (!is_array($u) || empty($u['host']) || empty($u['scheme'])) {
        return false;
    }
    if (defined('PUSH_DOZVOLI_LOKALNO') && PUSH_DOZVOLI_LOKALNO && $u['host'] === '127.0.0.1') {
        return true;
    }
    if ($u['scheme'] !== 'https') {
        return false;
    }
    foreach (PUSH_SERVISI as $servis) {
        if ($u['host'] === $servis || str_ends_with($u['host'], '.' . $servis)) {
            return true;
        }
    }
    return false;
}

/** Čuva pretplatu telefona (isti telefon ponovo = osvežava se). Vraća grešku ili null. */
function push_pretplata_sacuvaj(int $korisnik_id, string $endpoint, string $p256dh, string $auth, string $uredjaj): ?string
{
    if (strlen($endpoint) > 1000 || !push_adresa_ispravna($endpoint)) {
        return 'Nepoznat servis za obaveštenja.';
    }
    $k = b64u_dekod($p256dh);
    if (strlen($k) !== 65 || $k[0] !== "\x04" || strlen(b64u_dekod($auth)) !== 16) {
        return 'Neispravni ključevi pretplate.';
    }
    db_run(
        'INSERT INTO push_pretplate (korisnik_id, endpoint, endpoint_hes, p256dh, auth, uredjaj, napravljen) VALUES (?, ?, ?, ?, ?, ?, ?)
         ON DUPLICATE KEY UPDATE korisnik_id = VALUES(korisnik_id), p256dh = VALUES(p256dh), auth = VALUES(auth), uredjaj = VALUES(uredjaj), greska = NULL',
        [$korisnik_id, $endpoint, hash('sha256', $endpoint), $p256dh, $auth, mb_substr($uredjaj, 0, 120), sada()]
    );
    return null;
}

/** Pretplate aktivnih administratora. */
function push_pretplate_admina(): array
{
    return db_all("SELECT p.* FROM push_pretplate p JOIN korisnici k ON k.id = p.korisnik_id WHERE k.uloga = 'admin' AND k.aktivan = 1 ORDER BY p.id");
}

/**
 * Šalje poruku jednom telefonu. Vraća ['ok' => bool, 'kod' => HTTP status (0 = bez veze), 'greska' => ?string].
 * $brzo: kraće čekanje na servis (slanje posle stranice koju je neko otvorio).
 */
function push_posalji(array $pretplata, array $poruka, bool $brzo = false): array
{
    $kontakt = podesavanje('adresa_aplikacije') ?? 'mailto:obavestenja@farmerkop.rs';
    try {
        $telo = push_sifruj(json_encode($poruka, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES), (string)$pretplata['p256dh'], (string)$pretplata['auth']);
        $potpis = push_vapid_zaglavlje((string)$pretplata['endpoint'], $kontakt);
    } catch (RuntimeException $e) {
        return ['ok' => false, 'kod' => 0, 'greska' => $e->getMessage()];
    }
    $ch = curl_init((string)$pretplata['endpoint']);
    curl_setopt_array($ch, [
        CURLOPT_POST           => true,
        CURLOPT_POSTFIELDS     => $telo,
        CURLOPT_RETURNTRANSFER => true,
        CURLOPT_CONNECTTIMEOUT => $brzo ? 5 : 10,
        CURLOPT_TIMEOUT        => $brzo ? 8 : 20,
        CURLOPT_HTTPHEADER     => [
            'Content-Type: application/octet-stream',
            'Content-Encoding: aes128gcm',
            'TTL: 43200',                     // telefon bez veze dobije poruku kad se poveže (do 12 sati)
            'Urgency: high',                  // stiže odmah i kad telefon miruje sa ugašenim ekranom (štednja baterije)
            'Topic: dnevnizbir',              // nova poruka zamenjuje staru koja još nije stigla
            'Authorization: ' . $potpis,
        ],
    ]);
    $odgovor = curl_exec($ch);
    $kod = (int)curl_getinfo($ch, CURLINFO_HTTP_CODE);
    $greska = $odgovor === false ? curl_error($ch) : null;
    if ($kod >= 200 && $kod < 300) {
        return ['ok' => true, 'kod' => $kod, 'greska' => null];
    }
    return ['ok' => false, 'kod' => $kod, 'greska' => $greska ?? ('servis je odgovorio ' . $kod . ($odgovor !== '' ? ': ' . mb_substr(trim(strip_tags((string)$odgovor)), 0, 120) : ''))];
}

/**
 * Šalje poruku svim telefonima administratora. Pretplata koju servis više ne poznaje (404/410) se briše.
 * Vraća ['poslato' => broj, 'greske' => [opis …]].
 */
function push_posalji_svima(array $pretplate, array $poruka, bool $brzo = false): array
{
    $rez = ['poslato' => 0, 'greske' => []];
    foreach ($pretplate as $p) {
        $r = push_posalji($p, $poruka, $brzo);
        if ($r['ok']) {
            $rez['poslato']++;
            db_run('UPDATE push_pretplate SET poslednje_slanje = ?, greska = NULL WHERE id = ?', [sada(), (int)$p['id']]);
        } elseif (in_array($r['kod'], [404, 410], true)) {
            db_run('DELETE FROM push_pretplate WHERE id = ?', [(int)$p['id']]);
            $rez['greske'][] = $p['uredjaj'] . ': telefon više nije prijavljen (uklonjen sa spiska)';
        } else {
            db_run('UPDATE push_pretplate SET greska = ? WHERE id = ?', [mb_substr((string)$r['greska'], 0, 255), (int)$p['id']]);
            $rez['greske'][] = $p['uredjaj'] . ': ' . $r['greska'];
        }
    }
    return $rez;
}

// ─── Telefoni koje je administrator isključio ──────────────────────────────

/**
 * Telefon koji je administrator isključio ili uklonio ne sme sam da se vrati na spisak (tiho osvežavanje pretplate,
 * assets/js/push_sinhro.js). Pamti se heš adrese poslednjih 30 takvih telefona; "Uključi" ga skida sa spiska.
 */
function push_uklonjeni(): array
{
    $l = json_decode((string)podesavanje('push_uklonjeni', '[]'), true);
    return is_array($l) ? array_values(array_filter($l, 'is_string')) : [];
}

function push_uklonjen_upisi(string $endpoint_hes, bool $uklonjen): void
{
    $l = array_values(array_diff(push_uklonjeni(), [$endpoint_hes]));
    if ($uklonjen) {
        $l[] = $endpoint_hes;
    }
    podesavanje_upisi('push_uklonjeni', json_encode(array_slice($l, -30)));
}

/**
 * Deo stranice kojim se obaveštenja uključuju na ovom telefonu (assets/js/obavestenja.js): poruka o stanju,
 * dugmad i skrivena forma koja pretplatu šalje na admin/obavestenja.php. $tiho (početna): ceo deo je sakriven
 * i pojavljuje se samo ako na ovom telefonu obaveštenja mogu da se uključe, a još nisu.
 */
function push_ukljuci_html(bool $tiho = false): string
{
    $poznati = array_column(db_all('SELECT endpoint FROM push_pretplate'), 'endpoint');
    ob_start(); ?>
    <div data-push<?= $tiho ? ' data-push-tiho' : '' ?> data-vapid="<?= e(push_vapid()['javni']) ?>">
        <p class="push-status" data-push-status aria-live="polite"><?= $tiho ? '' : 'Proveravam ovaj telefon…' ?></p>
        <button type="button" class="btn btn-primary btn-blok btn-veliko" data-push-ukljuci hidden>🔔 Uključi obaveštenja na ovom telefonu</button>
        <?php if (!$tiho): ?><button type="button" class="btn btn-blok" data-push-iskljuci hidden>Isključi na ovom telefonu</button><?php endif; ?>
    </div>
    <form method="post" id="push-forma" action="<?= e(url('admin/obavestenja.php')) ?>" hidden>
        <?= csrf_polje() ?>
        <input type="hidden" name="akcija" value="pretplata">
        <input type="hidden" name="endpoint" value="">
        <input type="hidden" name="p256dh" value="">
        <input type="hidden" name="auth" value="">
    </form>
    <script type="application/json" id="push-poznati"><?= json_za_html($poznati) ?></script>
    <?php
    return (string)ob_get_clean();
}

/** Tajni ključ za pokretanje cron.php preko adrese (pravi se jednom). */
function push_cron_kljuc(): string
{
    db_run('INSERT IGNORE INTO podesavanja (kljuc, vrednost) VALUES (?, ?)', ['cron_kljuc', bin2hex(random_bytes(16))]);
    return (string)podesavanje('cron_kljuc');
}

/** Dan čiji zbir je na redu: posle zadatog sata današnji, pre toga jučerašnji (ako još nije poslat). */
function dnevni_zbir_dan(int $sat): string
{
    return (int)date('G') >= $sat ? date('Y-m-d') : date('Y-m-d', (int)strtotime('-1 day'));
}

/** Poslednji dan čiji je zbir obrađen (poslat, ili preskočen jer nije bilo ničega). '' = nijedan. */
function dnevni_zbir_obradjen(): string
{
    return max((string)podesavanje('dnevni_zbir_obradjen', ''), (string)podesavanje('dnevni_zbir_poslat', ''));
}

/**
 * Dnevni zbir na telefon: jednom dnevno, posle zadatog sata. Zove ga cron.php (jednom na sat) i, kad zakazano
 * slanje ne radi, sama aplikacija posle stranice koju je neko otvorio ($iz_crona = false, inc/zakazano.php).
 * Pre zadatog sata šalje se jučerašnji zbir ako sinoć nije poslat ("Juče …"). Dan bez ičega: kratka poruka da
 * nije bilo ničega (može da se isključi – podešavanje obavestenje_prazno); jučerašnji prazan dan se preskače.
 * Vraća rečenicu o tome šta je urađeno (za ispis i za stranicu Obaveštenja).
 */
function dnevni_zbir_posalji_ako_treba(bool $iz_crona = true): string
{
    if ($iz_crona) {
        podesavanje_upisi('cron_poslednji', sada());
    }
    $sat = (int)podesavanje('obavestenje_sat', '20');
    $dan = dnevni_zbir_dan($sat);
    $juce = $dan !== date('Y-m-d');
    $nista = $juce ? 'Još nije ' . $sat . 'h – dnevni zbir se šalje posle ' . $sat . 'h.' : 'Današnji zbir je već poslat.';
    if (dnevni_zbir_obradjen() >= $dan) {
        return $nista;
    }
    if ((int)db_val("SELECT GET_LOCK('farmerkop_zbir', 0)") !== 1) {
        return 'Slanje je već u toku.';
    }
    try {
        if (dnevni_zbir_obradjen() >= $dan) {          // drugi zahtev ga je upravo poslao
            return $nista;
        }
        $pretplate = push_pretplate_admina();
        if (!$pretplate) {
            return 'Nijedan telefon nije prijavljen za obaveštenja.';
        }
        $z = danas_zbir($dan);
        if (!$z['artikli'] && ($juce || podesavanje('obavestenje_prazno', '1') !== '1')) {
            podesavanje_upisi('dnevni_zbir_obradjen', $dan);
            return $juce ? $nista : 'Danas nije bilo ni proizvodnje ni robe koja je otišla – ništa se ne šalje.';
        }
        $r = push_posalji_svima($pretplate, danas_obavestenje($z), !$iz_crona);
        $opis = ($juce ? 'Jučerašnji zbir' : 'Dnevni zbir') . ' poslat na ' . $r['poslato'] . ' od ' . count($pretplate)
            . ($r['greske'] ? '. Greške: ' . implode('; ', $r['greske']) : '.');
        if ($r['poslato'] > 0) {
            podesavanje_upisi('dnevni_zbir_poslat', $dan);
            podesavanje_upisi('dnevni_zbir_obradjen', $dan);
            podesavanje_upisi('dnevni_zbir_pokusaj', '');
        } else {
            podesavanje_upisi('dnevni_zbir_pokusaj', sada());     // aplikacija pokušava ponovo najranije za 15 minuta
        }
        podesavanje_upisi('dnevni_zbir_rezultat', sada() . '|' . $opis);
        return $opis;
    } finally {
        db_run("DO RELEASE_LOCK('farmerkop_zbir')");
    }
}

// ─── Zakazano slanje: aplikacija ga sama upisuje u Cron Jobs hostinga ──────

/** Pokreće komandu (bez ljuske). Vraća [izlazni kod, izlaz, greška] ili null ako hosting ne dozvoljava pokretanje. */
function cron_komanda(array $komanda, string $ulaz = ''): ?array
{
    $zabranjene = array_map('trim', explode(',', (string)ini_get('disable_functions')));
    if (!function_exists('proc_open') || in_array('proc_open', $zabranjene, true)) {
        return null;
    }
    $p = @proc_open($komanda, [0 => ['pipe', 'r'], 1 => ['pipe', 'w'], 2 => ['pipe', 'w']], $cevi);
    if (!is_resource($p)) {
        return null;
    }
    fwrite($cevi[0], $ulaz);
    fclose($cevi[0]);
    $izlaz = (string)stream_get_contents($cevi[1]);
    $greska = (string)stream_get_contents($cevi[2]);
    fclose($cevi[1]);
    fclose($cevi[2]);
    return [proc_close($p), $izlaz, $greska];
}

/**
 * Upisuje zakazano slanje u Cron Jobs naloga na hostingu (komanda crontab): jednom na sat se otvara $cron_url.
 * Postojeći zakazani poslovi se ne diraju; raniji red ove aplikacije se zamenjuje. Ako hosting ne dozvoljava,
 * ništa se ne menja (ostaje ručno podešavanje u cPanel-u, a obaveštenje i dalje stiže preko aplikacije).
 * Vraća ['ok' => bool, 'poruka' => string].
 */
function cron_podesi_sam(string $cron_url): array
{
    $ne_moze = ['ok' => false, 'poruka' => 'Hosting ne dozvoljava aplikaciji da sama zakaže slanje.'];
    $oznaka = '# Farmerkop: dnevni zbir na telefon';
    $r = cron_komanda([CRONTAB_KOMANDA, '-l']);
    if ($r === null) {
        return $ne_moze;
    }
    [$kod, $postojece, $greska] = $r;
    if ($kod !== 0) {
        // "no crontab for …" = još nema nijednog posla; sve drugo je greška – tada se ništa ne upisuje,
        // da se postojeći poslovi ne bi pregazili
        if (stripos($greska . $postojece, 'no crontab') === false) {
            return $ne_moze;
        }
        $postojece = '';
    }
    $redovi = array_values(array_filter(explode("\n", str_replace("\r", '', $postojece)), static fn(string $l): bool => !str_contains($l, $oznaka)));
    while ($redovi && trim((string)end($redovi)) === '') {
        array_pop($redovi);
    }
    $alat = 'wget -q -O /dev/null';
    foreach (['/usr/bin/wget' => $alat, '/bin/wget' => $alat, '/usr/bin/curl' => 'curl -s -o /dev/null', '/bin/curl' => 'curl -s -o /dev/null'] as $putanja => $kako) {
        if (@is_executable($putanja)) {
            $alat = $kako;
            break;
        }
    }
    $redovi[] = '0 * * * * ' . $alat . ' ' . escapeshellarg($cron_url) . ' ' . $oznaka;
    $u = cron_komanda([CRONTAB_KOMANDA, '-'], implode("\n", $redovi) . "\n");
    $provera = cron_komanda([CRONTAB_KOMANDA, '-l']);
    if ($u === null || $u[0] !== 0 || $provera === null || !str_contains($provera[1], $cron_url)) {
        return $ne_moze;
    }
    podesavanje_upisi('cron_zakazan', sada());
    return ['ok' => true, 'poruka' => 'Slanje je zakazano – obaveštenje stiže tačno u zadati sat.'];
}
