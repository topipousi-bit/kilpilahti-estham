# ⚓ Porvoon Sataman alusliikenne (Kilpilahti AIS-tankkeriseuranta)

Automaattinen AIS-seurantajärjestelmä ja selainkäyttöliittymä Porvoon Kilpilahden öljysataman tankkeriliikenteen (AIS-alustyypit `80–89`) valvontaan. 

Projektin tavoitteena on korvata jatkuva MarineTrafficin ja PilotOnlinen manuaalinen kyttääminen automaattisilla mobiilihälytyksillä (`ntfy.sh`) sekä kevyellä reaaliaikaisella karttanäkymällä, joka laskee lähestyville aluksille saapumisajan (ETA) ja hälyttää äänimerkillä.

---

## 🏗️ Arkkitehtuuri

Järjestelmä koostuu kahdesta toisiaan täydentävästä osasta, jotka pyörivät ilmaiseksi suoraan GitHubissa ilman ulkoisia palvelimia:

1. **Taustavahti (`monitor.py` + GitHub Actions):**
   - Ajetaan automaattisesti 5 minuutin välein (tai manuaalisesti *Actions*-välilehdeltä).
   - Hakee reaaliaikaisen AIS-datan Fintrafficin avoimesta Digitraffic Marine API:sta.
   - Pitää kirjaa lähialueen tankkereiden tilasta `state.json`-tiedostossa.
   - Lähettää push-hälytyksen puhelimeen (`ntfy.sh`), kun tankkeri saapuu Esthamsfjärdenin 10 km rajan sisälle kohti satamaa tai lähtee sisäankkurista kohti laituria.

2. **Reaaliaikainen nettisivu (`index.html` + GitHub Pages):**
   - Kevyt yhden tiedoston kartta- ja ohjaamonäkymä (Leaflet + OpenStreetMap).
   - Päivittää AIS-sijainnit ja sataman sään (lämpötila ja tuuli Open-Meteosta) automaattisesti **1 minuutin välein** suoraan selaimessa.
   - Sisältää säädettävän hälytysrajan (`1.0–50.0 km`, askel `0.5 km`, oletus `10.0 km`), joka piirtyy kartalle punaisena katkoviivaympyränä ja tallentuu selaimen muistiin (`localStorage`).
   - Sisäänrakennettu Web Audio API -äänihälytys ja kuittausikkuna valvomo-/työpöytäkäyttöön.

---

## 📍 Alueet, koordinaatit ja raja-arvot

Kaikki etäisyydet lasketaan Haversine-kaavalla sataman keskipisteestä (origosta):

* **Sataman origo (Kilpilahti):** `60.3095, 25.5520`
* **Laiturialue (`berthed`):** `≤ 2.20 km` origosta ja nopeus `< 1.0 kn`
* **Sisäankkurialue (`anchored`):** Rengasalue `3.15–5.30 km` origosta ja nopeus `< 1.0 kn`
* **Esthamsfjärdenin hälytysraja (`inbound`):**
  * `monitor.py`: kiinteä `10.0 km` (poistumispuskuri / nollaus `12.0 km`)
  * `index.html`: käyttäjän säädettävissä `1.0–50.0 km` (oletus `10.0 km`, puskuri `raja + 2.0 km`)
* **Ulkoankkurialue (vain nettisivun seurannassa, ei hälytystä):** Keskipiste `60.015, 25.510`, säde `8.0 km` (~33 km satamasta etelään)
* **Taustatutka (karttanäkymä):** Kaikki tankkerit `≤ 100.0 km` säteellä näytetään kartalla harmaina pisteinä.

---

## 🧠 Hälytys- ja tilalogiikka

Järjestelmä seuraa vain tankkereita (**AIS `shipType` 80–89**). Turhien hälytysten estämiseksi käytössä on tilakone (`state.json` / selaimen muisti) sekä nopeus- ja suuntasuodatus:

* **Suuntatarkistus:** Aluksen todellisen kulkusuunnan (`COG`) on osoitettava kohti sataman origoa `±60°` sektorissa. Merelle päin poistuvista aluksista ei lähde hälytystä.
* **Liikkeelläolon raja:** Nopeuden (`SOG`) on oltava `≥ 2.0 solmua`, jotta saapumis- tai liikkeellelähtöhälytys voi laueta.
* **Tilat (`status`):**
  * `inbound`: Alus on ylittänyt hälytysrajan kohti satamaa vauhdilla `≥ 2.0 kn` → **HÄLYTYS ("Tankkeri saapuu")**.
  * `anchored`: Alus on pysähtynyt (`< 1.0 kn`) sisäankkurivyöhykkeelle (`3.15–5.30 km`) → rekisteröidään hiljaisesti ilman hälytystä.
  * `docking`: Aiemmin `anchored`-tilassa ollut alus nostaa nopeuden `≥ 2.0 kn` kohti satamaa → **HÄLYTYS ("Tankkeri saapuu ankkurista")**.
  * `berthed`: Alus on pysähtynyt (`< 1.0 kn`) laiturialueelle (`≤ 2.20 km`) → ei hälytystä.
  * `outbound`: Alus on lähtenyt laiturista tai sisäankkurista poispäin satamasta → ei hälytystä.
* **Muistin nollaus:** Alus poistetaan seurannasta vasta, kun sen etäisyys satamasta ylittää puskurirajan (`12.0 km` taustaskriptissä) tai se katoaa AIS-datasta. Tämä estää tuplahälytykset rajan tuntumassa.

---

## 📂 Tiedostorakenne

```text
├── .github/
│   └── workflows/
│       └── monitor.yml   # GitHub Actions -ajastus (5 min välein) ja state.json commitointi
├── index.html            # GitHub Pages -nettisivu (kartta, sää, ETA ja selainhälytys)
├── monitor.py            # Python-taustaskripti AIS-seurantaan ja ntfy-hälytyksiin
├── state.json            # Skriptin tallentama tilamuisti aktiivisista tankkereista
└── README.md             # Projektin dokumentaatio
