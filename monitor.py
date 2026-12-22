import json
import math
import os
import requests

# ==========================================
# ASETUKSET
# ==========================================
NTFY_TOPIC = os.environ.get("NTFY_TOPIC")
if not NTFY_TOPIC:
    raise ValueError("NTFY_TOPIC-ympäristömuuttuja puuttuu!")

# Kilpilahden jalostamon sataman keskipiste (origo)
TARGET_LAT = 60.3095
TARGET_LON = 25.5520

# Ulommat etäisyysrajat (Esthamsfjärden 10 km + 2 km puskurialue)
ENTER_RADIUS_KM = 10.0
EXIT_RADIUS_KM = 12.0

# Laiturialue ja sisäankkuripaikan rengasalue (etäisyys origosta)
BERTH_MAX_KM = 2.20
ANCHOR_MIN_KM = 3.15
ANCHOR_MAX_KM = 5.30

# Nopeusrajat (solmuina)
STOPPED_MAX_SPEED_KNOTS = 1.0  # Alle tämän nopeuden = paikallaan (laiturissa tai ankkurissa)
MOVING_MIN_SPEED_KNOTS = 2.0   # Yli tämän nopeuden = liikkeellä

# Sallittu kulmapoikkeama suuntimasta kohti satamaa (asteina, +/- 60 astetta)
TOWARDS_PORT_MAX_ANGLE_DIFF = 60.0

STATE_FILE = "state.json"

DIGITRAFFIC_HEADERS = {
    "Digitraffic-User": "KilpilahtiAISAlert/1.0",
    "Accept-Encoding": "gzip",
}


# ==========================================
# APUFUNKTIOT
# ==========================================
def haversine_km(lat1, lon1, lat2, lon2):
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


def bearing_deg(lat1, lon1, lat2, lon2):
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dlon = math.radians(lon2 - lon1)
    x = math.sin(dlon) * math.cos(phi2)
    y = math.cos(phi1) * math.sin(phi2) - (
        math.sin(phi1) * math.cos(phi2) * math.cos(dlon)
    )
    initial_bearing = math.degrees(math.atan2(x, y))
    return (initial_bearing + 360.0) % 360.0


def angle_diff_deg(a, b):
    diff = abs(a - b) % 360.0
    return 360.0 - diff if diff > 180.0 else diff


def is_heading_towards_port(lat, lon, cog):
    if cog is None or cog >= 360.0:
        return False
    target_bearing = bearing_deg(lat, lon, TARGET_LAT, TARGET_LON)
    return angle_diff_deg(cog, target_bearing) <= TOWARDS_PORT_MAX_ANGLE_DIFF


