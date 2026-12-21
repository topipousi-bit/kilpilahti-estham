import json
import math
import os
import requests

# ==========================================
# ASETUKSET
# ==========================================
# Ntfy-aihe luetaan turvallisesti GitHub Secrets -muuttujasta
NTFY_TOPIC = os.environ.get("NTFY_TOPIC")
if not NTFY_TOPIC:
    raise ValueError("NTFY_TOPIC-ympäristömuuttuja puuttuu!")

# Kilpilahden jalostamon sataman koordinaatit
TARGET_LAT = 60.3095
TARGET_LON = 25.5520

# Etäisyysrajat ja puskurialue (hysteresis)
ENTER_RADIUS_KM = 9.0    # Hälytys laukeaa, kun alus tulee <= 9.0 km etäisyydelle
EXIT_RADIUS_KM = 11.0    # Alus poistetaan muistista vasta >= 11.0 km päässä (9 + 2 km puskuri)

# Tilatiedosto, joka muistaa jo hälytetyt tankkerit
STATE_FILE = "state.json"

DIGITRAFFIC_HEADERS = {
    "Digitraffic-User": "KilpilahtiAISAlert/1.0",
    "Accept-Encoding": "gzip",
}

# ==========================================
# APUFUNKTIOT
# ==========================================
def haversine_km(lat1, lon1, lat2, lon2):
    """Laskee kahden koordinaattipisteen välisen etäisyyden kilometreinä."""
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (
        math.sin(dlat / 2) ** 2
        + math.cos(math.radians(lat1))
        * math.cos(math.radians(lat2))
        * math.sin(dlon / 2) ** 2
    )
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c

def load_state():
    """Lataa aiemmin havaitut tankkerit (sanakirja: {mmsi_str: name})."""
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            try:
                return json.load(f)
            except json.JSONDecodeError:
                return {}
    return {}

def save_state(state):
    """Tallentaa aktiivisten tankkereiden tilan JSON-tiedostoon."""
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)

def get_vessel_info(mmsi):
    """Hakee aluksen nimen ja AIS-tyypin MMSI-numerolla."""
    url = f"https://meri.digitraffic.fi/api/ais/v1/vessels/{mmsi}"
    try:
        r = requests.get(url, headers=DIGITRAFFIC_HEADERS, timeout=10)
        if r.status_code == 200:
            data = r.json()
            return data.get("name", "Tuntematon alus"), data.get("shipType")
    except Exception as e:
        print(f"Virhe haettaessa aluksen {mmsi} tietoja: {e}")
    return "Tuntematon alus", None

def send_ntfy(title, message):
    """Lähettää korkean prioriteetin ilmoituksen ntfy.sh-palveluun."""
    url = f"https://ntfy.sh/{NTFY_TOPIC}"
    headers = {
        "Title": title,
        "Tags": "oil_drum,ship",
        "Priority": "high",
    }
    resp = requests.post(url, data=message.encode("utf-8"), headers=headers, timeout=10)
    resp.raise_for_status()

# ==========================================
# PÄÄOHJELMA
# ==========================================
def main():
    active_tankers = load_state()
    state_changed = False

    print("Haetaan AIS-sijaintidataa Digitrafficista...")
    resp = requests.get(
        "https://meri.digitraffic.fi/api/ais/v1/locations",
        headers=DIGITRAFFIC_HEADERS,
        timeout=25,
    )
    resp.raise_for_status()
    features = resp.json().get("features", [])

    # Rakennetaan kartta nykyisistä alusten etäisyyksistä
    current_distances = {}
    for f in features:
        mmsi = str(f.get("mmsi"))
        coords = f.get("geometry", {}).get("coordinates", [])
        if len(coords) < 2:
            continue
        lon, lat = coords[0], coords[1]
        dist = haversine_km(TARGET_LAT, TARGET_LON, lat, lon)
        current_distances[mmsi] = dist

    # 1. TARKISTA UUDET SAAPUJAT (<= 9.0 km)
    for mmsi, dist in current_distances.items():
        if dist <= ENTER_RADIUS_KM and mmsi not in active_tankers:
            name, ship_type = get_vessel_info(mmsi)
            is_tanker = ship_type is not None and 80 <= ship_type <= 89

            if is_tanker:
                print(f"Uusi tankkeri havaittu: {name} ({mmsi}), {dist:.2f} km, tyyppi {ship_type}")
                msg = (
                    f"Alus: {name}\n"
                    f"MMSI: {mmsi}\n"
                    f"Etaisyys Kilpilahdesta: {dist:.2f} km\n"
                    f"AIS-tyyppi: {ship_type}"
                )
                send_ntfy(f"Tankkeri saapuu: {name}", msg)
                active_tankers[mmsi] = name
                state_changed = True

    # 2. TARKISTA POISTUNEET TANKKERIT (>= 11.0 km tai kadonnut AIS-kartalta)
    for mmsi in list(active_tankers.keys()):
        dist = current_distances.get(mmsi)
        if dist is None or dist >= EXIT_RADIUS_KM:
            removed_name = active_tankers.pop(mmsi)
            reason = "kadonnut AIS-datasta" if dist is None else f"{dist:.2f} km (>= {EXIT_RADIUS_KM} km)"
            print(f"Tankkeri poistettu seurannasta: {removed_name} ({mmsi}) - {reason}")
            state_changed = True

    # Tallenna state.json vain, jos tila muuttui
    if state_changed:
        save_state(active_tankers)
        print("state.json päivitetty.")
    else:
        print(f"Ei muutoksia. Aktiivisia tankkereita seurannassa: {len(active_tankers)}.")

if __name__ == "__main__":
    main()
