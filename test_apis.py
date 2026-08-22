import requests, json, sys

BASE = "http://rag-knowlg-nginx-1/api/v1"

def login():
    r = requests.post(f"{BASE}/auth/login", json={"username": "admin", "password": "admin123"})
    if r.status_code != 200:
        print(f"LOGIN FAILED: {r.status_code} {r.text[:200]}")
        sys.exit(1)
    token = r.json().get("data", {}).get("access_token") or r.json().get("access_token")
    print("LOGIN OK, token:", token[:30] + "...")
    return token

def test(name, method, url, headers=None, expected_status=200, **kwargs):
    h = headers or {}
    fn = getattr(requests, method.lower())
    r = fn(url, headers=h, **kwargs)
    status = "PASS" if r.status_code == expected_status else "FAIL"
    resp = r.text[:300]
    print(f"[{status}] {name} ({r.status_code}): {resp}")
    return r

def main():
    token = login()
    h = {"Authorization": f"Bearer {token}"}

    # 1. Test skill favorites
    r = requests.get(f"{BASE}/skill?page=1&page_size=5", headers=h)
    skills = r.json().get("data", {}).get("items", []) or r.json().get("items", [])
    if not skills:
        print("[SKIP] No skills found for testing")
    else:
        skill_id = skills[0]["id"]
        test("Toggle Favorite", "post", f"{BASE}/skill/{skill_id}/favorite", h)
        test("Toggle Favorite (undo)", "post", f"{BASE}/skill/{skill_id}/favorite", h)
        test("List Favorites", "get", f"{BASE}/skill/favorites", h)

    # 2. Test skill batch operations
    if skills and len(skills) >= 2:
        ids = [s["id"] for s in skills[:2]]
        test("Batch Unpublish", "post", f"{BASE}/skill/batch", h, json={"skill_ids": ids, "action": "unpublish"})
        test("Batch Publish", "post", f"{BASE}/skill/batch", h, json={"skill_ids": ids, "action": "publish"})

    # 3. Test Agent schedules
    test("Agent Schedules", "get", f"{BASE}/agent/schedules", h)

    # 4. Test Analytics compare
    test("Analytics Compare", "get", f"{BASE}/analytics/compare?start_a=2026-08-01&end_a=2026-08-05&start_b=2026-07-25&end_b=2026-07-29", h)

    print("\n=== ALL TESTS DONE ===")

if __name__ == "__main__":
    main()