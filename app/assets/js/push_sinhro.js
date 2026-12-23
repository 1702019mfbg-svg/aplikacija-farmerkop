/* Obaveštenja na telefon – tiho održavanje (sve stranice administratora): telefon na kom su obaveštenja već
 * dozvoljena najviše jednom u 12 sati javi serveru svoju pretplatu. Tako se sama vrati pretplata koju je server
 * izgubio ili koju je telefon promenio (novi ključ, obrisani podaci pregledača), pa obaveštenja ne prestanu
 * da stižu bez znanja vlasnika. Telefon koji je vlasnik sam isključio se ne vraća. */
(function () {
    'use strict';
    var s = document.currentScript;
    var adresa = s && s.getAttribute('data-adresa');
    var zeton = document.querySelector('input[name="csrf"]');
    if (!adresa || !zeton || !('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window)) { return; }
    if (Notification.permission !== 'granted') { return; }
    var ISKLJUCENO = 'fk-push-iskljuceno';
    var PROVERA = 'fk-push-provera';
    try {
        if (localStorage.getItem(ISKLJUCENO) === '1') { return; }
        if (Date.now() - Number(localStorage.getItem(PROVERA) || 0) < 12 * 3600 * 1000) { return; }
    } catch (e) { return; }

    function uBajtove(b64) {
        var t = atob((b64 + '==='.slice((b64.length + 3) % 4)).replace(/-/g, '+').replace(/_/g, '/'));
        var a = new Uint8Array(t.length);
        for (var i = 0; i < t.length; i++) { a[i] = t.charCodeAt(i); }
        return a;
    }
    function uB64(buf) {
        return btoa(String.fromCharCode.apply(null, new Uint8Array(buf))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
    }

    var reg;
    var kljuc;
    navigator.serviceWorker.ready.then(function (r) {
        reg = r;
        return fetch(adresa + '?stanje=1', { credentials: 'same-origin', headers: { 'Accept': 'application/json' } });
    }).then(function (o) {
        if (!o.ok) { throw new Error('stanje'); }
        return o.json();
    }).then(function (j) {
        kljuc = j.vapid;
        return reg.pushManager.getSubscription();
    }).then(function (sub) {
        // pretplata napravljena sa starim ključem servera više ne radi – napravi novu
        if (sub && sub.options && sub.options.applicationServerKey && uB64(sub.options.applicationServerKey) !== kljuc) {
            return sub.unsubscribe().then(function () { return null; });
        }
        return sub;
    }).then(function (sub) {
        return sub || reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: uBajtove(kljuc) });
    }).then(function (sub) {
        var j = sub.toJSON();
        var telo = new URLSearchParams();
        telo.set('akcija', 'osvezi');
        telo.set('csrf', zeton.value);
        telo.set('endpoint', j.endpoint);
        telo.set('p256dh', (j.keys && j.keys.p256dh) || '');
        telo.set('auth', (j.keys && j.keys.auth) || '');
        return fetch(adresa, { method: 'POST', credentials: 'same-origin', body: telo, headers: { 'Accept': 'application/json' } }).then(function (o) {
            if (!o.ok) { throw new Error('osvezi'); }
            return o.json();
        }).then(function (odg) {
            if (odg.stanje === 'uklonjen') {
                // vlasnik je ovaj telefon uklonio sa spiska (sa drugog uređaja): ne vraćaj ga
                localStorage.setItem(ISKLJUCENO, '1');
                return sub.unsubscribe();
            }
            if (odg.stanje === 'ok') { localStorage.setItem(PROVERA, String(Date.now())); }
        });
    }).catch(function () { /* nije kritično – pokušaće pri sledećem otvaranju */ });
})();
