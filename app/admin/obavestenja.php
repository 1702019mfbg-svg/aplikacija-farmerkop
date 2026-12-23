<?php
/**
 * Administrator – obaveštenja na telefon: svako veče u zadati sat (podrazumevano 20h) telefonu stiže zbir dana
 * (urađeno / otišlo po artiklu). Ovde se obaveštenja uključuju na telefonu (assets/js/obavestenja.js), vidi se
 * da li rade (prijavljeni telefoni, poslednje slanje), bira sat i šalje probno obaveštenje. Zakazano slanje na
 * hostingu aplikacija podešava sama; ako hosting to ne dozvoli, zbir stiže čim neko otvori aplikaciju.
 */
declare(strict_types=1);
require __DIR__ . '/../inc/bootstrap.php';
require __DIR__ . '/../inc/danas.php';
require __DIR__ . '/../inc/push.php';

$admin = zahtevaj_ulogu('admin');
$ovde = 'admin/obavestenja.php';
$adresa = (je_https() ? 'https' : 'http') . '://' . ($_SERVER['HTTP_HOST'] ?? 'localhost');
$cron_url = $adresa . url('cron.php') . '?kljuc=' . push_cron_kljuc();
$cron_radi = static function (): bool {
    $p = podesavanje('cron_poslednji');
    return $p !== null && strtotime($p) > time() - 3 * 3600;
};

/** Odgovor skripti (tiho osvežavanje pretplate sa bilo koje stranice administratora). */
$json = static function (array $podaci): void {
    while (ob_get_level() > 0) {
        ob_end_clean();
    }
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode($podaci);
    exit;
};

if (!je_post() && isset($_GET['stanje'])) {
    $json(['vapid' => push_vapid()['javni']]);
}

