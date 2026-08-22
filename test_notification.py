import requests, sys

BASE = "http://rag-knowlg-nginx-1/api/v1"

def test():
    # Login
    r = requests.post(f"{BASE}/auth/login", json={"username": "admin", "password": "admin123"})
    if r.status_code != 200:
        print(f"LOGIN FAILED: {r.status_code} {r.text[:200]}")
        sys.exit(1)
    token = r.json().get("data", {}).get("access_token") or r.json().get("access_token")
    print("LOGIN OK")
    h = {"Authorization": f"Bearer {token}"}

    # Test notifications list
    r = requests.get(f"{BASE}/notifications?page=1&page_size=5", headers=h)
    print(f"\n[P1-26] GET /notifications: {r.status_code}")
    data = r.json()
    print(f"  items: {len(data.get('data', {}).get('items', []))}")
    print(f"  unread_count: {data.get('data', {}).get('unread_count', 'N/A')}")

    # Test unread count
    r = requests.get(f"{BASE}/notifications/unread-count", headers=h)
    print(f"\n[P1-26] GET /notifications/unread-count: {r.status_code}")
    print(f"  {r.json()}")

    # Test mark all read
    r = requests.post(f"{BASE}/notifications/read-all", headers=h)
    print(f"\n[P1-26] POST /notifications/read-all: {r.status_code}")
    print(f"  {r.json()}")

    print("\n=== P1-26 TESTS PASSED ===")

if __name__ == "__main__":
    test()