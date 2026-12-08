
import time
import json
import requests

BASE_URL = "http://127.0.0.1:8082/ors/v2"
TIMEOUT = 60

# Coordinates use [longitude, latitude].
START = [106.7009, 10.7769]
END = [106.6817, 10.7626]

HEADERS = {
    "Content-Type": "application/json"
}


def print_result(name, response, elapsed):
    print(f"\n{'=' * 60}")
    print(f"TEST: {name}")
    print(f"HTTP STATUS: {response.status_code}")
    print(f"RESPONSE TIME: {elapsed:.3f}s")

    try:
        data = response.json()
        print(json.dumps(data, indent=2, ensure_ascii=False))

        if response.status_code >= 400:
            print("[FAILED] API returned an error.")
        else:
            print("[PASSED] Request successful.")

    except ValueError:
        print(response.text)


def test_get(name, endpoint):
    try:
        start = time.perf_counter()
        response = requests.get(
            f"{BASE_URL}{endpoint}",
            timeout=TIMEOUT
        )
        elapsed = time.perf_counter() - start
        print_result(name, response, elapsed)

    except requests.RequestException as error:
        print(f"\n[FAILED] {name}: {error}")


def test_post(name, endpoint, payload):
    try:
        start = time.perf_counter()
        response = requests.post(
            f"{BASE_URL}{endpoint}",
            headers=HEADERS,
            json=payload,
            timeout=TIMEOUT
        )
        elapsed = time.perf_counter() - start
        print_result(name, response, elapsed)

    except requests.RequestException as error:
        print(f"\n[FAILED] {name}: {error}")


def main():
    print("=" * 60)
    print("OPENROUTESERVICE API TEST")
    print("=" * 60)
    print(f"Server: {BASE_URL}")
    print(f"Start: {START}")
    print(f"End:   {END}")

    # 1. Health check
    test_get("HEALTH", "/health")

    # 2. Engine status
    test_get("STATUS", "/status")

    # 3. Directions
    test_post(
        "DIRECTIONS",
        "/directions/driving-car",
        {
            "coordinates": [START, END],
            "radiuses": [2000, 2000]
        }
    )

    # 4. Matrix
    test_post(
        "MATRIX",
        "/matrix/driving-car",
        {
            "locations": [START, END],
            "metrics": ["distance", "duration"],
            "units": "km"
        }
    )

    # 5. Isochrones
    test_post(
        "ISOCHRONES",
        "/isochrones/driving-car",
        {
            "locations": [START],
            "range": [300, 600, 900],
            "range_type": "time"
        }
    )

    print("\n" + "=" * 60)
    print("TEST COMPLETED")
    print("=" * 60)


if __name__ == "__main__":
    main()