if (je_post()) {
    csrf_proveri();
    $akcija = post_str('akcija', 20);
    $endpoint = post_str('endpoint', 1000);
    if ($akcija === 'osvezi') {
        // telefon na kom su obaveštenja dozvoljena javlja svoju pretplatu (ako je server izgubio, vraća se sama)
        if (in_array(hash('sha256', $endpoint), push_uklonjeni(), true)) {
            $json(['stanje' => 'uklonjen']);
        }
        $greska = push_pretplata_sacuvaj((int)$admin['id'], $endpoint, post_str('p256dh', 200), post_str('auth', 60), opis_uredjaja());
        $json(['stanje' => $greska === null ? 'ok' : 'greska']);
    }
    if ($akcija === 'pretplata') {
        $greska = push_pretplata_sacuvaj((int)$admin['id'], $endpoint, post_str('p256dh', 200), post_str('auth', 60), opis_uredjaja());
        if ($greska === null) {
            // adresa aplikacije ide u potpis obaveštenja (VAPID "sub"); cron je ne zna sam
            podesavanje_upisi('adresa_aplikacije', $adresa . url(''));
            push_uklonjen_upisi(hash('sha256', $endpoint), false);
            // odmah stiže potvrda na taj telefon – vidi se da radi
            $r = push_posalji_svima(db_all('SELECT * FROM push_pretplate WHERE endpoint_hes = ?', [hash('sha256', $endpoint)]), [
                'naslov' => 'Farmerkop – obaveštenja rade ✓',
                'tekst'  => 'Svako veče u ' . (int)podesavanje('obavestenje_sat', '20') . 'h ovde stiže šta je urađeno i šta je otišlo.',
                'url'    => 'admin/stanje.php#danas',
                'oznaka' => 'probno',
            ]);
            if ($r['poslato'] > 0) {
                flash_dodaj('uspeh', 'Obaveštenja su uključena na ovom telefonu. Upravo vam je stigla potvrda – ako je ne vidite za desetak sekundi, proverite da li su obaveštenja dozvoljena u podešavanjima telefona.');
            } else {
                flash_dodaj('greska', 'Telefon je prijavljen, ali probna poruka nije prošla (' . implode('; ', $r['greske']) . '). Pokušajte „Pošalji probno obaveštenje“.');
            }
            if (!$cron_radi()) {
                cron_podesi_sam($cron_url);           // ako hosting dozvoljava, zbir stiže tačno u zadati sat
            }
        } else {
            flash_dodaj('greska', $greska);
        }
    } elseif ($akcija === 'odjava') {
        db_run('DELETE FROM push_pretplate WHERE endpoint_hes = ?', [hash('sha256', $endpoint)]);
        push_uklonjen_upisi(hash('sha256', $endpoint), true);
        flash_dodaj('uspeh', 'Obaveštenja su isključena na ovom telefonu.');
    } elseif ($akcija === 'ukloni') {
        $hes = db_val('SELECT endpoint_hes FROM push_pretplate WHERE id = ?', [post_int('id')]);
        if ($hes !== null) {
            db_run('DELETE FROM push_pretplate WHERE id = ?', [post_int('id')]);
            push_uklonjen_upisi((string)$hes, true);
        }
        flash_dodaj('uspeh', 'Telefon je uklonjen – na njega više ne stižu obaveštenja.');
    } elseif ($akcija === 'sat') {
        $sat = post_int('sat');
        if ($sat >= 12 && $sat <= 23) {
            podesavanje_upisi('obavestenje_sat', (string)$sat);
            podesavanje_upisi('obavestenje_prazno', post_str('prazno', 1) === '1' ? '1' : '0');
            flash_dodaj('uspeh', 'Dnevni zbir stiže svako veče u ' . $sat . 'h.');
        } else {
            flash_dodaj('greska', 'Izaberite sat od 12 do 23.');
        }
    } elseif ($akcija === 'cron') {
        $r = cron_podesi_sam($cron_url);
        flash_dodaj($r['ok'] ? 'uspeh' : 'greska', $r['ok'] ? $r['poruka']
            : $r['poruka'] . ' Obaveštenje i dalje stiže – čim neko otvori aplikaciju posle zadatog sata. Za tačno vreme podesite ručno (uputstvo je niže).');
    } elseif ($akcija === 'probno') {
        $pretplate = push_pretplate_admina();
        if (!$pretplate) {
            flash_dodaj('greska', 'Nijedan telefon nije prijavljen – prvo na telefonu dodirnite „Uključi obaveštenja na ovom telefonu“.');
        } else {
            $poruka = danas_obavestenje(danas_zbir());
            $poruka['naslov'] = 'Probno – ' . $poruka['naslov'];
            $poruka['oznaka'] = 'probno';
            $r = push_posalji_svima($pretplate, $poruka);
            if ($r['poslato'] > 0) {
                flash_dodaj('uspeh', 'Probno obaveštenje je poslato na ' . $r['poslato'] . ' od ' . count($pretplate) . ' (stiže za nekoliko sekundi).');
            }
            foreach ($r['greske'] as $g) {
                flash_dodaj('greska', $g);
            }
        }
    }
    preusmeri($ovde);
}

$pretplate = db_all('SELECT p.*, k.ime FROM push_pretplate p JOIN korisnici k ON k.id = p.korisnik_id ORDER BY p.id');
$sat = (int)podesavanje('obavestenje_sat', '20');
$prazno = podesavanje('obavestenje_prazno', '1') === '1';
$cron_poslednji = podesavanje('cron_poslednji');
$cron_zakazan = podesavanje('cron_zakazan');
$rezultat = explode('|', (string)podesavanje('dnevni_zbir_rezultat', ''), 2);
$radi = $cron_radi();
$tek_zakazan = !$radi && $cron_zakazan !== null && strtotime($cron_zakazan) > time() - 2 * 3600;

