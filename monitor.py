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

# Kilpilahden jalostamon sataman koordinaatit
TARGET_LAT = 60.3095
TARGET_LON = 25.5520

# Etäisyysrajat ja puskurialue (hysteresis)
ENTER_RADIUS_KM = (
    100  # Hälytys laukeaa, kun alus tulee <= 9.0 km etäisyydelle
)
EXIT_RADIUS_KM = 110.0  # Alus poistetaan muistista vasta >= 11.0 km päässä

# Nopeussuodatus: vaadittu vähimmäisnopeus solmuina (estää paikallaan/ankkurissa olevien hälytykset)
MIN_SPEED_KNOTS = 2.0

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
  if os.path.exists(STATE_FILE):
    with open(STATE_FILE, "r", encoding="utf-8") as f:
      try:
        return json.load(f)
      except json.JSONDecodeError:
        return {}
  return {}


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

  # Talletetaan jokaisen aluksen etäisyys ja nopeus: {mmsi: (dist_km, sog_knots)}
  current_vessels = {}
  for f in features:
    mmsi = str(f.get("mmsi"))
    coords = f.get("geometry", {}).get("coordinates", [])
    if len(coords) < 2:
      continue
    lon, lat = coords[0], coords[1]
    dist = haversine_km(TARGET_LAT, TARGET_LON, lat, lon)
    sog = f.get("properties", {}).get("sog", 0.0)
    if sog is None:
      sog = 0.0
    current_vessels[mmsi] = (dist, sog)

  # 1. TARKISTA UUDET LIIKKUVAT SAAPUJAT (<= 9.0 km JA nopeus >= 2.0 solmua)
  for mmsi, (dist, sog) in current_vessels.items():
    if (
        dist <= ENTER_RADIUS_KM
        and sog >= MIN_SPEED_KNOTS
        and mmsi not in active_tankers
    ):
      name, ship_type = get_vessel_info(mmsi)
      is_tanker = ship_type is not None and 80 <= ship_type <= 89

      if is_tanker:
        print(
            f"Uusi tankkeri havaittu: {name} ({mmsi}), {dist:.2f} km,"
            f" {sog:.1f} kn, tyyppi {ship_type}"
        )
        msg = (
            f"Alus: {name}\n"
            f"MMSI: {mmsi}\n"
            f"Etaisyys Kilpilahdesta: {dist:.2f} km\n"
            f"Nopeus: {sog:.1f} solmua\n"
            f"AIS-tyyppi: {ship_type}"
        )
        send_ntfy(f"Tankkeri saapuu: {name}", msg)
        active_tankers[mmsi] = name
        state_changed = True

  # 2. TARKISTA POISTUNEET TANKKERIT (>= 11.0 km tai kadonnut AIS-kartalta)
  for mmsi in list(active_tankers.keys()):
    vessel_data = current_vessels.get(mmsi)
    dist = vessel_data[0] if vessel_data is not None else None
    if dist is None or dist >= EXIT_RADIUS_KM:
      removed_name = active_tankers.pop(mmsi)
      reason = (
          "kadonnut AIS-datasta"
          if dist is None
          else f"{dist:.2f} km (>= {EXIT_RADIUS_KM} km)"
      )
      print(
          f"Tankkeri poistettu seurannasta: {removed_name} ({mmsi}) - {reason}"
      )
      state_changed = True

  if state_changed:
    save_state(active_tankers)
    print("state.json päivitetty.")
  else:
    print(
        f"Ei muutoksia. Aktiivisia tankkereita seurannassa:"
        f" {len(active_tankers)}."
    )


if __name__ == "__main__":
  main()
