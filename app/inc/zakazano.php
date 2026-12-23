<?php
/**
 * Dnevni zbir na telefon bez zakazanog posla na hostingu: posle svake stranice aplikacija proveri da li večernji
 * zbir još čeka (cron nije podešen, kasni ili hosting ne radi) i, ako čeka, pošalje ga – korisnik svoju stranicu
 * dobija odmah, slanje ide posle nje. Provera je jedan mali upit; samo slanje je u inc/push.php.
 */
declare(strict_types=1);

/** Da li zbir čeka na slanje: dan na redu još nije obrađen, poslednji neuspeh nije bio pre manje od 15 minuta i ima prijavljenih telefona. */
function zbir_ceka(): bool
{
    $p = [];
    foreach (db_all("SELECT kljuc, vrednost FROM podesavanja WHERE kljuc IN ('obavestenje_sat', 'dnevni_zbir_obradjen', 'dnevni_zbir_poslat', 'dnevni_zbir_pokusaj')") as $r) {
        $p[(string)$r['kljuc']] = (string)$r['vrednost'];
    }
    $sat = (int)($p['obavestenje_sat'] ?? '20');
    $dan = (int)date('G') >= $sat ? date('Y-m-d') : date('Y-m-d', (int)strtotime('-1 day'));
    if (max($p['dnevni_zbir_obradjen'] ?? '', $p['dnevni_zbir_poslat'] ?? '') >= $dan) {
        return false;
    }
    $pokusaj = $p['dnevni_zbir_pokusaj'] ?? '';
    if ($pokusaj !== '' && (int)strtotime($pokusaj) > time() - 900) {
        return false;
    }
    return db_val("SELECT 1 FROM push_pretplate p JOIN korisnici k ON k.id = p.korisnik_id WHERE k.uloga = 'admin' AND k.aktivan = 1 LIMIT 1") !== null;
}

/** Na kraju svakog zahteva (register_shutdown_function u bootstrap.php). Greška ovde nikad ne kvari stranicu. */
function zbir_posle_stranice(): void
{
    try {
        if (!zbir_ceka()) {
            return;
        }
        // stranica ide korisniku odmah; slanje (sekunda-dve) radi posle nje
        ignore_user_abort(true);
        if (session_status() === PHP_SESSION_ACTIVE) {
            session_write_close();
        }
        while (ob_get_level() > 0) {
            ob_end_flush();
        }
        flush();
        if (function_exists('fastcgi_finish_request')) {
            fastcgi_finish_request();
        } elseif (function_exists('litespeed_finish_request')) {
            litespeed_finish_request();
        }
        require_once __DIR__ . '/danas.php';
        require_once __DIR__ . '/push.php';
        dnevni_zbir_posalji_ako_treba(false);
    } catch (Throwable $e) {
        error_log('[Farmerkop] dnevni zbir posle stranice: ' . $e->getMessage());
    }
}
