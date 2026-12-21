# Gleaner zelf draaien (Route B, AGPL)

Je eigen Gleaner, je eigen Google-project, je eigen server. Niemand
anders ziet je mail. Reken op ±15 minuten.

## 1. Eigen Google Cloud-project (gratis)

1. Ga naar <https://console.cloud.google.com>, maak een project
   (bv. `gleaner-eigen`).
2. **APIs & Services → Library → Gmail API → Enable.**
3. **OAuth consent screen**: type External, app-naam Gleaner, je
   e-mailadres. Scope toevoegen: `https://www.googleapis.com/auth/gmail.modify`.
   Laat de status op **Testing** staan en voeg **jezelf als test user**
   toe (ook als eigenaar — anders weigert Google de scope).
4. **Credentials → Create OAuth client ID → Web application.**
   Authorized redirect URI: `https://JOUW-DOMEIN/auth/google/callback`
   (lokaal testen: `http://localhost:8000/auth/google/callback`).
   Bewaar client id + secret.

> Testing-modus betekent: max. 100 testgebruikers en refresh tokens
> vervallen na 7 dagen (wekelijks opnieuw inloggen). Voor jezelf is
> dat prima; publiceren vereist Google-verificatie + betaalde CASA.

## 2. Secrets genereren

```bash
python3 -c "import secrets;print(secrets.token_hex(32))"  # USER_MASTER_KEY
python3 -c "import secrets;print(secrets.token_urlsafe(32))"  # SIGNING_SECRET
python3 -c "import secrets;print(secrets.token_urlsafe(32))"  # ADMIN_TOKEN
```

Bewaar ze in je wachtwoordmanager. `USER_MASTER_KEY` kwijt =
archief onleesbaar. Verander `USER_KEY_SALT` nooit na de eerste sync.

## 3. Starten met Docker Compose

```bash
cp .env.example .env   # vul alles in
docker compose up -d --build
curl http://localhost:8000/health
```

Zet er een HTTPS-reverse-proxy voor (Caddy/Traefik/nginx) en zet
`PUBLIC_BASE_URL=https://JOUW-DOMEIN` en de redirect URI gelijk.

## 4. Eerste gebruik

Open je domein → demo bekijken kan zonder account → inloggen met
Google (het "unverified app"-scherm is normaal in Testing-modus:
Advanced → verder) → eerst de droge lijst (Sync-tab), dan een kleine
eerste batch. Samenvatting komt alleen naar jou; er wordt niets
opnieuw verstuurd.

## 5. Backup

`scripts/backup_storage.py` maakt een versleutelde kopie met
hash-manifest. Kopieer die regelmatig naar een andere schijf/cloud
en test een restore. Verwijderde accounts/links herrijzen niet uit
een backup (tombstones).

## Support

Hulpknop in de app (mail naar de beheerder van jouw instantie via
`SUPPORT_EMAIL`, optioneel Telegram-notificatie met alleen ticket-id).
Licentie: AGPL-3.0 (zie `LICENSE`).