ui_start('Obaveštenja na telefon', ['nav' => 'admin', 'aktivno' => 'stanje', 'js' => ['assets/js/obavestenja.js']]);
?>
<section class="kartica" aria-labelledby="naslov-push">
    <div class="kartica-naslov"><h2 id="naslov-push">🔔 Dnevni zbir na telefon</h2></div>
    <p class="pomoc">Svako veče u <strong><?= $sat ?>h</strong> na telefon stiže obaveštenje: koliko je danas <strong>urađeno</strong> i koliko je <strong>otišlo</strong> (po artiklu, u paletama). Dodir na obaveštenje otvara početnu.</p>
    <?= push_ukljuci_html() ?>
    <p class="pomoc bez-margine razmak-gore"><strong>iPhone:</strong> obaveštenja rade samo kad je aplikacija dodata na početni ekran (Safari → Podeli → Dodaj na početni ekran) i otvorena odatle, na iOS 16.4 ili novijem.</p>
</section>

<section class="kartica" aria-labelledby="naslov-radi" id="radi">
    <div class="kartica-naslov"><h2 id="naslov-radi">Da li radi?</h2></div>
    <ul class="provera-lista">
        <?php if ($pretplate): ?>
            <li class="ok">✓ Prijavljenih telefona: <strong><?= count($pretplate) ?></strong>.</li>
        <?php else: ?>
            <li class="ne">✗ <strong>Nijedan telefon nije prijavljen</strong> – zato obaveštenje ne stiže. Otvorite ovu stranicu na svom telefonu i dodirnite „Uključi obaveštenja na ovom telefonu“.</li>
        <?php endif; ?>
        <?php if (count($rezultat) === 2): ?>
            <li class="<?= str_contains($rezultat[1], ' na 0 od ') ? 'ne' : 'ok' ?>">Poslednje slanje: <?= e(datum_kratko($rezultat[0])) ?> – <?= e($rezultat[1]) ?></li>
        <?php else: ?>
            <li>Dnevni zbir još nijednom nije poslat.</li>
        <?php endif; ?>
        <?php if ($radi): ?>
            <li class="ok">✓ Stiže tačno u <?= $sat ?>h (zakazano slanje radi, poslednja provera <?= e(datum_kratko((string)$cron_poslednji)) ?>).</li>
        <?php elseif ($tek_zakazan): ?>
            <li class="ok">✓ Slanje je zakazano – od sledećeg punog sata stiže tačno u <?= $sat ?>h.</li>
        <?php else: ?>
            <li>Stiže čim bilo ko otvori aplikaciju posle <?= $sat ?>h. Ako je do ponoći niko ne otvori, stiže sutradan ujutru („Juče urađeno …“).</li>
        <?php endif; ?>
    </ul>
    <?php if ($pretplate): ?>
        <form method="post" action="<?= e(url($ovde)) ?>" class="razmak-gore">
            <?= csrf_polje() ?>
            <input type="hidden" name="akcija" value="probno">
            <button type="submit" class="btn btn-braon btn-blok">Pošalji probno obaveštenje (današnji zbir do sada)</button>
        </form>
    <?php endif; ?>
    <?php if (!$radi && !$tek_zakazan): ?>
        <form method="post" action="<?= e(url($ovde)) ?>" class="razmak-gore">
            <?= csrf_polje() ?>
            <input type="hidden" name="akcija" value="cron">
            <button type="submit" class="btn btn-blok">Podesi da stiže tačno u <?= $sat ?>h (i kad niko ne otvori aplikaciju)</button>
        </form>
    <?php endif; ?>
</section>

