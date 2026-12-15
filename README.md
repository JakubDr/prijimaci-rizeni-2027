# Přijímací řízení 2027

Školní demonstrační informační systém vytvořený pomocí FastAPI, SQLAlchemy, Jinja2 a Alembicu. Projekt představuje ucelený model elektronické evidence uchazečů, přihlášek, přijímacích zkoušek a výsledků.

> **Důležité:** Jde o školní demonstrační projekt. Pět oborů vložených migrací je pouze orientační ukázka, nikoli oficiální nabídka konkrétní školy. Bodovací hranice a automatické rozdělování míst jsou modelová pravidla vytvořená pro demonstraci databázového a aplikačního řešení. Nejde o implementaci oficiálních pravidel českého přijímacího řízení ani o systém určený pro skutečné rozhodování o přijetí bez úprav a právního/procesního ověření.

## Funkce systému

### Uchazeč

- registrace a přihlášení s hesly hashovanými algoritmem Argon2;
- osobní profil: jméno, příjmení a e-mail;
- přehled demonstrační nabídky oborů a podání jedné přihlášky;
- první a druhá preference oboru;
- evidenční číslo přihlášky ve tvaru `PR27-00001`;
- nahrávání, stahování a mazání vlastních dokumentů;
- zobrazení stavu přihlášky, bodů, pořadí podle zvolených oborů a výsledku přijetí;
- schránka se zprávami od komise a jejich označování za přečtené;
- podání žádosti o přezkum rozhodnutí a sledování jeho vyřízení;
- změna hesla k vlastnímu účtu.

### Administrátor

- přehled registrovaných uchazečů, přihlášek a základních statistik;
- zakládání, zveřejňování a skrývání oborů;
- změna kapacity jednotlivých oborů;
- zadávání a aktualizace bodů z českého jazyka, matematiky a školní části;
- automatické vyhodnocení kapacit a přiřazení uchazečů k oborům podle bodů a pořadí preferencí;
- výsledkové pořadníky pro každý obor;
- ruční změna stavu a zpráva pro uchazeče;
- export evidovaných přihlášek, bodů a výsledků do CSV vhodného pro Excel;
- hromadný import bodů z CSV;
- nastavení pravidel bodování (stropy, váhy, prah pro přijetí, pravidlo pro shodu bodů);
- vyřizování žádostí o přezkum uchazečů a odesílání zpráv do jejich schránky;
- správa tokenů pro čtení přes JSON API `Bearer` tokenem na `/api/v1/*`;
- auditní stopa všech citlivých operací (append-only, chráněná i přímo v databázi).

## Ukázkové studijní obory

Migrace `8d42c1a6f901` automaticky založí následující orientační nabídku, pokud v databázi odpovídající kódy ještě nejsou:

| Kód | Ukázkový obor | Kapacita |
|---|---|---:|
| IT-27 | Informační technologie | 30 |
| GD-27 | Grafický design | 24 |
| MT-27 | Multimediální tvorba | 20 |
| EP-27 | Ekonomika a podnikání | 26 |
| EL-27 | Elektrotechnika | 22 |

V administraci lze přidat další obory, měnit jejich kapacitu a nabídku zveřejnit nebo skrýt. Před prezentací je vhodné názvy a kapacity upravit podle zadání učitele nebo zvolené modelové školy.

## Bodování a automatické vyhodnocení

Každá obodovaná přihláška má jednu tabulkovou položku v `exam_results`:

- český jazyk: 0–50 bodů;
- matematika: 0–50 bodů;
- školní část: 0–20 bodů;
- celkem: 0–120 bodů.

Celkový počet bodů se počítá aplikací jako součet tří uložených částí. Hodnoty se kontrolují ve formuláři i databázovými omezeními.

Po stisknutí tlačítka **Vyhodnotit výsledky** systém:

1. vezme pouze přihlášky, u kterých už byly zadány body;
2. seřadí uchazeče podle celkového počtu bodů sestupně;
3. při shodě rozhodne dřívější datum a čas podání, následně evidenční číslo;
4. každému uchazeči přidělí nejvýše preferovaný obor, ve kterém je ještě volná kapacita;
5. pokud je první volba plná, pokusí se o druhou volbu;
6. pokud není místo ani v jedné zvoleném oboru, nastaví výsledek `Nepřijat/a`;
7. neobodované přihlášky ponechá beze změny.

Tento algoritmus je záměrně jednoduchý, deterministický a dobře předveditelný. Představuje modelové pravidlo školního projektu; skutečná přijímací pravidla mohou být výrazně odlišná.

## Databázový model a vazby

