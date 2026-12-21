# Gleaner — privacy, security en GDPR (verwerkingsregister)

Datum: 2026-12-16. Geen juridisch advies. Gleaner heeft 2 tenants; geen
nieuwe tenants zonder herbeoordeling van rolverdeling, privacyverklaring en
DPIA-noodzaak.

## Verwerkingen
| Verwerking | Doel | Grondslag | Gegevens | Bewaring |
|---|---|---|---|---|
| Gmail-toegang | kandidaten vinden, archiveren, kopie invoegen, origineel naar prullenbak | OAuth-consent gebruiker | metadata; inhoud pas na dry-run/sync | token tot intrekken/verval (7d Testing) |
| Archief | bijlagen + originele .eml bewaren, undo | uitvoering dienst | bijlagen, onderwerp, van/aan, datum, hashes | tot verwijderen/account sluiten |
| Downloadlink | ontvanger/eigenaar download | capability-token (Q3) | linkversie/status, downloadteller | tot intrekken/roteren/verwijderen |
| Samenvatting | eigenaar informeren | uitvoering dienst | alleen aantallen/grootte, geen onderwerp/link | mail bij eigenaar |
| Audit | beveiliging/verantwoording | gerechtvaardigd belang | event + download-id + tijd, geen inhoud | 90 dagen |
| Kandidaat-index | slider/dry-run | uitvoering dienst | alleen metadata, in-memory | 10 minuten, nooit op schijf |
| Backup | herstel | beveiliging | versleutelde bestanden + hash-manifest | rotatie op Pi; sleutels apart in Vaultwarden |

## Derde partijen
Google (Gmail API/OAuth, restricted scope gmail.modify — periodiek
herbeoordelen of smaller kan; publicatie vereist betaalde CASA, dus
Testing-modus blijft), mailrelay/Gmail SMTP alleen voor samenvatting aan
eigenaar. Geen analytics, fonts, thumbnails of error-tracking extern.

## Rechten als functies
Export (/api/export), consent intrekken (/api/consent/revoke), account
verwijderen (DELETE /api/account), link intrekken/roteren/login-plichtig,
undo per mail, verwijderen-overal met tombstone tegen backup-herrijzen.

## Security
Tenant-isolatie via storage.py + tenant_hash, IDOR-tests, Fernet/HKDF per
tenant, HMAC-links met versie, rate-limit, security headers, CSP,
Referrer-Policy no-referrer, log-redactie (code/sig/token), CSRF origin-check
+ SameSite=Lax, padvalidatie, hash-verificatie vóór trash.

## Incidenten
Bij vermoeden van lek: links roteren/intrekken, sessies beëindigen
(SIGNING_SECRET roteren), Gmail-consent intrekken, sleutels roteren met
backup+restore-test, betrokkenen informeren, 72-uur-melding voorbereiden
als GDPR dat vereist.
