"""
Action library integration tests.
Runs each Nova Act action against the live simulated portal.

Usage:
  python3 test_actions.py           # run all tests
  python3 test_actions.py freeze    # run only the freeze test
  python3 test_actions.py search payment guests plan profile note

The portal must be running: cd portal && python3 app.py
"""

import sys
import time
from dotenv import load_dotenv

load_dotenv()

import requests
from nova_act import NovaAct

from copilot.actions import (
    add_note,
    check_guest_passes,
    confirm_plan_change,
    create_workflow,
    freeze_membership,
    get_plan_comparison,
    read_profile,
    search_member,
    unfreeze_membership,
    update_payment,
    update_profile_field,
)

PORTAL = "http://localhost:5050"
PASS = "✓"
FAIL = "✗"
results: list[tuple[str, bool, str]] = []


def check_portal():
    try:
        requests.get(f"{PORTAL}/search", timeout=3)
    except Exception:
        print("Portal not running — start it: cd portal && python3 app.py")
        sys.exit(1)


def reset_portal():
    requests.get(f"{PORTAL}/reset", timeout=5)


def log(name: str, ok: bool, detail: str):
    icon = PASS if ok else FAIL
    print(f"  {icon} {name}: {detail}")
    results.append((name, ok, detail))


def run_test_search(nova):
    print("\n── A1: search_member ────────────────────────────────")
    # Unambiguous name
    r = search_member(nova, "James Park 3345")
    ok = r.found and r.name and "Park" in r.name
    log("search by name+account", ok, f"found={r.found} name={r.name} id={r.member_id}")

    # Name only (multiple results expected — Park disambiguation)
    r2 = search_member(nova, "Park")
    log("search ambiguous (Park)", r2.found, f"found={r2.found} ambiguous={r2.ambiguous}")

    # Account last-4 only
    r3 = search_member(nova, "9901")
    ok3 = r3.found and r3.name and "Kim" in r3.name
    log("search by account last-4", ok3, f"found={r3.found} name={r3.name}")


def run_test_read_profile(nova):
    print("\n── A2: read_profile ─────────────────────────────────")
    p = read_profile(nova, "PF-3345")
    ok = "Park" in p.name and p.plan in ("Classic", "Black Card")
    log("read James Park profile", ok, f"name={p.name} plan={p.plan} status={p.status}")


def run_test_freeze(nova):
    print("\n── A3: freeze_membership ────────────────────────────")
    reset_portal()
    r = freeze_membership(nova, "PF-3345", "2026-04-01", "2026-05-31", "Member request")
    ok = r.is_frozen or (r.confirmation_message and "frozen" in r.confirmation_message.lower())
    log("freeze James Park Apr 1 – May 31", ok, f"frozen={r.is_frozen} msg={r.confirmation_message}")

    # Verify freeze persisted
    p = read_profile(nova, "PF-3345")
    log("status is now frozen", p.status.lower() == "frozen", f"status={p.status}")

    # Unfreeze
    u = unfreeze_membership(nova, "PF-3345")
    log("unfreeze", u.success, u.message)


def run_test_payment(nova):
    print("\n── A4: update_payment ───────────────────────────────")
    reset_portal()
    r = update_payment(nova, "PF-6612", "Visa", "4421", "08/28")
    ok = r.card_last4 == "4421" or (r.confirmation_message and "4421" in r.confirmation_message)
    log("update Maria Santos to Visa 4421", ok, f"last4={r.card_last4} exp={r.card_expiry} msg={r.confirmation_message}")


def run_test_guests(nova):
    print("\n── A5: check_guest_passes ───────────────────────────")
    # Black Card member with passes used
    r = check_guest_passes(nova, "PF-9901")
    ok = r.eligible and r.used_this_cycle >= 0
    log("David Kim guest passes", ok, f"eligible={r.eligible} used={r.used_this_cycle} msg={r.status_message}")

    # Classic member — not eligible
    r2 = check_guest_passes(nova, "PF-3345")
    log("James Park (Classic) not eligible", not r2.eligible, f"eligible={r2.eligible}")


def run_test_plan(nova):
    print("\n── A6: change_plan ──────────────────────────────────")
    reset_portal()
    # Read comparison first
    comp = get_plan_comparison(nova, "PF-7788", "Black Card")
    ok = "Black Card" in comp.new_plan and comp.annual_fee_applies
    log("plan comparison for Sarah Chen", ok,
        f"current={comp.current_plan} new={comp.new_plan} annual_fee={comp.annual_fee_applies}")
    print(f"    Copilot would say: \"{comp.summary}\"")

    # Execute upgrade
    r = confirm_plan_change(nova, "PF-7788", "Black Card")
    log("confirm upgrade to Black Card", r.success, r.message)

    # Verify plan changed
    p = read_profile(nova, "PF-7788")
    log("plan is now Black Card", p.plan == "Black Card", f"plan={p.plan} dues={p.monthly_dues}")


def run_test_profile(nova):
    print("\n── A7: update_profile_field ─────────────────────────")
    reset_portal()
    r = update_profile_field(nova, "PF-7788", "email", "sarah.chen.new@gmail.com")
    ok = r.success
    log("update Sarah Chen email", ok, r.message)

    # Verify
    p = read_profile(nova, "PF-7788")
    log("email updated in profile", "sarah.chen.new" in p.email, f"email={p.email}")


def run_test_note(nova):
    print("\n── A8: add_note ─────────────────────────────────────")
    reset_portal()
    r = add_note(nova, "PF-3345", "Member asked about personal training options.")
    log("add note to James Park", r.success, r.message)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

TESTS = {
    "search": run_test_search,
    "profile": run_test_read_profile,
    "freeze": run_test_freeze,
    "payment": run_test_payment,
    "guests": run_test_guests,
    "plan": run_test_plan,
    "email": run_test_profile,
    "note": run_test_note,
}

if __name__ == "__main__":
    check_portal()

    requested = sys.argv[1:] if len(sys.argv) > 1 else list(TESTS.keys())
    unknown = [t for t in requested if t not in TESTS]
    if unknown:
        print(f"Unknown tests: {unknown}. Available: {list(TESTS.keys())}")
        sys.exit(1)

    print("╔══════════════════════════════════════════════════════╗")
    print("║       PF Copilot — Action Library Tests               ║")
    print("╚══════════════════════════════════════════════════════╝")
    print(f"Running: {requested}")

    start = time.time()
    with create_workflow() as workflow:
        with NovaAct(
            starting_page=f"{PORTAL}/search",
            workflow=workflow,
            headless=False,   # visible so you can watch portal navigation
            ignore_https_errors=True,
            screen_width=1600,
            screen_height=900,
        ) as nova:
            for name in requested:
                TESTS[name](nova)

    elapsed = time.time() - start
    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)

    print(f"\n── Results ({'%.1f' % elapsed}s) {'─' * 40}")
    for name, ok, detail in results:
        print(f"  {'✓' if ok else '✗'} {name}")
    print(f"\n  {passed}/{total} passed")

    if passed < total:
        sys.exit(1)