def load_state():
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except json.JSONDecodeError:
        return {}

    normalized = {}
    for mmsi, val in raw.items():
        if isinstance(val, str):
            normalized[mmsi] = {"name": val, "status": "inbound"}
        elif isinstance(val, dict):
            normalized[mmsi] = val
    return normalized


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def get_vessel_info(mmsi):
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
    url = f"https://ntfy.sh/{NTFY_TOPIC}"
    headers = {
        "Title": title,
        "Tags": "oil_drum,ship",
        "Priority": "high",
    }
    resp = requests.post(
        url, data=message.encode("utf-8"), headers=headers, timeout=10
    )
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

    current_vessels = {}
    for f in features:
        mmsi = str(f.get("mmsi"))
        coords = f.get("geometry", {}).get("coordinates", [])
        if len(coords) < 2:
            continue
        lon, lat = coords[0], coords[1]
        dist = haversine_km(TARGET_LAT, TARGET_LON, lat, lon)

        props = f.get("properties", {})
        sog = props.get("sog")
        sog = 0.0 if sog is None else float(sog)
        cog = props.get("cog")
        cog = None if cog is None else float(cog)

        current_vessels[mmsi] = {
            "dist": dist,
            "sog": sog,
            "cog": cog,
            "lat": lat,
            "lon": lon,
        }

    # 1. KÄSITELLÄÄN ALUEELLA (<= 10.0 km) OLEVAT ALUKSET
    for mmsi, v in current_vessels.items():
        dist = v["dist"]
        sog = v["sog"]
        cog = v["cog"]
        lat, lon = v["lat"], v["lon"]

        if dist > ENTER_RADIUS_KM:
            continue

        in_berth_zone = dist <= BERTH_MAX_KM
        in_anchor_zone = ANCHOR_MIN_KM <= dist <= ANCHOR_MAX_KM
        is_stopped = sog < STOPPED_MAX_SPEED_KNOTS
        is_moving = sog >= MOVING_MIN_SPEED_KNOTS
        towards_port = is_heading_towards_port(lat, lon, cog)

        # A) Alus ei ole vielä seurannassa
        if mmsi not in active_tankers:
            if not ((in_berth_zone or in_anchor_zone) and is_stopped) and not (
                is_moving and towards_port
            ):
                continue

            name, ship_type = get_vessel_info(mmsi)
            is_tanker = ship_type is not None and 80 <= ship_type <= 89
            if not is_tanker:
                continue

            if in_berth_zone and is_stopped:
                print(f"Tankkeri rekisteröity laituriin: {name} ({mmsi}), {dist:.2f} km")
                active_tankers[mmsi] = {
                    "name": name,
                    "status": "berthed",
                    "ship_type": ship_type,
                }
                state_changed = True

            elif in_anchor_zone and is_stopped:
                print(
                    f"Tankkeri rekisteröity sisäankkuriin: {name} ({mmsi}), {dist:.2f} km"
                )
                active_tankers[mmsi] = {
                    "name": name,
                    "status": "anchored",
                    "ship_type": ship_type,
                }
                state_changed = True

            elif is_moving and towards_port:
                print(
                    f"Uusi saapuva tankkeri: {name} ({mmsi}), {dist:.2f} km, {sog:.1f} kn"
                )
                cog_str = f"{cog:.0f}°" if cog is not None else "Ei tiedossa"
                msg = (
                    f"Alus: {name}\n"
                    f"MMSI: {mmsi}\n"
                    f"Tilanne: Saapuu alueelle\n"
                    f"Etaisyys satamasta: {dist:.2f} km\n"
                    f"Nopeus: {sog:.1f} solmua (suunta {cog_str})\n"
                    f"AIS-tyyppi: {ship_type}"
                )
                send_ntfy(f"Tankkeri saapuu: {name}", msg)
                active_tankers[mmsi] = {
                    "name": name,
                    "status": "inbound",
                    "ship_type": ship_type,
                }
                state_changed = True

        # B) Alus on jo seurannassa -> tarkistetaan tilamuutokset
        else:
            entry = active_tankers[mmsi]
            name = entry.get("name", "Tuntematon alus")
            status = entry.get("status", "inbound")
            ship_type = entry.get("ship_type", "80-89")

            if status != "berthed" and in_berth_zone and is_stopped:
                print(f"Tankkeri kiinnittyi laituriin: {name} ({mmsi}), {dist:.2f} km")
                entry["status"] = "berthed"
                state_changed = True

            elif status != "anchored" and in_anchor_zone and is_stopped:
                print(
                    f"Tankkeri pysähtyi sisäankkuriin: {name} ({mmsi}), {dist:.2f} km"
                )
                entry["status"] = "anchored"
                state_changed = True

            elif status == "anchored" and is_moving:
                if towards_port:
                    print(
                        f"Tankkeri lähtee sisäankkurista kohti satamaa: {name} ({mmsi}), "
                        f"{dist:.2f} km, {sog:.1f} kn"
                    )
                    cog_str = f"{cog:.0f}°" if cog is not None else "Ei tiedossa"
                    msg = (
                        f"Alus: {name}\n"
                        f"MMSI: {mmsi}\n"
                        f"Tilanne: Lahtee sisaankkurista kohti satamaa\n"
                        f"Etaisyys satamasta: {dist:.2f} km\n"
                        f"Nopeus: {sog:.1f} solmua (suunta {cog_str})\n"
                        f"AIS-tyyppi: {ship_type}"
                    )
                    send_ntfy(f"Tankkeri saapuu ankkurista: {name}", msg)
                    entry["status"] = "docking"
                    state_changed = True
                elif not in_anchor_zone:
                    print(
                        f"Tankkeri poistui sisäankkurista merelle päin: {name} ({mmsi}), {dist:.2f} km"
                    )
                    entry["status"] = "outbound"
                    state_changed = True

            elif status == "berthed" and is_moving and not in_berth_zone:
                print(f"Tankkeri lähti laiturista: {name} ({mmsi}), {dist:.2f} km")
                entry["status"] = "outbound"
                state_changed = True

    # 2. POISTETAAN ALUEELTA KOKONAAN POISTUNEET (>= 12.0 km tai kadonnut AIS-datasta)
    for mmsi in list(active_tankers.keys()):
        v = current_vessels.get(mmsi)
        dist = v["dist"] if v is not None else None
        if dist is None or dist >= EXIT_RADIUS_KM:
            removed = active_tankers.pop(mmsi)
            reason = (
                "kadonnut AIS-datasta"
                if dist is None
                else f"{dist:.2f} km (>= {EXIT_RADIUS_KM} km)"
            )
            print(
                f"Tankkeri poistettu seurannasta: {removed.get('name')} ({mmsi}) - {reason}"
            )
            state_changed = True

    if state_changed:
        save_state(active_tankers)
        print("state.json päivitetty.")
    else:
        print(
            f"Ei tilamuutoksia. Seurannassa olevia tankkereita: {len(active_tankers)}."
        )


if __name__ == "__main__":
    main()
