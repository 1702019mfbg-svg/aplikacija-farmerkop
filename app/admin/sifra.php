<?php
/**
 * Administrator – Podešavanja → promena administratorske šifre i uređaji na kojima administrator ostaje prijavljen.
 */
declare(strict_types=1);
require __DIR__ . '/../inc/bootstrap.php';
require __DIR__ . '/../inc/podesavanja.php';

$admin = zahtevaj_ulogu('admin');

$ovaj = trajna_prijava_red();

if (je_post() && post_str('akcija', 20) === 'odjavi_uredjaj') {
    csrf_proveri();
    $id = post_int('id');
    if ($ovaj !== null && (int)$ovaj['id'] === $id) {
        trajna_prijava_obrisi();
        flash_dodaj('uspeh', 'Ovaj uređaj vas više ne pamti – posle odjave ili isteka sesije traži šifru.');
    } elseif (db_run('DELETE FROM trajne_prijave WHERE id = ? AND korisnik_id = ?', [$id, (int)$admin['id']])->rowCount() > 0) {
        flash_dodaj('uspeh', 'Uređaj je odjavljen – sledeći put traži šifru.');
    }
    preusmeri('admin/sifra.php');
}

if (je_post()) {
    csrf_proveri();
    $trenutna = (string)($_POST['trenutna'] ?? '');
    $nova = (string)($_POST['nova'] ?? '');
    $potvrda = (string)($_POST['potvrda'] ?? '');
    $hes = (string)db_val('SELECT hes FROM korisnici WHERE id = ?', [(int)$admin['id']]);

    if (!password_verify($trenutna, $hes)) {
        $n = (int)($_SESSION['sifra_pokusaji'] ?? 0) + 1;
        if ($n >= 5) {
            odjavi();
            sesija_start();
            flash_dodaj('greska', 'Previše pogrešnih pokušaja. Prijavite se ponovo.');
            preusmeri('login.php?admin=1');
        }
        $_SESSION['sifra_pokusaji'] = $n;
        flash_dodaj('greska', 'Trenutna šifra nije tačna. Preostalo pokušaja: ' . (5 - $n) . '.');
    } elseif (mb_strlen($nova) < MIN_DUZINA_SIFRE) {
        flash_dodaj('greska', 'Nova šifra mora imati najmanje ' . MIN_DUZINA_SIFRE . ' znakova.');
    } elseif ($nova !== $potvrda) {
        flash_dodaj('greska', 'Nova šifra i potvrda se ne poklapaju.');
    } elseif ($nova === $trenutna) {
        flash_dodaj('greska', 'Nova šifra mora biti drugačija od trenutne.');
    } elseif (mb_strtolower($nova) === mb_strtolower((string)$admin['korisnicko_ime'])) {
        flash_dodaj('greska', 'Šifra ne sme biti isto što i korisničko ime.');
    } else {
        db_run('UPDATE korisnici SET hes = ?, neuspesni_pokusaji = 0, zakljucan_do = NULL WHERE id = ?', [napravi_hes($nova), (int)$admin['id']]);
        sesije_obrisi_korisnika((int)$admin['id'], session_id());
        db_run('DELETE FROM trajne_prijave WHERE korisnik_id = ? AND id <> ?', [(int)$admin['id'], (int)($ovaj['id'] ?? 0)]);
        session_regenerate_id(true);
        unset($_SESSION['sifra_pokusaji']);
        dnevnik_podesavanje('Promenjena administratorska šifra', 'korisnik', (int)$admin['id']);
        flash_dodaj('uspeh', 'Šifra je promenjena. Na ostalim uređajima ste odjavljeni.');
        preusmeri('admin/podesavanja.php');
    }
    preusmeri('admin/sifra.php');
}

$uredjaji = db_all('SELECT * FROM trajne_prijave WHERE korisnik_id = ? AND istice >= ? ORDER BY poslednje DESC, id DESC', [(int)$admin['id'], sada()]);

ui_start('Promena šifre', ['nav' => 'admin', 'aktivno' => 'podesavanja']);
?>
<p><a class="btn btn-mali" href="<?= e(url('admin/podesavanja.php')) ?>"><?= ikona('nazad') ?> Podešavanja</a></p>
<form method="post" class="kartica" autocomplete="off" action="<?= e(url('admin/sifra.php')) ?>">
    <?= csrf_polje() ?>
    <div class="kartica-naslov"><h2>Nova administratorska šifra</h2></div>
    <input type="text" name="korisnicko" value="<?= e($admin['korisnicko_ime'] ?? '') ?>" autocomplete="username" hidden readonly>
    <div class="red-polja">
        <label for="trenutna">Trenutna šifra</label>
        <input class="polje" id="trenutna" name="trenutna" type="password" required autocomplete="current-password">
    </div>
    <div class="red-polja">
        <label for="nova">Nova šifra (najmanje <?= (int)MIN_DUZINA_SIFRE ?> znakova)</label>
        <input class="polje" id="nova" name="nova" type="password" required minlength="<?= (int)MIN_DUZINA_SIFRE ?>" autocomplete="new-password">
    </div>
    <div class="red-polja">
        <label for="potvrda">Nova šifra još jednom</label>
        <input class="polje" id="potvrda" name="potvrda" type="password" required autocomplete="new-password">
    </div>
    <button class="btn btn-primary btn-veliko btn-blok" type="submit">Promeni šifru</button>
</form>

<section class="kartica" aria-labelledby="naslov-uredjaji" id="uredjaji">
    <div class="kartica-naslov"><h2 id="naslov-uredjaji">Uređaji na kojima ostajete prijavljeni (<?= count($uredjaji) ?>)</h2></div>
    <?php if (!$uredjaji): ?>
        <p class="pomoc bez-margine">Nijedan. Da vas telefon pamti: odjavite se, pa se prijavite sa uključenim „Ostani prijavljen na ovom telefonu“.</p>
    <?php else: ?>
        <p class="pomoc">Na ovim uređajima aplikacija ne traži šifru. Izgubljen ili tuđ uređaj odmah odjavite ovde (ili promenite šifru – to odjavljuje sve ostale).</p>
        <ul class="lista">
            <?php foreach ($uredjaji as $u): ?>
                <li>
                    <div class="unos-red">
                        <span class="naziv"><?= e($u['uredjaj'] ?? 'Uređaj') ?><?= $ovaj !== null && (int)$ovaj['id'] === (int)$u['id'] ? ' · ovaj uređaj' : '' ?></span>
                        <span class="pod">prijavljen <?= e(datum_srp((string)$u['napravljen'])) ?> · poslednji put otvoren <?= e(datum_kratko((string)$u['poslednje'])) ?></span>
                        <div class="akcije">
                            <form method="post" action="<?= e(url('admin/sifra.php')) ?>" class="forma-u-liniji" data-potvrda="Odjaviti ovaj uređaj? Sledeći put će tražiti šifru.">
                                <?= csrf_polje() ?>
                                <input type="hidden" name="akcija" value="odjavi_uredjaj">
                                <input type="hidden" name="id" value="<?= (int)$u['id'] ?>">
                                <button type="submit" class="btn btn-opasno btn-mali"><?= ikona('odjava') ?> Odjavi</button>
                            </form>
                        </div>
                    </div>
                </li>
            <?php endforeach; ?>
        </ul>
    <?php endif; ?>
</section>
<?php
ui_end();