- `users` ↔ `applicant_profiles`: jeden účet má jeden osobní profil (1:1);
- `users` → `uploaded_documents`: uživatel může mít více dokumentů (1:N);
- `users` ↔ `admission_applications`: jeden účet může podat jednu přihlášku pro rok 2027 (1:1);
- `admission_applications` → `application_choices`: přihláška obsahuje jednu nebo dvě volby s pořadím (1:N);
- `study_programs` → `application_choices`: jeden obor může být zvolen v mnoha přihláškách (1:N);
- `admission_applications` ↔ `exam_results`: jedna přihláška má nejvýše jeden bodový výsledek (1:1);
- `admission_applications` → `study_programs` přes `admitted_program_id`: uložený obor, do kterého byl uchazeč přijat (N:1).

Klíčová je spojovací tabulka `application_choices`, která uchovává pořadí preferencí. `exam_results` je oddělena od přihlášky, protože bodový výsledek je samostatná část přijímacího řízení. Databáze využívá cizí klíče, jedinečné hodnoty a kontrolní omezení pro rozsahy bodů, kapacity a pořadí voleb.

## Nastavení prostředí

1. Zkopíruj `.env.example` do `.env`.
2. Vygeneruj vlastní tajný klíč:

   ```powershell
   .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

3. Vlož klíč do `SECRET_KEY` v `.env`. Musí mít alespoň 32 bajtů. Soubor `.env` nikam veřejně nenahrávej.

Výchozí databáze je SQLite (`storage/app.db`). Projekt obsahuje také závislost `psycopg` pro PostgreSQL. Produkční nasazení vyžaduje nastavení databázové URL, HTTPS a skutečné domény v `ALLOWED_HOSTS`.

## Aktualizace databáze

Po rozbalení nové verze spusť z kořenové složky projektu:

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
```

Nová migrace `8d42c1a6f901` přidá bodovací tabulku, vazbu na přijatý obor a pět demonstračních oborů. Existující účty, profily, dokumenty a přihlášky zachová. Pokud už některý z ukázkových kódů oboru v databázi existuje, migrace jej znovu nevkládá.

## Spuštění aplikace

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Aplikace bude dostupná na `http://127.0.0.1:8000`.

## Vytvoření administrátorského účtu

```powershell
.\.venv\Scripts\python.exe -m app.cli create-admin
```

Administrátor se po přihlášení přesměruje přímo do `/admin`. Uchazeči se přesměrují do osobního přehledu `/prehled`.

## Doporučený demonstrační postup

1. Aktualizuj databázi příkazem `alembic upgrade head` a spusť aplikaci.
2. Přihlas se jako administrátor. V administraci uvidíš pět ukázkových oborů a jejich kapacity.
3. Vytvoř dva nebo tři testovací účty uchazečů. Pro každého doplň osobní údaje.
4. Jako každý uchazeč podej přihlášku s první a případně druhou volbou. Účet uchazeče může mít jednu přihlášku.
5. Jako administrátor otevři sekci **Přihlášky a bodování** a zadej body z českého jazyka, matematiky a školní části.
6. Stiskni **Vyhodnotit výsledky**. Systém uchazeče seřadí a rozdělí do oborů podle volné kapacity a pořadí voleb.
7. Otevři **Pořadí podle oborů** a prohlédni si výsledkové listiny.
8. Přihlas se jako testovací uchazeč. V osobním přehledu uvidíš své body, pořadí a výsledek.
9. V administraci vyzkoušej export CSV.

## Dokumenty a zabezpečení

Nahrané soubory se ukládají do `UPLOAD_DIR` (výchozí `storage/uploads`), nikoli do veřejné statické složky. Uchazeč má přístup pouze k vlastním dokumentům, administrátor ke všem dokumentům. Povolené formáty jsou PDF, JPG a PNG; výchozí limit činí 10 MB na soubor a 5 souborů na uchazeče.

Formuláře používají CSRF tokeny, administrační funkce kontrolují roli uživatele a hesla jsou hashována pomocí Argon2. Při nasazení musí být adresář `UPLOAD_DIR` na trvalém úložišti. Při více instancích aplikace je potřeba společné úložiště souborů.

## Testy

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Testy pokrývají registraci, přihlášení, oprávnění, ochranu dokumentů, podání přihlášky, bodování, validaci bodů, přidělování míst, zobrazení výsledků uchazeči a CSV export.

## Omezení školní demonstrační verze

- systém nekomunikuje s oficiálními státními přijímacími systémy;
- automatické vyhodnocení používá pouze popsaný modelový algoritmus;
- nejsou zapojena skutečná pravidla konkrétní školy, zákonná kritéria, termíny, odvolání ani e-mailové notifikace;
- pro reálné nasazení by bylo potřeba doplnit řízení přístupů komise, auditní log, zásady ochrany osobních údajů, zálohování a ověření souladu s příslušnými pravidly.