<?php if ($pretplate): ?>
<section class="kartica" aria-labelledby="naslov-telefoni">
    <div class="kartica-naslov"><h2 id="naslov-telefoni">Prijavljeni telefoni (<?= count($pretplate) ?>)</h2></div>
    <ul class="lista">
        <?php foreach ($pretplate as $p): ?>
            <li>
                <div class="unos-red">
                    <span class="naziv"><?= e($p['uredjaj'] ?? 'Telefon') ?></span>
                    <span class="pod"><?= e($p['ime']) ?> · od <?= e(datum_srp((string)$p['napravljen'])) ?><?= $p['poslednje_slanje'] ? ' · poslednje obaveštenje ' . e(datum_kratko((string)$p['poslednje_slanje'])) : '' ?></span>
                    <?php if ($p['greska']): ?><span class="kol-pod tekst-crveno"><?= e($p['greska']) ?></span><?php endif; ?>
                    <div class="akcije">
                        <form method="post" action="<?= e(url($ovde)) ?>" class="forma-u-liniji" data-potvrda="Ukloniti ovaj telefon? Na njega više neće stizati obaveštenja.">
                            <?= csrf_polje() ?>
                            <input type="hidden" name="akcija" value="ukloni">
                            <input type="hidden" name="id" value="<?= (int)$p['id'] ?>">
                            <button type="submit" class="btn btn-opasno btn-mali"><?= ikona('kanta') ?> Ukloni</button>
                        </form>
                    </div>
                </div>
            </li>
        <?php endforeach; ?>
    </ul>
</section>
<?php endif; ?>

<form method="post" class="kartica" action="<?= e(url($ovde)) ?>">
    <?= csrf_polje() ?>
    <input type="hidden" name="akcija" value="sat">
    <div class="kartica-naslov"><h2>Vreme dnevnog zbira</h2></div>
    <div class="red-polja">
        <label for="sat">Svako veče u</label>
        <select class="polje" id="sat" name="sat">
            <?php for ($h = 12; $h <= 23; $h++): ?><option value="<?= $h ?>"<?= $h === $sat ? ' selected' : '' ?>><?= $h ?>:00</option><?php endfor; ?>
        </select>
    </div>
    <label class="izbor-red">
        <input type="checkbox" name="prazno" value="1"<?= $prazno ? ' checked' : '' ?>>
        <span><strong>Pošalji i kad tog dana nije bilo ničega</strong><br><span class="pomoc">Tako svaki dan vidite da obaveštenja rade (npr. nedeljom stiže „Danas nije bilo ni proizvodnje ni utovara“).</span></span>
    </label>
    <button class="btn btn-primary btn-blok" type="submit">Sačuvaj</button>
</form>

<details class="kartica" id="rucno">
    <summary class="kartica-naslov"><h2>Ručno podešavanje tačnog vremena (cPanel)</h2></summary>
    <?php if ($radi): ?>
        <p class="poruka poruka-uspeh">✓ Zakazano slanje radi (poslednje pokretanje <?= e(datum_kratko((string)$cron_poslednji)) ?>) – ovde ne treba ništa da radite.</p>
    <?php else: ?>
        <p class="pomoc">Treba samo ako dugme „Podesi da stiže tačno u <?= $sat ?>h“ ne uspe<?= $cron_poslednji ? ' (poslednje pokretanje ' . e(datum_kratko($cron_poslednji)) . ')' : '' ?>. Bez ovoga obaveštenje i dalje stiže, ali tek kad neko otvori aplikaciju.</p>
    <?php endif; ?>
    <ol class="pomoc razmak-gore">
        <li>U cPanel-u otvorite <strong>Cron Jobs</strong> (deo „Advanced“).</li>
        <li>Kod <strong>Common Settings</strong> izaberite <strong>Once Per Hour (0 * * * *)</strong>.</li>
        <li>U polje <strong>Command</strong> nalepite (dodirnite red da se označi, pa Kopiraj):
            <code class="cron-komanda">wget -q -O /dev/null "<?= e($cron_url) ?>"</code>
            Ako hosting ne dozvoljava wget, može i: <code class="cron-komanda">php <?= e(APP_ROOT) ?>/cron.php</code>
        </li>
        <li><strong>Add New Cron Job</strong>. Posle sat vremena gore piše „Stiže tačno u <?= $sat ?>h“.</li>
    </ol>
    <p class="pomoc bez-margine">Ključ u adresi je tajna (sa njim se pokreće samo slanje dnevnog zbira).</p>
</details>
<?php
ui_end();