Projekt je tak určen k výuce návrhu relační databáze a webové aplikace, k demonstraci vazeb mezi entitami a k předvedení základního pracovního toku přijímacího řízení.

## Lokální spuštění pomocí Docker Compose

Projekt obsahuje `Dockerfile` a `compose.yaml`. Docker Compose spouští aplikaci FastAPI a databázi PostgreSQL. Databáze i nahrané dokumenty jsou uloženy v oddělených pojmenovaných volumes, takže zůstávají zachovány po běžném zastavení kontejnerů.

### Požadavky

- Docker Desktop pro Windows s podporou Docker Compose v2;
- spuštěný Docker Engine (Docker Desktop musí být otevřený a ve stavu Running).

### Vygenerování lokální konfigurace

V PowerShellu v kořenové složce projektu spusť:

```powershell
.\scripts\create_docker_env.ps1
```

Skript vytvoří `.env.docker` s náhodným tajným klíčem a heslem PostgreSQL. Tento soubor je záměrně ignorovaný Gitem a nesmí se nahrávat na GitHub. Docker konfigurace určená pro lokální test běží s `APP_ENV=development` a je dostupná jen na `127.0.0.1`.

### Sestavení a spuštění

```powershell
docker compose --env-file .env.docker config --quiet
docker compose --env-file .env.docker up --build -d
docker compose --env-file .env.docker ps
```

Při startu webového kontejneru se nejprve spustí databázové migrace (`alembic upgrade head`) a potom Uvicorn. Aplikace bude dostupná na `http://127.0.0.1:8000`.

Logy aplikace:

```powershell
docker compose --env-file .env.docker logs -f web
```

### Vytvoření administrátorského účtu v nové PostgreSQL databázi

Docker Compose používá novou PostgreSQL databázi. Účty z lokální SQLite databáze se automaticky nekopírují. Po prvním spuštění vytvoř nový administrátorský účet:

```powershell
docker compose --env-file .env.docker exec web python -m app.cli create-admin
```

Následně otevři `http://127.0.0.1:8000`, přihlas se novým administrátorem a vytvoř zkušební účty uchazečů.

### Zastavení a zachování dat

```powershell
docker compose --env-file .env.docker down
```

Tento příkaz zastaví a odstraní kontejnery, ale pojmenované volumes s PostgreSQL databází a dokumenty ponechá zachované. **Nepoužívej `docker compose down -v`, pokud nechceš smazat databázi i nahrané dokumenty.**

Opětovné spuštění:

```powershell
docker compose --env-file .env.docker up -d
```

Tato Compose konfigurace slouží pro lokální ověření Docker nasazení. Hotové Kubernetes manifesty najdeš v sekci [Nasazení na Kubernetes](#nasazení-na-kubernetes) níže.

## Nasazení na Kubernetes

Manifesty v adresáři `k8s/` počítají se single-node nasazením se SQLite na trvalém volume. Pro větší provoz přepni `DATABASE_URL` na PostgreSQL a navyš `replicas`.

1. Postav a pushni image (např. na GitHub Container Registry):

   ```bash
   docker build -t ghcr.io/<uzivatel>/prijimaci-rizeni-2027:latest .
   docker push ghcr.io/<uzivatel>/prijimaci-rizeni-2027:latest
   ```

2. Vytvoř namespace, secret a aplikuj manifesty:

   ```bash
   kubectl create namespace prijimaci
   kubectl -n prijimaci create secret generic prijimaci-secrets \
     --from-literal=SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(48))')"
   kubectl -n prijimaci apply -f k8s/app.yaml
   ```

   Než manifesty aplikuješ, uprav v `k8s/app.yaml` hostitele `prijimaci.example.edu` (ConfigMap `ALLOWED_HOSTS` i Ingress) na skutečnou doménu a obraz na skutečné jméno image. TLS certifikát vytvoř např. přes cert-manager nebo `kubectl create secret tls prijimaci-tls`.

3. Init kontejner při startu spustí `alembic upgrade head`; nasazená aplikace pak běží na `/readyz` (readiness) a `/healthz` (liveness). Administrátora založíš stejně jako lokálně:

   ```bash
   kubectl -n prijimaci exec deploy/prijimaci-rizeni -c app -- python -m app.cli create-admin
   ```

Použitá architektura: Deployment s `strategy: Recreate` (kvůli RWO SQLite svazku), Service ClusterIP na portu 80, Ingress s TLS a limity CPU/paměti. Nahráné dokumenty a databáze sdílejí PVC `prijimaci-data` připojené na `/data`. Pro PostgreSQL nasazení stačí měnit jen `DATABASE_URL` v ConfigMapu, `replicas` a odstranit `Recreate`.
